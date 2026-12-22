"""Optional server-side PostgreSQL connectivity for Supabase.

The legacy SQLite store remains authoritative until the application data layer
has been migrated and verified. This module only establishes a safe connection
and reports health; it never exposes credentials or query data.
"""
from threading import Lock

from config import Config

_pool = None
_lock = Lock()


def _get_pool():
    global _pool
    if not Config.DATABASE_URL:
        return None
    with _lock:
        if _pool is None:
            from psycopg_pool import ConnectionPool
            _pool = ConnectionPool(
                conninfo=Config.DATABASE_URL,
                min_size=1,
                max_size=4,
                timeout=5,
                kwargs={"sslmode": Config.DATABASE_SSLMODE},
                open=True,
                name="supabase-postgres",
            )
        return _pool


def healthcheck():
    """Return safe connection metadata, or raise a sanitized exception."""
    pool = _get_pool()
    if pool is None:
        return {"configured": False, "connected": False, "provider": "Supabase"}
    with pool.connection(timeout=5) as conn:
        row = conn.execute(
            "SELECT current_database() AS database_name, current_setting('server_version') AS server_version"
        ).fetchone()
    return {
        "configured": True,
        "connected": True,
        "provider": "Supabase",
        "database": row[0],
        "server_version": row[1],
    }


def close_pool():
    global _pool
    with _lock:
        if _pool is not None:
            _pool.close()
            _pool = None
