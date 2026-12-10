"""Static checks for the Olist metric contract, using SQLite scopes and column lineage.

Simple CTEs and derived tables propagate projected columns, grouping keys and filters.
Set operations, recursion, windows and joins beyond INNER, CROSS and LEFT are
undecidable, as are subqueries in row predicates. Independent scalar projections
are analyzed separately. A correlated SELECT projection leaves the surrounding
row set intact, so an independently provable finding still applies (pilot_012 A).
With no such finding the result is undecidable.
"""

from dataclasses import dataclass, field
from typing import Literal, TypedDict

from sqlglot import exp, parse
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, build_scope

from .catalog import Catalog


class Finding(TypedDict):
    rule_id: str
    message: str
    evidence: str


@dataclass(frozen=True)
class DiagnosticReport:
    status: Literal["ok", "violation", "undecidable"]
    findings: list[Finding] = field(default_factory=list)
    undecidable_reason: str | None = None


ORDERS = "已交付订单数"
MERCHANDISE = "商品成交额"
AOV = "客单价"
CUSTOMERS = "已交付下单客户数"
PRICE = ("order_items", "price")
FREIGHT = ("order_items", "freight_value")
PAYMENT = ("order_payments", "payment_value")
STATUS = ("orders", "order_status")
ORDER_LEVEL = {ORDERS, AOV, CUSTOMERS}
ColumnOrigin = tuple[str, str]


class UnresolvedScope(ValueError):
    pass


def _walk(expression: exp.Expr):
    return expression.walk(prune=lambda node: isinstance(node, exp.Query))


def _conjuncts(expression: exp.Expr):
    expression = expression.unnest()
    if isinstance(expression, exp.And):
        yield from _conjuncts(expression.left)
        yield from _conjuncts(expression.right)
    else:
        yield expression


def _column_literal(expression: exp.Expr) -> tuple[exp.Column, str] | None:
    if isinstance(expression, exp.EQ):
        left, right = expression.left.unnest(), expression.right.unnest()
        if isinstance(left, exp.Literal):
            left, right = right, left
    elif isinstance(expression, exp.In) and len(expression.expressions) == 1:
        left, right = expression.this.unnest(), expression.expressions[0].unnest()
    else:
        return None
    if isinstance(left, exp.Column) and isinstance(right, exp.Literal) and right.is_string:
        return left, right.this
    return None


def _status_terms(expression: exp.Expr) -> set[tuple[str, str, str]]:
    expression = expression.unnest()
    if isinstance(expression, exp.And):
        return _status_terms(expression.left) | _status_terms(expression.right)
    if isinstance(expression, exp.Or):
        return _status_terms(expression.left) & _status_terms(expression.right)
    if pair := _column_literal(expression):
        column, literal = pair
        return {(column.table.casefold(), column.name.casefold(), literal)}
    return set()


