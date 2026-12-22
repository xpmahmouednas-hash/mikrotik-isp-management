"""Security helpers: encryption, CSRF, rate limiting, authentication."""
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from functools import wraps

from cryptography.fernet import Fernet, InvalidToken
from flask import g, jsonify, redirect, request, session, url_for

from config import Config
from models import fetch_one

_fernet = None


def _get_fernet():
    global _fernet
    if _fernet is None:
        _fernet = Fernet(Config.FERNET_KEY.encode())
    return _fernet


def encrypt(text):
    return _get_fernet().encrypt(text.encode()).decode() if text else ""


def decrypt(token):
    if not token:
        return ""
    try:
        return _get_fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return ""


# ---------------------------------------------------------------------- CSRF
def csrf_token():
    token = session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf"] = token
    return token


def check_csrf():
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    expected = session.get("csrf", "")
    return bool(expected) and hmac.compare_digest(sent, expected)


# -------------------------------------------------------------- rate limiter
class RateLimiter:
    def __init__(self):
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key, limit, window):
        """Register a hit; return False when the limit is exceeded."""
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 5000:
                self._purge(now, window)
            q = self._hits[key]
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def _purge(self, now, window):
        for key in [k for k, q in self._hits.items() if not q or now - q[-1] > window]:
            del self._hits[key]

    def reset(self):
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def rate_limit(name, limit, window):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not limiter.hit(f"{name}:{request.remote_addr}", limit, window):
                return _deny(429, "عدد الطلبات كبير جداً، حاول مرة أخرى بعد قليل")
            return fn(*args, **kwargs)

        return wrapper

    return decorator


# ---------------------------------------------------------------------- auth
ROLE_RANK = {"viewer": 1, "operator": 2, "admin": 3}


def current_user():
    if "user" in g:
        return g.user
    user = None
    uid = session.get("uid")
    if uid:
        row = fetch_one("SELECT id, username, role, active, avatar_path FROM admin_users WHERE id = ?", (uid,))
        if row and row["active"]:
            user = row
    g.user = user
    return user


def _deny(status, message):
    if request.path.startswith("/api/"):
        return jsonify(ok=False, error=message), status
    if status == 401:
        return redirect(url_for("auth.login", next=request.path))
    return message, status


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user():
            return _deny(401, "يجب تسجيل الدخول أولاً")
        return fn(*args, **kwargs)

    return wrapper


def role_required(role):
    needed = ROLE_RANK[role]

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = current_user()
            if not user:
                return _deny(401, "يجب تسجيل الدخول أولاً")
            if ROLE_RANK.get(user["role"], 0) < needed:
                return _deny(403, "ليست لديك صلاحية لتنفيذ هذه العملية")
            return fn(*args, **kwargs)

        return wrapper

    return decorator
