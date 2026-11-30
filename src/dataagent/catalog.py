import json
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict


class Table(TypedDict):
    description: str
    columns: dict[str, str]


class Metric(TypedDict):
    name: str
    aliases: list[str]
    definition: str


class CatalogContext(TypedDict):
    tables: dict[str, Table]
    relationships: list[str]
    metrics: list[Metric]


@dataclass(frozen=True)
class Catalog:
    version: str
    tables: dict[str, Table]
    relationships: list[str]
    metrics: list[Metric]

    @classmethod
    def load(cls, path: Path) -> "Catalog":
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            version = payload["version"]
            tables = payload["tables"]
            relationships = payload["relationships"]
            metrics = payload["metrics"]
            if (
                not isinstance(version, str) or not version
                or not isinstance(tables, dict) or not tables
                or not isinstance(relationships, list)
                or not all(isinstance(rule, str) for rule in relationships)
                or not isinstance(metrics, list)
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
        return cls(version, tables, relationships, metrics)

    def context_for(self, question: str) -> CatalogContext:
        question = question.casefold()
        matches = [
            metric for metric in self.metrics
            if any(alias.casefold() in question for alias in metric["aliases"])
        ]
        return {
            "tables": self.tables,
            "relationships": self.relationships,
            "metrics": matches or self.metrics,
        }
