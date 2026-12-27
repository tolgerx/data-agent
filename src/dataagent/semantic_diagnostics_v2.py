"""Contract-driven static diagnostics over qualified SQLite scopes."""

import re
from collections import defaultdict
from dataclasses import dataclass, field

from sqlglot import exp, parse
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, build_scope

from .catalog import Catalog
from .semantic_diagnostics import (
    DiagnosticReport, Finding, UnresolvedScope, _column_literal, _conjuncts, _walk,
)

ColumnOrigin = tuple[str, str]
Edge = tuple[str, str]
PARENT = {"parent_entity_count", "ratio_with_parent_denominator"}
PRESERVE = PARENT | {"distinct_entity_count", "order_level_avg_or_rate", "two_stage_entity_rate"}


def _origins(names):
    return {tuple(name.casefold().split(".", 1)) for name in names}


def _terms(expr):
    """Predicates guaranteed for every row. None denotes IS NOT NULL."""
    expr = expr.unnest()
    if isinstance(expr, exp.Or):
        return _terms(expr.left) & _terms(expr.right)
    if isinstance(expr, exp.And):
        return _terms(expr.left) | _terms(expr.right)
    if pair := _column_literal(expr):
        col, value = pair
    elif (isinstance(expr, exp.Not) and isinstance(expr.this, exp.Is)
          and isinstance(expr.this.expression, exp.Null) and isinstance(expr.this.this, exp.Column)):
        col, value = expr.this.this, None
    else:
        return set()
    return {(col.table.casefold(), col.name.casefold(), value)}


@dataclass
class Relation:
    tables: set[str]
    columns: dict[str, set[ColumnOrigin]]
    direct_columns: dict[str, ColumnOrigin]
    many: set[Edge] = field(default_factory=set)
    required: dict[Edge, str] = field(default_factory=dict)
    filtered: set[str] = field(default_factory=set)
    grouping_key: frozenset[str] | None = None
    grouped_columns: set[str] = field(default_factory=set)
    values: dict[str, set[ColumnOrigin]] = field(default_factory=dict)
    nonadditive: set[str] = field(default_factory=set)


