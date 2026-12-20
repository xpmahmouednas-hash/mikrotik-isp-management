"""In-app notifications and alert channel settings."""
from flask import Blueprint, jsonify, request

from models import log_activity
from security import login_required, role_required
from services import notification_service
from utils import json_body, to_int

bp = Blueprint("notifications", __name__)


@bp.get("/api/notifications")
@login_required
def list_notifications():
    limit = min(max(to_int(request.args.get("limit"), 30), 1), 200)
    return jsonify(ok=True, data=notification_service.list_notifications(limit))


@bp.post("/api/notifications/read-all")
@login_required
def read_all():
    notification_service.mark_all_read()
    return jsonify(ok=True)


@bp.get("/api/notifications/settings")
@role_required("admin")
def get_settings():
    return jsonify(ok=True, data=notification_service.public_settings())


@bp.put("/api/notifications/settings")
@role_required("admin")
def put_settings():
    notification_service.save_settings(json_body())
    log_activity("notifications.settings_update")
    return jsonify(ok=True)


@bp.post("/api/notifications/test")
@role_required("admin")
def test():
    results = notification_service.send_test()
    log_activity("notifications.test", "", str(results))
    return jsonify(ok=True, data=results)