@dataclass
class Relation:
    tables: set[str]
    columns: dict[str, set[ColumnOrigin]]
    direct_columns: dict[str, ColumnOrigin]
    many_per_order: set[str] = field(default_factory=set)
    item_requirement: str | None = None
    item_filter: bool = False
    grouping_key: frozenset[str] | None = None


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
        self.by_order = len(self.groups) == 1 and self._is_order_key(self.groups[0])
        self.aggregates = [
            node for expression in self.select.expressions
            for node in _walk(expression) if isinstance(node, exp.AggFunc)
        ]

    def lineage(self, expression: exp.Expr) -> set[ColumnOrigin]:
        origins = set()
        for node in _walk(expression):
            if isinstance(node, exp.Column) and (source := self.sources.get(node.table.casefold())):
                origins.update(source.columns.get(node.name.casefold(), ()))
        return origins

    def direct(self, expression: exp.Expr) -> ColumnOrigin | None:
        expression = expression.unnest()
        if isinstance(expression, exp.Column) and (source := self.sources.get(expression.table.casefold())):
            return source.direct_columns.get(expression.name.casefold())
        return None

    def _is_order_key(self, expression: exp.Expr) -> bool:
        origin = self.direct(expression)
        return origin is not None and origin[1] == "order_id"

    def status_filters(self, alias: str) -> set[tuple[str, str]]:
        """An inner ON can filter either side. A left ON only constrains its right input."""
        terms = _status_terms(self.where.this) if self.where else set()
        if self.having:
            group_columns = {
                (column.table.casefold(), column.name.casefold())
                for expression in self.groups if isinstance(column := expression.unnest(), exp.Column)
            }
            terms.update(term for term in _status_terms(self.having.this) if term[:2] in group_columns)
        for join in self.joins:
            if join.args.get("on") and (not join.side or join.alias_or_name.casefold() == alias):
                terms.update(_status_terms(join.args["on"]))
        return {(column, literal) for qualifier, column, literal in terms if qualifier == alias}

    def _item_predicate(self, expression: exp.Expr) -> bool:
        expression = expression.unnest()
        if isinstance(expression, exp.Or):
            return self._item_predicate(expression.left) and self._item_predicate(expression.right)
        if isinstance(expression, exp.And):
            return self._item_predicate(expression.left) or self._item_predicate(expression.right)
        if isinstance(expression, exp.EQ) and all(
            isinstance(operand.unnest(), exp.Column) for operand in (expression.left, expression.right)
        ):
            return False
        return any(
            table in {"products", "product_category_name_translation"}
            or (table == "order_items" and column in {"product_id", "seller_id", "price", "freight_value"})
            for table, column in self.lineage(expression)
        )

    def _item_threshold(self) -> bool:
        if not self.by_order or not self.having:
            return False
        for predicate in _conjuncts(self.having.this):
            if not isinstance(predicate, (exp.GT, exp.GTE)):
                continue
            count, limit = predicate.left.unnest(), predicate.right.unnest()
            if isinstance(count, exp.Count) and isinstance(limit, exp.Literal) and limit.is_number:
                if any(table == "order_items" for table, _ in self.lineage(count)):
                    return True
                if (count.this is None or isinstance(count.this, exp.Star)) and any(
                    "order_items" in source.tables for source in self.sources.values()
                ):
                    return True
        return False

    def _joins_order_to_item(self, join: exp.Join) -> bool:
        on = join.args.get("on")
        return on is not None and any(
            isinstance(term, exp.EQ) and {self.direct(term.left), self.direct(term.right)}
            == {("orders", "order_id"), ("order_items", "order_id")}
            for term in _conjuncts(on)
        )

    def may_multiply(self, alias: str) -> bool:
        source = self.sources[alias]
        if not source.many_per_order:
            return False
        if source.grouping_key is not None:
            for join in self.joins:
                matched = set()
                if on := join.args.get("on"):
                    for term in _conjuncts(on):
                        if not isinstance(term, exp.EQ):
                            continue
                        left, right = term.left.unnest(), term.right.unnest()
                        if isinstance(left, exp.Column) and isinstance(right, exp.Column) and left.table != right.table:
                            matched.update(
                                column.name.casefold() for column in (left, right) if column.table.casefold() == alias
                            )
                if source.grouping_key <= matched:
                    return False
        return True

    def relation(self) -> Relation:
        tables = set().union(*(source.tables for source in self.sources.values()))
        many = set().union(*(source.many_per_order for source in self.sources.values()))
        columns = {name: self.lineage(expression) for name, expression in self.projections.items()}
        direct = {
            name: origin for name, expression in self.projections.items()
            if (origin := self.direct(expression)) is not None
        }
        grouping_key = frozenset(
            next((name for name, expression in self.projections.items() if expression.unnest() == group.unnest()), "")
            for group in self.groups
        )
        if not self.groups or "" in grouping_key:
            grouping_key = None
        if (
            self.by_order
            or (self.aggregates and not self.groups)
            or (self.select.args.get("distinct") and len(direct) == len(columns) == 1
                and self._is_order_key(next(iter(self.projections.values()))))
        ):
            many = set()
        anchor = self.select.args.get("from_")
        if not anchor:
            return Relation(tables, columns, direct, many)
        anchor_name = anchor.this.alias_or_name.casefold()
        anchor_relation = self.sources[anchor_name]
        mandatory = [anchor_relation]
        requirement = anchor_relation.item_requirement
        for join in self.joins:
            source = self.sources[join.alias_or_name.casefold()]
            if join.side == "LEFT":
                if "orders" not in anchor_relation.tables and "orders" in source.tables:
                    if self._joins_order_to_item(join):
                        requirement = requirement or join.sql(dialect="sqlite")
                continue
            mandatory.append(source)
            if source.item_requirement or self._joins_order_to_item(join):
                requirement = requirement or join.sql(dialect="sqlite")
        predicates = [self.where.this] if self.where else []
        predicates.extend(join.args["on"] for join in self.joins if not join.side and join.args.get("on"))
        filtered = (
            self._item_threshold()
            or any(source.item_filter for source in mandatory)
            or any(self._item_predicate(predicate) for predicate in predicates)
        )
        return Relation(
            tables, columns, direct, many, requirement if "orders" in tables else None, filtered, grouping_key,
        )


