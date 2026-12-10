import sqlite3
from contextlib import closing
from pathlib import Path

from sqlglot import ErrorLevel, exp, parse_one
from sqlglot.errors import SqlglotError

from .catalog import Catalog


GROUPS = ("A", "B", "C")
ABLATIONS = {"C_no_metrics": "metrics", "C_no_values": "value_mappings"}


def build_contexts(
    database: Path, catalog: Catalog, groups: tuple[str, ...] = GROUPS,
) -> dict[str, dict]:
    uri = f"{database.resolve().as_uri()}?mode=ro"
    ddl_by_table = {}
    metadata_by_table = {}
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        for table in catalog.tables:
            row = connection.execute(
                "SELECT sql FROM sqlite_schema WHERE type = 'table' AND name = ? COLLATE NOCASE",
                (table,),
            ).fetchone()
            if row is None or not row[0]:
                raise ValueError(f"数据库缺少目录中的业务表 {table}。")
            ddl = row[0]
            declared_types = dict(connection.execute(
                "SELECT name, type FROM pragma_table_xinfo(?)", (table,)
            ))
            if {name.casefold() for name in declared_types} != {
                name.casefold() for name in catalog.tables[table]["columns"]
            }:
                raise ValueError(f"{table} 的数据库列与语义目录不一致。")
            ddl_by_table[table] = ddl
            metadata_by_table[table] = _structure(ddl, declared_types)
    schema = {"format": "metadata", "tables": metadata_by_table}
    semantics = catalog.business_context()
    contexts = {
        "A": {"schema": {"format": "ddl", "tables": ddl_by_table}},
        "B": {"schema": schema},
        "C": {
            "schema": schema,
            "business_semantics": semantics,
        },
    }
    for group, omitted in ABLATIONS.items():
        if group in groups:
            contexts[group] = {
                "schema": schema,
                "business_semantics": {key: value for key, value in semantics.items() if key != omitted},
            }
    return {group: contexts[group] for group in groups}


def _structure(ddl: str, declared_types: dict[str, str]) -> dict:
    def render(expression):
        return expression.sql(dialect="sqlite", unsupported_level=ErrorLevel.RAISE)

    try:
        statement = parse_one(ddl, read="sqlite")
        if not isinstance(statement, exp.Create) or not isinstance(statement.this, exp.Schema):
            raise ValueError("评测仅支持可解析的 SQLite CREATE TABLE 定义。")
        columns = []
        constraints = []
        for item in statement.this.expressions:
            if isinstance(item, exp.ColumnDef):
                columns.append({
                    "name": item.name,
                    "type": declared_types[item.name],
                    "constraints": [render(constraint) for constraint in item.constraints],
                })
            else:
                constraints.append(render(item))
        if {column["name"] for column in columns} != declared_types.keys():
            raise ValueError("结构化元数据未覆盖全部列。")
        properties = statement.args.get("properties")
        return {
            "columns": columns,
            "table_constraints": constraints,
            "table_options": [render(option) for option in properties.expressions] if properties else [],
        }
    except (KeyError, SqlglotError) as error:
        raise ValueError(f"无法结构化 SQLite 建表语句：{ddl}") from error
