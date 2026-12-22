"""Active hotspot sessions."""
from flask import Blueprint, jsonify, render_template, request

from models import log_activity
from security import login_required, role_required
from services import mikrotik_service
from utils import clean_router_id

bp = Blueprint("active", __name__)


@bp.get("/active")
@login_required
def page():
    return render_template("active.html")


@bp.get("/api/hotspot/active")
@login_required
def list_active():
    rows = mikrotik_service.list_active(force=request.args.get("force") == "1")
    return jsonify(ok=True, data=rows, meta={"source": "router", "total_bytes": sum(r["total_bytes"] for r in rows)})


@bp.delete("/api/hotspot/active/<rid>")
@role_required("operator")
def disconnect(rid):
    rid = clean_router_id(rid)  # exact router session id, never the username
    user = mikrotik_service.remove_active(rid)
    log_activity("session.disconnect", user, f"session={rid}")
    return jsonify(ok=True)
