"""Alerts: Telegram bot, SMTP email, in-app notifications and the background monitor."""
import logging
import smtplib
import ssl
import threading
import time
from datetime import timedelta
from email.message import EmailMessage

import requests

from config import Config
from models import db, fetch_all, fetch_one, get_settings, set_settings
from router_api import RouterOSError
from security import decrypt, encrypt
from services import billing_service, mikrotik_service
from utils import ApiError, clean_int, clean_text, fmt, now

log = logging.getLogger(__name__)

ALERT_KINDS = {
    "router_down": "انقطاع اتصال الراوتر",
    "cpu_high": "ارتفاع استهلاك المعالج",
    "mem_low": "انخفاض الذاكرة الحرة",
    "max_active": "تجاوز الحد الأقصى للمتصلين",
    "sub_expired": "انتهاء اشتراك",
    "sub_near": "اقتراب انتهاء اشتراك",
    "log_errors": "أخطاء متكررة في السجلات",
}

DEFAULTS = {
    "tg_enabled": "0", "tg_token_enc": "", "tg_chat_id": "",
    "smtp_enabled": "0", "smtp_host": "", "smtp_port": "587", "smtp_user": "", "smtp_pass_enc": "",
    "smtp_from": "", "smtp_to": "", "smtp_security": "starttls",
    "cpu_threshold": "90", "mem_free_pct": "10", "max_active": "0",
    "near_expiry_days": "3", "log_error_threshold": "10", "currency": "EGP", "ai_model": "",
    **{f"alert_{k}": "1" for k in ALERT_KINDS},
}


def load_settings():
    return get_settings(DEFAULTS)


def public_settings():
    s = load_settings()
    out = {k: v for k, v in s.items() if not k.endswith("_enc")}
    out["tg_has_token"] = bool(s["tg_token_enc"])
    out["smtp_has_password"] = bool(s["smtp_pass_enc"])
    out["ai_key_configured"] = bool(Config.OPENAI_API_KEY)
    out["ai_model"] = s["ai_model"] or Config.OPENAI_MODEL
    out["alert_kinds"] = ALERT_KINDS
    return out


def save_settings(data):
    values = {}
    for key in ("tg_enabled", "smtp_enabled"):
        if key in data:
            values[key] = "1" if data[key] else "0"
    for kind in ALERT_KINDS:
        key = f"alert_{kind}"
        if key in data:
            values[key] = "1" if data[key] else "0"
    if "tg_chat_id" in data:
        values["tg_chat_id"] = clean_text(data["tg_chat_id"], "معرّف المحادثة", 64)
    if str(data.get("tg_token") or "").strip():
        values["tg_token_enc"] = encrypt(clean_text(data["tg_token"], "رمز البوت", 200))
    for key, label in (("smtp_host", "خادم SMTP"), ("smtp_user", "مستخدم SMTP"),
                       ("smtp_from", "بريد المرسل"), ("smtp_to", "بريد المستلم")):
        if key in data:
            values[key] = clean_text(data[key], label, 200)
    if "smtp_port" in data:
        values["smtp_port"] = str(clean_int(data["smtp_port"], "منفذ SMTP", 1, 65535, default=587))
    if data.get("smtp_security") in ("starttls", "ssl", "none"):
        values["smtp_security"] = data["smtp_security"]
    if str(data.get("smtp_password") or "").strip():
        values["smtp_pass_enc"] = encrypt(clean_text(data["smtp_password"], "كلمة مرور SMTP", 200))
    for key, label, lo, hi in (
        ("cpu_threshold", "حد المعالج", 1, 100), ("mem_free_pct", "حد الذاكرة الحرة %", 1, 90),
        ("max_active", "الحد الأقصى للمتصلين", 0, 100000), ("near_expiry_days", "أيام التنبيه قبل الانتهاء", 1, 60),
        ("log_error_threshold", "حد أخطاء السجلات", 1, 100),
    ):
        if key in data:
            values[key] = str(clean_int(data[key], label, lo, hi))
    if "currency" in data:
        values["currency"] = clean_text(data["currency"], "العملة", 8, required=True).upper()
    if "ai_model" in data:
        values["ai_model"] = clean_text(data["ai_model"], "نموذج الذكاء الاصطناعي", 64)
    set_settings(values)


