"""High level MikroTik operations (RouterOS 6.x hotspot) used by the blueprints.

All router access is serialized through one lock and uses short-lived
connections. Read results are cached for a few seconds so several open
dashboard tabs do not overload the router.
"""
import logging
import threading
import time
from contextlib import contextmanager
from datetime import timedelta

from models import db, fetch_one
from router_api import (
    RouterAuthError,
    RouterCommandError,
    RouterConnectionError,
    RouterOSApi,
    RouterOSError,
)
from security import decrypt, encrypt
from utils import ApiError, clean_int, clean_text, fmt, now, parse_router_uptime, to_int

log = logging.getLogger(__name__)

CACHE_TTL = 8  # seconds
_router_lock = threading.RLock()
_cache_lock = threading.Lock()
_cache = {}
_status = {"connected": None, "latency_ms": None, "last_ok": None, "last_error": None}


class RouterNotConfigured(RouterConnectionError):
    """No router settings have been saved yet."""


# ------------------------------------------------------------------ settings
def get_settings(include_password=False):
    row = fetch_one("SELECT * FROM router_settings WHERE id = 1")
    if not row:
        return None
    cfg = {
        "host": row["host"],
        "port": row["port"],
        "username": row["username"],
        "use_ssl": bool(row["use_ssl"]),
        "ssl_verify": bool(row["ssl_verify"]),
        "ca_file": row["ca_file"],
        "timeout": row["timeout"],
    }
    if include_password:
        cfg["password"] = decrypt(row["password_enc"])
    else:
        cfg["has_password"] = bool(row["password_enc"])
    return cfg


def validate_settings(data, require_password):
    host = clean_text(data.get("host"), "عنوان الراوتر", 253, required=True)
    use_ssl = bool(data.get("use_ssl"))
    default_port = 8729 if use_ssl else 8728
    cfg = {
        "host": host,
        "port": clean_int(data.get("port"), "المنفذ", 1, 65535, default=default_port),
        "username": clean_text(data.get("username"), "اسم مستخدم الراوتر", 64, required=True),
        "password": clean_text(data.get("password"), "كلمة مرور الراوتر", 128, required=require_password),
        "use_ssl": use_ssl,
        "ssl_verify": bool(data.get("ssl_verify", True)),
        "ca_file": clean_text(data.get("ca_file"), "مسار شهادة CA", 300),
        "timeout": clean_int(data.get("timeout"), "مهلة الاتصال", 2, 60, default=8),
    }
    return cfg


def save_settings(data):
    stored = get_settings(include_password=True)
    password_given = bool(str(data.get("password") or "").strip())
    cfg = validate_settings(data, require_password=stored is None)
    if not password_given and stored:
        cfg["password"] = stored["password"]
    with db() as conn:
        conn.execute(
            "INSERT INTO router_settings(id, host, port, username, password_enc, use_ssl, ssl_verify, "
            "ca_file, timeout, updated_at) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET host=excluded.host, port=excluded.port, "
            "username=excluded.username, password_enc=excluded.password_enc, use_ssl=excluded.use_ssl, "
            "ssl_verify=excluded.ssl_verify, ca_file=excluded.ca_file, timeout=excluded.timeout, "
            "updated_at=excluded.updated_at",
            (
                cfg["host"], cfg["port"], cfg["username"], encrypt(cfg["password"]),
                int(cfg["use_ssl"]), int(cfg["ssl_verify"]), cfg["ca_file"], cfg["timeout"], fmt(now()),
            ),
        )
    invalidate()


def is_configured():
    return get_settings() is not None


# ---------------------------------------------------------------- connection
def _open(cfg):
    api = RouterOSApi(
        cfg["host"], cfg["port"], cfg["timeout"], cfg["use_ssl"], cfg["ssl_verify"], cfg["ca_file"] or None
    )
    started = time.monotonic()
    api.connect()
    try:
        api.login(cfg["username"], cfg["password"])
    except Exception:
        api.close()
        raise
    return api, round((time.monotonic() - started) * 1000)


