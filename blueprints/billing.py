"""Invoices, payments, subscriptions and revenue reports."""
from flask import Blueprint, jsonify, render_template, request

from models import db, fetch_one, log_activity
from security import current_user, login_required, role_required
from services import billing_service
from utils import ApiError, clean_number, clean_text, clean_username, fmt, json_body, parse_dt

bp = Blueprint("billing", __name__)

METHODS = ("cash", "transfer", "card", "other")


def _actor():
    user = current_user()
    return user["username"] if user else ""


@bp.get("/billing")
@login_required
def billing_page():
    return render_template("billing.html")


@bp.get("/invoices")
@login_required
def invoices_page():
    return render_template("invoices.html")


@bp.get("/invoices/<int:invoice_id>/print")
@login_required
def print_invoice(invoice_id):
    return render_template("invoice_print.html", inv=billing_service.get_invoice(invoice_id))


@bp.get("/api/billing/invoices")
@login_required
def list_invoices():
    limit = min(max(int(request.args.get("limit", 300) or 300), 1), 1000)
    rows = billing_service.list_invoices(request.args.get("q", "").strip(), request.args.get("status", ""), limit)
    return jsonify(ok=True, data=rows, meta={"source": "database"})


@bp.post("/api/billing/invoices")
@role_required("operator")
def create_invoice():
    d = json_body()
    username = clean_username(d.get("username"))
    profile = clean_text(d.get("profile_name"), "الباقة", 64)
    price_row = fetch_one("SELECT * FROM profiles WHERE name = ?", (profile,)) if profile else None
    price = clean_number(d.get("price"), "السعر", minimum=0, default=price_row["price"] if price_row else None)
    customer = clean_text(d.get("customer_name"), "اسم العميل", 120)
    notes = clean_text(d.get("notes"), "ملاحظات", 500)
    due = clean_text(d.get("due_date"), "تاريخ الاستحقاق", 20)
    due_date = fmt(parse_dt(due)) if due else None
    with db() as conn:
        billing_service.ensure_user_extra(conn, username, None, customer or None)
        if not customer:
            row = conn.execute("SELECT customer_name FROM users_extra WHERE username = ?", (username,)).fetchone()
            customer = row["customer_name"] if row else ""
        inv = billing_service.create_invoice(conn, username, profile, price, customer, None, due_date, notes, _actor())
    log_activity("invoice.create", inv["number"], f"user={username} price={price}")
    return jsonify(ok=True, data=inv), 201


@bp.post("/api/billing/invoices/<int:invoice_id>/void")
@role_required("admin")
def void_invoice(invoice_id):
    with db() as conn:
        inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
        if inv is None:
            raise ApiError("الفاتورة غير موجودة", 404)
        if conn.execute("SELECT 1 FROM payments WHERE invoice_id = ?", (invoice_id,)).fetchone():
            raise ApiError("لا يمكن إلغاء فاتورة عليها مدفوعات", 409)
        conn.execute("UPDATE invoices SET status = 'void' WHERE id = ?", (invoice_id,))
    log_activity("invoice.void", inv["number"])
    return jsonify(ok=True)


@bp.get("/api/billing/payments")
@login_required
def list_payments():
    return jsonify(ok=True, data=billing_service.list_payments(request.args.get("q", "").strip()),
                   meta={"source": "database"})


@bp.post("/api/billing/payments")
@role_required("operator")
def create_payment():
    d = json_body()
    amount = clean_number(d.get("amount"), "المبلغ", minimum=0.01, maximum=10_000_000)
    method = d.get("method") if d.get("method") in METHODS else "cash"
    invoice_id = d.get("invoice_id")
    if invoice_id in ("", None):
        invoice_id = None
        username = clean_username(d.get("username"))
    else:
        try:
            invoice_id = int(invoice_id)
        except (TypeError, ValueError):
            raise ApiError("رقم الفاتورة غير صالح")
        username = ""
    notes = clean_text(d.get("notes"), "ملاحظات", 500)
    ref = clean_text(d.get("client_ref"), "المرجع", 64) or None
    paid_at = fmt(parse_dt(clean_text(d.get("paid_at"), "تاريخ الدفع", 20))) if d.get("paid_at") else None
    with db() as conn:
        if invoice_id is None:
            billing_service.ensure_user_extra(conn, username)
        pid = billing_service.record_payment(conn, username, amount, method, invoice_id, notes, paid_at, ref, _actor())
    log_activity("payment.create", str(pid), f"amount={amount} invoice={invoice_id}")
    return jsonify(ok=True, data={"id": pid}), 201


@bp.get("/api/billing/subscriptions")
@login_required
def list_subscriptions():
    rows = billing_service.list_subscriptions(request.args.get("q", "").strip(), request.args.get("status", ""))
    return jsonify(ok=True, data=rows, meta={"source": "database"})


@bp.get("/api/billing/reports")
@login_required
def reports():
    return jsonify(ok=True, data=billing_service.reports())


@bp.post("/api/billing/sync")
@role_required("operator")
def sync_now():
    result = billing_service.sync_expiry()
    log_activity("subscription.sync", "", f"expired={len(result['expired'])} disabled={len(result['disabled'])}")
    return jsonify(ok=True, data={"expired": len(result["expired"]), "disabled": len(result["disabled"]),
                                  "router_error": result["router_error"]})
