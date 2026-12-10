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


class Join(TypedDict):
    left: str
    right: str
    on: list[str]
    cardinality: str
    note: NotRequired[str]


class CatalogContext(TypedDict):
    tables: dict[str, Table]
    relationships: list[str]
    metrics: list[Metric]
    joins: NotRequired[list[Join]]
    value_mappings: NotRequired[dict[str, dict[str, str]]]


@dataclass(frozen=True)
class Catalog:
    version: str
    tables: dict[str, Table]
    relationships: list[str]
    metrics: list[Metric]
    joins: list[Join] = field(default_factory=list)
    value_mappings: dict[str, dict[str, str]] = field(default_factory=dict)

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
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"语义目录格式无效：{path}") from error
        return cls(version, tables, relationships, metrics, joins, value_mappings)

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
