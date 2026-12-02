"""Read-only SQLite access for allowlisted, parameterised templates.

Defence in depth: file opened mode=ro, PRAGMA query_only, and a SQLite *authorizer* that denies every
action except SELECT, reads of allowlisted (table, column) pairs and a few aggregate functions."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

ALLOWED_FUNCTIONS = {"count", "sum", "avg", "min", "max", "round", "coalesce", "nullif", "abs", "group_concat",
                     "cast", "length", "substr"}


class AnalyticsDBError(RuntimeError):
    pass


class AnalyticsDB:
    def __init__(self, path: Path, timeout: float = 5.0, max_rows: int = 2000):
        self.path = Path(path)
        self.timeout = timeout
        self.max_rows = max_rows
        if not self.path.is_file():
            raise AnalyticsDBError(f"analytics database not found: {self.path}")

    def execute(self, sql: str, params: tuple, allowed_columns: set[tuple[str, str]]) -> tuple[list[str], list[tuple]]:
        deny = sqlite3.SQLITE_DENY
        tables = {t for t, _ in allowed_columns}

        def authorizer(action, a1, a2, dbname, source):
            if action == sqlite3.SQLITE_SELECT:
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_READ:
                if a1 in tables and (a2 == "" or (a1, a2) in allowed_columns):
                    return sqlite3.SQLITE_OK
                return deny
            if action == sqlite3.SQLITE_FUNCTION:
                return sqlite3.SQLITE_OK if (a2 or "").lower() in ALLOWED_FUNCTIONS else deny
            return deny  # INSERT/UPDATE/DELETE/DDL/ATTACH/PRAGMA/TRANSACTION/...

        try:
            con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=self.timeout)
        except sqlite3.Error as e:
            raise AnalyticsDBError(f"cannot open analytics database: {e}") from e
        try:
            con.execute("PRAGMA query_only = ON")
            con.set_authorizer(authorizer)
            deadline = time.monotonic() + self.timeout
            con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
            cur = con.execute(sql, params)
            cols = [d[0] for d in cur.description]
            rows = cur.fetchmany(self.max_rows + 1)
            if len(rows) > self.max_rows:
                raise AnalyticsDBError(f"query returned more than {self.max_rows} rows")
            return cols, rows
        except sqlite3.Error as e:
            raise AnalyticsDBError(f"query rejected or failed: {e}") from e
        finally:
            con.close()
