from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl

from copilot_api.schemas.common import DataOrigin, IntegrationState


class DashboardModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourcePreferences(DashboardModel):
    hidden: bool = Field(strict=True)
    manual_score: int | None = Field(ge=0, le=100, strict=True)


class AttentionItem(DashboardModel):
    hidden: bool = False
    manual_score: int | None = None
    item_id: UUID
    tenant_id: UUID
    owner_id: UUID
    source_id: UUID
    source_type: str = "unknown"
    source_title: str = ""
    score: int = Field(ge=0, le=100)
    summary: str = Field(min_length=1)
    importance_reason: str = Field(min_length=1)
    next_step: str = Field(min_length=1)
    source_timestamp: AwareDatetime
    deadline_at: AwareDatetime | None = None
    deadline_text: str | None = Field(default=None, max_length=500)
    deadline_timezone: str | None = Field(default=None, max_length=100)
    data_origin: DataOrigin


class IntegrationStatus(DashboardModel):
    folders: list[str] = Field(default_factory=list)
    integration_id: UUID
    provider: str = Field(min_length=1)
    status: IntegrationState
    last_sync_at: AwareDatetime | None
    detail: str = Field(min_length=1)
    data_origin: DataOrigin
    credentials_configured: bool = False


class SourceDetail(DashboardModel):
    source_id: UUID
    tenant_id: UUID
    owner_id: UUID
    external_id: str = Field(min_length=1)
    source_type: str = Field(min_length=1)
    title: str = Field(min_length=1)
    content: str = Field(min_length=1)
    source_timestamp: AwareDatetime
    source_url: HttpUrl | None
    data_origin: DataOrigin


class Digest(DashboardModel):
    digest_id: UUID
    generated_at: AwareDatetime
    attention_items: list[AttentionItem]
    integrations: list[IntegrationStatus]
    data_origin: DataOrigin


class ServiceStatus(DashboardModel):
    name: str
    mode: str
    setup: str
    last_success: AwareDatetime | None = None
    problem: str | None = None
