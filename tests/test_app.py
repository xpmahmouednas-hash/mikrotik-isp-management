import io
import json
import sqlite3
from datetime import timedelta

from models import db, fetch_all, fetch_one
from tests.conftest import Client, make_login
from utils import fmt, now


def ok(resp, status=200):
    assert resp.status_code == status, resp.get_json() or resp.data[:200]
    return resp.get_json()


# ------------------------------------------------------------------ auth / security
def test_first_run_setup_then_login_required(app):
    c = Client(app)
    assert c.get("/").status_code == 302
    assert c.get("/api/status").status_code == 401
    page = c.get("/login").get_data(as_text=True)
    assert "إنشاء حساب المدير" in page
    make_login(c)
    assert c.get("/").status_code == 200
    assert fetch_one("SELECT role FROM admin_users")["role"] == "admin"


def test_login_wrong_password_and_rate_limit(admin, app):
    from security import limiter

    limiter.reset()  # the admin fixture's own setup login already counted as one hit
    other = Client(app)
    for _ in range(10):
        r = other.c.post("/login", data={"username": "admin", "password": "bad", "csrf_token": other.token()})
        assert r.status_code == 401
    r = other.c.post("/login", data={"username": "admin", "password": "Password123", "csrf_token": other.token()})
    assert r.status_code == 429


def test_csrf_required_for_writes(admin):
    r = admin.c.post("/api/billing/payments", json={"amount": 5, "username": "x"})
    assert r.status_code == 403
    assert "رمز الحماية" in r.get_json()["error"]


def test_security_headers(admin):
    r = admin.get("/")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "script-src 'self'" in r.headers["Content-Security-Policy"]


def test_roles(admin, app):
    ok(admin.post("/api/settings/admins", json={"username": "viewer1", "password": "viewerpass1", "role": "viewer"}), 201)
    v = Client(app)
    make_login(v, "viewer1", "viewerpass1")
    assert v.get("/api/billing/invoices").status_code == 200
    assert v.post("/api/billing/payments", json={"amount": 5, "username": "x"}).status_code == 403
    assert v.get("/api/settings/admins").status_code == 403
    assert v.post("/api/hotspot/users/*1/password").status_code == 403


# ---------------------------------------------------------------------- router
def test_router_not_configured(admin):
    r = admin.get("/api/hotspot/users")
    assert r.status_code == 503
    assert "إعدادات الراوتر" in r.get_json()["error"]
    s = ok(admin.get("/api/status"))
    assert s["router"]["configured"] is False


def test_router_password_encrypted_and_not_exposed(configured):
    row = fetch_one("SELECT password_enc FROM router_settings")
    assert row["password_enc"] and "secret" not in row["password_enc"]
    data = ok(configured.get("/api/settings/router"))["data"]
    assert "password" not in data and data["has_password"] is True
    assert "secret" not in configured.get("/settings").get_data(as_text=True)


def test_test_connection_bad_credentials(admin, fake):
    r = admin.post("/api/router/test-connection", json={
        "host": "127.0.0.1", "port": fake.port, "username": "api", "password": "nope", "timeout": 3})
    assert r.status_code == 502


def test_test_connection_unreachable(admin):
    r = admin.post("/api/router/test-connection", json={
        "host": "127.0.0.1", "port": 1, "username": "api", "password": "x", "timeout": 2})
    assert r.status_code == 503


def test_status_dashboard(configured):
    s = ok(configured.get("/api/status"))
    assert s["router"]["connected"] is True and s["router"]["version"].startswith("6.47")
    st = s["stats"]
    assert (st["users_total"], st["users_online"], st["users_offline"], st["profiles_count"]) == (2, 1, 1, 2)
    assert st["total_bytes"] == 6000 and st["cpu_load"] == 12
    assert s["sources"]["users_total"] == "router" and s["sources"]["revenue"] == "database"
    res = ok(configured.get("/api/router/resources"))["data"]
    assert res["total_memory"] == 134217728


def test_router_down_is_handled(configured, fake):
    fake.stop()
    s = ok(configured.get("/api/status?force=1"))
    assert s["router"]["connected"] is False and s["router"]["error"]
    assert s["stats"]["revenue"] == 0  # database values still served
    assert configured.get("/api/hotspot/active?force=1").status_code == 503


