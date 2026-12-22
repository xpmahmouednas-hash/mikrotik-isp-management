"""Active hotspot sessions."""
from flask import Blueprint, jsonify, render_template, request

from models import log_activity
from security import login_required, role_required
from services import mikrotik_service
from sync_route import read_snapshot
from router_api import RouterOSError
from utils import clean_router_id

bp = Blueprint("active", __name__)


@bp.get("/active")
@login_required
def page():
    return render_template("active.html")


@bp.get("/api/hotspot/active")
@login_required
def list_active():
    try:
        rows = mikrotik_service.list_active(force=request.args.get("force") == "1")
        source = "router"
    except RouterOSError:
        snap = read_snapshot() or {}
        raw = snap.get("active_users") if isinstance(snap.get("active_users"), list) else []
        rows = [{"id": str(x.get(".id", "")), "user": x.get("user", ""), "address": x.get("address", ""), "mac_address": x.get("mac-address", ""), "server": x.get("server", ""), "uptime": x.get("uptime", ""), "login_time": "", "upload": int(x.get("bytes-in", 0) or 0), "download": int(x.get("bytes-out", 0) or 0), "total_bytes": int(x.get("bytes-in", 0) or 0) + int(x.get("bytes-out", 0) or 0)} for x in raw if isinstance(x, dict)]
        source = "snapshot"
    return jsonify(ok=True, data=rows, meta={"source": source, "total_bytes": sum((r.get("total_bytes", 0) or 0) for r in rows)})


@bp.delete("/api/hotspot/active/<rid>")
@role_required("operator")
def disconnect(rid):
    rid = clean_router_id(rid)  # exact router session id, never the username
    user = mikrotik_service.remove_active(rid)
    log_activity("session.disconnect", user, f"session={rid}")
    return jsonify(ok=True)