class SelectScope:
    def __init__(self, scope: Scope, sources: dict[str, Relation]):
        self.scope = scope
        self.select = scope.expression
        self.sources = sources
        self.joins = self.select.args.get("joins") or []
        self.where = self.select.args.get("where")
        self.having = self.select.args.get("having")
        self.projections = dict(zip(
            (name.casefold() for name in scope.outer_columns or self.select.named_selects),
            (projection.unalias() for projection in self.select.expressions),
            strict=True,
        ))
        group = self.select.args.get("group")
        self.groups = group.expressions if group else []
        self.keys = {self.direct(group) for group in self.groups}
        self.aggregates = [
            node for expression in [*self.select.expressions, *([self.having] if self.having else [])]
            for node in _walk(expression) if isinstance(node, exp.AggFunc)
        ]

    def lineage(self, expression: exp.Expr) -> set[ColumnOrigin]:
        origins = set()
        for node in _walk(expression):
            if isinstance(node, exp.Column) and (source := self.sources.get(node.table.casefold())):
                origins.update(source.columns.get(node.name.casefold(), ()))
        return origins

    def value_lineage(self, expression: exp.Expr) -> set[ColumnOrigin]:
        """Trace contributed values separately from the predicates selecting them."""
        if isinstance(expression, exp.Query):
            return set()
        if isinstance(expression, exp.Column):
            source = self.sources.get(expression.table.casefold())
            name = expression.name.casefold()
            return (source.values or source.columns).get(name, set()) if source else set()
        if isinstance(expression, exp.Case):
            parts = [branch.args["true"] for branch in expression.args["ifs"]]
            if default := expression.args.get("default"):
                parts.append(default)
        else:
            parts = expression.iter_expressions()
        return set().union(*(self.value_lineage(part) for part in parts))

    def nonadditive(self, expression):
        for node in _walk(expression):
            if isinstance(node, (exp.Count, exp.Avg)):
                return True
            if isinstance(node, exp.Column) and (source := self.sources.get(node.table.casefold())):
                if node.name.casefold() in source.nonadditive:
                    return True
        return False

    def direct(self, expression: exp.Expr) -> ColumnOrigin | None:
        expression = expression.unnest()
        if isinstance(expression, exp.Column) and (source := self.sources.get(expression.table.casefold())):
            return source.direct_columns.get(expression.name.casefold())
        return None

    def status_filters(self, alias: str) -> set[tuple[str, str | None]]:
        """An inner ON can filter either side. A left ON only constrains its right input."""
        terms = _terms(self.where.this) if self.where else set()
        if self.having:
            group_columns = {
                (column.table.casefold(), column.name.casefold())
                for expression in self.groups if isinstance(column := expression.unnest(), exp.Column)
            }
            terms.update(term for term in _terms(self.having.this) if term[:2] in group_columns)
        for join in self.joins:
            if join.args.get("on") and (not join.side or join.alias_or_name.casefold() == alias):
                terms.update(_terms(join.args["on"]))
        return {(column, literal) for qualifier, column, literal in terms if qualifier == alias}

    def constrained(self, predicate):
        node = predicate.unnest()
        if isinstance(node, exp.Or):
            return self.constrained(node.left) & self.constrained(node.right)
        if isinstance(node, exp.And):
            return self.constrained(node.left) | self.constrained(node.right)
        if isinstance(node, exp.EQ) and all(
            isinstance(side.unnest(), exp.Column) for side in (node.left, node.right)
        ):
            return set()
        return {table for table, _ in self.lineage(node)}

    def joined_once(self, alias, parent_keys=None):
        source = self.sources[alias]
        key = source.grouping_key
        if not key and not source.grouped_columns:
            return False
        for join in self.joins:
            matched = set()
            if on := join.args.get("on"):
                for term in _conjuncts(on):
                    if isinstance(term, exp.EQ):
                        a, b = term.left.unnest(), term.right.unnest()
                        if isinstance(a, exp.Column) and isinstance(b, exp.Column) and a.table != b.table:
                            matched.update(c.name.casefold() for c in (a, b) if c.table.casefold() == alias)
            if key and key <= matched:
                return True
            # An additional grouping expression (e.g. a parent attribute)
            # need not be repeated in ON when the grouped parent key matches.
            if parent_keys and any(source.direct_columns.get(name) in parent_keys
                                   for name in matched & source.grouped_columns):
                return True
        return False

    def relation(self, engine):
        tables = set()
        required = {}
        filtered = self.constrained(self.where.this) if self.where else set()
        many = set()
        for alias, source in self.sources.items():
            for parent, child in source.many:
                if not self.joined_once(alias, engine.keys[parent]):
                    many.add((parent, child))
        anchor = self.select.args.get("from_")
        if anchor:
            first = self.sources[anchor.this.alias_or_name.casefold()]
            tables.update(first.tables)
            required.update(first.required)
            filtered.update(first.filtered)
        for join in self.joins:
            source = self.sources[join.alias_or_name.casefold()]
            on = join.args.get("on")
            if not join.side:
                required.update(source.required)
                filtered.update(source.filtered)
                if on:
                    filtered.update(self.constrained(on))
            for edge in sorted(engine.optional):
                parent, child = edge
                forward = parent in tables and child in source.tables
                reverse = child in tables and parent in source.tables
                # Two summaries may both contain the entire edge in their ancestry.
                # Joining those summaries does not introduce a new mandatory child.
                if {parent, child} <= tables or {parent, child} <= source.tables:
                    continue
                if (forward and not join.side) or reverse:
                    required.setdefault(edge, join.sql(dialect="sqlite"))
            tables.update(source.tables)

        self.existence_counts = set()
        if self.having:
            for term in _conjuncts(self.having.this):
                if not isinstance(term, (exp.GTE, exp.GT)):
                    continue
                count, limit = term.left.unnest(), term.right.unnest()
                if isinstance(count, exp.Count) and isinstance(limit, exp.Literal) and limit.is_number:
                    threshold = float(limit.this)
                    if threshold == (1 if isinstance(term, exp.GTE) else 0):
                        self.existence_counts.add(id(count))
                    if threshold > 0 or isinstance(term, exp.GT):
                        filtered.update(t for t, _ in self.lineage(count))
                        if isinstance(count.this, exp.Star) and self.groups:
                            filtered.update(c for p, c in engine.optional if c in tables and engine.grouped(self, p))

        columns = {name: self.lineage(expr) for name, expr in self.projections.items()}
        direct = {name: col for name, expr in self.projections.items() if (col := self.direct(expr))}
        key = frozenset(
            next((name for name, expr in self.projections.items() if expr.unnest() == group.unnest()), "")
            for group in self.groups
        )
        # Check the input grain before reducing this scope to a scalar.
        self.input_many = many.copy()
        if self.aggregates and not self.groups:
            many.clear()
        elif len(self.groups) == 1:
            many = {(p, c) for p, c in many if not engine.grouped(self, p)}
        if self.select.args.get("distinct") and not self.groups:
            key = frozenset(columns)
            if len(key) == 1 and direct:
                many = {(p, c) for p, c in many if not engine.keys[p].intersection(direct.values())}
        return Relation(
            tables, columns, direct, many, required, filtered,
            grouping_key=key if key and "" not in key else None,
            grouped_columns={name for name, expr in self.projections.items()
                             if any(expr.unnest() == group.unnest() for group in self.groups)},
            values={name: self.value_lineage(expr) for name, expr in self.projections.items()},
            nonadditive={name for name, expr in self.projections.items() if self.nonadditive(expr)},
        )


