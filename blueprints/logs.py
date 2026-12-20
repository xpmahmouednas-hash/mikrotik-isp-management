"""MikroTik logs and the application's administrative activity log."""
from flask import Blueprint, jsonify, render_template, request

from models import fetch_all
from security import login_required, role_required
from services import mikrotik_service
from utils import to_int

bp = Blueprint("logs", __name__)


@bp.get("/logs")
@login_required
def page():
    return render_template("logs.html")


@bp.get("/api/logs")
@login_required
def router_logs():
    limit = min(max(to_int(request.args.get("limit"), 100), 10), 200)
    entries = mikrotik_service.get_logs(limit)
    counts = {}
    for e in entries:
        counts[e["severity"]] = counts.get(e["severity"], 0) + 1
    return jsonify(ok=True, data=entries, meta={"counts": counts, "source": "router"})


@bp.get("/api/activity")
@role_required("admin")
def activity():
    limit = min(max(to_int(request.args.get("limit"), 100), 10), 500)
    return jsonify(ok=True, data=fetch_all("SELECT * FROM activity_logs ORDER BY id DESC LIMIT ?", (limit,)))
