"""Small transactional persistence contract shared by local and distributed workers."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import Callable
from threading import Lock
from typing import Protocol, TypeVar

T = TypeVar("T")


class Transaction(Protocol):
    def get(self, kind: str, key: str, default=None): ...
    def put(self, kind: str, key: str, value: dict): ...
    def delete(self, kind: str, key: str): ...
    def count(self, kind: str, *, state: str) -> int: ...
    def scan(
        self, kind: str, *, state: str | None = None, limit: int = 100, oldest: bool = False
    ) -> list[dict]: ...


class Store(Protocol):
    async def atomic(self, tenant: str, change: Callable[[Transaction], T]) -> T:
        """Serialize a short, synchronous, side-effect-free transaction within a tenant."""
        ...

    async def close(self): ...


DDL = """CREATE TABLE IF NOT EXISTS rb_objects(
 tenant TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL, state TEXT NOT NULL,
 changed DOUBLE PRECISION NOT NULL, body TEXT NOT NULL,
 PRIMARY KEY (tenant,kind,id))"""


class SQLTransaction:
    def __init__(self, conn, tenant, pg=False):
        self.conn, self.tenant, self.pg = conn, tenant, pg

    def execute(self, sql, *params):
        return self.conn.execute(sql.replace("?", "%s") if self.pg else sql, (self.tenant, *params))

    def get(self, kind, key, default=None):
        row = self.execute(
            "SELECT body FROM rb_objects WHERE tenant=? AND kind=? AND id=?", kind, key
        ).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, kind, key, value):
        self.execute(
            """INSERT INTO rb_objects(tenant,kind,id,state,changed,body) VALUES(?,?,?,?,?,?)
            ON CONFLICT(tenant,kind,id) DO UPDATE SET
            body=excluded.body,state=excluded.state,changed=excluded.changed""",
            kind,
            key,
            value.get("status", ""),
            self.clock(),
            json.dumps(value, allow_nan=False),
        )

    def delete(self, kind, key):
        self.execute("DELETE FROM rb_objects WHERE tenant=? AND kind=? AND id=?", kind, key)

    def clock(self):
        if self.pg:
            return self.conn.execute(
                "SELECT EXTRACT(epoch FROM clock_timestamp())::double precision"
            ).fetchone()[0]
        return time.time()

    def _extract(self, field):
        # Field names are fixed by the adapter. All user input is parameterized.
        if self.pg:
            expr = f"body::json->>'{field}'"
            return f"({expr})::double precision" if field == "lease" else expr
        return f"json_extract(body,'$.{field}')"

    def live_count(self, at):
        return self.execute(
            f"""SELECT count(*) FROM rb_objects WHERE tenant=? AND kind='run'
            AND state='running' AND {self._extract("lease")}>?""",
            at,
        ).fetchone()[0]

    def active_counts(self, at):
        rows = self.execute(
            f"""SELECT {self._extract("worker")},count(*) FROM rb_objects
            WHERE tenant=? AND kind='run' AND state='running'
            AND {self._extract("lease")}>? GROUP BY 1""",
            at,
        )
        return dict(rows.fetchall())

    def ready(self, at):
        """Yield metadata in pages. Don't load prompts, checkpoints or trace arrays into the worker."""
        fields = ("agent", "model", "release", "fleet")
        projection = ",".join(self._extract(f) for f in fields)
        for state in ("running", "queued"):
            args = (at,) if state == "running" else ()
            expired = f" AND {self._extract('lease')}<=?" if args else ""
            last = None
            while True:
                page = " AND (changed,id)>(?,?)" if last else ""
                rows = self.execute(
                    f"""SELECT changed,id,{projection} FROM rb_objects
                    WHERE tenant=? AND kind='run' AND state=?{expired}{page}
                    ORDER BY changed,id LIMIT 64""",
                    state,
                    *args,
                    *(last or ()),
                ).fetchall()
                for row in rows:
                    yield dict(id=row[1], **dict(zip(fields, row[2:], strict=True)))
                if len(rows) < 64:
                    break
                last = rows[-1][:2]

    def queue_stats(self):
        rows = self.execute("""SELECT state,count(*),min(changed) FROM rb_objects
                 WHERE tenant=? AND kind='run' AND state IN ('queued','running','waiting','review')
                 GROUP BY state""")
        return {state: (count, oldest) for state, count, oldest in rows}

    def count(self, kind, *, state):
        return self.execute(
            "SELECT COUNT(*) FROM rb_objects WHERE tenant=? AND kind=? AND state=?", kind, state
        ).fetchone()[0]

    def scan(self, kind, *, state=None, limit=100, oldest=False):
        cond, params = ("", []) if state is None else (" AND state=?", [state])
        sort = "ASC" if oldest else "DESC"
        rows = self.execute(
            f"SELECT body FROM rb_objects WHERE tenant=? AND kind=?{cond} ORDER BY changed {sort},id LIMIT ?",
            kind,
            *params,
            limit,
        )
        return [json.loads(r[0]) for r in rows]