class DiagnosticEngine:
    def __init__(self, catalog: Catalog, question: str | None):
        self.catalog = catalog
        self.question = (question or "").casefold()
        self.metrics = {m["name"]: m for m in catalog.metrics}
        self.measures = {n: _origins(m.get("measure_columns", [])) for n, m in self.metrics.items()}
        self.hits = set()
        for name, metric in self.metrics.items():
            for alias in [name, *metric.get("aliases", [])]:
                # A shortened count label may describe only the population of a different metric.
                if (metric.get("aggregation_semantics") == "parent_entity_count"
                        and alias != name and name.startswith(alias)):
                    continue
                if alias.casefold() in self.question:
                    self.hits.add(name)
        self.semantics = {self.metrics[n].get("aggregation_semantics") for n in self.hits}
        self.optional = set()
        self.children = defaultdict(set)
        self.keys = defaultdict(set)
        self.lookups = defaultdict(set)
        for join in catalog.joins:
            p, c = join["left"].casefold(), join["right"].casefold()
            if join.get("optional_right"):
                self.optional.add((p, c))
            if join["cardinality"] == "N:1":
                self.lookups[p].add(c)
            if join["cardinality"] == "1:N":
                self.children[p].add(c)
                for condition in join["on"]:
                    for col in parse(condition, read="sqlite")[0].find_all(exp.Column):
                        self.keys[p].add((col.table.casefold(), col.name.casefold()))
        # Propagate restrictions through chains of dimension lookups.
        for source in list(self.lookups):
            pending = list(self.lookups[source])
            while pending:
                target = pending.pop()
                extra = self.lookups[target] - self.lookups[source]
                self.lookups[source].update(extra)
                pending.extend(extra)
        self.primary = {}
        for table, definition in catalog.tables.items():
            pk = definition.get("primary_key") or definition.get("grain", [])
            self.primary[table] = {(table, col.casefold()) for col in pk}
            self.keys[table].update(self.primary[table])
        self.dimensions = {
            dim["name"]: _origins([f'{dim["table"]}.{dim["column"]}', *dim.get("hierarchy", [])])
            for dim in catalog.dimensions
        }
        self.findings: list[Finding] = []
        self.views: dict[Scope, SelectScope] = {}
        self.relations: dict[Scope, Relation] = {}
        self.opaque_projection = False
        self.uncertain_filter = False

    def grouped(self, view, parent):
        pk = self.primary[parent]
        return bool(pk and pk <= view.keys) or (len(pk) == 1 and bool(view.keys & self.keys[parent]))

    def _table(self, table: str) -> Relation:
        if table not in self.catalog.tables:
            raise UnresolvedScope(f"无法解析目录外的数据来源：{table}。")
        columns = {name.casefold(): (table, name.casefold()) for name in self.catalog.tables[table]["columns"]}
        many = {(p, table) for p, children in self.children.items() if table in children}
        return Relation({table}, {name: {col} for name, col in columns.items()}, columns, many)

    def _build(self, scope: Scope) -> Relation:
        if scope not in self.views:
            sources = {}
            for name, (_, source) in scope.selected_sources.items():
                if isinstance(source, Scope):
                    sources[name.casefold()] = self._build(source)
                elif isinstance(source, exp.Table) and isinstance(source.this, exp.Identifier):
                    sources[name.casefold()] = self._table(source.name.casefold())
                else:
                    raise UnresolvedScope("无法静态解析数据来源。")
            view = SelectScope(scope, sources)
            self.views[scope] = view
            self.relations[scope] = view.relation(self)
            for subquery in scope.subquery_scopes:
                node = subquery.expression
                while node.parent is not scope.expression:
                    node = node.parent
                if not any(node is projection for projection in view.select.expressions):
                    raise UnresolvedScope("无法静态解析非 SELECT 投影子查询对行集或过滤条件的影响。")
                if subquery.is_correlated_subquery:
                    self.opaque_projection = True
                else:
                    self._build(subquery)
        return self.relations[scope]

    def _add(self, rule_id: str, message: str, evidence: exp.Expr | str) -> None:
        finding = {
            "rule_id": rule_id,
            "message": message,
            "evidence": evidence if isinstance(evidence, str) else evidence.sql(dialect="sqlite"),
        }
        if finding not in self.findings:
            self.findings.append(finding)

    def _filters(self, scope, origin, literal, inherited):
        view = self.views[scope]
        propagated = defaultdict(set)
        for name in inherited:
            expr = view.projections[name].unnest()
            if (not isinstance(expr, exp.Column) or view.select.args.get("limit")
                    or ((view.groups or view.aggregates) and expr not in view.groups)):
                self.uncertain_filter = True
            else:
                propagated[expr.table.casefold()].add(expr.name.casefold())
        for alias, (_, source) in scope.selected_sources.items():
            alias = alias.casefold()
            rel = view.sources[alias]
            # A projection-only scope can reach base tables exclusively through
            # scalar subqueries. Its row-source table set does not include them.
            if not isinstance(source, Scope) and origin[0] not in rel.tables:
                continue
            valid = propagated[alias]
            for col, value in view.status_filters(alias):
                if value == literal and origin in rel.columns.get(col, ()):
                    if rel.direct_columns.get(col) == origin:
                        valid.add(col)
                    else:
                        self.uncertain_filter = True
            if isinstance(source, Scope):
                self._filters(source, origin, literal, valid)
            elif origin[1] not in valid:
                if view.having and origin in view.lineage(view.having):
                    self.uncertain_filter = True
                if any(isinstance(node, (exp.Case, exp.Filter)) and origin in view.lineage(node)
                       for expr in view.select.expressions for node in _walk(expr)):
                    self.uncertain_filter = True
                condition = "IS NOT NULL" if literal is None else f"= '{literal}'"
                self._add("required_filter_missing", f"缺少必要过滤 {'.'.join(origin)} {condition}。", source)
        for subquery in scope.subquery_scopes:
            if subquery in self.views:
                self._filters(subquery, origin, literal, set())

    def _mentions(self, term):
        term = term.casefold()
        if term.isascii():
            return bool(re.search(r"(?<![a-z0-9_])" + re.escape(term) + r"(?![a-z0-9_])", self.question))
        return term in self.question

    def _requirements(self, root):
        inferred = set()
        for view in self.views.values():
            for agg in view.aggregates:
                inferred.update(self.candidates(view.lineage(agg)))
        names = self.hits or inferred or self.metrics.keys()
        contracts = {}
        for name in sorted(names):
            terms = set()
            for text in self.metrics[name].get("required_filters", []):
                predicates = _terms(parse(text, read="sqlite")[0])
                if not predicates:
                    raise UnresolvedScope("无法解析必要过滤契约。")
                terms.update(predicates)
            contracts[name] = terms
        if not contracts:
            return
        combine = set.union if self.hits else set.intersection
        requirements = combine(*contracts.values())
        for table, column, value in sorted(requirements, key=str):
            origin = (table, column)
            mappings = self.catalog.value_mappings.get(".".join(origin), {})
            mentioned = {v for label, v in mappings.items() if self._mentions(label) or self._mentions(v)}
            locked = any(
                (table, column, value) in terms and self.metrics[name].get("aggregation_semantics") != "parent_entity_count"
                for name, terms in contracts.items() if name in self.hits
            )
            if (value is not None and mentioned - {value} and value not in mentioned
                    and not self._mentions(value) and not locked):
                continue
            self._filters(root, origin, value, set())

    def candidates(self, origins):
        matches = {name for name, cols in self.measures.items() if cols & origins}
        if matches & self.hits:
            return matches & self.hits
        exact = {name for name in matches if self.measures[name] <= origins}
        return exact or matches

    def requested(self, origin):
        table, col = origin
        description = self.catalog.tables[table]["columns"][col].casefold()
        words = {col, col.replace("_", " ")}
        words.update(w for w in col.split("_") if len(w) > 3 and w not in {"value", "amount"})
        for phrase in re.findall(r"[一-鿿]{2,}|[a-z]{3,}", description):
            if phrase.startswith(("不含", "排除", "不包含")):
                continue
            if phrase not in {"real", "text", "integer", "numeric", "单位"}:
                words.add(phrase)
                if re.match("[一-鿿]", phrase):
                    words.add(phrase[-2:])
                    words.add(phrase.split("的")[-1])
        pattern = "(?:" + "|".join(re.escape(w) for w in words if w) + ")"
        return bool(re.search(pattern, self.question) and not re.search(
            r"(?:不包含|不含|不计|排除|剔除|去掉|excluding|exclude|without)\s*" + pattern, self.question
        ))

    def _amount(self, agg, origins):
        if isinstance(agg, exp.Sum) and isinstance(agg.this, exp.Distinct) and any(
            m.get("disallow_sum_distinct") and self.measures[n] & origins for n, m in self.metrics.items()
        ):
            self._add("entity_key_duplication", "按实体粒度求和，避免 DISTINCT 合并同值记录。", agg)
        candidates = self.hits or self.candidates(origins)
        # For reciprocal exclusions, an explicitly requested addition resolves
        # the ambiguity between two possible base measures.
        if not self.hits and len(candidates) > 1:
            allowed = {
                name for name in candidates
                if (mixed := _origins(self.metrics[name].get("disallowed_mix_columns", [])) & origins)
                and all(self.requested(col) for col in mixed)
            }
            if allowed:
                return
        for name in sorted(candidates):
            metric = self.metrics[name]
            for col in sorted(_origins(metric.get("disallowed_mix_columns", [])) & origins):
                if self.measures[name] & origins or not any(col in self.measures[n] for n in self.hits):
                    if not self.requested(col):
                        self._add("disallowed_measure_mix", f"{name} 应排除 {'.'.join(col)}。", agg)

    def _dimensions(self, view, names):
        expressions = [*view.groups, *(expr for expr in view.projections.values()
                                       if not any(isinstance(n, exp.AggFunc) for n in _walk(expr)))]
        origins = set()
        for expr in expressions:
            for node in _walk(expr):
                if isinstance(node, exp.Column):
                    alias = node.table.casefold()
                    if alias in view.sources and not view.joined_once(alias):
                        origins.update(view.lineage(node))
        dims = {name for name, cols in self.dimensions.items() if cols & origins}
        for rule in self.catalog.metric_dimension_compatibility:
            if (not rule["compatible"] and names.intersection(rule["metrics"])
                    and dims.intersection(rule["dimensions"])):
                resolution = (rule.get("resolution") or "").strip()
                message = rule["reason"] + (f" {resolution}" if resolution else "")
                self._add("incompatible_metric_dimension", message, view.select)

    def _aggregates(self, view):
        rel = self.relations[view.scope]
        names = set()
        counts = set()
        aggregate_columns = set()
        detail_targets = {
            table for agg in view.aggregates if isinstance(agg, (exp.Sum, exp.Avg))
            and not agg.find_ancestor(exp.Having) for table, _ in view.value_lineage(agg)
        }
        for agg in view.aggregates:
            if id(agg) in view.existence_counts:
                continue
            origins = view.lineage(agg)
            aggregate_columns.update(origins)
            names.update(self.candidates(origins))
            if isinstance(agg, (exp.Sum, exp.Avg)):
                self._amount(agg, origins)
            distinct = isinstance(agg.this, exp.Distinct)
            star = isinstance(agg.this, exp.Star)
            if isinstance(agg, exp.Count):
                if distinct:
                    for name in sorted(self.hits):
                        metric = self.metrics[name]
                        if origins & _origins(metric.get("disallowed_distinct_keys", [])):
                            self._add("entity_key_duplication", f'{name} 请按 {metric.get("entity_key")} 去重。', agg)
                for parent in sorted(rel.tables):
                    detail_count = (not self.semantics & PARENT and self.children.get(parent, set()) & detail_targets
                                    and view.direct(agg.this) in self.keys[parent] - self.primary[parent])
                    if detail_count:
                        continue
                    if star or origins & self.keys[parent]:
                        counts.add(parent)
                    if (not distinct and (star or view.direct(agg.this) in self.keys[parent])
                            and (not self.question or self.semantics & PARENT or (not self.hits and not star))
                            and not self.grouped(view, parent) and any(p == parent for p, _ in view.input_many)):
                        self._add("entity_key_duplication", f"按 {parent} 主键去重，避免重复统计。", agg)
            # Even an already summarized measure can be repeated by a raw sibling.
            for p, b in sorted(view.input_many):
                for a in sorted(self.children[p] - {b}):
                    if (star and (p, a) in view.input_many) or any(t == a for t, _ in origins):
                        if (p, a) in view.input_many and star and a > b:
                            continue
                        self._add("entity_key_duplication", f"{a} 与 {b} 连接会放大行数，请先按 {p} 连接键汇总。", agg)
        if view.aggregates:
            # Use the question to disambiguate the current measure, without
            # assigning unrelated sibling metrics to every subquery.
            local_hits = {n for n in self.hits if self.measures[n] & aggregate_columns}
            self._dimensions(view, (names | local_hits) or self.hits)
        for (parent, child), evidence in rel.required.items():
            if {child, *self.lookups[child]} & rel.filtered:
                continue
            # A ratio of sums over the same detail measure is invariant to
            # missing child rows. A parent denominator or another source is not.
            ratios = [node for expr in view.select.expressions for node in _walk(expr)
                      if isinstance(node, exp.Div)]
            other_sources = any(
                view.nonadditive(node) or {table for table, _ in view.value_lineage(node)} != {child}
                for node in ratios
            )
            sensitive = (
                parent in counts or any(isinstance(a, exp.Avg) for a in view.aggregates)
                or other_sources
                or (view.scope.is_root and (self.semantics & PRESERVE or len(self.hits) > 1))
            )
            if sensitive:
                self._add("inner_join_drops_optional_rows",
                          f"以 {parent} 为基表 LEFT JOIN {child}，保留无匹配记录的父行。", evidence)

    def run(self, root):
        self._build(root)
        if self.hits or any(view.aggregates for view in self.views.values()):
            self._requirements(root)
        if self.uncertain_filter:
            return DiagnosticReport("undecidable", undecidable_reason="必要过滤依赖聚合或行数限制。")
        for view in self.views.values():
            self._aggregates(view)
        if self.findings:
            return DiagnosticReport("violation", self.findings)
        if self.opaque_projection:
            return DiagnosticReport("undecidable", undecidable_reason="相关投影子查询的口径无法静态解析。")
        return DiagnosticReport("ok")


