"""Hotspot users: list, create, update, delete, disconnect, renew, export."""
import csv
import io

from flask import Blueprint, Response, jsonify, render_template, request

from models import db, fetch_one, log_activity
from security import login_required, role_required
from services import billing_service, mikrotik_service
from utils import (
    ApiError, clean_mac, clean_number, clean_password, clean_router_id, clean_text, clean_username, json_body,
)
from router_api import RouterOSError

bp = Blueprint("users", __name__)

STATUS_AR = {"active": "نشط", "offline": "غير متصل", "expired": "منتهي", "near_expiry": "قارب على الانتهاء", "disabled": "معطّل"}


@bp.get("/users")
@login_required
def page():
    return render_template("users.html")


@bp.get("/api/hotspot/users")
@login_required
def list_users():
    view = billing_service.users_view(force=request.args.get("force") == "1")
    return jsonify(ok=True, data=view["users"], meta={"online_count": view["online_count"], "source": "router+database"})


@bp.post("/api/hotspot/users")
@role_required("operator")
def create_user():
    d = json_body()
    username = clean_username(d.get("username"))
    password = clean_password(d.get("password"))
    profile = clean_text(d.get("profile"), "الباقة", 64, required=True)
    mac = clean_mac(d.get("mac_address"))
    comment = clean_text(d.get("comment"), "الملاحظة", 200)
    customer = clean_text(d.get("customer_name"), "اسم العميل", 120)
    phone = clean_text(d.get("phone"), "الهاتف", 40)
    notes = clean_text(d.get("notes"), "ملاحظات العميل", 500)
    paid = clean_number(d.get("paid_amount"), "المبلغ المدفوع", minimum=0, default=0)

    price_row = fetch_one("SELECT * FROM profiles WHERE name = ?", (profile,))
    subscribe = bool(d.get("subscribe", price_row is not None))
    if subscribe and price_row is None:
        raise ApiError("حدد سعر ومدة الباقة أولاً من صفحة الباقات، أو أنشئ المستخدم بدون اشتراك")
    if subscribe and paid > price_row["price"] + billing_service.EPS:
        raise ApiError("المبلغ المدفوع أكبر من سعر الباقة")
    if profile not in [p["name"] for p in mikrotik_service.list_profiles(force=True)]:
        raise ApiError("هذه الباقة غير موجودة على الراوتر")

    rid = mikrotik_service.add_user(username, password, profile, mac, comment)
    actor = _actor()
    result = {"id": rid, "username": username}
    try:
        with db() as conn:
            billing_service.ensure_user_extra(conn, username, rid, customer, phone, notes)
            if subscribe:
                sub = billing_service.start_subscription(conn, username, profile, "new")
                result["end_date"] = sub["end_date"]
                if sub["price"] > 0:
                    inv = billing_service.create_invoice(
                        conn, username, profile, sub["price"], customer, sub["id"], notes="اشتراك جديد", created_by=actor)
                    result["invoice"] = inv["number"]
                    if paid > 0:
                        billing_service.record_payment(
                            conn, username, paid, d.get("payment_method") if d.get("payment_method") in
                            ("cash", "transfer", "card", "other") else "cash", inv["id"], created_by=actor)
    except Exception as exc:  # roll the router back so both stores stay consistent
        try:
            mikrotik_service.remove_user(rid)
        except RouterOSError:
            pass
        if isinstance(exc, ApiError):
            raise
        raise ApiError("فشل حفظ بيانات المستخدم في قاعدة البيانات وتم التراجع عن الإنشاء", 500)
    log_activity("user.create", username, f"profile={profile} subscribe={subscribe}")
    return jsonify(ok=True, data=result), 201


@bp.put("/api/hotspot/users/<rid>")
@role_required("operator")
def update_user(rid):
    rid = clean_router_id(rid)
    d = json_body()
    user = mikrotik_service.get_user(rid)
    fields = {}
    if d.get("password"):
        fields["password"] = clean_password(d.get("password"))
    if "profile" in d:
        profile = clean_text(d.get("profile"), "الباقة", 64, required=True)
        if profile not in [p["name"] for p in mikrotik_service.list_profiles(force=True)]:
            raise ApiError("هذه الباقة غير موجودة على الراوتر")
        fields["profile"] = profile
    if "mac_address" in d:
        fields["mac_address"] = clean_mac(d.get("mac_address"))
    if "comment" in d:
        fields["comment"] = clean_text(d.get("comment"), "الملاحظة", 200)
    if "disabled" in d:
        disabled = bool(d.get("disabled"))
        if not disabled:
            sub = fetch_one("SELECT status FROM subscriptions WHERE username = ? AND status IN ('active','expired') "
                            "ORDER BY id DESC LIMIT 1", (user["name"],))
            if sub and sub["status"] == "expired":
                raise ApiError("اشتراك المستخدم منتهي؛ جدّد الاشتراك لتفعيل الحساب")
        fields["disabled"] = disabled
    extras = {k: clean_text(d.get(k), label, n) for k, label, n in
              (("customer_name", "اسم العميل", 120), ("phone", "الهاتف", 40), ("notes", "ملاحظات العميل", 500)) if k in d}
    mikrotik_service.update_user(rid, fields)
    if fields.get("disabled"):
        mikrotik_service.disconnect_user(user["name"])
    if extras:
        with db() as conn:
            billing_service.ensure_user_extra(conn, user["name"], rid, **extras)
    changed = [k for k in (*fields, *extras) if k != "password"] + (["password"] if "password" in fields else [])
    log_activity("user.update", user["name"], "fields=" + ",".join(changed))
    return jsonify(ok=True)