# ------------------------------------------------------------------- profiles
def test_profile_prices(configured):
    r = ok(configured.post("/api/hotspot/profiles/prices", json={"name": "1Mbps", "price": 100, "duration_days": 30}), 201)
    pid = r["data"]["id"]
    dup = configured.post("/api/hotspot/profiles/prices", json={"name": "1Mbps", "price": 5})
    assert dup.status_code == 409
    fake_profile = configured.post("/api/hotspot/profiles/prices", json={"name": "ghost", "price": 5})
    assert fake_profile.status_code == 400
    ok(configured.put(f"/api/hotspot/profiles/prices/{pid}", json={"price": 120, "duration_days": 15, "currency": "egp"}))
    rows = {p["name"]: p for p in ok(configured.get("/api/hotspot/profiles"))["data"]}
    assert rows["1Mbps"]["price"] == 120 and rows["1Mbps"]["currency"] == "EGP" and rows["1Mbps"]["duration_days"] == 15
    assert rows["1Mbps"]["users_count"] == 1 and rows["2Mbps"]["price"] is None
    assert configured.post("/api/hotspot/profiles/prices", json={"name": "2Mbps", "price": -1}).status_code == 400


# ---------------------------------------------------------------------- users
def _price(c, name="1Mbps", price=100, days=30):
    ok(c.post("/api/hotspot/profiles/prices", json={"name": name, "price": price, "duration_days": days}), 201)


def test_users_list_never_contains_passwords(configured):
    users = ok(configured.get("/api/hotspot/users"))["data"]
    by = {u["name"]: u for u in users}
    assert by["alice"]["online"] and by["alice"]["status"] == "active" and by["alice"]["ip"] == "10.5.50.10"
    assert by["bob"]["status"] == "offline" and by["alice"]["download"] == 5000
    assert "alicepw" not in json.dumps(users) and "password" not in by["alice"]


def test_create_user_full_flow(configured, fake):
    _price(configured)
    r = ok(configured.post("/api/hotspot/users", json={
        "username": "carol", "password": "pw1234", "profile": "1Mbps", "customer_name": "كارول", "phone": "0100",
        "mac_address": "aa:bb:cc:dd:ee:ff", "paid_amount": 40}), 201)["data"]
    assert r["invoice"].startswith("INV-") and "end_date" in r
    router_user = fake.state.users[r["id"]]
    assert router_user["name"] == "carol" and router_user["mac-address"] == "AA:BB:CC:DD:EE:FF"
    inv = ok(configured.get("/api/billing/invoices"))["data"][0]
    assert inv["status"] == "partial" and inv["paid"] == 40 and inv["remaining"] == 60
    users = {u["name"]: u for u in ok(configured.get("/api/hotspot/users?force=1"))["data"]}
    assert users["carol"]["customer_name"] == "كارول" and users["carol"]["expiry_date"] == r["end_date"]
    # duplicates and validation
    assert configured.post("/api/hotspot/users", json={"username": "carol", "password": "x", "profile": "1Mbps"}).status_code == 409
    assert configured.post("/api/hotspot/users", json={"username": "bad name!", "password": "x", "profile": "1Mbps"}).status_code == 400
    assert configured.post("/api/hotspot/users", json={"username": "dave", "password": "x", "profile": "nope"}).status_code == 400
    assert configured.post("/api/hotspot/users", json={"username": "dave", "password": "x", "profile": "1Mbps", "paid_amount": 999}).status_code == 400
    assert "dave" not in {u["name"] for u in fake.state.users.values()}


def test_create_user_without_price_requires_opt_out(configured):
    assert configured.post("/api/hotspot/users", json={"username": "eve", "password": "x", "profile": "2Mbps", "subscribe": True}).status_code == 400
    ok(configured.post("/api/hotspot/users", json={"username": "eve", "password": "x", "profile": "2Mbps", "subscribe": False}), 201)


