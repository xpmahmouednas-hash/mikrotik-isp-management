"""AI network analysis (read-only). Calls OpenAI from the backend only.

Only an aggregated, anonymised summary is sent: no passwords, no router
credentials, no MAC addresses and no IP addresses.
"""
import json
import logging
import re

import requests

from config import Config
from models import db, fetch_all, get_setting
from router_api import RouterOSError
from services import mikrotik_service
from utils import ApiError, fmt, now
from security import decrypt

log = logging.getLogger(__name__)

_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_MAC = re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b")

SYSTEM_PROMPT = (
    "أنت مهندس شبكات خبير بأجهزة MikroTik. ستستلم ملخصاً مجمّعاً بصيغة JSON عن شبكة هوت سبوت. "
    "مهمتك القراءة والتحليل فقط، ولا تقترح أوامر تنفذ تلقائياً. اكتب تقريراً باللغة العربية بالأقسام التالية بالترتيب: "
    "1) تقييم الحالة العامة للشبكة 2) المشاكل المكتشفة 3) تحليل استهلاك الإنترنت 4) المستخدمون مرتفعو الاستهلاك "
    "5) المشاكل الأمنية المحتملة 6) التوصيات الفنية 7) اقتراحات تحسين الأداء. "
    "اعتمد فقط على البيانات المرسلة ولا تخترع أرقاماً، وإذا كانت بيانات قسم ما غير كافية فاذكر ذلك بوضوح."
)


def mask(text):
    return _MAC.sub("[mac]", _IP.sub("[ip]", text))[:200]


def collect_summary():
    """Gather the data to analyse. Router problems are reported, not hidden."""
    summary = {"router_connected": True}
    try:
        res = mikrotik_service.resources(force=True)
        summary.update(
            routeros_version=res["version"], board=res["board"], uptime=res["uptime"],
            cpu_load_pct=res["cpu_load"], total_memory_mb=round(res["total_memory"] / 1048576),
            free_memory_mb=round(res["free_memory"] / 1048576), free_memory_pct=res["free_memory_pct"],
        )
        users = mikrotik_service.list_users(force=True)
        active = mikrotik_service.list_active(force=True)
        summary["users_total"] = len(users)
        summary["users_online"] = len(active)
        summary["users_disabled"] = sum(1 for u in users if u["disabled"])
        summary["total_data_gb"] = round(sum(u["total_bytes"] for u in users) / 1073741824, 2)
        top = sorted(users, key=lambda u: u["total_bytes"], reverse=True)[:5]
        summary["top_consumers"] = [
            {"user": u["name"], "profile": u["profile"], "total_gb": round(u["total_bytes"] / 1073741824, 2)}
            for u in top if u["total_bytes"] > 0
        ]
        try:
            logs = mikrotik_service.get_logs(100)
            problems = [e for e in logs if e["severity"] in ("error", "critical", "warning")]
            summary["log_entries_checked"] = len(logs)
            summary["log_errors"] = sum(1 for e in problems if e["severity"] in ("error", "critical"))
            summary["log_warnings"] = sum(1 for e in problems if e["severity"] == "warning")
            summary["log_samples"] = sorted({mask(e["message"]) for e in problems})[:10]
        except RouterOSError:
            summary["logs_unavailable"] = True
    except RouterOSError as exc:
        summary["router_connected"] = False
        summary["router_error"] = mask(str(exc))
    return summary


def analyze(created_by=""):
    api_key = decrypt(get_setting("ai_api_key_enc", "")) or Config.OPENAI_API_KEY
    if not api_key:
        raise ApiError("مفتاح الذكاء الاصطناعي غير مضبوط. أضفه من الإعدادات أو اضبط OPENAI_API_KEY في ملف البيئة.", 400)
    model = get_setting("ai_model", "") or Config.OPENAI_MODEL
    summary = collect_summary()
    payload = {
        "model": model,
        "temperature": 0.3,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(summary, ensure_ascii=False)},
        ],
    }
    try:
        resp = requests.post(
            f"{Config.OPENAI_BASE_URL.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"}, json=payload, timeout=60,
        )
    except requests.RequestException as exc:
        raise ApiError(f"تعذر الوصول إلى خدمة OpenAI: {type(exc).__name__}", 502)
    if resp.status_code == 401:
        raise ApiError("مفتاح OpenAI مرفوض، تحقق من OPENAI_API_KEY", 502)
    if resp.status_code == 429:
        raise ApiError("تجاوزت حد الطلبات أو الرصيد في OpenAI", 502)
    if resp.status_code != 200:
        raise ApiError(f"أعادت خدمة OpenAI خطأ (HTTP {resp.status_code})", 502)
    try:
        text = resp.json()["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, ValueError):
        raise ApiError("ردّ غير متوقع من خدمة OpenAI", 502)
    with db() as conn:
        rid = conn.execute(
            "INSERT INTO ai_reports(summary_json, report_text, model, created_by, created_at) VALUES (?, ?, ?, ?, ?)",
            (json.dumps(summary, ensure_ascii=False), text, model, created_by, fmt(now())),
        ).lastrowid
    return {"id": rid, "report": text, "model": model, "created_at": fmt(now()), "summary": summary}


def list_reports(limit=20):
    return fetch_all("SELECT id, model, created_by, created_at, report_text FROM ai_reports ORDER BY id DESC LIMIT ?", (limit,))



def test_key(api_key, model=None):
    """Validate a user-supplied API key with a minimal backend-only request."""
    if not api_key or len(api_key.strip()) < 12:
        raise ApiError("أدخل مفتاح API صالحاً للاختبار")
    selected_model = (model or Config.OPENAI_MODEL).strip()
    payload = {"model": selected_model, "max_tokens": 8,
               "messages": [{"role": "user", "content": "Reply with OK"}]}
    try:
        resp = requests.post(
            f"{Config.OPENAI_BASE_URL.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {api_key.strip()}"},
            json=payload, timeout=25,
        )
    except requests.RequestException as exc:
        raise ApiError(f"تعذر الوصول إلى مزود الذكاء الاصطناعي: {type(exc).__name__}", 502)
    if resp.status_code == 401:
        raise ApiError("المفتاح مرفوض (HTTP 401). راجع المفتاح.", 400)
    if resp.status_code == 429:
        raise ApiError("المزود رفض الطلب بسبب حد الاستخدام أو الرصيد (HTTP 429).", 429)
    if resp.status_code != 200:
        raise ApiError(f"فشل اختبار المفتاح: HTTP {resp.status_code}", 502)
    try:
        answer = resp.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError, ValueError):
        raise ApiError("استجابة غير متوقعة من مزود الذكاء الاصطناعي", 502)
    return {"valid": True, "model": selected_model, "response_received": bool(answer)}
