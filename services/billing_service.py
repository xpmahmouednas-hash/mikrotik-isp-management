"""Local accounting: subscriptions, invoices, payments, reports, expiry sync.

The local SQLite database is the financial source of truth; the router is
the source of truth for users, sessions and profiles.
"""
import logging
from datetime import timedelta

from models import db, fetch_all, fetch_one, get_setting
from router_api import RouterOSError
from services import mikrotik_service
from utils import ApiError, escape_like, fmt, now, parse_dt

log = logging.getLogger(__name__)

EPS = 0.005


# ------------------------------------------------------------------ profiles
def profile_price_row(conn_or_none, name):
    if conn_or_none is None:
        return fetch_one("SELECT * FROM profiles WHERE name = ?", (name,))
    row = conn_or_none.execute("SELECT * FROM profiles WHERE name = ?", (name,)).fetchone()
    return dict(row) if row else None


def default_currency():
    return get_setting("currency", "EGP")


# ------------------------------------------------------------ users / extras
def ensure_user_extra(conn, username, router_id=None, customer_name=None, phone=None, notes=None):
    row = conn.execute("SELECT * FROM users_extra WHERE username = ?", (username,)).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO users_extra(username, router_id, customer_name, phone, notes, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (username, router_id, customer_name or "", phone or "", notes or "", fmt(now())),
        )
        return
    updates, args = [], []
    for column, value in (("router_id", router_id), ("customer_name", customer_name), ("phone", phone), ("notes", notes)):
        if value is not None:
            updates.append(f"{column} = ?")
            args.append(value)
    if updates:
        conn.execute(f"UPDATE users_extra SET {', '.join(updates)} WHERE username = ?", (*args, username))


# ------------------------------------------------------------- subscriptions
def start_subscription(conn, username, profile_name, kind="new"):
    """Create a subscription row. A renewal made before expiry extends the end date."""
    prof = profile_price_row(conn, profile_name)
    if prof is None:
        raise ApiError("حدد سعر ومدة الباقة أولاً من صفحة الباقات", 400)
    current = conn.execute(
        "SELECT * FROM subscriptions WHERE username = ? AND status = 'active' ORDER BY id DESC LIMIT 1",
        (username,),
    ).fetchone()
    start = now()
    if current is not None:
        current_end = parse_dt(current["end_date"])
        if current_end > start:
            start = current_end
        conn.execute("UPDATE subscriptions SET status = 'replaced' WHERE username = ? AND status = 'active'", (username,))
    end = start + timedelta(days=prof["duration_days"])
    cur = conn.execute(
        "INSERT INTO subscriptions(username, profile_name, price, kind, start_date, end_date, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
        (username, profile_name, prof["price"], kind, fmt(start), fmt(end), fmt(now())),
    )
    return {
        "id": cur.lastrowid, "username": username, "profile_name": profile_name, "price": prof["price"],
        "start_date": fmt(start), "end_date": fmt(end), "kind": kind,
    }


def list_subscriptions(search="", status="", limit=300):
    sql = (
        "SELECT s.*, e.customer_name, e.phone FROM subscriptions s "
        "LEFT JOIN users_extra e ON e.username = s.username WHERE 1=1"
    )
    args = []
    if status in ("active", "expired", "replaced", "cancelled"):
        sql += " AND s.status = ?"
        args.append(status)
    if search:
        like = f"%{escape_like(search)}%"
        sql += " AND (s.username LIKE ? ESCAPE '\\' OR e.customer_name LIKE ? ESCAPE '\\')"
        args += [like, like]
    sql += " ORDER BY s.id DESC LIMIT ?"
    args.append(limit)
    rows = fetch_all(sql, args)
    near_days = _near_days()
    cutoff = now() + timedelta(days=near_days)
    for r in rows:
        r["near_expiry"] = r["status"] == "active" and parse_dt(r["end_date"]) <= cutoff
    return rows