def test_update_disconnect_delete_user(configured, fake):
    ok(configured.put("/api/hotspot/users/*2", json={"password": "newpw", "comment": "hello", "phone": "555"}))
    assert fake.state.users["*2"]["password"] == "newpw" and fake.state.users["*2"]["comment"] == "hello"
    ok(configured.put("/api/hotspot/users/*1", json={"disabled": True}))
    assert fake.state.users["*1"]["disabled"] == "true" and "*A1" not in fake.state.active
    assert configured.put("/api/hotspot/users/*77", json={"comment": "x"}).status_code == 404
    assert configured.put("/api/hotspot/users/abc", json={"comment": "x"}).status_code == 400
    ok(configured.delete("/api/hotspot/users/*2"))
    assert "*2" not in fake.state.users
    assert configured.delete("/api/hotspot/users/*2").status_code == 404


def test_disconnect_user_by_id(configured, fake):
    r = ok(configured.post("/api/hotspot/users/*1/disconnect"))
    assert r["data"]["sessions_removed"] == 1 and not fake.state.active


def test_reveal_password_admin_only_and_logged(configured):
    assert ok(configured.post("/api/hotspot/users/*1/password"))["data"]["password"] == "alicepw"
    assert fetch_one("SELECT 1 AS x FROM activity_logs WHERE action = 'user.reveal_password'")


def test_renew_extends_and_reenables(configured, fake):
    _price(configured)
    ok(configured.post("/api/hotspot/users/*1/renew", json={"paid_amount": 100}))
    sub = fetch_one("SELECT * FROM subscriptions WHERE username = 'alice' AND status = 'active'")
    assert sub["kind"] == "renewal"
    first_end = sub["end_date"]
    ok(configured.post("/api/hotspot/users/*1/renew", json={}))  # early renewal extends from current end
    sub2 = fetch_one("SELECT * FROM subscriptions WHERE username = 'alice' AND status = 'active'")
    assert sub2["start_date"] == first_end
    assert fetch_one("SELECT COUNT(*) AS c FROM subscriptions WHERE status = 'replaced'")["c"] == 1
    assert ok(configured.get("/api/billing/reports"))["data"]["collected_total"] == 100


def test_export_csv_and_xlsx(configured):
    r = configured.get("/api/hotspot/users/export?format=csv")
    text = r.get_data(as_text=True)
    assert text.startswith("﻿") and "alice" in text and "alicepw" not in text
    r = configured.get("/api/hotspot/users/export?format=xlsx")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    assert configured.get("/api/hotspot/users/export?format=pdf").status_code == 400


def test_csv_formula_injection_is_neutralised(configured, fake):
    fake.state.users["*2"]["comment"] = "=HYPERLINK(\"http://x\")"
    text = configured.get("/api/hotspot/users/export?format=csv&force=1").get_data(as_text=True)
    assert "'=HYPERLINK" in text


# ---------------------------------------------------------------------- active
def test_active_sessions(configured, fake):
    rows = ok(configured.get("/api/hotspot/active"))["data"]
    assert rows[0]["user"] == "alice" and rows[0]["login_time"] and rows[0]["total_bytes"] == 6000
    assert configured.delete("/api/hotspot/active/alice").status_code == 400  # must be a router id
    ok(configured.delete("/api/hotspot/active/*A1"))
    assert not fake.state.active
    assert configured.delete("/api/hotspot/active/*A1").status_code == 404


