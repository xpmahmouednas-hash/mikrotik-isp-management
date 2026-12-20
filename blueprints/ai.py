"""AI network analysis (read-only)."""
from flask import Blueprint, jsonify, render_template

from models import log_activity
from security import current_user, login_required, rate_limit, role_required
from services import ai_service

bp = Blueprint("ai", __name__)


@bp.get("/ai")
@login_required
def page():
    return render_template("ai.html")


@bp.get("/api/ai/analyze")
@role_required("operator")
@rate_limit("ai", 5, 60)
def analyze():
    user = current_user()
    result = ai_service.analyze(user["username"])
    log_activity("ai.analyze", str(result["id"]), f"model={result['model']}")
    return jsonify(ok=True, data=result)


@bp.get("/api/ai/reports")
@login_required
def reports():
    return jsonify(ok=True, data=ai_service.list_reports())
