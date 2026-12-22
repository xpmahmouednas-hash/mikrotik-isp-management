"""SQLite data layer (standard library sqlite3) with versioned migrations.

Writers are serialized with BEGIN IMMEDIATE, which also protects invoice
number generation from races.
"""
import logging
import sqlite3
from contextlib import contextmanager

from config import Config
from utils import fmt, now

log = logging.getLogger(__name__)


def connect(path=None):
    conn = sqlite3.connect(path or Config.DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


@contextmanager
def db():
    """Write transaction: commit on success, rollback on any exception."""
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()


def fetch_all(sql, args=()):
    conn = connect()
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def fetch_one(sql, args=()):
    conn = connect()
    try:
        row = conn.execute(sql, args).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def execute(sql, args=()):
    with db() as conn:
        return conn.execute(sql, args).lastrowid


# ---------------------------------------------------------------- migrations
MIGRATIONS = [
    (
        1,
        """
CREATE TABLE admin_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin','operator','viewer')),
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE router_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    host TEXT NOT NULL,
    port INTEGER NOT NULL DEFAULT 8728,
    username TEXT NOT NULL,
    password_enc TEXT NOT NULL,
    use_ssl INTEGER NOT NULL DEFAULT 0,
    ssl_verify INTEGER NOT NULL DEFAULT 1,
    ca_file TEXT NOT NULL DEFAULT '',
    timeout INTEGER NOT NULL DEFAULT 8,
    updated_at TEXT NOT NULL
);
CREATE TABLE profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    price REAL NOT NULL DEFAULT 0 CHECK (price >= 0),
    currency TEXT NOT NULL DEFAULT 'EGP',
    duration_days INTEGER NOT NULL DEFAULT 30 CHECK (duration_days > 0),
    updated_at TEXT NOT NULL
);
CREATE TABLE users_extra (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    router_id TEXT,
    customer_name TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL REFERENCES users_extra(username) ON UPDATE CASCADE,
    profile_name TEXT NOT NULL,
    price REAL NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'new' CHECK (kind IN ('new','renewal')),
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','expired','replaced','cancelled')),
    router_disabled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_subs_user ON subscriptions(username, status);
CREATE INDEX idx_subs_end ON subscriptions(status, end_date);
CREATE TABLE invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    number TEXT NOT NULL UNIQUE,
    username TEXT NOT NULL,
    customer_name TEXT NOT NULL DEFAULT '',
    profile_name TEXT NOT NULL DEFAULT '',
    price REAL NOT NULL CHECK (price >= 0),
    subscription_id INTEGER REFERENCES subscriptions(id),
    issue_date TEXT NOT NULL,
    due_date TEXT,
    status TEXT NOT NULL DEFAULT 'unpaid' CHECK (status IN ('unpaid','partial','paid','void')),
    notes TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_invoices_user ON invoices(username);
CREATE TABLE payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER REFERENCES invoices(id),
    username TEXT NOT NULL,
    amount REAL NOT NULL CHECK (amount > 0),
    method TEXT NOT NULL DEFAULT 'cash' CHECK (method IN ('cash','transfer','card','other')),
    paid_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    client_ref TEXT UNIQUE,
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_payments_paid ON payments(paid_at);
CREATE TABLE notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    level TEXT NOT NULL DEFAULT 'info' CHECK (level IN ('info','warning','critical')),
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    dedupe_key TEXT,
    sent_telegram INTEGER NOT NULL DEFAULT 0,
    sent_email INTEGER NOT NULL DEFAULT 0,
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_notif_dedupe ON notifications(dedupe_key, created_at);
CREATE TABLE activity_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_username TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    details TEXT NOT NULL DEFAULT '',
    ip TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE ai_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    summary_json TEXT NOT NULL,
    report_text TEXT NOT NULL,
    model TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
""",
    ),
    (2, "ALTER TABLE admin_users ADD COLUMN avatar_path TEXT NOT NULL DEFAULT '';"),
]


def migrate():
    conn = connect()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        applied = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
        for version, script in MIGRATIONS:
            if version in applied:
                continue
            log.info("Applying migration %s", version)
            conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in _split_script(script):
                    conn.execute(statement)
                conn.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (version, fmt(now())),
                )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
    finally:
        conn.close()


def _split_script(script):
    return [s.strip() for s in script.split(";") if s.strip()]


# ------------------------------------------------------------------ settings
def get_setting(key, default=None):
    row = fetch_one("SELECT value FROM app_settings WHERE key = ?", (key,))
    return row["value"] if row else default


def get_settings(keys_defaults):
    """keys_defaults: dict of key -> default; returns dict with stored values."""
    rows = fetch_all("SELECT key, value FROM app_settings")
    stored = {r["key"]: r["value"] for r in rows}
    return {k: stored.get(k, d) for k, d in keys_defaults.items()}


def set_settings(values):
    with db() as conn:
        for key, value in values.items():
            conn.execute(
                "INSERT INTO app_settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )


# ------------------------------------------------------------------ activity
def log_activity(action, target="", details="", username=None):
    """Record an administrative action. Never raises."""
    try:
        from flask import g, has_request_context, request

        ip = ""
        if has_request_context():
            ip = request.remote_addr or ""
            user = getattr(g, "user", None)
            if username is None and user:
                username = user["username"]
        execute(
            "INSERT INTO activity_logs(admin_username, action, target, details, ip, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (username or "system", action, target, details[:500], ip, fmt(now())),
        )
    except Exception:  # noqa: BLE001 - logging must never break the request
        log.exception("Failed to write activity log")
