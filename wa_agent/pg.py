"""Postgres backend, used when DATABASE_URL is set (Vercel, or any host without a lasting disk).

It mimics the small part of the sqlite3 connection API that Store uses, so Store's SQL works on
both. Each business gets its own Postgres schema (named after its slug), so they never mix.
Works with pooled connection strings (Neon, Supabase): no prepared statements, no session state.
"""

from __future__ import annotations

import re
import threading

import psycopg
from psycopg.rows import dict_row

IntegrityError = psycopg.errors.IntegrityError
TABLES = re.compile(r"\b(contacts|messages|bookings|events)\b(?!\.)")
_conns: dict[str, psycopg.Connection] = {}
_lock = threading.Lock()


def connect(url: str) -> psycopg.Connection:
    """One shared autocommit connection per URL (re-opened if the server closed it)."""
    with _lock:
        conn = _conns.get(url)
        if conn is None or conn.closed:
            conn = psycopg.connect(url, autocommit=True, row_factory=dict_row, prepare_threshold=None)
            _conns[url] = conn
        return conn


class _Cursor:
    def __init__(self, rows: list[dict], lastrowid: int | None = None):
        self.rows, self.lastrowid = rows, lastrowid

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class PgConnection:
    def __init__(self, url: str, schema: str):
        self.url = url
        self.schema = '"' + schema.replace('"', "") + '"'
        self._local = threading.local()

    @property
    def raw(self) -> psycopg.Connection:
        return connect(self.url)

    def _sql(self, sql: str) -> str:
        sql = TABLES.sub(lambda m: f"{self.schema}.{m.group(1)}", sql)
        return sql.replace("?", "%s")

    def execute(self, sql: str, args: tuple = ()) -> _Cursor:
        query = self._sql(sql)
        returning = query.lstrip().upper().startswith("INSERT") and "RETURNING" not in query.upper() \
            and "ON CONFLICT" not in query.upper()
        if returning:
            query += " RETURNING id"
        with self.raw.cursor() as cur:
            cur.execute(query, args)
            rows = cur.fetchall() if cur.description else []
        if returning:
            return _Cursor([], rows[0]["id"] if rows else None)
        return _Cursor(rows)

    def executescript(self, script: str) -> None:
        script = script.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
        script = re.sub(r"--[^\n]*", "", script)
        with self.raw.transaction():
            self.raw.execute(f"CREATE SCHEMA IF NOT EXISTS {self.schema}")
            for stmt in script.split(";"):
                if stmt.strip():
                    self.raw.execute(self._sql(stmt))

    # `with conn:` = one transaction, like sqlite3
    def __enter__(self):
        stack = getattr(self._local, "tx", None) or []
        tx = self.raw.transaction()
        tx.__enter__()
        stack.append(tx)
        self._local.tx = stack
        return self

    def __exit__(self, *exc):
        return self._local.tx.pop().__exit__(*exc)


class PgKV:
    """Tiny key-value table for things that must outlive a serverless instance (number routes, usage counts)."""

    def __init__(self, url: str):
        self.url = url
        connect(url).execute("CREATE TABLE IF NOT EXISTS wa_kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")

    def get(self, key: str) -> str | None:
        row = connect(self.url).execute("SELECT v FROM wa_kv WHERE k = %s", (key,)).fetchone()
        return row["v"] if row else None

    def set(self, key: str, value: str) -> None:
        connect(self.url).execute(
            "INSERT INTO wa_kv (k, v) VALUES (%s, %s) ON CONFLICT (k) DO UPDATE SET v = excluded.v", (key, value))

    def incr(self, key: str) -> int:
        row = connect(self.url).execute(
            "INSERT INTO wa_kv (k, v) VALUES (%s, '1') ON CONFLICT (k) DO UPDATE "
            "SET v = (wa_kv.v::int + 1)::text RETURNING v", (key,)).fetchone()
        return int(row["v"])
