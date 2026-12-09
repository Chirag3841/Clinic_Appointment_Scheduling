"""PostgreSQL connection helpers with connection pooling."""
import os
import re
import sys
import time
from contextlib import contextmanager
from zoneinfo import ZoneInfo

import psycopg2
import psycopg2.extensions
from dotenv import load_dotenv
from psycopg2 import pool, sql as pgsql
from psycopg2.extras import RealDictCursor

load_dotenv()

CLINIC_TZ = ZoneInfo(os.getenv("CLINIC_TZ", "Asia/Kolkata"))
_pool = None

# A connection idle for longer than this is re-checked before use (pooler/DB may have dropped it).
_IDLE_RECHECK_SECONDS = 30


class _Conn(psycopg2.extensions.connection):
    """Connection that remembers which schema its search_path was set for, and when it was last used."""
    ready = False
    schema = ""        # the DB_SCHEMA value ("" = default) that search_path was last set for
    last_used = 0.0


def _get_pool():
    global _pool
    if _pool is None:
        url = os.getenv("DATABASE_URL")
        if not url:
            raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and fill it in.")
        _pool = pool.ThreadedConnectionPool(
            minconn=1,
            maxconn=10,
            dsn=url,
            sslmode=os.getenv("DB_SSLMODE", "require"),
            cursor_factory=RealDictCursor,
            connection_factory=_Conn,
        )
    return _pool


def _connect():
    """Check a connection out of the pool and point it at the right schema.

    SET search_path runs only on a NEW connection, one idle for more than 30 seconds, or one whose
    schema no longer matches DB_SCHEMA (the tests switch DB_SCHEMA to a throwaway schema, and must
    never fall back to the real tables). On a busy connection that saves several network round trips
    per query. The statement doubles as a health check: a dead connection is discarded (freeing its
    pool slot) and we retry once with a fresh one, so a stale connection never surfaces as an error page."""
    schema = os.getenv("DB_SCHEMA")
    if schema and not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
        raise RuntimeError("DB_SCHEMA must be a simple lowercase identifier.")
    pool_ = _get_pool()
    last_error = None
    for _ in range(2):
        conn = pool_.getconn()
        try:
            if (not conn.ready or conn.schema != (schema or "")
                    or time.monotonic() - conn.last_used > _IDLE_RECHECK_SECONDS):
                with conn.cursor() as cur:
                    if schema:
                        cur.execute(pgsql.SQL("SET search_path TO {}, public, extensions").format(pgsql.Identifier(schema)))
                    else:
                        cur.execute("SET search_path TO public, extensions")
                conn.commit()
                conn.ready = True
                conn.schema = schema or ""
            conn.last_used = time.monotonic()
            return conn
        except psycopg2.Error as err:
            pool_.putconn(conn, close=True)  # discard the broken connection and free its slot
            last_error = err
    raise last_error


@contextmanager
def transaction():
    """Yield a cursor inside one transaction: commit on success, roll back on any error."""
    conn = _connect()
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except psycopg2.Error:
            pass  # connection already dead; putconn() below discards it. Keep the ORIGINAL error.
        raise
    finally:
        _get_pool().putconn(conn)


@contextmanager
def _read_cursor():
    """Cursor in autocommit mode: a single statement needs no BEGIN/COMMIT round trips.

    Single-statement writes (e.g. INSERT ... RETURNING) are still atomic. Anything that needs several
    statements to succeed or fail together must use transaction() instead."""
    conn = _connect()
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            yield cur
    finally:
        try:
            conn.autocommit = False
        except psycopg2.Error:
            pass  # connection already dead; putconn() below discards it
        _get_pool().putconn(conn)


def fetch_all(sql, params=None):
    with _read_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def fetch_one(sql, params=None):
    with _read_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def execute(sql, params=None):
    """Run a single write statement; returns the number of affected rows."""
    with transaction() as cur:
        cur.execute(sql, params)
        return cur.rowcount


def init_schema():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")
    with open(path, encoding="utf-8") as f:
        sql = f.read()
    with transaction() as cur:
        cur.execute(sql)
    print("schema.sql applied.")


if __name__ == "__main__":
    if sys.argv[1:] == ["init"]:
        init_schema()
    else:
        print("Usage: python db.py init")