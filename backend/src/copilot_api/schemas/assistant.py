from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from copilot_api.schemas.common import DataOrigin
from copilot_api.schemas.semantic import SemanticApiModel, SemanticSearchHit, SemanticSourceType


class AssistantChatRequest(SemanticApiModel):
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: UUID | None = None
    source_types: set[SemanticSourceType] = Field(default_factory=set, max_length=8)
    limit: int = Field(default=5, ge=1, le=8)

    @field_validator("question")
    @classmethod
    def require_non_blank_question(cls, value: str) -> str:
        question = value.strip()
        if not question:
            raise ValueError("Question must not be blank")
        return question


class AssistantCitation(SemanticSearchHit):
    citation_id: str


class AssistantChatResponse(SemanticApiModel):
    conversation_id: UUID
    answer: str
    insufficient_context: bool
    citations: list[AssistantCitation]
    follow_up_question: str | None = None
    history_persisted: bool = False
    data_origin: DataOrigin


class ConversationMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_id: UUID
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=10000)
    created_at: AwareDatetime
    citations: list[AssistantCitation] = Field(default_factory=list)


class ConversationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: UUID
    created_at: AwareDatetime
    updated_at: AwareDatetime
    message_count: int = Field(ge=0)
    preview: str = Field(default="", max_length=200)


class Conversation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: UUID
    organization_id: UUID
    owner_id: UUID
    created_at: AwareDatetime
    updated_at: AwareDatetime
    messages: list[ConversationMessage] = Field(default_factory=list)


class AssistantContextDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    citation_id: str
    source_id: str
    source_type: str
    title: str
    content: str
    source_timestamp: datetime
    segment_id: str | None = None
    start_time: float | None = None
    end_time: float | None = None


class AssistantHistoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str


class AssistantCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    documents: list[AssistantContextDocument]
    history: list[AssistantHistoryItem]


class AssistantClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)
    citation_ids: list[str] = Field(min_length=1, max_length=8)


class AssistantCompletionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    insufficient_context: bool
    claims: list[AssistantClaim] = Field(default_factory=list, max_length=12)
    follow_up_question: str | None = Field(default=None, max_length=500)
