from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, field_validator

from copilot_api.schemas.common import DataOrigin


class SemanticApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SemanticSourceType(StrEnum):
    TELEGRAM = "telegram"
    EMAIL = "email"
    SYNTHETIC = "synthetic"
    YANDEX_EMAIL = "yandex_email"
    YANDEX_CALENDAR = "yandex_calendar"
    TRANSCRIPT_SEGMENT = "transcript_segment"
    MEETING_MINUTES = "meeting_minutes"
    MEETING_DECISION = "meeting_decision"
    MEETING_ACTION_ITEM = "meeting_action_item"


class SemanticIndexRequest(SemanticApiModel):
    mode: Literal["incremental", "rebuild"] = "incremental"


class SemanticIndexResponse(SemanticApiModel):
    mode: Literal["incremental", "rebuild"]
    source_documents: int = Field(ge=0)
    indexed_documents: int = Field(ge=0)
    deleted_vectors: int = Field(ge=0)
    indexed_vectors: int = Field(ge=0)
    embedding_fingerprint: str | None = None
    data_origin: DataOrigin


class SemanticSearchRequest(SemanticApiModel):
    query: str = Field(min_length=1, max_length=2000)
    source_types: set[SemanticSourceType] = Field(default_factory=set, max_length=9)
    limit: int = Field(default=5, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def require_non_blank_query(cls, value: str) -> str:
        query = value.strip()
        if not query:
            raise ValueError("Query must not be blank")
        return query


class SemanticSearchHit(SemanticApiModel):
    source_id: UUID
    source_type: str
    title: str
    snippet: str
    score: float
    source_timestamp: AwareDatetime
    source_url: HttpUrl | None
    segment_id: str | None
    start_time: float | None
    end_time: float | None


class SemanticSearchResponse(SemanticApiModel):
    results: list[SemanticSearchHit]
    data_origin: DataOrigin