# -------------------------------------------------------------------- senders
def send_telegram(text, settings=None):
    s = settings or load_settings()
    token = decrypt(s["tg_token_enc"])
    if not token or not s["tg_chat_id"]:
        raise ApiError("إعدادات تيليجرام غير مكتملة (الرمز أو معرّف المحادثة)", 400)
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": s["tg_chat_id"], "text": text}, timeout=10,
        )
    except requests.RequestException as exc:
        raise ApiError(f"تعذر الوصول إلى تيليجرام: {type(exc).__name__}", 502)
    if resp.status_code != 200:
        raise ApiError(f"رفض تيليجرام الرسالة (HTTP {resp.status_code})", 502)


def send_email(subject, body, settings=None):
    s = settings or load_settings()
    if not s["smtp_host"] or not s["smtp_to"] or not s["smtp_from"]:
        raise ApiError("إعدادات البريد غير مكتملة (الخادم والمرسل والمستلم)", 400)
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = s["smtp_from"]
    msg["To"] = s["smtp_to"]
    msg.set_content(body)
    port = int(s["smtp_port"])
    try:
        if s["smtp_security"] == "ssl":
            server = smtplib.SMTP_SSL(s["smtp_host"], port, timeout=15, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(s["smtp_host"], port, timeout=15)
        with server:
            if s["smtp_security"] == "starttls":
                server.starttls(context=ssl.create_default_context())
            if s["smtp_user"]:
                server.login(s["smtp_user"], decrypt(s["smtp_pass_enc"]))
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise ApiError(f"فشل إرسال البريد: {type(exc).__name__}", 502)


def send_test():
    s = load_settings()
    results = {}
    for channel, enabled, fn in (
        ("telegram", s["tg_enabled"] == "1", lambda: send_telegram("رسالة اختبار من لوحة إدارة الهوت سبوت", s)),
        ("email", s["smtp_enabled"] == "1", lambda: send_email("اختبار التنبيهات", "رسالة اختبار من لوحة إدارة الهوت سبوت", s)),
    ):
        if not enabled:
            results[channel] = "معطّل"
            continue
        try:
            fn()
            results[channel] = "تم الإرسال"
        except ApiError as exc:
            results[channel] = f"فشل: {exc.message}"
    return results


# --------------------------------------------------------------------- notify
def notify(kind, level, title, message, dedupe_key=None, cooldown_minutes=30, force=False):
    """Store an in-app notification and push it to enabled channels. Never raises."""
    try:
        s = load_settings()
        if not force and kind in ALERT_KINDS and s.get(f"alert_{kind}") != "1":
            return None
        if dedupe_key:
            since = fmt(now() - timedelta(minutes=cooldown_minutes))
            if fetch_one("SELECT 1 AS x FROM notifications WHERE dedupe_key = ? AND created_at >= ?", (dedupe_key, since)):
                return None
        with db() as conn:
            nid = conn.execute(
                "INSERT INTO notifications(kind, level, title, message, dedupe_key, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (kind, level, title, message, dedupe_key, fmt(now())),
            ).lastrowid
        text = f"{title}\n{message}"
        sent_tg = sent_mail = 0
        if s["tg_enabled"] == "1":
            try:
                send_telegram(text, s)
                sent_tg = 1
            except ApiError as exc:
                log.warning("Telegram alert failed: %s", exc.message)
        if s["smtp_enabled"] == "1":
            try:
                send_email(title, message, s)
                sent_mail = 1
            except ApiError as exc:
                log.warning("Email alert failed: %s", exc.message)
        if sent_tg or sent_mail:
            with db() as conn:
                conn.execute("UPDATE notifications SET sent_telegram=?, sent_email=? WHERE id=?", (sent_tg, sent_mail, nid))
        return nid
    except Exception:  # noqa: BLE001
        log.exception("notify() failed")
        return None


def list_notifications(limit=50):
    items = fetch_all("SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,))
    unread = fetch_one("SELECT COUNT(*) AS c FROM notifications WHERE is_read = 0")["c"]
    return {"items": items, "unread": unread}


def mark_all_read():
    with db() as conn:
        conn.execute("UPDATE notifications SET is_read = 1 WHERE is_read = 0")


# -------------------------------------------------------------------- monitor
def check_router_health(s):
    try:
        res = mikrotik_service.resources(force=True)
    except RouterOSError as exc:
        notify("router_down", "critical", "انقطاع اتصال الراوتر",
               f"تعذر الاتصال بالراوتر: {exc}", dedupe_key="router_down", cooldown_minutes=30)
        return
    if res["cpu_load"] >= int(s["cpu_threshold"]):
        notify("cpu_high", "warning", "ارتفاع استهلاك المعالج",
               f"حمل المعالج {res['cpu_load']}% (الحد {s['cpu_threshold']}%)", "cpu_high", 30)
    pct = res.get("free_memory_pct")
    if pct is not None and pct <= float(s["mem_free_pct"]):
        notify("mem_low", "warning", "انخفاض الذاكرة الحرة",
               f"الذاكرة الحرة {pct}% فقط (الحد {s['mem_free_pct']}%)", "mem_low", 30)
    max_active = int(s["max_active"])
    if max_active > 0:
        count = len(mikrotik_service.list_active(force=True))
        if count > max_active:
            notify("max_active", "warning", "تجاوز الحد الأقصى للمتصلين",
                   f"عدد المتصلين الآن {count} (الحد {max_active})", "max_active", 30)
    try:
        logs = mikrotik_service.get_logs(100)
        errors = sum(1 for e in logs if e["severity"] in ("error", "critical"))
        if errors >= int(s["log_error_threshold"]):
            notify("log_errors", "warning", "أخطاء متكررة في السجلات",
                   f"{errors} خطأ ضمن آخر {len(logs)} سجل", "log_errors", 60)
    except RouterOSError:
        pass


def monitor_tick():
    s = load_settings()
    if mikrotik_service.is_configured():
        try:
            check_router_health(s)
        except Exception:  # noqa: BLE001
            log.exception("Router health check failed")
    try:
        result = billing_service.sync_expiry()
        for sub in result["expired"]:
            notify("sub_expired", "info", "انتهاء اشتراك",
                   f"انتهى اشتراك المستخدم {sub['username']} (الباقة {sub['profile_name']})",
                   dedupe_key=f"expired:{sub['username']}:{sub['end_date']}", cooldown_minutes=60 * 24 * 30)
        for sub in billing_service.near_expiry_list():
            notify("sub_near", "warning", "اقتراب انتهاء اشتراك",
                   f"سينتهي اشتراك {sub['username']} بتاريخ {sub['end_date']}",
                   dedupe_key=f"near:{sub['username']}:{sub['end_date']}", cooldown_minutes=60 * 24 * 30)
    except Exception:  # noqa: BLE001
        log.exception("Subscription sync failed")


_thread = None


def start_background():
    """Start the daemon monitor thread once."""
    global _thread
    if _thread is not None or Config.DISABLE_BACKGROUND:
        return

    def loop():
        time.sleep(5)
        while True:
            try:
                monitor_tick()
            except Exception:  # noqa: BLE001
                log.exception("Monitor tick crashed")
            time.sleep(max(Config.MONITOR_INTERVAL, 15))

    _thread = threading.Thread(target=loop, name="hotspot-monitor", daemon=True)
    _thread.start()