def _open_with_retry(cfg, attempts=2):
    last = None
    for attempt in range(attempts):
        try:
            return _open(cfg)
        except RouterConnectionError as exc:  # reconnect on network problems only
            last = exc
            time.sleep(0.4 * (attempt + 1))
    raise last


@contextmanager
def session(cfg=None):
    if cfg is None:
        cfg = get_settings(include_password=True)
        if cfg is None:
            raise RouterNotConfigured("Router settings are not configured")
    with _router_lock:
        api = None
        try:
            api, latency = _open_with_retry(cfg)
            _status.update(connected=True, latency_ms=latency, last_ok=fmt(now()), last_error=None)
            yield api
        except RouterConnectionError as exc:
            _status.update(connected=False, last_error=str(exc))
            raise
        finally:
            if api is not None:
                api.close()


def run(fn, retries=1):
    """Run fn(api). Read operations may be retried after a dropped connection."""
    last = None
    for _ in range(retries + 1):
        try:
            with session() as api:
                return fn(api)
        except RouterNotConfigured:
            raise
        except RouterConnectionError as exc:
            last = exc
            time.sleep(0.3)
    raise last


def connection_status():
    return dict(_status)


# --------------------------------------------------------------------- cache
def cached(key, loader, force=False):
    with _cache_lock:
        item = _cache.get(key)
        if item and not force and time.monotonic() - item[0] < CACHE_TTL:
            return item[1]
    value = loader()
    with _cache_lock:
        _cache[key] = (time.monotonic(), value)
    return value


def invalidate():
    with _cache_lock:
        _cache.clear()


# --------------------------------------------------------------- test / info
def test_connection(data):
    stored = get_settings(include_password=True)
    cfg = validate_settings(data, require_password=stored is None)
    if not cfg["password"] and stored:
        cfg["password"] = stored["password"]
    started = time.monotonic()
    api = None
    try:
        api, connect_ms = _open(cfg)
        resource = (api.talk("/system/resource/print") or [{}])[0]
        identity = (api.talk("/system/identity/print") or [{}])[0]
    finally:
        if api is not None:
            api.close()
    version = resource.get("version", "")
    return {
        "version": version,
        "ros_major": to_int(version.split(".")[0]) if version else None,
        "identity": identity.get("name", ""),
        "board": resource.get("board-name", ""),
        "latency_ms": connect_ms,
        "total_ms": round((time.monotonic() - started) * 1000),
    }


def resources(force=False):
    def load():
        def op(api):
            res = (api.talk("/system/resource/print") or [{}])[0]
            ident = (api.talk("/system/identity/print") or [{}])[0]
            return res, ident

        res, ident = run(op)
        total = to_int(res.get("total-memory"))
        free = to_int(res.get("free-memory"))
        version = res.get("version", "")
        return {
            "identity": ident.get("name", ""),
            "version": version,
            "ros_major": to_int(version.split(".")[0]) if version else None,
            "board": res.get("board-name", ""),
            "architecture": res.get("architecture-name", ""),
            "uptime": res.get("uptime", ""),
            "cpu_load": to_int(res.get("cpu-load")),
            "cpu_count": to_int(res.get("cpu-count")),
            "total_memory": total,
            "free_memory": free,
            "used_memory": max(total - free, 0),
            "free_memory_pct": round(free * 100 / total, 1) if total else None,
            "total_hdd": to_int(res.get("total-hdd-space")),
            "free_hdd": to_int(res.get("free-hdd-space")),
            "latency_ms": _status.get("latency_ms"),
        }

    return cached("resources", load, force)


# --------------------------------------------------------------------- users
def _user_row(r):
    bytes_in = to_int(r.get("bytes-in"))
    bytes_out = to_int(r.get("bytes-out"))
    return {
        "id": r.get(".id", ""),
        "name": r.get("name", ""),
        "profile": r.get("profile", ""),
        "bound_mac": r.get("mac-address", ""),
        "address": r.get("address", ""),
        "server": r.get("server", ""),
        "uptime": r.get("uptime", "0s"),
        "uptime_seconds": parse_router_uptime(r.get("uptime")),
        # bytes-in is traffic received from the client (upload), bytes-out is download
        "upload": bytes_in,
        "download": bytes_out,
        "total_bytes": bytes_in + bytes_out,
        "comment": r.get("comment", ""),
        "disabled": r.get("disabled") == "true",
    }