# --------------------------------------------------------------------- billing
def test_invoices_and_payments(admin):
    inv = ok(admin.post("/api/billing/invoices", json={"username": "zed", "profile_name": "", "price": 50}), 201)["data"]
    assert inv["number"].endswith("-0001")
    inv2 = ok(admin.post("/api/billing/invoices", json={"username": "zed", "price": 10}), 201)["data"]
    assert inv2["number"].endswith("-0002")
    ok(admin.post("/api/billing/payments", json={"invoice_id": inv["id"], "amount": 20, "client_ref": "r1"}), 201)
    assert admin.post("/api/billing/payments", json={"invoice_id": inv["id"], "amount": 20, "client_ref": "r1"}).status_code == 409
    assert admin.post("/api/billing/payments", json={"invoice_id": inv["id"], "amount": 31}).status_code == 400
    ok(admin.post("/api/billing/payments", json={"invoice_id": inv["id"], "amount": 30}), 201)
    rows = {i["id"]: i for i in ok(admin.get("/api/billing/invoices"))["data"]}
    assert rows[inv["id"]]["status"] == "paid" and rows[inv2["id"]]["status"] == "unpaid"
    rep = ok(admin.get("/api/billing/reports"))["data"]
    assert rep["collected_total"] == 50 and rep["unpaid_total"] == 10 and rep["unpaid_count"] == 1
    assert rep["daily"][-1]["total"] == 50 and rep["yearly"][-1]["total"] == 50
    assert admin.post("/api/billing/payments", json={"amount": 0, "username": "zed"}).status_code == 400
    assert admin.post("/api/billing/payments", json={"amount": 5}).status_code == 400
    assert ok(admin.post(f"/api/billing/invoices/{inv2['id']}/void"))
    assert admin.post("/api/billing/payments", json={"invoice_id": inv2["id"], "amount": 1}).status_code == 409
    assert admin.post(f"/api/billing/invoices/{inv['id']}/void").status_code == 409
    printed = admin.get(f"/invoices/{inv['id']}/print").get_data(as_text=True)
    assert inv["number"] in printed


def test_unpaid_invoice_is_not_revenue(admin):
    ok(admin.post("/api/billing/invoices", json={"username": "u", "price": 99}), 201)
    assert ok(admin.get("/api/billing/reports"))["data"]["collected_total"] == 0
    assert ok(admin.get("/api/status"))["stats"]["revenue"] == 0


def test_search_escapes_like_wildcards(admin):
    ok(admin.post("/api/billing/invoices", json={"username": "abc", "price": 1}), 201)
    assert len(ok(admin.get("/api/billing/invoices?q=%25"))["data"]) == 0


# ------------------------------------------------------------- expiry sync
def test_expiry_sync_disables_on_router(configured, fake):
    _price(configured, "2Mbps")
    ok(configured.post("/api/hotspot/users/*2/renew", json={}))
    past = fmt(now() - timedelta(days=1))
    with db() as conn:
        conn.execute("UPDATE subscriptions SET end_date = ? WHERE username = 'bob'", (past,))
    # offline user without any subscription must not be treated as expired
    users = {u["name"]: u for u in ok(configured.get("/api/hotspot/users?force=1"))["data"]}
    assert users["bob"]["status"] == "expired"
    r = ok(configured.post("/api/billing/sync"))["data"]
    assert r["expired"] == 1 and r["disabled"] == 1 and r["router_error"] is None
    assert fake.state.users["*2"]["disabled"] == "true"
    # enabling manually while expired is refused; renewing re-enables
    assert configured.put("/api/hotspot/users/*2", json={"disabled": False}).status_code == 400
    ok(configured.post("/api/hotspot/users/*2/renew", json={}))
    assert fake.state.users["*2"]["disabled"] == "false"
    assert ok(configured.post("/api/billing/sync"))["data"]["expired"] == 0


def test_offline_user_is_not_expired(configured):
    users = {u["name"]: u for u in ok(configured.get("/api/hotspot/users"))["data"]}
    assert users["bob"]["status"] == "offline"


def test_near_expiry_status(configured):
    _price(configured, "2Mbps", days=2)
    ok(configured.post("/api/hotspot/users/*2/renew", json={}))
    users = {u["name"]: u for u in ok(configured.get("/api/hotspot/users?force=1"))["data"]}
    assert users["bob"]["status"] == "near_expiry"


# ----------------------------------------------------------------------- logs
def test_router_logs(configured):
    r = ok(configured.get("/api/logs?limit=50"))
    first = r["data"][0]
    assert first["message"].startswith("login failure") and first["severity"] == "error" and first["category"] == "security"
    assert r["meta"]["counts"]["error"] == 1
    cats = {e["category"] for e in r["data"]}
    assert "login" in cats
    assert ok(configured.get("/api/activity"))["data"] is not None