class DiagnosticEngine:
    def __init__(self, catalog: Catalog, question: str | None):
        self.catalog = catalog
        self.question = (question or "").casefold()
        self.metrics = {
            metric["name"] for metric in catalog.metrics if any(
                alias.casefold() in self.question for alias in [metric["name"], *metric["aliases"]]
            )
        }
        if self.metrics - {ORDERS} and not any(
            alias.casefold() in self.question
            for metric in catalog.metrics if metric["name"] == ORDERS
            for alias in metric["aliases"] if alias != "已交付订单"
        ) and ORDERS not in self.question:
            # "已交付订单的商品成交额" specifies the population but requests only GMV.
            self.metrics.discard(ORDERS)
        self.required_status = next((
            pair[1] for metric in catalog.metrics
            if not self.metrics or metric["name"] in self.metrics
            for requirement in metric.get("required_filters", ())
            if (pair := _column_literal(parse(requirement, read="sqlite")[0]))
            and (pair[0].table.casefold(), pair[0].name.casefold()) == STATUS
        ), None)
        self.many_tables = {
            join["right"].casefold() for join in catalog.joins
            if join.get("left", "").casefold() == "orders" and join.get("cardinality") == "1:N"
        }
        self.customer_key = next((
            key for metric in catalog.metrics if metric["name"] == CUSTOMERS
            for key in metric.get("entity_key", ())
        ), "customers.customer_unique_id")
        self.findings: list[Finding] = []
        self.views: dict[Scope, SelectScope] = {}
        self.relations: dict[Scope, Relation] = {}
        self.opaque_projection = False
        self.uncertain_filter = False

    def _table(self, table: str) -> Relation:
        if table not in self.catalog.tables:
            raise UnresolvedScope(f"无法解析目录外的数据来源：{table}。")
        definition = self.catalog.tables[table]
        columns = {name.casefold(): (table, name.casefold()) for name in definition["columns"]}
        grain = definition.get("grain", definition.get("primary_key", []))
        many = table in self.many_tables or (
            table in {"order_items", "order_payments"} and len(grain) > 1 and "order_id" in grain
        )
        return Relation({table}, {name: {origin} for name, origin in columns.items()}, columns, {table} if many else set())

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
            self.relations[scope] = view.relation()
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

    def _delivered(self, scope: Scope, inherited: set[str]) -> None:
        view = self.views[scope]
        # A downstream predicate can cross a projected column, unless grouping or
        # LIMIT has already changed the population before that predicate runs.
        inherited_filters = set()
        for name in inherited:
            column = view.projections[name].unnest()
            if (
                isinstance(column, exp.Column) and not view.select.args.get("limit")
                and (column in view.groups or (not view.groups and not view.aggregates))
            ):
                inherited_filters.add((column.table.casefold(), column.name.casefold()))
            else:
                self.uncertain_filter = True
        for alias, (_, source) in scope.selected_sources.items():
            alias = alias.casefold()
            filters = view.status_filters(alias)
            relation = view.sources[alias]
            status = {
                column for column, literal in filters
                if literal == self.required_status and relation.direct_columns.get(column) == STATUS
            }
            if any(
                literal == self.required_status and column not in status
                and STATUS in relation.columns.get(column, ())
                for column, literal in filters
            ):
                self.uncertain_filter = True
            status.update(column for qualifier, column in inherited_filters if qualifier == alias)
            if isinstance(source, Scope):
                self._delivered(source, status)
            elif source.name.casefold() == "orders" and "order_status" not in status:
                alternate_status = any(
                    column == "order_status" and literal != self.required_status
                    for column, literal in filters
                )
                if alternate_status and not self.metrics and "已交付" not in self.question and "delivered" not in self.question:
                    continue
                if any(isinstance(node, (exp.Case, exp.Filter)) and STATUS in view.lineage(node)
                       for projection in view.select.expressions for node in _walk(projection)):
                    self.uncertain_filter = True
                self._add(
                    "missing_delivered_filter",
                    f"使用 WHERE 或有效的内连接条件将订单限制为 order_status = '{self.required_status}'。",
                    source,
                )
        for subquery in scope.subquery_scopes:
            if subquery in self.views:
                self._delivered(subquery, set())

    def _aggregates(self, view: SelectScope) -> None:
        amounts = [aggregate for aggregate in view.aggregates if isinstance(aggregate, (exp.Sum, exp.Avg))]
        amount_origins = set().union(*(view.lineage(aggregate) for aggregate in amounts))
        freight_requested = any(word in self.question for word in ("运费", "freight", "shipping fee"))
        freight_excluded = any(word in self.question for word in ("不含运费", "排除运费", "不包含运费", "excluding freight"))
        merchandise = bool(self.metrics & {MERCHANDISE, AOV}) or (
            PRICE in amount_origins and PAYMENT not in amount_origins
        )
        for amount in amounts:
            origins = view.lineage(amount)
            if merchandise and (not freight_requested or freight_excluded) and FREIGHT in origins:
                self._add("freight_in_merchandise_metric", "商品成交额和客单价的商品金额应排除运费。", amount)
            if isinstance(amount, exp.Sum) and isinstance(amount.this, exp.Distinct) and PRICE in origins:
                self._add("entity_key_duplication", "按商品明细粒度求和，避免 DISTINCT 合并同价明细。", amount)
            for measure, opposite in ((PRICE, "order_payments"), (PAYMENT, "order_items")):
                if measure not in origins:
                    continue
                measure_aliases = {
                    column.table.casefold() for column in _walk(amount)
                    if isinstance(column, exp.Column) and measure in view.lineage(column)
                }
                if any(
                    alias not in measure_aliases and opposite in source.many_per_order
                    and view.may_multiply(alias)
                    for alias, source in view.sources.items()
                ):
                    self._add("entity_key_duplication", "商品与支付连接会放大度量，先按 order_id 预聚合。", amount)
        relation = self.relations[view.scope]
        counts = [aggregate for aggregate in view.aggregates if isinstance(aggregate, exp.Count)]
        order_count = bool(self.metrics & {ORDERS, AOV}) or (
            not self.metrics and not self.question and "orders" in relation.tables
        )
        counts_orders = False
        for count in counts:
            origins = view.lineage(count)
            if isinstance(count.this, exp.Distinct):
                wrong_customer_keys = {("orders", "customer_id"), ("customers", "customer_id")}
                if CUSTOMERS in self.metrics and origins & wrong_customer_keys:
                    self._add("entity_key_duplication", f"按 {self.customer_key} 去重统计自然人客户。", count)
                counts_orders |= any(column == "order_id" for _, column in origins)
            elif order_count and not view.by_order and "orders" in relation.tables:
                counts_orders = True
                if any(view.may_multiply(alias) for alias in view.sources):
                    self._add("entity_key_duplication", "订单指标按 order_id 去重，避免重复统计明细或支付行。", count)
        if (
            relation.item_requirement and not relation.item_filter and (
                counts_orders or (CUSTOMERS in self.metrics and counts)
                or (view.scope.is_root and (self.metrics & ORDER_LEVEL or len(self.metrics) > 1))
            )
        ):
            self._add(
                "inner_join_drops_zero_item_orders",
                "当前行集要求订单有商品明细。以订单集合为基表 LEFT JOIN 明细或其汇总，保留零明细订单。",
                relation.item_requirement,
            )

    def run(self, root: Scope) -> DiagnosticReport:
        self._build(root)
        if self.required_status:
            other_statuses = self.catalog.value_mappings.get("orders.order_status", {})
            explicit_override = (
                not any(word in self.question for word in ("已交付", "delivered"))
                and any(label.casefold() in self.question or value.casefold() in self.question
                        for label, value in other_statuses.items() if value != self.required_status)
                and not (self.metrics - {ORDERS})
            )
            if not explicit_override and (self.metrics or any(view.aggregates for view in self.views.values())):
                self._delivered(root, set())
        if self.uncertain_filter:
            return DiagnosticReport("undecidable", undecidable_reason="订单状态过滤依赖聚合或行数限制。")
        for view in self.views.values():
            self._aggregates(view)
        if self.findings:
            return DiagnosticReport("violation", self.findings)
        if self.opaque_projection:
            return DiagnosticReport("undecidable", undecidable_reason="相关 SELECT 子查询的指标口径无法静态解析。")
        return DiagnosticReport("ok")


def diagnose_sql(sql: str, catalog: Catalog, *, question: str | None = None) -> DiagnosticReport:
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