# ------------------------------------------------------------------ invoices
def create_invoice(conn, username, profile_name, price, customer_name="", subscription_id=None,
                   due_date=None, notes="", created_by=""):
    prefix = f"INV-{now():%Y%m}-"
    row = conn.execute(
        "SELECT number FROM invoices WHERE number LIKE ? ORDER BY number DESC LIMIT 1", (prefix + "%",)
    ).fetchone()
    seq = int(row["number"].rsplit("-", 1)[1]) + 1 if row else 1
    number = f"{prefix}{seq:04d}"
    cur = conn.execute(
        "INSERT INTO invoices(number, username, customer_name, profile_name, price, subscription_id, "
        "issue_date, due_date, status, notes, created_by, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'unpaid', ?, ?, ?)",
        (number, username, customer_name, profile_name, price, subscription_id, fmt(now()),
         due_date, notes, created_by, fmt(now())),
    )
    return {"id": cur.lastrowid, "number": number}


def _invoice_paid(conn, invoice_id):
    return conn.execute("SELECT COALESCE(SUM(amount), 0) FROM payments WHERE invoice_id = ?", (invoice_id,)).fetchone()[0]


def record_payment(conn, username, amount, method="cash", invoice_id=None, notes="", paid_at=None,
                   client_ref=None, created_by=""):
    if invoice_id is not None:
        inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
        if inv is None:
            raise ApiError("الفاتورة غير موجودة", 404)
        if inv["status"] == "void":
            raise ApiError("لا يمكن تسجيل دفعة على فاتورة ملغاة", 409)
        remaining = inv["price"] - _invoice_paid(conn, invoice_id)
        if amount > remaining + EPS:
            raise ApiError(f"المبلغ أكبر من المتبقي على الفاتورة ({remaining:g})", 400)
        username = inv["username"]
    if client_ref and conn.execute("SELECT 1 FROM payments WHERE client_ref = ?", (client_ref,)).fetchone():
        raise ApiError("تم تسجيل هذه الدفعة مسبقاً", 409)
    cur = conn.execute(
        "INSERT INTO payments(invoice_id, username, amount, method, paid_at, notes, client_ref, created_by, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (invoice_id, username, amount, method, paid_at or fmt(now()), notes, client_ref or None, created_by, fmt(now())),
    )
    if invoice_id is not None:
        paid = _invoice_paid(conn, invoice_id)
        status = "paid" if paid >= inv["price"] - EPS else "partial"
        conn.execute("UPDATE invoices SET status = ? WHERE id = ?", (status, invoice_id))
    return cur.lastrowid


def list_invoices(search="", status="", limit=300):
    sql = (
        "SELECT i.*, COALESCE(SUM(p.amount), 0) AS paid FROM invoices i "
        "LEFT JOIN payments p ON p.invoice_id = i.id WHERE 1=1"
    )
    args = []
    if status in ("unpaid", "partial", "paid", "void"):
        sql += " AND i.status = ?"
        args.append(status)
    if search:
        like = f"%{escape_like(search)}%"
        sql += " AND (i.number LIKE ? ESCAPE '\\' OR i.username LIKE ? ESCAPE '\\' OR i.customer_name LIKE ? ESCAPE '\\')"
        args += [like, like, like]
    sql += " GROUP BY i.id ORDER BY i.id DESC LIMIT ?"
    args.append(limit)
    rows = fetch_all(sql, args)
    for r in rows:
        r["remaining"] = 0 if r["status"] == "void" else max(r["price"] - r["paid"], 0)
    return rows


def get_invoice(invoice_id):
    rows = fetch_all(
        "SELECT i.*, COALESCE(SUM(p.amount), 0) AS paid FROM invoices i "
        "LEFT JOIN payments p ON p.invoice_id = i.id WHERE i.id = ? GROUP BY i.id",
        (invoice_id,),
    )
    if not rows:
        raise ApiError("الفاتورة غير موجودة", 404)
    inv = rows[0]
    inv["remaining"] = 0 if inv["status"] == "void" else max(inv["price"] - inv["paid"], 0)
    inv["payments"] = fetch_all("SELECT * FROM payments WHERE invoice_id = ? ORDER BY id", (invoice_id,))
    return inv