def list_users(force=False):
    return cached(
        "users",
        lambda: [_user_row(r) for r in run(lambda api: api.talk("/ip/hotspot/user/print"))],
        force,
    )


def _find_user_raw(api, rid):
    rows = api.talk("/ip/hotspot/user/print", queries={".id": rid})
    return rows[0] if rows else None


def get_user(rid):
    raw = run(lambda api: _find_user_raw(api, rid))
    if not raw:
        raise ApiError("المستخدم غير موجود على الراوتر", 404)
    return _user_row(raw)


def reveal_password(rid):
    raw = run(lambda api: _find_user_raw(api, rid))
    if not raw:
        raise ApiError("المستخدم غير موجود على الراوتر", 404)
    return raw.get("password", "")


def add_user(name, password, profile, mac="", comment=""):
    attrs = {"name": name, "password": password, "profile": profile}
    if mac:
        attrs["mac-address"] = mac
    if comment:
        attrs["comment"] = comment

    def op(api):
        api.talk("/ip/hotspot/user/add", attrs)
        return api.last_done.get("ret", "")

    rid = run(op, retries=0)
    invalidate()
    return rid


def update_user(rid, fields):
    """fields: any of password, profile, mac_address, comment, disabled (bool)."""
    attrs = {".id": rid}
    mapping = {"password": "password", "profile": "profile", "mac_address": "mac-address", "comment": "comment"}
    for key, router_key in mapping.items():
        if key in fields and fields[key] is not None:
            attrs[router_key] = fields[key]
    if fields.get("disabled") is not None:
        attrs["disabled"] = "yes" if fields["disabled"] else "no"
    if len(attrs) == 1:
        return

    def op(api):
        api.talk("/ip/hotspot/user/set", attrs)

    run(op, retries=0)
    invalidate()


def _kick(api, username):
    count = 0
    for session_row in api.talk("/ip/hotspot/active/print", queries={"user": username}):
        api.talk("/ip/hotspot/active/remove", {".id": session_row[".id"]})
        count += 1
    return count


def disconnect_user(username):
    count = run(lambda api: _kick(api, username), retries=0)
    invalidate()
    return count


def remove_user(rid):
    def op(api):
        raw = _find_user_raw(api, rid)
        if not raw:
            raise ApiError("المستخدم غير موجود على الراوتر", 404)
        _kick(api, raw.get("name", ""))
        api.talk("/ip/hotspot/user/remove", {".id": rid})
        return raw.get("name", "")

    name = run(op, retries=0)
    invalidate()
    return name


def disable_user_by_name(username):
    """Disable a user and drop its sessions. Returns False if the user no longer exists."""

    def op(api):
        rows = api.talk("/ip/hotspot/user/print", queries={"name": username})
        if not rows:
            return False
        api.talk("/ip/hotspot/user/set", {".id": rows[0][".id"], "disabled": "yes"})
        _kick(api, username)
        return True

    result = run(op, retries=0)
    invalidate()
    return result


# -------------------------------------------------------------------- active
def _active_row(r):
    uptime_seconds = parse_router_uptime(r.get("uptime"))
    bytes_in = to_int(r.get("bytes-in"))
    bytes_out = to_int(r.get("bytes-out"))
    return {
        "id": r.get(".id", ""),
        "user": r.get("user", ""),
        "address": r.get("address", ""),
        "mac_address": r.get("mac-address", ""),
        "server": r.get("server", ""),
        "uptime": r.get("uptime", ""),
        "uptime_seconds": uptime_seconds,
        # derived: RouterOS does not expose the login timestamp directly
        "login_time": fmt(now() - timedelta(seconds=uptime_seconds)),
        "login_by": r.get("login-by", ""),
        "session_time_left": r.get("session-time-left", ""),
        "upload": bytes_in,
        "download": bytes_out,
        "total_bytes": bytes_in + bytes_out,
    }