class SQLite:
    """Use a file path for persistence. One connection also supports :memory: and sync callers."""

    def __init__(self, path=":memory:"):
        self.path = str(path)
        self.lock = Lock()
        self.conn = None

    def _open(self):
        # Two first connections can both hold a read lock while requesting WAL.
        # SQLite may reject this upgrade immediately, bypassing busy_timeout.
        # Release that connection before retrying. Never replay user callbacks.
        deadline = time.monotonic() + 10
        delay = 0.005
        while True:
            conn = sqlite3.connect(
                self.path, timeout=10, check_same_thread=False, isolation_level=None
            )
            try:
                conn.execute("PRAGMA journal_mode=WAL").fetchone()
                conn.execute(DDL)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS rb_ready ON rb_objects(tenant,kind,state,changed,id)"
                )
                return conn
            except sqlite3.OperationalError as exc:
                conn.close()
                code = getattr(exc, "sqlite_errorcode", 0) & 255
                if (
                    code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
                    or time.monotonic() >= deadline
                ):
                    raise
                time.sleep(delay)
                delay = min(0.25, 2 * delay)
            except BaseException:
                conn.close()
                raise

    def _apply(self, tenant, fn):
        with self.lock:
            if self.conn is None:
                self.conn = self._open()
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                result = fn(SQLTransaction(self.conn, tenant))
                self.conn.commit()
                return result
            except BaseException:
                self.conn.rollback()
                raise

    async def atomic(self, tenant, change):
        return await asyncio.to_thread(self._apply, tenant, change)

    async def close(self):
        def release():
            with self.lock:
                if self.conn:
                    self.conn.close()
                    self.conn = None

        await asyncio.to_thread(release)


class Postgres:
    """Bounded connection pool with transaction-scoped tenant locks."""

    def __init__(self, dsn, *, pool_size=8):
        self.dsn = dsn
        self.pool_size = pool_size
        self._pool = None
        self.ready = False
        self._lock = Lock()

    def _apply(self, tenant, fn):
        from psycopg_pool import ConnectionPool

        with self._lock:
            if self._pool is None:
                self._pool = ConnectionPool(
                    self.dsn, min_size=0, max_size=self.pool_size, open=True
                )
            pool = self._pool
        with pool.connection() as conn:
            if not self.ready:
                with self._lock:
                    if not self.ready:
                        with conn.transaction():
                            conn.execute("SELECT pg_advisory_xact_lock(187123831)")
                            conn.execute(DDL)
                            conn.execute(
                                "CREATE INDEX IF NOT EXISTS rb_ready ON rb_objects(tenant,kind,state,changed,id)"
                            )
                        self.ready = True
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 127))", (tenant,))
            return fn(SQLTransaction(conn, tenant, True))

    async def atomic(self, tenant, change):
        return await asyncio.to_thread(self._apply, tenant, change)

    async def close(self):
        with self._lock:
            pool, self._pool = self._pool, None
            self.ready = False
        if pool is not None:
            await asyncio.to_thread(pool.close)
