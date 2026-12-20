"""Router settings/status endpoints, backups and administrator accounts."""
import os
import re
import sqlite3
import tempfile
from pathlib import Path

from flask import Blueprint, jsonify, render_template, request, send_file
from werkzeug.security import generate_password_hash

from config import Config
from models import connect, db, fetch_all, fetch_one, log_activity
from router_api import RouterOSError
from security import current_user, login_required, role_required
from services import billing_service, mikrotik_service
from utils import ApiError, clean_password, clean_text, fmt, json_body, now

bp = Blueprint("settings", __name__)

BACKUP_RE = re.compile(r"^hotspot-backup-\d{8}-\d{6}(?:-[a-z]+)?\.db$")
REQUIRED_TABLES = {"admin_users", "router_settings", "profiles", "users_extra", "subscriptions", "payments", "invoices"}


@bp.get("/settings")
@role_required("admin")
def page():
    return render_template("settings.html")


# --------------------------------------------------------------- router/status
@bp.get("/api/status")
@login_required
def status():
    router = {"configured": mikrotik_service.is_configured(), "connected": False, "error": None}
    stats = {}
    sources = {}
    db_stats = billing_service.dashboard_db_stats()
    stats.update(revenue=db_stats["revenue"], currency=db_stats["currency"], profiles_priced=db_stats["profiles_priced"])
    sources.update(revenue="database", expired_accounts="database")
    stats["expired_accounts"] = db_stats["expired_accounts"]
    stats["revenue_week"] = billing_service.revenue_last_days(7)
    if router["configured"]:
        try:
            res = mikrotik_service.resources(force=request.args.get("force") == "1")
            view = billing_service.users_view()
            profiles = mikrotik_service.list_profiles()
            users = view["users"]
            router.update(connected=True, **{k: res[k] for k in ("identity", "version", "board", "uptime", "latency_ms")})
            stats.update(
                users_total=len(users), users_online=view["online_count"],
                users_offline=len(users) - view["online_count"], profiles_count=len(profiles),
                total_bytes=sum(u["total_bytes"] for u in users),
                expired_accounts=sum(1 for u in users if u["status"] == "expired") or db_stats["expired_accounts"],
                cpu_load=res["cpu_load"], free_memory=res["free_memory"], total_memory=res["total_memory"],
                near_expiry=sum(1 for u in users if u["status"] == "near_expiry"),
            )
            sources.update(users_total="router", users_online="router", users_offline="router",
                           profiles_count="router", total_bytes="router", cpu_load="router", memory="router")
        except RouterOSError as exc:
            router["error"] = mikrotik_service.friendly_error(exc).message
    return jsonify(ok=True, router=router, stats=stats, sources=sources, server_time=fmt(now()))


@bp.get("/api/router/system")
@login_required
def router_system():
    return jsonify(ok=True, data=mikrotik_service.resources(), meta={"source": "router"})


@bp.get("/api/router/resources")
@login_required
def router_resources():
    res = mikrotik_service.resources(force=request.args.get("force") == "1")
    keys = ("cpu_load", "cpu_count", "total_memory", "free_memory", "used_memory", "free_memory_pct",
            "total_hdd", "free_hdd", "uptime", "latency_ms")
    return jsonify(ok=True, data={k: res[k] for k in keys}, meta={"source": "router"})


@bp.post("/api/router/test-connection")
@role_required("admin")
def test_connection():
    try:
        info = mikrotik_service.test_connection(json_body())
    except RouterOSError as exc:
        raise mikrotik_service.friendly_error(exc)
    log_activity("router.test_connection", "", f"version={info['version']}")
    return jsonify(ok=True, data=info)


@bp.get("/api/settings/router")
@role_required("admin")
def get_router_settings():
    return jsonify(ok=True, data=mikrotik_service.get_settings())


@bp.put("/api/settings/router")
@role_required("admin")
def put_router_settings():
    d = json_body()
    mikrotik_service.save_settings(d)
    log_activity("router.settings_update", d.get("host", ""))
    return jsonify(ok=True)


