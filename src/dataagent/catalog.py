import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import NotRequired, TypedDict


class Table(TypedDict):
    description: str
    columns: dict[str, str]
    primary_key: NotRequired[list[str]]
    grain: NotRequired[list[str]]


class Metric(TypedDict):
    name: str
    aliases: list[str]
    definition: str
    entity_key: NotRequired[list[str]]
    required_filters: NotRequired[list[str]]
    measure_table: NotRequired[str]
    time_column: NotRequired[str]
    formula: NotRequired[str]
    ambiguous_group: NotRequired[str]
    measure_columns: NotRequired[list[str]]
    disallowed_mix_columns: NotRequired[list[str]]
    disallowed_distinct_keys: NotRequired[list[str]]
    disallow_sum_distinct: NotRequired[bool]
    aggregation_semantics: NotRequired[str]


class Join(TypedDict):
    left: str
    right: str
    on: list[str]
    cardinality: str
    note: NotRequired[str]
    optional_right: NotRequired[bool]


class AmbiguousTerm(TypedDict):
    term: str
    candidates: list[str]
    explicit_disambiguators: NotRequired[list[str]]
    require_missing_year: NotRequired[bool]


class Dimension(TypedDict):
    name: str
    aliases: list[str]
    description: str
    table: str
    column: str
    dimension_type: str
    hierarchy: NotRequired[list[str]]
    time_columns: NotRequired[list[dict]]
    rollups: NotRequired[dict[str, list[str]]]
    ambiguous_terms: NotRequired[list[AmbiguousTerm]]
    default_granularity: NotRequired[str]
    grain_note: NotRequired[str]


class CompatibilityRule(TypedDict):
    metrics: list[str]
    dimensions: list[str]
    compatible: bool
    reason: str
    resolution: NotRequired[str]


class CatalogContext(TypedDict):
    tables: dict[str, Table]
    relationships: list[str]
    metrics: list[Metric]
    joins: NotRequired[list[Join]]
    value_mappings: NotRequired[dict[str, dict[str, str]]]
    dimensions: NotRequired[list[Dimension]]
    metric_dimension_compatibility: NotRequired[list[CompatibilityRule]]


_AGGREGATIONS = {
    "parent_entity_count", "additive_detail_sum", "ratio_with_parent_denominator",
    "distinct_entity_count", "order_level_avg_or_rate", "two_stage_entity_rate",
    "cross_child_ratio",
}


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _strings(values: list) -> list[str]:
    if not isinstance(values, list) or not all(_text(v) for v in values):
        raise ValueError("需要字符串列表")
    return values


def _records(values: list) -> list[dict]:
    if not isinstance(values, list) or not all(isinstance(v, dict) for v in values):
        raise ValueError("需要对象列表")
    return values


def _validate_contract(tables, joins, metrics, dimensions, rules) -> None:
    columns = {f"{name}.{col}" for name, table in tables.items() for col in table["columns"]}

    def check_column(ref: str) -> None:
        if ref not in columns:
            raise ValueError(f"未知列 {ref}")

    metric_names = {m["name"] for m in metrics}
    if len(metric_names) != len(metrics):
        raise ValueError("重复指标名")

    for name, table in tables.items():
        for key in ("primary_key", "grain"):
            for ref in _strings(table.get(key, [])):
                if "." in ref and ref.partition(".")[0] != name:
                    raise ValueError(f"{name}.{key} 引用了其他表的列 {ref}")
                check_column(ref if "." in ref else f"{name}.{ref}")

    for join in joins:
        if join.get("left") not in tables or join.get("right") not in tables:
            raise ValueError("未知关联表")
        if join.get("cardinality") not in {"1:1", "1:N", "N:1", "N:M", "M:N"}:
            raise ValueError("关联基数无效")
        if not isinstance(join.get("optional_right", False), bool):
            raise ValueError("optional_right 无效")

    for metric in metrics:
        for ref in _strings(metric.get("entity_key", [])):
            if "." in ref:
                check_column(ref)
            elif not any(ref in table["columns"] for table in tables.values()):
                raise ValueError(f"未知实体列 {ref}")
        if "measure_table" in metric and metric["measure_table"] not in tables:
            raise ValueError("未知度量表")
        if "time_column" in metric:
            check_column(metric["time_column"])
        for key in ("formula", "ambiguous_group"):
            if key in metric and not _text(metric[key]):
                raise ValueError(key)
        for key in ("measure_columns", "disallowed_mix_columns", "disallowed_distinct_keys"):
            for ref in _strings(metric.get(key, [])):
                check_column(ref)
        if not isinstance(metric.get("disallow_sum_distinct", False), bool):
            raise ValueError("disallow_sum_distinct")
        if "aggregation_semantics" in metric and metric["aggregation_semantics"] not in _AGGREGATIONS:
            raise ValueError("aggregation_semantics")

    dimension_names = set()
    for dim in _records(dimensions):
        if not all(_text(dim[k]) for k in ("name", "description", "table", "column", "dimension_type")):
            raise ValueError("维度字段无效")
        if dim["name"] in dimension_names:
            raise ValueError("重复维度名")
        dimension_names.add(dim["name"])
        _strings(dim["aliases"])
        check_column(f"{dim['table']}.{dim['column']}")
        for key in ("grain_note", "default_granularity"):
            if key in dim and not _text(dim[key]):
                raise ValueError(key)
        for ref in _strings(dim.get("hierarchy", [])):
            check_column(ref)
        for item in _records(dim.get("time_columns", [])):
            check_column(item["column"])
        rollups = dim.get("rollups", {})
        if not isinstance(rollups, dict) or not all(_text(k) and _strings(v) for k, v in rollups.items()):
            raise ValueError("rollups")
        for item in _records(dim.get("ambiguous_terms", [])):
            if not _text(item["term"]) or not _strings(item["candidates"]):
                raise ValueError("歧义词或候选项无效")
            _strings(item.get("explicit_disambiguators", []))
            if not isinstance(item.get("require_missing_year", False), bool):
                raise ValueError("require_missing_year")

    for rule in _records(rules):
        for key, names in (("metrics", metric_names), ("dimensions", dimension_names)):
            if not _strings(rule[key]) or not names.issuperset(rule[key]):
                raise ValueError(f"兼容规则引用无效 {key}")
        if not isinstance(rule["compatible"], bool) or not _text(rule["reason"]):
            raise ValueError("兼容规则无效")
        if "resolution" in rule and not _text(rule["resolution"]):
            raise ValueError("resolution")


