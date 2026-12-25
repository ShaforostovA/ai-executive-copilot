from datetime import UTC, datetime, timedelta, timezone, tzinfo
from enum import StrEnum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from copilot_api.services.work_time import ZONES


class NotificationCategory(StrEnum):
    URGENT_EMAIL = "URGENT_EMAIL"
    IMPORTANT_EVENT = "IMPORTANT_EVENT"
    DEADLINE = "DEADLINE"
    EMAIL_DEADLINE = "EMAIL_DEADLINE"
    IMPORTANT_MEETING = "IMPORTANT_MEETING"
    MEETING = "MEETING"
    MEETING_READY = "MEETING_READY"
    SCHEDULE_CONFLICT = "SCHEDULE_CONFLICT"
    MORNING_DIGEST = "MORNING_DIGEST"
    EVENING_SUMMARY = "EVENING_SUMMARY"
    INTEGRATION_ERROR = "INTEGRATION_ERROR"
    TEST = "TEST"


class DeliveryStatus(StrEnum):
    PENDING = "PENDING"
    DEFERRED = "DEFERRED"
    SENDING = "SENDING"
    RETRY = "RETRY"
    SENT = "SENT"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    SKIPPED = "SKIPPED"


class ContentMode(StrEnum):
    """How much information a Telegram message may contain.

    Full email bodies are never sent, in any mode.
    """

    MINIMAL = "MINIMAL"
    STANDARD = "STANDARD"
    EXTENDED = "EXTENDED"


class DeliveryError(StrEnum):
    RATE_LIMITED = "rate_limited"
    NETWORK = "network"
    TELEGRAM_UNAVAILABLE = "telegram_unavailable"
    FORBIDDEN = "forbidden"
    BAD_REQUEST = "bad_request"
    NOT_LINKED = "not_linked"
    DISABLED_BY_SETTINGS = "disabled_by_settings"
    SOURCE_CHANGED = "source_changed"
    SOURCE_UNAVAILABLE = "source_unavailable"
    EXPIRED = "expired"
    UNKNOWN = "unknown"


URGENT_SCORE = 80
CALENDAR_CATEGORIES = frozenset(
    {
        NotificationCategory.IMPORTANT_MEETING,
        NotificationCategory.MEETING,
        NotificationCategory.SCHEDULE_CONFLICT,
        NotificationCategory.DEADLINE,
    }
)
EMAIL_SOURCE_TYPES = frozenset({"yandex_email", "email", "synthetic"})

# Russian time zones have had fixed offsets since 2014. The table is a fallback for platforms
# without an IANA database (Windows without the `tzdata` package).
CITIES: dict[str, tuple[str, int]] = {
    "Europe/Kaliningrad": ("Калининград", 2),
    "Europe/Moscow": ("Москва", 3),
    "Europe/Samara": ("Самара", 4),
    "Asia/Yekaterinburg": ("Екатеринбург", 5),
    "Asia/Omsk": ("Омск", 6),
    "Asia/Novosibirsk": ("Новосибирск", 7),
    "Asia/Krasnoyarsk": ("Красноярск", 7),
    "Asia/Irkutsk": ("Иркутск", 8),
    "Asia/Yakutsk": ("Якутск", 9),
    "Asia/Vladivostok": ("Владивосток", 10),
    "Asia/Magadan": ("Магадан", 11),
    "Asia/Kamchatka": ("Петропавловск-Камчатский", 12),
    "UTC": ("UTC", 0),
}
DEFAULT_TIMEZONE = "Europe/Moscow"


TIMEZONES = sorted(ZONES)


def timezone_label(name: str) -> str:
    city = CITIES[name][0] if name in CITIES else name.split("/")[-1].replace("_", " ")
    offset = datetime.now(ZoneInfo(name)).strftime("%z")
    return f"{city} (UTC{offset[:3]}:{offset[3:]})"


def resolve_timezone(name: str) -> tzinfo:
    if name not in ZONES:
        raise ValueError("Unsupported timezone")
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        if name not in CITIES:
            raise
        return timezone(timedelta(hours=CITIES[name][1]), name)


def local_now(name: str, now: datetime | None = None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(resolve_timezone(name))
