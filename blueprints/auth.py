"""Login, first-run setup, logout and own-password change."""
from flask import Blueprint, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from models import db, fetch_one, log_activity
from security import csrf_token, current_user, limiter, login_required
from utils import ApiError, clean_password, clean_text, fmt, json_body, now

bp = Blueprint("auth", __name__)

_DUMMY_HASH = generate_password_hash("dummy-password-for-timing")


def _safe_next(target):
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("index")


def _admin_count():
    return fetch_one("SELECT COUNT(*) AS c FROM admin_users")["c"]


@bp.route("/login", methods=["GET", "POST"])
def login():
    setup = _admin_count() == 0
    error = None
    if request.method == "POST":
        if not limiter.hit(f"login:{request.remote_addr}", 10, 600):
            return render_template("login.html", setup=setup, error="محاولات كثيرة، انتظر 10 دقائق ثم حاول مجدداً"), 429
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        if setup:
            try:
                username = clean_text(username, "اسم المستخدم", 64, required=True)
                if len(password) < 8:
                    raise ApiError("كلمة المرور يجب ألا تقل عن 8 أحرف")
                if password != (request.form.get("confirm") or ""):
                    raise ApiError("تأكيد كلمة المرور غير مطابق")
                with db() as conn:
                    if conn.execute("SELECT COUNT(*) FROM admin_users").fetchone()[0] != 0:
                        raise ApiError("تم إنشاء حساب المدير مسبقاً")
                    uid = conn.execute(
                        "INSERT INTO admin_users(username, password_hash, role, active, created_at) "
                        "VALUES (?, ?, 'admin', 1, ?)",
                        (username, generate_password_hash(password), fmt(now())),
                    ).lastrowid
            except ApiError as exc:
                error = exc.message
            else:
                _start_session(uid)
                log_activity("auth.setup", username, "first admin created", username=username)
                return redirect(url_for("index"))
        else:
            row = fetch_one("SELECT * FROM admin_users WHERE username = ?", (username,))
            ok = check_password_hash(row["password_hash"] if row else _DUMMY_HASH, password)
            if row and ok and row["active"]:
                _start_session(row["id"])
                log_activity("auth.login", username, username=username)
                return redirect(_safe_next(request.args.get("next")))
            log_activity("auth.login_failed", username[:64], username="anonymous")
            error = "اسم المستخدم أو كلمة المرور غير صحيحة"
        return render_template("login.html", setup=setup, error=error), 400 if setup else 401
    if current_user():
        return redirect(url_for("index"))
    return render_template("login.html", setup=setup, error=None)


def _start_session(uid):
    session.clear()
    session["uid"] = uid
    session.permanent = True
    csrf_token()


@bp.post("/logout")
@login_required
def logout():
    log_activity("auth.logout")
    session.clear()
    return redirect(url_for("auth.login"))


@bp.post("/api/account/password")
@login_required
def change_password():
    data = json_body()
    user = current_user()
    row = fetch_one("SELECT * FROM admin_users WHERE id = ?", (user["id"],))
    if not check_password_hash(row["password_hash"], str(data.get("current") or "")):
        raise ApiError("كلمة المرور الحالية غير صحيحة", 403)
    new = clean_password(data.get("new"), "كلمة المرور الجديدة")
    if len(new) < 8:
        raise ApiError("كلمة المرور الجديدة يجب ألا تقل عن 8 أحرف")
    with db() as conn:
        conn.execute("UPDATE admin_users SET password_hash = ? WHERE id = ?", (generate_password_hash(new), user["id"]))
    log_activity("account.password_change", user["username"])
    return jsonify(ok=True)
