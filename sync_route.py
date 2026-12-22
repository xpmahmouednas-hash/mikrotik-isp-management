"""Authenticated local-agent snapshot receiver for PythonAnywhere deployments."""
import hmac
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from flask import jsonify, request

from security import login_required


def snapshot_path():
    sqlite_path = os.environ.get("SQLITE_PATH") or os.environ.get("HOTSPOT_DB_PATH")
    if sqlite_path:
        directory = Path(sqlite_path).expanduser().parent
    else:
        directory = Path.home() / "data"
    return directory / "mikrotik_snapshot.json"


def _authorized():
    expected = os.environ.get("SYNC_TOKEN", "")
    if not expected:
        return None, 503

    authorization = request.headers.get("Authorization", "")
    scheme, separator, bearer = authorization.partition(" ")
    candidate = bearer.strip() if separator and scheme.lower() == "bearer" else ""
    candidate = candidate or request.headers.get("X-Sync-Token", "")
    if not candidate or not hmac.compare_digest(candidate, expected):
        return None, 401
    return True, None


def _write_snapshot(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    snapshot = {
        **payload,
        "last_synced_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    fd, temporary_path = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(snapshot, output, ensure_ascii=False, separators=(",", ":"))
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, path)
    except BaseException:
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            pass
        raise
    return snapshot


def register_sync_route(app):
    @app.post("/api/sync/mikrotik")
    def receive_mikrotik_snapshot():
        authorized, error_status = _authorized()
        if not authorized:
            if error_status == 503:
                return jsonify(ok=False, error="مزامنة الراوتر غير مهيأة على الخادم"), error_status
            return jsonify(ok=False, error="بيانات اعتماد المزامنة غير صحيحة"), error_status

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(ok=False, error="يجب إرسال كائن JSON صالح"), 400

        try:
            snapshot = _write_snapshot(snapshot_path(), payload)
        except OSError:
            app.logger.exception("Unable to persist MikroTik sync snapshot")
            return jsonify(ok=False, error="تعذر حفظ بيانات المزامنة"), 500
        return jsonify(ok=True, last_synced_at=snapshot["last_synced_at"]), 200

    @app.get("/api/sync/mikrotik/status")
    @login_required
    def mikrotik_sync_status():
        path = snapshot_path()
        try:
            with path.open(encoding="utf-8") as source:
                snapshot = json.load(source)
        except FileNotFoundError:
            return jsonify(ok=True, data={
                "last_synced_at": None,
                "active_users_count": 0,
                "profiles_count": 0,
                "resources": {},
            })
        except (OSError, json.JSONDecodeError):
            app.logger.exception("Unable to read MikroTik sync snapshot")
            return jsonify(ok=False, error="تعذر قراءة بيانات المزامنة"), 500

        active_users = snapshot.get("active_users", [])
        profiles = snapshot.get("profiles", [])
        return jsonify(ok=True, data={
            "last_synced_at": snapshot.get("last_synced_at"),
            "active_users_count": len(active_users) if isinstance(active_users, list) else 0,
            "profiles_count": len(profiles) if isinstance(profiles, list) else 0,
            "resources": snapshot.get("resources", {}),
        })
