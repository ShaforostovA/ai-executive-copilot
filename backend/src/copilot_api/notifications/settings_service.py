from datetime import UTC, datetime, time, timedelta
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.database.models import User
from copilot_api.notifications.categories import (
    DEFAULT_TIMEZONE,
    TIMEZONES,
    ContentMode,
    NotificationCategory,
    local_now,
)
from copilot_api.telegram.models import NotificationSettingsRecord

_TIME_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"


def parse_hhmm(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def format_hhmm(value: time) -> str:
    return f"{value.hour:02d}:{value.minute:02d}"


class NotificationSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    urgent_enabled: bool = True
    email_enabled: bool = True
    meetings_enabled: bool = True
    deadlines_enabled: bool = True
    integration_errors_enabled: bool = True
    morning_digest_enabled: bool = False
    morning_digest_time: str = Field(default="08:30", pattern=_TIME_PATTERN)
    evening_summary_enabled: bool = False
    evening_summary_time: str = Field(default="19:00", pattern=_TIME_PATTERN)
    timezone: str = DEFAULT_TIMEZONE
    quiet_hours_enabled: bool = False
    quiet_start: str = Field(default="22:00", pattern=_TIME_PATTERN)
    quiet_end: str = Field(default="08:00", pattern=_TIME_PATTERN)
    min_score: int = Field(default=60, ge=0, le=100)
    meeting_lead_minutes: int = Field(default=15, ge=5, le=240)
    content_mode: Literal["MINIMAL", "STANDARD", "EXTENDED"] = ContentMode.MINIMAL.value

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        if value not in TIMEZONES:
            raise ValueError("Unsupported timezone.")
        return value

    @model_validator(mode="after")
    def quiet_window_not_empty(self) -> "NotificationSettingsUpdate":
        if self.quiet_hours_enabled and self.quiet_start == self.quiet_end:
            raise ValueError("Quiet hours start and end must differ.")
        return self


class NotificationSettings(NotificationSettingsUpdate):
    muted_until: AwareDatetime | None = None


class MuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    duration_minutes: int = Field(ge=1, le=10080)


DEFAULT_SETTINGS = NotificationSettings()


def to_model(record: NotificationSettingsRecord | None) -> NotificationSettings:
    if record is None:
        return DEFAULT_SETTINGS.model_copy()
    return NotificationSettings(
        urgent_enabled=record.urgent_enabled,
        email_enabled=record.email_enabled,
        meetings_enabled=record.meetings_enabled,
        deadlines_enabled=record.deadlines_enabled,
        integration_errors_enabled=record.integration_errors_enabled,
        morning_digest_enabled=record.morning_digest_enabled,
        morning_digest_time=format_hhmm(record.morning_digest_time),
        evening_summary_enabled=record.evening_summary_enabled,
        evening_summary_time=format_hhmm(record.evening_summary_time),
        timezone=record.timezone if record.timezone in TIMEZONES else DEFAULT_TIMEZONE,
        quiet_hours_enabled=record.quiet_hours_enabled,
        quiet_start=format_hhmm(record.quiet_start),
        quiet_end=format_hhmm(record.quiet_end),
        min_score=record.min_score,
        meeting_lead_minutes=record.meeting_lead_minutes,
        content_mode=record.content_mode
        if record.content_mode in ContentMode.__members__
        else ContentMode.MINIMAL.value,
        muted_until=record.muted_until,
    )


def _columns(update: NotificationSettingsUpdate) -> dict[str, object]:
    values = update.model_dump()
    for key in ("morning_digest_time", "evening_summary_time", "quiet_start", "quiet_end"):
        values[key] = parse_hhmm(values[key])
    return values


class NotificationSettingsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, organization_id: UUID, owner_id: UUID) -> NotificationSettings:
        record = await self.session.get(NotificationSettingsRecord, (organization_id, owner_id))
        if record is None:
            owner = await self.session.get(User, owner_id)
            if owner and owner.organization_id == organization_id:
                return NotificationSettings(
                    timezone=owner.preferences.get("timezone", DEFAULT_TIMEZONE)
                )
        return to_model(record)

    async def save(
        self,
        organization_id: UUID,
        owner_id: UUID,
        update: NotificationSettingsUpdate,
    ) -> NotificationSettings:
        now = datetime.now(UTC)
        values = _columns(update)
        await self.session.execute(
            insert(NotificationSettingsRecord)
            .values(organization_id=organization_id, owner_id=owner_id, updated_at=now, **values)
            .on_conflict_do_update(
                index_elements=["organization_id", "owner_id"],
                set_={**values, "updated_at": now},
            )
        )
        await self.session.commit()
        return await self._reload(organization_id, owner_id)

    async def set_mute(
        self,
        organization_id: UUID,
        owner_id: UUID,
        until: datetime | None,
    ) -> NotificationSettings:
        now = datetime.now(UTC)
        profile = await self.get(organization_id, owner_id)
        defaults = _columns(NotificationSettingsUpdate(timezone=profile.timezone))
        await self.session.execute(
            insert(NotificationSettingsRecord)
            .values(
                organization_id=organization_id,
                owner_id=owner_id,
                muted_until=until,
                updated_at=now,
                **defaults,
            )
            .on_conflict_do_update(
                index_elements=["organization_id", "owner_id"],
                set_={"muted_until": until, "updated_at": now},
            )
        )
        await self.session.commit()
        return await self._reload(organization_id, owner_id)

    async def mute_for(
        self,
        organization_id: UUID,
        owner_id: UUID,
        minutes: int,
    ) -> NotificationSettings:
        return await self.set_mute(
            organization_id, owner_id, datetime.now(UTC) + timedelta(minutes=minutes)
        )

    async def _reload(self, organization_id: UUID, owner_id: UUID) -> NotificationSettings:
        record = await self.session.get(
            NotificationSettingsRecord, (organization_id, owner_id), populate_existing=True
        )
        return to_model(record)