# --------------------------------------------------------------------- backup
def test_backup_and_restore(configured):
    ok(configured.post("/api/billing/invoices", json={"username": "keep", "price": 1}), 201)
    name = ok(configured.post("/api/settings/backups"), 201)["data"]["name"]
    assert name in [b["name"] for b in ok(configured.get("/api/settings/backups"))["data"]]
    ok(configured.post("/api/billing/invoices", json={"username": "later", "price": 2}), 201)
    assert len(fetch_all("SELECT * FROM invoices")) == 2
    r = ok(configured.post("/api/settings/backups/restore", json={"name": name}))
    assert r["data"]["safety_backup"].endswith("-prerestore.db")
    assert [i["username"] for i in fetch_all("SELECT username FROM invoices")] == ["keep"]
    assert configured.get(f"/api/settings/backups/{name}").status_code == 200
    assert configured.get("/api/settings/backups/..%2Fapp.py").status_code in (400, 404)
    assert configured.post("/api/settings/backups/restore", json={"name": "../../etc/passwd"}).status_code == 404


def test_restore_rejects_foreign_files(configured, tmp_path):
    bad = tmp_path / "x.db"
    conn = sqlite3.connect(bad)
    conn.execute("CREATE TABLE foo(a)")
    conn.commit()
    conn.close()
    r = configured.post("/api/settings/backups/restore", data={"file": (io.BytesIO(bad.read_bytes()), "x.db")},
                        content_type="multipart/form-data")
    assert r.status_code == 400
    r = configured.post("/api/settings/backups/restore", data={"file": (io.BytesIO(b"not a database"), "x.db")},
                        content_type="multipart/form-data")
    assert r.status_code == 400


# ------------------------------------------------------------- notifications
def test_notifications_dedupe_and_settings(admin):
    from services import notification_service as ns

    assert ns.notify("cpu_high", "warning", "t", "m", dedupe_key="k", cooldown_minutes=30)
    assert ns.notify("cpu_high", "warning", "t", "m", dedupe_key="k", cooldown_minutes=30) is None
    data = ok(admin.get("/api/notifications"))["data"]
    assert data["unread"] == 1 and len(data["items"]) == 1
    ok(admin.post("/api/notifications/read-all"))
    assert ok(admin.get("/api/notifications"))["data"]["unread"] == 0
    ok(admin.put("/api/notifications/settings", json={"alert_cpu_high": False, "tg_token": "123:ABC", "tg_chat_id": "42",
                                                        "cpu_threshold": 80}))
    pub = ok(admin.get("/api/notifications/settings"))["data"]
    assert pub["alert_cpu_high"] == "0" and pub["tg_has_token"] is True and "123:ABC" not in json.dumps(pub)
    assert fetch_one("SELECT value FROM app_settings WHERE key = 'tg_token_enc'")["value"] != "123:ABC"
    assert ns.notify("cpu_high", "warning", "t", "m") is None  # disabled alert
    assert admin.put("/api/notifications/settings", json={"cpu_threshold": 500}).status_code == 400


def test_monitor_tick_raises_alerts(configured, fake):
    from services import notification_service as ns

    fake.state.cpu = 99
    ns.monitor_tick()
    kinds = {n["kind"] for n in fetch_all("SELECT kind FROM notifications")}
    assert "cpu_high" in kinds
    fake.stop()
    from services import mikrotik_service

    mikrotik_service.invalidate()
    ns.monitor_tick()
    assert "router_down" in {n["kind"] for n in fetch_all("SELECT kind FROM notifications")}


# ------------------------------------------------------------------------- AI
def test_ai_requires_key(configured):
    r = configured.get("/api/ai/analyze")
    assert r.status_code == 400 and "OPENAI_API_KEY" in r.get_json()["error"]