def list_payments(search="", limit=300):
    sql = "SELECT p.*, i.number AS invoice_number FROM payments p LEFT JOIN invoices i ON i.id = p.invoice_id WHERE 1=1"
    args = []
    if search:
        like = f"%{escape_like(search)}%"
        sql += " AND (p.username LIKE ? ESCAPE '\\' OR i.number LIKE ? ESCAPE '\\')"
        args += [like, like]
    sql += " ORDER BY p.id DESC LIMIT ?"
    args.append(limit)
    return fetch_all(sql, args)


# ------------------------------------------------------------------- reports
def reports():
    today = now()
    d_since = fmt(today - timedelta(days=29))[:10]
    first_month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    for _ in range(10):
        first_month = (first_month - timedelta(days=1)).replace(day=1)
    m_since = fmt(first_month)[:10]
    month_prefix = fmt(today)[:7]
    daily = fetch_all(
        "SELECT substr(paid_at,1,10) AS period, SUM(amount) AS total, COUNT(*) AS count FROM payments "
        "WHERE paid_at >= ? GROUP BY period ORDER BY period", (d_since,))
    monthly = fetch_all(
        "SELECT substr(paid_at,1,7) AS period, SUM(amount) AS total, COUNT(*) AS count FROM payments "
        "WHERE paid_at >= ? GROUP BY period ORDER BY period", (m_since,))
    yearly = fetch_all(
        "SELECT substr(paid_at,1,4) AS period, SUM(amount) AS total, COUNT(*) AS count FROM payments "
        "GROUP BY period ORDER BY period")
    counts = fetch_one(
        "SELECT "
        "COALESCE(SUM(CASE WHEN kind='new' AND substr(created_at,1,7)=? THEN 1 ELSE 0 END),0) AS new_month, "
        "COALESCE(SUM(CASE WHEN kind='renewal' AND substr(created_at,1,7)=? THEN 1 ELSE 0 END),0) AS renewed_month, "
        "COALESCE(SUM(CASE WHEN status='expired' THEN 1 ELSE 0 END),0) AS expired_total, "
        "COALESCE(SUM(CASE WHEN status='active' THEN 1 ELSE 0 END),0) AS active_total "
        "FROM subscriptions", (month_prefix, month_prefix))
    unpaid = fetch_one(
        "SELECT COALESCE(SUM(i.price - COALESCE(p.paid, 0)), 0) AS total, COUNT(*) AS count FROM invoices i "
        "LEFT JOIN (SELECT invoice_id, SUM(amount) AS paid FROM payments GROUP BY invoice_id) p ON p.invoice_id = i.id "
        "WHERE i.status IN ('unpaid','partial')")
    collected = fetch_one("SELECT COALESCE(SUM(amount), 0) AS total FROM payments")
    return {
        "daily": daily, "monthly": monthly, "yearly": yearly, "counts": counts,
        "unpaid_total": unpaid["total"], "unpaid_count": unpaid["count"],
        "collected_total": collected["total"], "currency": default_currency(),
    }


def revenue_last_days(days=7):
    since = fmt(now() - timedelta(days=days - 1))[:10]
    rows = {r["period"]: r["total"] for r in fetch_all(
        "SELECT substr(paid_at,1,10) AS period, SUM(amount) AS total FROM payments WHERE paid_at >= ? GROUP BY period",
        (since,))}
    out = []
    for i in range(days):
        d = fmt(now() - timedelta(days=days - 1 - i))[:10]
        out.append({"date": d, "total": rows.get(d, 0)})
    return out


# ------------------------------------------------------------------ user view
def _near_days():
    try:
        return int(get_setting("near_expiry_days", 3))
    except (TypeError, ValueError):
        return 3


def compute_status(user, online, sub, near_cutoff, current):
    if user["disabled"]:
        return "disabled"
    if sub is not None:
        end = parse_dt(sub["end_date"])
        if sub["status"] == "expired" or end <= current:
            return "expired"
        if end <= near_cutoff:
            return "near_expiry"
    return "active" if online else "offline"


