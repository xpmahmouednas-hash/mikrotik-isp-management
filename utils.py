"""Small helpers: validation, time formatting, RouterOS value parsing."""
import math
import re
from datetime import datetime

from flask import request

DT_FORMAT = "%Y-%m-%d %H:%M:%S"
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
USERNAME_RE = re.compile(r"^[\w.\-@:]{1,64}$")
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
ROUTER_ID_RE = re.compile(r"^\*[0-9A-Fa-f]{1,12}$")


class ApiError(Exception):
    """Error that is returned to the client as JSON with an Arabic message."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("البيانات المرسلة غير صالحة (JSON مطلوب)")
    return data


def clean_text(value, label, max_len=200, required=False):
    if value is None:
        value = ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ApiError(f"قيمة غير صالحة في الحقل: {label}")
    value = str(value).strip()
    if required and not value:
        raise ApiError(f"الحقل مطلوب: {label}")
    if len(value) > max_len:
        raise ApiError(f"الحقل {label} أطول من الحد المسموح ({max_len} حرفاً)")
    if _CTRL.search(value):
        raise ApiError(f"الحقل {label} يحتوي على أحرف غير مسموحة")
    return value


def clean_username(value):
    value = clean_text(value, "اسم المستخدم", 64, required=True)
    if not USERNAME_RE.match(value):
        raise ApiError("اسم المستخدم يجب أن يتكون من حروف وأرقام والرموز . _ - @ : فقط (حتى 64 حرفاً)")
    return value


def clean_password(value, label="كلمة المرور", required=True):
    value = clean_text(value, label, 64, required=required)
    if value and " " in value:
        raise ApiError(f"{label} لا يجب أن تحتوي على مسافات")
    return value


def clean_mac(value):
    value = clean_text(value, "عنوان MAC", 17)
    if not value:
        return ""
    if not MAC_RE.match(value):
        raise ApiError("عنوان MAC غير صالح، الصيغة الصحيحة AA:BB:CC:DD:EE:FF")
    return value.upper()


def clean_number(value, label, minimum=None, maximum=None, default=None):
    if value is None or value == "":
        if default is not None:
            return default
        raise ApiError(f"الحقل مطلوب: {label}")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ApiError(f"قيمة غير صالحة في الحقل: {label}")
    if math.isnan(number) or math.isinf(number):
        raise ApiError(f"قيمة غير صالحة في الحقل: {label}")
    if minimum is not None and number < minimum:
        raise ApiError(f"قيمة الحقل {label} يجب ألا تقل عن {minimum}")
    if maximum is not None and number > maximum:
        raise ApiError(f"قيمة الحقل {label} يجب ألا تزيد عن {maximum}")
    return number


def clean_int(value, label, minimum=None, maximum=None, default=None):
    number = clean_number(value, label, minimum, maximum, default)
    return int(number)


def clean_router_id(value):
    if not isinstance(value, str) or not ROUTER_ID_RE.match(value):
        raise ApiError("معرّف الراوتر غير صالح")
    return value


def now():
    return datetime.now().replace(microsecond=0)


def fmt(dt):
    return dt.strftime(DT_FORMAT)


def parse_dt(text):
    if not text:
        return None
    for pattern in (DT_FORMAT, "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip(), pattern)
        except ValueError:
            continue
    raise ApiError("صيغة التاريخ غير صالحة، استخدم YYYY-MM-DD")


_UPTIME_PART = re.compile(r"(\d+)([wdhms])")
_UPTIME_SECONDS = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}


def parse_router_uptime(text):
    """Convert RouterOS durations such as '1w2d3h4m5s' to seconds."""
    if not text:
        return 0
    return sum(int(n) * _UPTIME_SECONDS[u] for n, u in _UPTIME_PART.findall(str(text)))


def to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def escape_like(text):
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