# --------------------------------------------------------------------- backups
def _backup_dir():
    path = Path(Config.BACKUP_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def create_backup(suffix=""):
    name = f"hotspot-backup-{now():%Y%m%d-%H%M%S}{('-' + suffix) if suffix else ''}.db"
    target = _backup_dir() / name
    src = connect()
    try:
        dst = sqlite3.connect(str(target))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return name


@bp.get("/api/settings/backups")
@role_required("admin")
def list_backups():
    items = []
    for p in sorted(_backup_dir().glob("hotspot-backup-*.db"), reverse=True):
        if BACKUP_RE.match(p.name):
            st = p.stat()
            items.append({"name": p.name, "size": st.st_size, "modified": fmt(now().fromtimestamp(st.st_mtime))})
    return jsonify(ok=True, data=items)


@bp.post("/api/settings/backups")
@role_required("admin")
def make_backup():
    name = create_backup()
    log_activity("backup.create", name)
    return jsonify(ok=True, data={"name": name}), 201


@bp.get("/api/settings/backups/<name>")
@role_required("admin")
def download_backup(name):
    if not BACKUP_RE.match(name) or not (_backup_dir() / name).is_file():
        raise ApiError("النسخة الاحتياطية غير موجودة", 404)
    log_activity("backup.download", name)
    return send_file(_backup_dir() / name, as_attachment=True, download_name=name)


def _validate_backup_file(path):
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ApiError("ملف النسخة الاحتياطية تالف")
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
    except sqlite3.DatabaseError:
        raise ApiError("الملف ليس قاعدة بيانات صالحة")
    if not REQUIRED_TABLES.issubset(tables):
        raise ApiError("الملف لا يطابق بنية قاعدة بيانات هذا البرنامج")


@bp.post("/api/settings/backups/restore")
@role_required("admin")
def restore_backup():
    temp_path = None
    if "file" in request.files:
        upload = request.files["file"]
        fd, temp_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        upload.save(temp_path)
        source = temp_path
        label = "upload"
    else:
        name = (request.get_json(silent=True) or {}).get("name", "")
        if not BACKUP_RE.match(str(name)) or not (_backup_dir() / name).is_file():
            raise ApiError("النسخة الاحتياطية غير موجودة", 404)
        source = str(_backup_dir() / name)
        label = name
    try:
        _validate_backup_file(source)
        safety = create_backup("prerestore")  # always keep a copy of the current data first
        src = sqlite3.connect(source)
        dst = connect()
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
        from models import migrate

        migrate()  # bring an older backup up to the current schema
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)
    mikrotik_service.invalidate()
    log_activity("backup.restore", label, f"safety_copy={safety}", username=current_user()["username"])
    return jsonify(ok=True, data={"safety_backup": safety})


# ---------------------------------------------------------------- admin users
@bp.get("/api/settings/admins")
@role_required("admin")
def list_admins():
    return jsonify(ok=True, data=fetch_all("SELECT id, username, role, active, created_at FROM admin_users ORDER BY id"))


@bp.post("/api/settings/admins")
@role_required("admin")
def create_admin():
    d = json_body()
    username = clean_text(d.get("username"), "اسم المستخدم", 64, required=True)
    password = clean_password(d.get("password"))
    if len(password) < 8:
        raise ApiError("كلمة المرور يجب ألا تقل عن 8 أحرف")
    role = d.get("role")
    if role not in ("admin", "operator", "viewer"):
        raise ApiError("الدور غير صالح")
    try:
        with db() as conn:
            aid = conn.execute(
                "INSERT INTO admin_users(username, password_hash, role, active, created_at) VALUES (?, ?, ?, 1, ?)",
                (username, generate_password_hash(password), role, fmt(now()))).lastrowid
    except sqlite3.IntegrityError:
        raise ApiError("اسم المستخدم موجود مسبقاً", 409)
    log_activity("admin.create", username, f"role={role}")
    return jsonify(ok=True, data={"id": aid}), 201


@bp.put("/api/settings/admins/<int:aid>")
@role_required("admin")
def update_admin(aid):
    d = json_body()
    row = fetch_one("SELECT * FROM admin_users WHERE id = ?", (aid,))
    if not row:
        raise ApiError("المستخدم غير موجود", 404)
    me = current_user()
    role = d.get("role", row["role"])
    active = int(bool(d.get("active", row["active"])))
    if role not in ("admin", "operator", "viewer"):
        raise ApiError("الدور غير صالح")
    if aid == me["id"] and (role != "admin" or not active):
        raise ApiError("لا يمكنك إنزال صلاحيتك أو تعطيل حسابك بنفسك", 409)
    password_hash = row["password_hash"]
    if d.get("password"):
        password = clean_password(d.get("password"))
        if len(password) < 8:
            raise ApiError("كلمة المرور يجب ألا تقل عن 8 أحرف")
        password_hash = generate_password_hash(password)
    with db() as conn:
        conn.execute("UPDATE admin_users SET role = ?, active = ?, password_hash = ? WHERE id = ?",
                     (role, active, password_hash, aid))
    log_activity("admin.update", row["username"], f"role={role} active={active}")
    return jsonify(ok=True)


@bp.delete("/api/settings/admins/<int:aid>")
@role_required("admin")
def delete_admin(aid):
    row = fetch_one("SELECT * FROM admin_users WHERE id = ?", (aid,))
    if not row:
        raise ApiError("المستخدم غير موجود", 404)
    if aid == current_user()["id"]:
        raise ApiError("لا يمكنك حذف حسابك الحالي", 409)
    with db() as conn:
        conn.execute("DELETE FROM admin_users WHERE id = ?", (aid,))
    log_activity("admin.delete", row["username"])
    return jsonify(ok=True)