@dataclass(frozen=True)
class Catalog:
    version: str
    tables: dict[str, Table]
    relationships: list[str]
    metrics: list[Metric]
    joins: list[Join] = field(default_factory=list)
    value_mappings: dict[str, dict[str, str]] = field(default_factory=dict)
    dimensions: list[Dimension] = field(default_factory=list)
    metric_dimension_compatibility: list[CompatibilityRule] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "Catalog":
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            version = payload["version"]
            tables = payload["tables"]
            relationships = payload["relationships"]
            metrics = payload["metrics"]
            joins = payload.get("joins", [])
            value_mappings = payload.get("value_mappings", {})
            if (
                not isinstance(version, str) or not version
                or not isinstance(tables, dict) or not tables
                or not isinstance(relationships, list)
                or not all(isinstance(rule, str) for rule in relationships)
                or not isinstance(metrics, list)
                or not isinstance(joins, list)
                or not all(isinstance(join, dict) for join in joins)
                or not isinstance(value_mappings, dict)
                or not all(
                    isinstance(mapping, dict) and all(isinstance(value, str) for value in mapping.values())
                    for mapping in value_mappings.values()
                )
            ):
                raise ValueError
            for table in tables.values():
                columns = table["columns"]
                if (
                    not isinstance(table["description"], str)
                    or not isinstance(columns, dict) or not columns
                    or not all(isinstance(description, str) for description in columns.values())
                ):
                    raise ValueError
            for metric in metrics:
                aliases = metric["aliases"]
                if (
                    not isinstance(metric["name"], str)
                    or not isinstance(metric["definition"], str)
                    or not isinstance(aliases, list)
                    or not all(isinstance(alias, str) and alias for alias in aliases)
                ):
                    raise ValueError
            dimensions = payload.get("dimensions", [])
            rules = payload.get("metric_dimension_compatibility", [])
            # Legacy projections may trim tables while retaining all metric metadata.
            # Validate those references once the catalog opts into the v2 contract.
            v2_fields = {
                "measure_columns", "disallowed_mix_columns", "disallowed_distinct_keys",
                "disallow_sum_distinct", "aggregation_semantics",
            }
            if (
                version.endswith("v2") or "dimensions" in payload or "metric_dimension_compatibility" in payload
                or any("optional_right" in join for join in joins)
                or any(v2_fields.intersection(metric) for metric in metrics)
            ):
                _validate_contract(tables, joins, metrics, dimensions, rules)
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"语义目录格式无效：{path}") from error
        return cls(version, tables, relationships, metrics, joins, value_mappings, dimensions, rules)

    def business_context(self) -> CatalogContext:
        context: CatalogContext = {
            "tables": self.tables,
            "relationships": self.relationships,
            "metrics": self.metrics,
        }
        if self.joins:
            context["joins"] = self.joins
        if self.value_mappings:
            context["value_mappings"] = self.value_mappings
        if self.dimensions:
            context["dimensions"] = self.dimensions
        if self.metric_dimension_compatibility:
            context["metric_dimension_compatibility"] = self.metric_dimension_compatibility
        return context

    def context_for(self, question: str) -> CatalogContext:
        question = question.casefold()
        matches = [
            metric for metric in self.metrics
            if any(alias.casefold() in question for alias in metric["aliases"])
        ]
        context = self.business_context()
        context["metrics"] = matches or self.metrics
        return context