def users_view(force=False):
    users = mikrotik_service.list_users(force)
    active = mikrotik_service.list_active(force)
    active_by_name = {}
    for a in active:
        active_by_name.setdefault(a["user"], a)
    subs = {
        r["username"]: r
        for r in fetch_all(
            "SELECT * FROM subscriptions WHERE id IN "
            "(SELECT MAX(id) FROM subscriptions WHERE status IN ('active','expired') GROUP BY username)")
    }
    extras = {r["username"]: r for r in fetch_all("SELECT * FROM users_extra")}
    prices = {r["name"]: r for r in fetch_all("SELECT * FROM profiles")}
    current = now()
    cutoff = current + timedelta(days=_near_days())
    currency = default_currency()
    out = []
    for u in users:
        act = active_by_name.get(u["name"])
        sub = subs.get(u["name"])
        extra = extras.get(u["name"], {})
        price_row = prices.get(u["profile"])
        out.append({
            **u,
            "online": act is not None,
            "current_mac": act["mac_address"] if act else "",
            "mac_address": (act["mac_address"] if act else "") or u["bound_mac"],
            "ip": (act["address"] if act else "") or u["address"],
            "status": compute_status(u, act is not None, sub, cutoff, current),
            "start_date": sub["start_date"] if sub else "",
            "expiry_date": sub["end_date"] if sub else "",
            "price": sub["price"] if sub else (price_row["price"] if price_row else None),
            "currency": price_row["currency"] if price_row else currency,
            "customer_name": extra.get("customer_name", ""),
            "phone": extra.get("phone", ""),
            "notes": extra.get("notes", ""),
            "has_subscription": sub is not None,
        })
    return {"users": out, "online_count": len(active)}


# --------------------------------------------------------------- expiry sync
def sync_expiry():
    """Mark overdue subscriptions as expired and disable them on the router.

    Expiry is decided only by the subscription end date, never by the user
    being offline. If the router is unreachable the DB part still completes
    and the router part is retried on the next run.
    """
    ts = fmt(now())
    newly_expired = []
    with db() as conn:
        rows = conn.execute(
            "SELECT id, username, profile_name, end_date FROM subscriptions WHERE status='active' AND end_date <= ?", (ts,)
        ).fetchall()
        for r in rows:
            conn.execute("UPDATE subscriptions SET status='expired' WHERE id = ?", (r["id"],))
            newly_expired.append(dict(r))
    disabled = []
    pending = fetch_all(
        "SELECT s.id, s.username FROM subscriptions s WHERE s.status='expired' AND s.router_disabled=0 "
        "AND NOT EXISTS (SELECT 1 FROM subscriptions a WHERE a.username = s.username AND a.status='active')")
    router_error = None
    for p in pending:
        try:
            mikrotik_service.disable_user_by_name(p["username"])
        except RouterOSError as exc:
            router_error = str(exc)
            break
        with db() as conn:
            conn.execute("UPDATE subscriptions SET router_disabled = 1 WHERE id = ?", (p["id"],))
        disabled.append(p["username"])
    if newly_expired or disabled:
        log.info("Expiry sync: %d expired, %d disabled on router", len(newly_expired), len(disabled))
    return {"expired": newly_expired, "disabled": disabled, "router_error": router_error}


def near_expiry_list():
    cutoff = fmt(now() + timedelta(days=_near_days()))
    return fetch_all(
        "SELECT username, end_date, profile_name FROM subscriptions WHERE status='active' AND end_date <= ? AND end_date > ?",
        (cutoff, fmt(now())))


def dashboard_db_stats():
    revenue = fetch_one("SELECT COALESCE(SUM(amount),0) AS total FROM payments")["total"]
    expired = fetch_one(
        "SELECT COUNT(DISTINCT username) AS c FROM subscriptions WHERE status='expired' AND username NOT IN "
        "(SELECT username FROM subscriptions WHERE status='active')")["c"]
    profiles_local = fetch_one("SELECT COUNT(*) AS c FROM profiles")["c"]
    return {"revenue": revenue, "expired_accounts": expired, "profiles_priced": profiles_local,
            "currency": default_currency()}