def list_active(force=False):
    return cached(
        "active",
        lambda: [_active_row(r) for r in run(lambda api: api.talk("/ip/hotspot/active/print"))],
        force,
    )


def remove_active(rid):
    def op(api):
        rows = api.talk("/ip/hotspot/active/print", queries={".id": rid})
        if not rows:
            raise ApiError("الجلسة غير موجودة أو انتهت بالفعل", 404)
        api.talk("/ip/hotspot/active/remove", {".id": rid})
        return rows[0].get("user", "")

    user = run(op, retries=0)
    invalidate()
    return user


# ------------------------------------------------------------------ profiles
def list_profiles(force=False):
    def load():
        rows = run(lambda api: api.talk("/ip/hotspot/user/profile/print"))
        return [
            {
                "id": r.get(".id", ""),
                "name": r.get("name", ""),
                "rate_limit": r.get("rate-limit", ""),
                "shared_users": r.get("shared-users", ""),
                "session_timeout": r.get("session-timeout", ""),
                "idle_timeout": r.get("idle-timeout", ""),
                "keepalive_timeout": r.get("keepalive-timeout", ""),
            }
            for r in rows
        ]

    return cached("profiles", load, force)


# ---------------------------------------------------------------------- logs
def _classify_log(topics, message):
    topic_set = {t.strip() for t in topics.split(",") if t.strip()}
    text = message.lower()
    if topic_set & {"critical"}:
        severity = "critical"
    elif topic_set & {"error"}:
        severity = "error"
    elif topic_set & {"warning"}:
        severity = "warning"
    else:
        severity = "info"
    category = "general"
    if "hotspot" in topic_set and ("logged in" in text or "login" in text):
        category = "login"
    elif "logged out" in text or "logged in" in text:
        category = "login"
    elif "link down" in text or "disconnected" in text or "link up" in text or "dhcp" in topic_set and "deassigned" in text:
        category = "connection"
    elif "account" in topic_set or "login failure" in text or "failure" in text or "denied" in text:
        category = "security"
    return severity, category


def get_logs(limit=100):
    rows = run(lambda api: api.talk("/log/print", {".proplist": ".id,time,topics,message"}))
    rows = rows[-limit:]
    entries = []
    for r in reversed(rows):
        stamp = r.get("time", "")
        date_part, _, time_part = stamp.rpartition(" ")
        severity, category = _classify_log(r.get("topics", ""), r.get("message", ""))
        entries.append(
            {
                "id": r.get(".id", ""),
                "date": date_part,
                "time": time_part or stamp,
                "topics": r.get("topics", ""),
                "message": r.get("message", ""),
                "severity": severity,
                "category": category,
            }
        )
    return entries


def friendly_error(exc):
    """Map RouterOS exceptions to Arabic API errors."""
    if isinstance(exc, RouterNotConfigured):
        return ApiError("لم يتم ضبط إعدادات الراوتر بعد، افتح صفحة الإعدادات أولاً", 503)
    if isinstance(exc, RouterConnectionError):
        return ApiError(f"تعذر الاتصال بالراوتر. ({exc})", 503)
    if isinstance(exc, RouterAuthError):
        return ApiError("رفض الراوتر اسم المستخدم أو كلمة المرور الخاصة بحساب الـ API", 502)
    if isinstance(exc, RouterCommandError):
        msg = str(exc)
        if "already have" in msg:
            return ApiError("هذا الاسم موجود مسبقاً على الراوتر", 409)
        if "no such item" in msg:
            return ApiError("العنصر غير موجود على الراوتر", 404)
        if "not enough permissions" in msg:
            return ApiError("حساب الـ API على الراوتر لا يملك الصلاحيات الكافية لهذه العملية", 403)
        return ApiError(f"رفض الراوتر العملية: {msg}", 409)
    return ApiError("خطأ غير متوقع أثناء التعامل مع الراوتر", 500)


__all__ = ["RouterOSError"]
