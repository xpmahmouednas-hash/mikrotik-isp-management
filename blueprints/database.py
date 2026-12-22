"""Database connectivity diagnostics."""
from flask import Blueprint, jsonify

from database import healthcheck
from security import login_required

bp = Blueprint("database", __name__)


@bp.get("/api/database/status")
@login_required
def database_status():
    try:
        data = healthcheck()
    except Exception:
        # Do not leak hostnames, usernames, passwords, DSNs or driver errors.
        return jsonify(ok=False, error="تعذر الاتصال بقاعدة PostgreSQL؛ راجع إعداد DATABASE_URL وسجلات الخادم"), 503
    if not data["configured"]:
        return jsonify(ok=True, data=data, message="DATABASE_URL غير مضبوط بعد")
    return jsonify(ok=True, data=data)
