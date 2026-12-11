"""Semantic retriever and read-only field value index built over Catalog metadata."""

import json
import math
import re
import sqlite3
from collections import Counter, deque
from contextlib import closing
from pathlib import Path
from typing import Literal, TypedDict

from .catalog import Catalog, CatalogContext, Metric


_ASCII_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_AMBIGUOUS_AMOUNT_TERMS = ("销售额", "营收", "收入", "金额")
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

    def _detect_ambiguity_hints(self, question: str) -> list[str]:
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

        scored_metrics: list[tuple[float, Metric]] = []
        for metric, doc_tokens in self._metric_docs:
            exact_hits = [len(alias) for alias in metric["aliases"] if alias.casefold() in lowered]
            cosine = _cosine(q_tokens, doc_tokens, self._idf)
            score = (1.0 + max(exact_hits) * 0.02 if exact_hits else 0.0) + cosine
            if exact_hits or cosine >= 0.08:
                scored_metrics.append((score, metric))

        scored_metrics.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
        selected_metrics_pairs = scored_metrics[:top_k_metrics]
        matched_metrics = [metric for _, metric in selected_metrics_pairs]
        matched_metric_evidence = [
            {"name": metric["name"], "score": round(score, 4)}
            for score, metric in selected_metrics_pairs
        ]

        value_hits = self._match_values(question, q_tokens, top_k=top_k_values)
        ambiguity_hints = self._detect_ambiguity_hints(question)

        seed_tables: set[str] = set()
        for metric in matched_metrics:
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

        q_low = query.strip().casefold()
        q_tokens = _tokens(query)
        results: list[dict] = []
        seen: set[tuple[str, str | None]] = set()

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
                seen.add((canonical, alias))

        if self.db_path is not None and self.db_path.is_file():
            uri = f"{self.db_path.resolve().as_uri()}?mode=ro"
            quoted_table = '"' + table.replace('"', '""') + '"'
            quoted_col = '"' + column.replace('"', '""') + '"'
            with closing(sqlite3.connect(uri, uri=True, timeout=1.0)) as connection:
                connection.execute("PRAGMA query_only = ON")
                if q_low:
                    rows = connection.execute(
                        f"SELECT DISTINCT {quoted_col} FROM {quoted_table} "
                        f"WHERE {quoted_col} IS NOT NULL AND LOWER(CAST({quoted_col} AS TEXT)) LIKE ? "
                        f"LIMIT ?",
                        (f"%{q_low}%", limit),
                    ).fetchall()
                    if not rows:
                        rows = connection.execute(
                            f"SELECT DISTINCT {quoted_col} FROM {quoted_table} "
                            f"WHERE {quoted_col} IS NOT NULL LIMIT ?",
                            (limit,),
                        ).fetchall()
                else:
                    rows = connection.execute(
                        f"SELECT DISTINCT {quoted_col} FROM {quoted_table} "
                        f"WHERE {quoted_col} IS NOT NULL LIMIT ?",
                        (limit,),
                    ).fetchall()
                for row in rows:
                    val = str(row[0])
                    if (val, None) not in seen and not any(r["canonical_value"] == val for r in results):
                        results.append({
                            "table": table,
                            "column": column,
                            "alias": None,
                            "canonical_value": val,
                            "source": "sqlite",
                        })
                        seen.add((val, None))

        return results[:limit]