# --- delivery policy -------------------------------------------------------------------------


def quiet_window_end(settings: NotificationSettings, now: datetime) -> datetime | None:
    """End of the current quiet window (UTC) or None when not inside it."""
    if not settings.quiet_hours_enabled:
        return None
    local = local_now(settings.timezone, now)
    start, end = parse_hhmm(settings.quiet_start), parse_hhmm(settings.quiet_end)
    current = local.time().replace(second=0, microsecond=0)
    if start < end:
        inside = start <= current < end
        end_day = local.date()
    else:  # crosses midnight, e.g. 22:00-08:00
        inside = current >= start or current < end
        end_day = local.date() + timedelta(days=1) if current >= start else local.date()
    if not inside:
        return None
    end_local = datetime.combine(end_day, end, tzinfo=local.tzinfo)
    return end_local.astimezone(UTC)


def deferral_until(settings: NotificationSettings, now: datetime) -> datetime | None:
    """When delivery must wait for mute or quiet hours; None when it may go now."""
    candidates = []
    if settings.muted_until is not None and settings.muted_until > now:
        candidates.append(settings.muted_until)
    quiet_end = quiet_window_end(settings, now)
    if quiet_end is not None:
        candidates.append(quiet_end)
    if not candidates:
        return None
    until = max(candidates)
    # Mute may end inside quiet hours: check once more from the later boundary.
    follow_up = quiet_window_end(settings, until)
    return max(until, follow_up) if follow_up else until


def category_allowed(
    settings: NotificationSettings,
    category: NotificationCategory,
    score: int | None = None,
) -> bool:
    if category is NotificationCategory.TEST:
        return True
    if category is NotificationCategory.URGENT_EMAIL:
        return settings.urgent_enabled and (score is None or score >= settings.min_score)
    if category is NotificationCategory.IMPORTANT_EVENT:
        return settings.email_enabled and (score is None or score >= settings.min_score)
    if category is NotificationCategory.IMPORTANT_MEETING:
        return settings.meetings_enabled and (score is None or score >= settings.min_score)
    if category in (
        NotificationCategory.MEETING,
        NotificationCategory.MEETING_READY,
        NotificationCategory.SCHEDULE_CONFLICT,
    ):
        return settings.meetings_enabled
    if category in (NotificationCategory.DEADLINE, NotificationCategory.EMAIL_DEADLINE):
        return settings.deadlines_enabled
    if category is NotificationCategory.MORNING_DIGEST:
        return settings.morning_digest_enabled
    if category is NotificationCategory.EVENING_SUMMARY:
        return settings.evening_summary_enabled
    if category is NotificationCategory.INTEGRATION_ERROR:
        return settings.integration_errors_enabled
    return False
