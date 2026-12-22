"""MikroTik Hotspot Billing & Management Dashboard - application entry point."""
import logging
import sqlite3
from datetime import timedelta

from flask import Flask, jsonify, render_template, request

import models
from config import Config
from router_api import RouterOSError
from security import csrf_token, current_user, limiter, login_required
from services import mikrotik_service, notification_service
from utils import ApiError

log = logging.getLogger("hotspot")


def create_app():
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=Config.SECRET_KEY,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=Config.SESSION_COOKIE_SECURE,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        MAX_CONTENT_LENGTH=64 * 1024 * 1024,
        JSON_AS_ASCII=False,
    )
    app.json.ensure_ascii = False
    models.migrate()

    from blueprints import register_blueprints

    register_blueprints(app)
    from sync_route import register_sync_route

    register_sync_route(app)
    _register_hooks(app)
    _register_errors(app)

    @app.get("/health")
    def health():
        try:
            models.fetch_one("SELECT 1 AS healthy")
        except sqlite3.Error:
            log.exception("Health check failed: database unavailable")
            return jsonify(ok=False), 503
        return jsonify(ok=True)

    @app.get("/")
    @login_required
    def index():
        return render_template("index.html")

    if not Config.DISABLE_BACKGROUND:
        notification_service.start_background()
    return app


def _register_hooks(app):
    @app.before_request
    def guard():
        if request.endpoint == "static":
            return None
        csrf_token()
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            from security import check_csrf

            if request.path != "/api/sync/mikrotik" and not check_csrf():
                if request.path.startswith("/api/"):
                    return jsonify(ok=False, error="رمز الحماية غير صالح، أعد تحميل الصفحة"), 403
                return "رمز الحماية غير صالح، أعد تحميل الصفحة", 403
        if request.path.startswith("/api/") and not limiter.hit(f"api:{request.remote_addr}", 600, 60):
            return jsonify(ok=False, error="عدد الطلبات كبير جداً، حاول بعد قليل"), 429
        return None

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
            "font-src 'self' https://cdn.jsdelivr.net https://fonts.gstatic.com; img-src 'self' data:; "
            "connect-src 'self'; frame-ancestors 'none'; form-action 'self'",
        )
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.context_processor
    def inject():
        user = current_user()
        return {
            "csrf_token": csrf_token(),
            "user": user,
            "currency": models.get_setting("currency", "EGP"),
        }


def _register_errors(app):
    def respond(message, status):
        if request.path.startswith("/api/"):
            return jsonify(ok=False, error=message), status
        return message, status

    @app.errorhandler(ApiError)
    def api_error(exc):
        return respond(exc.message, exc.status)

    @app.errorhandler(RouterOSError)
    def router_error(exc):
        err = mikrotik_service.friendly_error(exc)
        if err.status >= 500 and err.status != 503:
            log.exception("Router error", exc_info=exc)
        return respond(err.message, err.status)

    @app.errorhandler(404)
    def not_found(_):
        return respond("الصفحة أو المورد غير موجود", 404)

    @app.errorhandler(405)
    def not_allowed(_):
        return respond("الطريقة غير مسموحة", 405)

    @app.errorhandler(413)
    def too_large(_):
        return respond("حجم الملف أكبر من الحد المسموح", 413)

    @app.errorhandler(500)
    def server_error(exc):
        log.exception("Unhandled error", exc_info=exc)
        return respond("حدث خطأ داخلي في الخادم", 500)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    app = create_app()
    try:
        from waitress import serve

        log.info("Serving on http://%s:%s (waitress)", Config.HOST, Config.PORT)
        serve(app, host=Config.HOST, port=Config.PORT, threads=8)
    except ImportError:
        log.warning("waitress is not installed; using the Flask development server")
        app.run(host=Config.HOST, port=Config.PORT, debug=False, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()
