"""Profiles imported from the router plus locally stored prices/durations."""
import sqlite3

from flask import Blueprint, jsonify, render_template, request

from models import db, fetch_all, fetch_one, log_activity
from router_api import RouterOSError
from security import login_required, role_required
from services import billing_service, mikrotik_service
from utils import ApiError, clean_int, clean_number, clean_text, fmt, json_body, now
from sync_route import read_snapshot, snapshot_is_fresh

bp = Blueprint("profiles", __name__)


@bp.get("/profiles")
@login_required
def page():
    return render_template("profiles.html")


@bp.get("/api/hotspot/profiles")
@login_required
def list_profiles():
    prices = {r["name"]: r for r in fetch_all("SELECT * FROM profiles")}
    router_error = None
    source = "router"
    try:
        router_profiles = mikrotik_service.list_profiles(force=request.args.get("force") == "1")
        users = mikrotik_service.list_users()
        counts = {}
        for u in users:
            counts[u["profile"]] = counts.get(u["profile"], 0) + 1
    except RouterOSError as exc:
        router_error = mikrotik_service.friendly_error(exc).message
        snap = read_snapshot() or {}
        raw_profiles = snap.get("profiles") if isinstance(snap.get("profiles"), list) else []
        raw_active = snap.get("active_users") if isinstance(snap.get("active_users"), list) else []
        router_profiles = []
        for item in raw_profiles:
            if not isinstance(item, dict):
                continue
            router_profiles.append({"id": str(item.get(".id", "")), "name": str(item.get("name", "")),
                                    "rate_limit": item.get("rate-limit", ""), "shared_users": item.get("shared-users", ""),
                                    "session_timeout": item.get("session-timeout", ""), "idle_timeout": item.get("idle-timeout", ""),
                                    "keepalive_timeout": item.get("keepalive-timeout", "")})
        counts = {}
        for item in raw_active:
            if isinstance(item, dict) and item.get("profile"):
                key = str(item["profile"]); counts[key] = counts.get(key, 0) + 1
        source = "snapshot" if snapshot_is_fresh(snap) else "database"
    rows = []
    for p in router_profiles:
        price = prices.get(p["name"])
        rows.append({**p, "price_id": price["id"] if price else None,
                     "price": price["price"] if price else None,
                     "currency": price["currency"] if price else billing_service.default_currency(),
                     "duration_days": price["duration_days"] if price else None,
                     "users_count": counts.get(p["name"], 0), "on_router": True})
    router_names = {p["name"] for p in router_profiles}
    if router_error:  # router unavailable: still show the locally stored prices
        for name, price in prices.items():
            if name not in router_names:
                rows.append({"id": "", "name": name, "rate_limit": "", "shared_users": "", "session_timeout": "",
                             "idle_timeout": "", "keepalive_timeout": "", "price_id": price["id"],
                             "price": price["price"], "currency": price["currency"],
                             "duration_days": price["duration_days"], "users_count": 0, "on_router": False})
    return jsonify(ok=True, data=rows, meta={"router_error": router_error, "source": source, "last_synced_at": (read_snapshot() or {}).get("last_synced_at")})


def _price_fields(d):
    return (
        clean_number(d.get("price"), "السعر", minimum=0, maximum=10_000_000),
        clean_text(d.get("currency") or billing_service.default_currency(), "العملة", 8, required=True).upper(),
        clean_int(d.get("duration_days"), "مدة الاشتراك بالأيام", 1, 3650, default=30),
    )


@bp.post("/api/hotspot/profiles/prices")
@role_required("operator")
def add_price():
    d = json_body()
    name = clean_text(d.get("name"), "اسم الباقة", 64, required=True)
    price, currency, days = _price_fields(d)
    if name not in [p["name"] for p in mikrotik_service.list_profiles(force=True)]:
        raise ApiError("هذه الباقة غير موجودة على الراوتر، السعر يُربط بباقة موجودة فقط")
    try:
        with db() as conn:
            pid = conn.execute(
                "INSERT INTO profiles(name, price, currency, duration_days, updated_at) VALUES (?, ?, ?, ?, ?)",
                (name, price, currency, days, fmt(now()))).lastrowid
    except sqlite3.IntegrityError:
        raise ApiError("يوجد سعر مسجّل لهذه الباقة مسبقاً، استخدم التعديل", 409)
    log_activity("profile.price_add", name, f"price={price} days={days}")
    return jsonify(ok=True, data={"id": pid}), 201


@bp.put("/api/hotspot/profiles/prices/<int:pid>")
@role_required("operator")
def update_price(pid):
    d = json_body()
    if not fetch_one("SELECT id FROM profiles WHERE id = ?", (pid,)):
        raise ApiError("السعر غير موجود", 404)
    price, currency, days = _price_fields(d)
    with db() as conn:
        conn.execute("UPDATE profiles SET price = ?, currency = ?, duration_days = ?, updated_at = ? WHERE id = ?",
                     (price, currency, days, fmt(now()), pid))
        name = conn.execute("SELECT name FROM profiles WHERE id = ?", (pid,)).fetchone()["name"]
    log_activity("profile.price_update", name, f"price={price} days={days}")
    return jsonify(ok=True)
