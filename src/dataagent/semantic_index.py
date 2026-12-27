"""Semantic retriever and read-only field value index built over Catalog metadata."""

import json
import math
import re
import sqlite3
from collections import Counter, deque
from contextlib import closing
from pathlib import Path
from time import monotonic
from typing import Literal, TypedDict

from .catalog import Catalog, CatalogContext, CompatibilityRule, Dimension, Metric


_ASCII_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_AMBIGUOUS_AMOUNT_TERMS = ("销售额", "营收", "收入", "金额")
_ACCOUNTING_TERMS = ("税额", "运费", "均价", "客单价", "实付", "实收", "成交额", "净")
_DISAMBIGUATED_AMOUNT_TERMS = (
    "商品成交额",
    "成交额",
    "商品销售额",
    "gmv",
    "实付总额",
    "支付总额",
    "实收金额",
    "付款金额",
    "客单价",
    "平均订单金额",
    "单均商品成交额",
    "运费",
)


class ValueMatch(TypedDict):
    table: str
    column: str
    alias: str | None
    canonical_value: str
    match_type: Literal["mapping_exact", "mapping_fuzzy", "db_value"]
    score: float


class RetrievalEvidence(TypedDict):
    matched_metrics: list[dict]
    selected_tables: list[str]
    bridge_tables: list[str]
    value_hits: list[ValueMatch]
    ambiguity_hints: list[str]
    context_chars: int
    full_context_chars: int


class RetrievalResult(TypedDict):
    context: CatalogContext
    evidence: RetrievalEvidence


def _tokens(text: str) -> Counter[str]:
    """Extract lowercase ASCII tokens plus Chinese unigrams and bigrams."""
    lowered = text.casefold()
    counts: Counter[str] = Counter(_ASCII_TOKEN_RE.findall(lowered))
    for run in _CJK_RUN_RE.findall(lowered):
        counts.update(run)
        if len(run) > 1:
            counts.update(run[i : i + 2] for i in range(len(run) - 1))
    return counts