def test_ai_payload_has_no_secrets(configured, monkeypatch):
    from config import Config
    from services import ai_service

    sent = {}

    class Resp:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": "تقرير تجريبي"}}]}

    def fake_post(url, headers=None, json=None, timeout=None):
        sent["body"] = json
        sent["headers"] = headers
        return Resp()

    monkeypatch.setattr(Config, "OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(ai_service.requests, "post", fake_post)
    r = ok(configured.get("/api/ai/analyze"))["data"]
    assert r["report"] == "تقرير تجريبي"
    payload = json.dumps(sent["body"], ensure_ascii=False)
    for secret in ("alicepw", "bobpw", "secret", "AA:BB:CC:00:00:01", "10.5.50.10", "sk-test"):
        assert secret not in payload
    assert "[ip]" in payload  # log samples are masked
    assert sent["headers"]["Authorization"] == "Bearer sk-test"
    assert fetch_one("SELECT COUNT(*) AS c FROM ai_reports")["c"] == 1


# ---------------------------------------------------------------- admin users
def test_admin_user_management_guards(admin):
    me = fetch_one("SELECT id FROM admin_users")["id"]
    assert admin.delete(f"/api/settings/admins/{me}").status_code == 409
    assert admin.put(f"/api/settings/admins/{me}", json={"role": "viewer"}).status_code == 409
    assert admin.post("/api/settings/admins", json={"username": "x", "password": "short", "role": "viewer"}).status_code == 400
    ok(admin.post("/api/settings/admins", json={"username": "op", "password": "operator123", "role": "operator"}), 201)
    assert admin.post("/api/settings/admins", json={"username": "op", "password": "operator123", "role": "operator"}).status_code == 409


def test_password_change(admin, app):
    assert admin.post("/api/account/password", json={"current": "wrong", "new": "Another1234"}).status_code == 403
    ok(admin.post("/api/account/password", json={"current": "Password123", "new": "Another1234"}))
    c = Client(app)
    r = c.c.post("/login", data={"username": "admin", "password": "Another1234", "csrf_token": c.token()})
    assert r.status_code == 302


def test_pages_render(configured):
    for path in ("/", "/users", "/profiles", "/active", "/billing", "/invoices", "/logs", "/settings", "/ai", "/profile"):
        r = configured.get(path)
        assert r.status_code == 200, path
        html = r.get_data(as_text=True)
        assert 'dir="rtl"' in html and 'lang="ar"' in html



def test_profile_avatar_upload_and_delete(admin):
    import io
    png = b"\x89PNG\r\n\x1a\n" + b"fake-image-data"
    r = admin.post("/api/account/profile/avatar", data={"avatar": (io.BytesIO(png), "avatar.png")},
                   content_type="multipart/form-data")
    assert r.status_code == 200, r.get_json()
    profile = ok(admin.get("/api/account/profile"))["data"]
    assert profile["avatar_url"].startswith("/static/uploads/avatars/user-")
    assert admin.delete("/api/account/profile/avatar").status_code == 200
    assert ok(admin.get("/api/account/profile"))["data"]["avatar_url"] == ""


def test_server_status_endpoint(admin):
    data = ok(admin.get("/api/server/status"))["data"]
    assert data["python"] and data["os"] and data["disk_total"] > 0
    assert data["process_uptime_seconds"] >= 0


def test_ai_key_settings_are_encrypted_and_testable(admin, monkeypatch):
    from services import ai_service
    from models import fetch_one
    from security import decrypt

    sent = {}
    class Resp:
        status_code = 200
        def json(self):
            return {"choices": [{"message": {"content": "OK"}}]}
    def fake_post(url, headers=None, json=None, timeout=None):
        sent["authorization"] = headers["Authorization"]
        return Resp()
    monkeypatch.setattr(ai_service.requests, "post", fake_post)
    secret = "sk-test-secret-key-123456"
    ok(admin.put("/api/settings/ai", json={"api_key": secret, "model": "gpt-4o-mini"}))
    stored = fetch_one("SELECT value FROM app_settings WHERE key = 'ai_api_key_enc'")["value"]
    assert stored != secret and decrypt(stored) == secret
    tested = ok(admin.post("/api/settings/ai/test", json={}))["data"]
    assert tested["valid"] is True and sent["authorization"] == "Bearer " + secret
    public = ok(admin.get("/api/settings/ai"))["data"]
    assert public["configured"] is True and secret not in json.dumps(public)


def test_database_status_endpoint_without_connection(admin):
    response = admin.get("/api/database/status")
    assert response.status_code == 200
    data = ok(response)["data"]
    assert data["provider"] == "Supabase"
    assert data["configured"] is False
    assert data["connected"] is False