@bp.delete("/api/hotspot/users/<rid>")
@role_required("operator")
def delete_user(rid):
    rid = clean_router_id(rid)
    name = mikrotik_service.remove_user(rid)
    with db() as conn:
        conn.execute("UPDATE subscriptions SET status='cancelled' WHERE username = ? AND status = 'active'", (name,))
    log_activity("user.delete", name)
    return jsonify(ok=True)


@bp.post("/api/hotspot/users/<rid>/disconnect")
@role_required("operator")
def disconnect(rid):
    rid = clean_router_id(rid)
    user = mikrotik_service.get_user(rid)
    count = mikrotik_service.disconnect_user(user["name"])
    log_activity("user.disconnect", user["name"], f"sessions={count}")
    return jsonify(ok=True, data={"sessions_removed": count})


@bp.post("/api/hotspot/users/<rid>/renew")
@role_required("operator")
def renew(rid):
    rid = clean_router_id(rid)
    d = json_body()
    user = mikrotik_service.get_user(rid)
    profile = clean_text(d.get("profile") or user["profile"], "الباقة", 64, required=True)
    price_row = fetch_one("SELECT * FROM profiles WHERE name = ?", (profile,))
    if price_row is None:
        raise ApiError("حدد سعر ومدة الباقة أولاً من صفحة الباقات")
    paid = clean_number(d.get("paid_amount"), "المبلغ المدفوع", minimum=0, default=0)
    if paid > price_row["price"] + billing_service.EPS:
        raise ApiError("المبلغ المدفوع أكبر من سعر الباقة")
    if profile not in [p["name"] for p in mikrotik_service.list_profiles(force=True)]:
        raise ApiError("هذه الباقة غير موجودة على الراوتر")
    mikrotik_service.update_user(rid, {"disabled": False, "profile": profile})
    actor = _actor()
    result = {}
    with db() as conn:
        billing_service.ensure_user_extra(conn, user["name"], rid)
        sub = billing_service.start_subscription(conn, user["name"], profile, "renewal")
        result.update(start_date=sub["start_date"], end_date=sub["end_date"])
        if sub["price"] > 0:
            extra = conn.execute("SELECT customer_name FROM users_extra WHERE username = ?", (user["name"],)).fetchone()
            inv = billing_service.create_invoice(conn, user["name"], profile, sub["price"], extra["customer_name"],
                                                 sub["id"], notes="تجديد اشتراك", created_by=actor)
            result["invoice"] = inv["number"]
            if paid > 0:
                method = d.get("payment_method") if d.get("payment_method") in ("cash", "transfer", "card", "other") else "cash"
                billing_service.record_payment(conn, user["name"], paid, method, inv["id"], created_by=actor)
    log_activity("subscription.renew", user["name"], f"profile={profile} end={result['end_date']}")
    return jsonify(ok=True, data=result)


@bp.post("/api/hotspot/users/<rid>/password")
@role_required("admin")
def reveal_password(rid):
    rid = clean_router_id(rid)
    password = mikrotik_service.reveal_password(rid)
    log_activity("user.reveal_password", rid)
    return jsonify(ok=True, data={"password": password})


def _actor():
    from security import current_user

    user = current_user()
    return user["username"] if user else ""


def _safe_cell(value):
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


@bp.get("/api/hotspot/users/export")
@login_required
def export_users():
    fmt_ = request.args.get("format", "csv")
    rows = billing_service.users_view()["users"]
    headers = ["اسم المستخدم", "الباقة", "العميل", "الهاتف", "MAC", "IP", "الرفع (بايت)", "التحميل (بايت)",
               "الإجمالي (بايت)", "مدة الاتصال", "تاريخ الانتهاء", "السعر", "الحالة", "ملاحظة"]
    data = [[_safe_cell(v) for v in (
        r["name"], r["profile"], r["customer_name"], r["phone"], r["mac_address"], r["ip"], r["upload"],
        r["download"], r["total_bytes"], r["uptime"], r["expiry_date"], r["price"] if r["price"] is not None else "",
        STATUS_AR.get(r["status"], r["status"]), r["comment"])] for r in rows]
    log_activity("user.export", fmt_, f"rows={len(rows)}")
    if fmt_ == "xlsx":
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "المستخدمون"
        ws.sheet_view.rightToLeft = True
        ws.append(headers)
        for row in data:
            ws.append(row)
        buf = io.BytesIO()
        wb.save(buf)
        return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": "attachment; filename=hotspot-users.xlsx"})
    if fmt_ != "csv":
        raise ApiError("الصيغة غير مدعومة (csv أو xlsx)")
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    writer.writerows(data)
    return Response("﻿" + buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=hotspot-users.csv"})
