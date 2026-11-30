import math
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from time import monotonic
from typing import TypedDict

from .catalog import Catalog


class QueryError(Exception):
    pass


class QueryResult(TypedDict):
    columns: list[str]
    rows: list[tuple[str | int | float | None, ...]]
    truncated: bool


READ_FUNCTIONS = frozenset({
    "abs", "avg", "cast", "coalesce", "count", "date", "datetime", "ifnull",
    "instr", "julianday", "length", "like", "lower", "max", "min", "nullif",
    "round", "strftime", "substr", "substring", "sum", "total", "trim", "upper",
})
MAX_ROWS = 200


class SQLiteQuery:
    def __init__(self, database: Path, catalog: Catalog, *, timeout_seconds: float = 2.0):
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("SQLite 查询超时须为大于 0 的有限秒数。")
        self.database_uri = f"{database.resolve().as_uri()}?mode=ro"
        self.timeout_seconds = timeout_seconds
        self.allowed_columns = {
            name.casefold(): {column.casefold() for column in table["columns"]}
            for name, table in catalog.tables.items()
        }

    def execute(self, sql: str) -> QueryResult:
        if not re.match(r"\s*(SELECT|WITH)\b", sql, re.IGNORECASE) or len(sql) > 10_000:
            raise QueryError("需要一条以 SELECT 或 WITH 开头的 SQLite 查询，长度上限为 10000 字符。")

        reads_catalog = False

        def authorize(action, target, column, database, _source):
            nonlocal reads_catalog
            if action == sqlite3.SQLITE_SELECT:
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_READ and target:
                allowed = self.allowed_columns.get(target.casefold())
                if allowed is None:
                    return sqlite3.SQLITE_DENY
                # COUNT(*) 等表级读取的列名为空，SQLite 可能省略库名。
                table_read = column == "" and database in (None, "main")
                column_read = database == "main" and column and column.casefold() in allowed
                if table_read or column_read:
                    reads_catalog = True
                    return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_FUNCTION and column and column.casefold() in READ_FUNCTIONS:
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        try:
            with closing(sqlite3.connect(self.database_uri, uri=True, timeout=1.0)) as connection:
                connection.execute("PRAGMA query_only = ON")
                connection.execute("PRAGMA trusted_schema = OFF")
                connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 100_000)
                connection.set_authorizer(authorize)
                deadline = monotonic() + self.timeout_seconds
                connection.set_progress_handler(lambda: monotonic() >= deadline, 1000)
                cursor = connection.execute(sql)
                if not reads_catalog:
                    raise QueryError("查询须引用语义目录中允许的业务表。")
                columns = [column[0] for column in cursor.description]
                rows = cursor.fetchmany(MAX_ROWS + 1)
        except sqlite3.Error as error:
            if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
                raise QueryError("SQLite 查询超时。") from error
            raise QueryError(str(error)) from error

        rows_to_return = rows[:MAX_ROWS]
        if any(
            isinstance(value, bytes) or (isinstance(value, float) and not math.isfinite(value))
            for row in rows_to_return for value in row
        ):
            raise QueryError("查询结果包含二进制值或非有限数值。")
        return {
            "columns": columns,
            "rows": rows_to_return,
            "truncated": len(rows) > MAX_ROWS,
        }