def diagnose_sql_v2(sql: str, catalog: Catalog, *, question: str | None = None) -> DiagnosticReport:
    """Check statically provable violations of the supported metric rules."""
    try:
        statements = [
            statement for statement in parse(sql, read="sqlite")
            if statement is not None and not isinstance(statement, exp.Semicolon)
        ]
        if len(statements) != 1 or not isinstance(statements[0], exp.Select):
            raise UnresolvedScope("仅支持单条 SELECT 或 WITH SELECT 查询，不分析集合操作。")
        statement = statements[0]
        if statement.find(exp.Into, exp.SetOperation) or any(
            node.args.get("recursive") for node in statement.find_all(exp.With)
        ):
            raise UnresolvedScope("集合操作或递归 CTE 超出静态分析范围。")
        if any(
            join.side not in ("", "LEFT") or join.method or join.kind not in ("", "INNER", "OUTER", "CROSS")
            for join in statement.find_all(exp.Join)
        ) or statement.find(exp.Window):
            raise UnresolvedScope("连接或窗口函数的实体粒度超出静态分析范围。")
        schema = {name: dict.fromkeys(table["columns"], "UNKNOWN") for name, table in catalog.tables.items()}
        qualified = qualify(statement, dialect="sqlite", schema=schema, identify=False)
        root = build_scope(qualified)
        if root is None or any(
            not isinstance(scope.expression, exp.Select) or not scope.expression.expressions
            for scope in root.traverse()
        ):
            raise UnresolvedScope("无法静态解析查询作用域。")
        return DiagnosticEngine(catalog, question).run(root)
    except UnresolvedScope as error:
        return DiagnosticReport("undecidable", undecidable_reason=str(error))
    except (SqlglotError, RecursionError, ValueError):
        return DiagnosticReport("undecidable", undecidable_reason="SQLite SQL 或列引用无法静态解析。")