def _cosine(left: Counter[str], right: Counter[str], idf: dict[str, float] | None = None) -> float:
    if not left or not right:
        return 0.0
    shared = left.keys() & right.keys()
    if not shared:
        return 0.0
    weight = (lambda token: idf.get(token, 1.0)) if idf is not None else (lambda _token: 1.0)
    dot = sum(left[t] * right[t] * (weight(t) ** 2) for t in shared)
    left_norm = math.sqrt(sum((left[t] * weight(t)) ** 2 for t in left))
    right_norm = math.sqrt(sum((right[t] * weight(t)) ** 2 for t in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return dot / (left_norm * right_norm)


def _table_from_ref(ref: str) -> str | None:
    if "." in ref:
        return ref.split(".", 1)[0].strip()
    return None


def _bfs_bridge_tables(seeds: list[str], adjacency: dict[str, set[str]]) -> list[str]:
    """Find intermediate tables needed to connect seed tables across catalog joins."""
    if len(seeds) <= 1:
        return []
    seed_set = set(seeds)
    added: set[str] = set()
    root = seeds[0]
    connected = {root}
    remaining = seed_set - connected
    while remaining:
        found_path: list[str] | None = None
        queue: deque[list[str]] = deque([[node] for node in sorted(connected)])
        visited = set(connected)
        while queue:
            path = queue.popleft()
            tail = path[-1]
            if tail in remaining:
                found_path = path
                break
            for neighbor in sorted(adjacency.get(tail, ())):
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append([*path, neighbor])
        if found_path is None:
            # Disconnected component: re-anchor on the next unreachable seed.
            next_seed = min(remaining)
            connected.add(next_seed)
            remaining.remove(next_seed)
            continue
        for node in found_path:
            connected.add(node)
            if node not in seed_set:
                added.add(node)
            remaining.discard(node)
    return sorted(added)


class SemanticIndex:
    """Deterministic semantic retriever and SQLite field value index."""

    def __init__(
        self,
        catalog: Catalog,
        db_path: Path | None = None,
        *,
        max_distinct_per_column: int = 200,
    ):
        if max_distinct_per_column <= 0:
            raise ValueError("max_distinct_per_column 须为正整数。")
        self.catalog = catalog
        self.db_path = db_path
        self.max_distinct_per_column = max_distinct_per_column
        self._full_context = catalog.business_context()
        self._full_context_chars = len(json.dumps(self._full_context, ensure_ascii=False))

        self._metric_docs: list[tuple[Metric, Counter[str]]] = []
        for metric in catalog.metrics:
            text = " ".join([
                metric["name"],
                *metric["aliases"],
                metric["definition"],
                " ".join(metric.get("required_filters", [])),
            ])
            self._metric_docs.append((metric, _tokens(text)))

        self._dimension_docs: list[tuple[Dimension, Counter[str], list[str]]] = []
        for dim in catalog.dimensions:
            names = [dim["name"], *dim["aliases"], *dim.get("rollups", {})]
            text = " ".join([*names, dim["description"], dim["column"], *dim.get("hierarchy", [])])
            names.extend(item["term"] for item in dim.get("ambiguous_terms", []))
            self._dimension_docs.append((dim, _tokens(text), names))

        self._table_docs: dict[str, Counter[str]] = {}
        for table_name, table in catalog.tables.items():
            col_text = " ".join(f"{col} {desc}" for col, desc in table["columns"].items())
            self._table_docs[table_name] = _tokens(f"{table_name} {table['description']} {col_text}")

        all_docs = [doc for _, doc in self._metric_docs] + list(self._table_docs.values())
        doc_count = max(len(all_docs), 1)
        df: Counter[str] = Counter()
        for doc in all_docs:
            df.update(doc.keys())
        self._idf = {token: math.log((doc_count + 1) / (freq + 1)) + 1.0 for token, freq in df.items()}

        self._join_adj: dict[str, set[str]] = {name: set() for name in catalog.tables}
        for join in catalog.joins:
            left, right = join.get("left"), join.get("right")
            if left in self._join_adj and right in self._join_adj:
                self._join_adj[left].add(right)
                self._join_adj[right].add(left)

        self._db_values: dict[tuple[str, str], list[str]] = {}
        if db_path is not None and db_path.is_file():
            self._load_db_values(db_path)

    def _load_db_values(self, db_path: Path) -> None:
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1.0)) as connection:
            connection.execute("PRAGMA query_only = ON")
            for table_name, table in self.catalog.tables.items():
                row = connection.execute(
                    "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ? COLLATE NOCASE",
                    (table_name,),
                ).fetchone()
                if row is None:
                    continue
                for column in table["columns"]:
                    quoted_table = '"' + table_name.replace('"', '""') + '"'
                    quoted_col = '"' + column.replace('"', '""') + '"'
                    try:
                        distinct_rows = connection.execute(
                            f"SELECT DISTINCT {quoted_col} FROM {quoted_table} "
                            f"WHERE {quoted_col} IS NOT NULL AND typeof({quoted_col}) = 'text' "
                            f"LIMIT ?",
                            (self.max_distinct_per_column + 1,),
                        ).fetchall()
                    except sqlite3.Error:
                        continue
                    if 0 < len(distinct_rows) <= self.max_distinct_per_column:
                        values = [str(r[0]) for r in distinct_rows if str(r[0]).strip()]
                        if values:
                            self._db_values[(table_name, column)] = values

    def _match_dimensions(self, lowered: str, metrics: list[Metric]) -> list[Dimension]:
        if not self._dimension_docs:
            return []
        # A metric such as 客户复购率 does not by itself request 客户地理.
        remaining = lowered
        for metric in metrics:
            for alias in sorted(metric["aliases"], key=len, reverse=True):
                remaining = remaining.replace(alias.casefold(), " ")
        tokens = _tokens(remaining)
        matches = []
        for dim, doc, names in self._dimension_docs:
            columns = [dim["column"], *(ref.split(".")[1] for ref in dim.get("hierarchy", []))]
            columns.extend(item["column"].split(".")[1] for item in dim.get("time_columns", []))
            exact = any(name.casefold() in lowered for name in names) or any(
                col.casefold() in tokens for col in columns
            )
            # A shared single character (e.g. 单) is too weak to infer a grouping.
            shared_phrase = any(len(t) > 1 and t in doc for t in tokens)
            if exact or (shared_phrase and _cosine(tokens, doc, self._idf) >= 0.18):
                matches.append(dim)
        return matches

    def _matching_rules(self, metrics: list[Metric], dimensions: list[Dimension]) -> list[CompatibilityRule]:
        metric_names = {m["name"] for m in metrics}
        dim_names = {d["name"] for d in dimensions}
        return [
            rule for rule in self.catalog.metric_dimension_compatibility
            if metric_names.intersection(rule["metrics"]) and dim_names.intersection(rule["dimensions"])
        ]

    def _detect_ambiguity_hints(
        self, question: str, matched_metrics: list[Metric] | None = None,
        matched_dimensions: list[Dimension] | None = None,
    ) -> list[str]:
        hints = self._amount_hints(question)
        lowered = question.casefold()
        for dim in self.catalog.dimensions:
            # Prefer the longer term when aliases overlap (里约热内卢 / 里约).
            seen = []
            for item in sorted(dim.get("ambiguous_terms", []), key=lambda a: -len(a["term"])):
                term = item["term"].casefold()
                if term not in lowered or any(term in previous for previous in seen):
                    continue
                seen.append(term)
                if any(word.casefold() in lowered for word in item.get("explicit_disambiguators", [])):
                    continue
                missing_year = item.get("require_missing_year", False)
                if missing_year and re.search(r"20[0-9]{2}", lowered):
                    continue
                reason = "缺少年份" if missing_year else "存在歧义"
                choices = "、".join(item["candidates"])
                hints.append(f"【{dim['name']}】“{item['term']}”{reason}，请明确范围：{choices}。")

        metrics = matched_metrics or []
        dimensions = matched_dimensions or []
        for rule in self._matching_rules(metrics, dimensions):
            if rule["compatible"]:
                continue
            names = "、".join(m["name"] for m in metrics if m["name"] in rule["metrics"])
            axes = "、".join(d["name"] for d in dimensions if d["name"] in rule["dimensions"])
            advice = rule.get("resolution", "请更换维度或明确归因规则。")
            hints.append(f"【指标与维度不兼容】{names}不可直接按{axes}切分。{rule['reason']}建议：{advice}")
        return hints

    def _amount_hints(self, question: str) -> list[str]:
        if self.catalog.dimensions or self.catalog.metric_dimension_compatibility:
            amount_metrics = [
                m["name"] for m in self.catalog.metrics if m.get("ambiguous_group") == "amount"
            ]
            lowered = question.casefold()
            if len(amount_metrics) < 2 or not any(t in lowered for t in _AMBIGUOUS_AMOUNT_TERMS):
                return []
            terms = _AMBIGUOUS_AMOUNT_TERMS + _ACCOUNTING_TERMS
            for metric in self.catalog.metrics:
                names = [metric["name"], *metric.get("aliases", [])]
                if metric.get("ambiguous_group") == "amount" or any(
                    term in name for name in names for term in terms
                ):
                    if any(name and name.casefold() in lowered for name in names):
                        return []
            joined = "、".join(amount_metrics)
            return [f"问题中的金额/销售额表述存在歧义，候选口径包括：{joined}，请明确所需统计口径。"]

        # Frozen v1 wording and vocabulary.
        lowered = question.casefold()
        has_generic_amount = any(term in lowered for term in _AMBIGUOUS_AMOUNT_TERMS)
        has_specific_amount = any(term in lowered for term in _DISAMBIGUATED_AMOUNT_TERMS)
        if not has_generic_amount or has_specific_amount:
            return []
        amount_metrics = [
            metric["name"]
            for metric in self.catalog.metrics
            if metric.get("ambiguous_group") == "amount"
        ]
        if len(amount_metrics) < 2:
            return []
        joined = "、".join(amount_metrics)
        return [f"问题中的金额/销售额表述存在歧义，候选口径包括：{joined}（不含运费的商品口径 vs 含运费实付口径）。"]

    def _match_values(self, question: str, query_tokens: Counter[str], top_k: int) -> list[ValueMatch]:
        lowered = question.casefold()
        best: dict[tuple[str, str, str], ValueMatch] = {}

        def record(hit: ValueMatch) -> None:
            key = (hit["table"], hit["column"], hit["canonical_value"])
            previous = best.get(key)
            if previous is None or hit["score"] > previous["score"]:
                best[key] = hit

        geo_tables = {
            dim["table"] for dim in self.catalog.dimensions
            if dim["dimension_type"] == "geography" and dim.get("ambiguous_terms")
        }
        for col_ref, mapping in self.catalog.value_mappings.items():
            table_name, _, column = col_ref.partition(".")
            if table_name not in self.catalog.tables or not column:
                continue
            for alias, canonical in mapping.items():
                alias_low = alias.casefold()
                canon_low = canonical.casefold()
                if alias_low in lowered:
                    record({
                        "table": table_name,
                        "column": column,
                        "alias": alias,
                        "canonical_value": canonical,
                        "match_type": "mapping_exact",
                        "score": round(1.0 + min(len(alias_low), 20) * 0.01, 4),
                    })
                elif len(canon_low) >= 2 and re.search(rf"(?<![a-z0-9_]){re.escape(canon_low)}(?![a-z0-9_])", lowered):
                    record({
                        "table": table_name,
                        "column": column,
                        "alias": alias,
                        "canonical_value": canonical,
                        "match_type": "mapping_exact",
                        "score": 0.95,
                    })
                else:
                    # Fuzzy matching must not undo an explicit state/city distinction.
                    if table_name in geo_tables:
                        continue
                    overlap = _cosine(query_tokens, _tokens(alias))
                    if overlap >= 0.55:
                        record({
                            "table": table_name,
                            "column": column,
                            "alias": alias,
                            "canonical_value": canonical,
                            "match_type": "mapping_fuzzy",
                            "score": round(overlap * 0.85, 4),
                        })

        for (table_name, column), values in self._db_values.items():
            for value in values:
                val_low = value.casefold()
                if len(val_low) >= 2 and (
                    re.search(rf"(?<![a-z0-9_]){re.escape(val_low)}(?![a-z0-9_])", lowered)
                    if val_low.isascii()
                    else val_low in lowered
                ):
                    record({
                        "table": table_name,
                        "column": column,
                        "alias": None,
                        "canonical_value": value,
                        "match_type": "db_value",
                        "score": round(0.92 + min(len(val_low), 20) * 0.005, 4),
                    })
                else:
                    overlap = _cosine(query_tokens, _tokens(value.replace("_", " ")))
                    if overlap >= 0.6:
                        record({
                            "table": table_name,
                            "column": column,
                            "alias": None,
                            "canonical_value": value,
                            "match_type": "db_value",
                            "score": round(overlap * 0.8, 4),
                        })

        ordered = sorted(
            best.values(),
            key=lambda item: (-item["score"], item["table"], item["column"], item["canonical_value"]),
        )
        return ordered[:top_k]

    def retrieve(
        self,
        question: str,
        *,
        top_k_metrics: int = 3,
        top_k_values: int = 8,
    ) -> RetrievalResult:
        lowered = question.casefold()
        q_tokens = _tokens(question)

        # Grouping words alone are not evidence for a metric (e.g. 按支付方式统计).
        metric_query = lowered
        for _, _, names in self._dimension_docs:
            for name in sorted(names, key=len, reverse=True):
                metric_query = metric_query.replace(name.casefold(), " ")
        metric_tokens = _tokens(metric_query) if self._dimension_docs else q_tokens
        scored_metrics: list[tuple[float, Metric]] = []
        exact_metrics: list[tuple[float, Metric]] = []
        for metric, doc_tokens in self._metric_docs:
            exact_hits = [len(alias) for alias in metric["aliases"] if alias.casefold() in lowered]
            if self._dimension_docs and not exact_hits:
                labels = _tokens(" ".join([metric["name"], *metric["aliases"]]))
                if not any(len(t) > 1 and t in labels for t in metric_tokens):
                    continue
            cosine = _cosine(metric_tokens, doc_tokens, self._idf)
            score = (1.0 + max(exact_hits) * 0.02 if exact_hits else 0.0) + cosine
            if exact_hits and self._dimension_docs:
                exact_metrics.append((score, metric))
            elif exact_hits or cosine >= 0.08:
                scored_metrics.append((score, metric))

        # Do not issue incompatibility warnings for unrelated lexical runners-up.
        scored_metrics = exact_metrics or scored_metrics
        scored_metrics.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
        selected_metrics_pairs = scored_metrics[:top_k_metrics]
        matched_metrics = [metric for _, metric in selected_metrics_pairs]
        matched_metric_evidence = [
            {"name": metric["name"], "score": round(score, 4)}
            for score, metric in selected_metrics_pairs
        ]

        value_hits = self._match_values(question, q_tokens, top_k=top_k_values)
        matched_dimensions = self._match_dimensions(lowered, matched_metrics)
        ambiguity_hints = self._detect_ambiguity_hints(question, matched_metrics, matched_dimensions)

        seed_tables: set[str] = set()
        for dim in matched_dimensions:
            seed_tables.add(dim["table"])
            seed_tables.update(ref.split(".")[0] for ref in dim.get("hierarchy", []))
        for metric in matched_metrics:
            if self._dimension_docs:
                seed_tables.update(ref.split(".")[0] for ref in metric.get("measure_columns", []))
            measure_table = metric.get("measure_table")
            if isinstance(measure_table, str) and measure_table in self.catalog.tables:
                seed_tables.add(measure_table)
            for ref in metric.get("entity_key", []):
                if (table_name := _table_from_ref(ref)) in self.catalog.tables:
                    seed_tables.add(table_name)
            for expr in metric.get("required_filters", []):
                for token in _ASCII_TOKEN_RE.findall(expr.casefold()):
                    if token in self.catalog.tables:
                        seed_tables.add(token)

        for hit in value_hits:
            seed_tables.add(hit["table"])

        for table_name, doc_tokens in self._table_docs.items():
            table_meta = self.catalog.tables[table_name]
            name_mentioned = bool(re.search(rf"(?<![a-z0-9_]){re.escape(table_name.casefold())}(?![a-z0-9_])", lowered))
            col_mentioned = any(
                re.search(rf"(?<![a-z0-9_]){re.escape(col.casefold())}(?![a-z0-9_])", lowered)
                for col in table_meta["columns"]
            )
            lexical = _cosine(q_tokens, doc_tokens, self._idf)
            if name_mentioned or col_mentioned or lexical >= 0.14:
                seed_tables.add(table_name)

        ordered_seeds = [t for t in self.catalog.tables if t in seed_tables]
        if ordered_seeds:
            bridge_tables = _bfs_bridge_tables(ordered_seeds, self._join_adj)
            selected_set = seed_tables | set(bridge_tables)
            selected_tables = [t for t in self.catalog.tables if t in selected_set]
        else:
            bridge_tables = []
            selected_tables = list(self.catalog.tables.keys())
            selected_set = set(selected_tables)

        joins = [
            join
            for join in self.catalog.joins
            if join.get("left") in selected_set and join.get("right") in selected_set
        ]
        relationships = [
            rel
            for rel in self.catalog.relationships
            if any(table_name in rel for table_name in selected_set)
        ] or list(self.catalog.relationships)
        value_mappings = {
            col_ref: mapping
            for col_ref, mapping in self.catalog.value_mappings.items()
            if col_ref.split(".", 1)[0] in selected_set
        }

        context: CatalogContext = {
            "tables": {t: self.catalog.tables[t] for t in selected_tables},
            "relationships": relationships,
            "metrics": matched_metrics or list(self.catalog.metrics),
        }
        if joins:
            context["joins"] = joins
        if value_mappings:
            context["value_mappings"] = value_mappings

        if matched_dimensions:
            context["dimensions"] = matched_dimensions
            rules = self._matching_rules(matched_metrics, matched_dimensions)
            if rules:
                context["metric_dimension_compatibility"] = rules

        context_chars = len(json.dumps(context, ensure_ascii=False))
        return {
            "context": context,
            "evidence": {
                "matched_metrics": matched_metric_evidence,
                "selected_tables": selected_tables,
                "bridge_tables": bridge_tables,
                "value_hits": value_hits,
                "ambiguity_hints": ambiguity_hints,
                "context_chars": context_chars,
                "full_context_chars": self._full_context_chars,
            },
        }

    def search_values(self, table: str, column: str, query: str = "", *, limit: int = 10) -> list[dict]:
        """Search known mappings and read-only distinct DB values for a catalog column."""
        if table not in self.catalog.tables:
            raise ValueError(f"未知业务表：{table}")
        if column not in self.catalog.tables[table]["columns"]:
            raise ValueError(f"表 {table} 中不存在允许的字段：{column}")
        if limit <= 0:
            raise ValueError("limit 须为正整数。")

        limit = min(limit, 50)
        q_low = query.strip().casefold()
        q_tokens = _tokens(query)
        results: list[dict] = []
        col_ref = f"{table}.{column}"
        for alias, canonical in self.catalog.value_mappings.get(col_ref, {}).items():
            if (
                not q_low
                or q_low in alias.casefold()
                or q_low in canonical.casefold()
                or _cosine(q_tokens, _tokens(alias)) >= 0.4
            ):
                results.append({
                    "table": table,
                    "column": column,
                    "alias": alias,
                    "canonical_value": canonical,
                    "source": "value_mapping",
                })
                if len(results) == limit:
                    return results

        if self.db_path is not None and self.db_path.is_file():
            uri = f"{self.db_path.resolve().as_uri()}?mode=ro"
            quoted_table = '"' + table.replace('"', '""') + '"'
            quoted_col = '"' + column.replace('"', '""') + '"'
            with closing(sqlite3.connect(uri, uri=True, timeout=1.0)) as connection:
                connection.execute("PRAGMA query_only = ON")
                connection.execute("PRAGMA trusted_schema = OFF")
                if hasattr(connection, "setlimit") and hasattr(sqlite3, "SQLITE_LIMIT_LENGTH"):
                    connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 100_000)
                deadline = monotonic() + 2.0
                connection.set_progress_handler(lambda: monotonic() >= deadline, 1000)
                base = f"SELECT DISTINCT {quoted_col} FROM {quoted_table} WHERE {quoted_col} IS NOT NULL"
                try:
                    queries = [(base + " LIMIT ?", (limit,))]
                    if q_low:
                        queries.insert(0, (base + f" AND LOWER(CAST({quoted_col} AS TEXT)) LIKE ? LIMIT ?",
                                           (f"%{q_low}%", limit)))
                    seen = {row["canonical_value"] for row in results}
                    for statement, params in queries:
                        matched = False
                        for row in connection.execute(statement, params):
                            matched = True
                            val = str(row[0])
                            if val in seen:
                                continue
                            results.append({
                                "table": table,
                                "column": column,
                                "alias": None,
                                "canonical_value": val,
                                "source": "sqlite",
                            })
                            seen.add(val)
                            if len(results) == limit:
                                return results
                        if matched:
                            break
                except sqlite3.OperationalError as error:
                    if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_INTERRUPT:
                        raise

        return results
