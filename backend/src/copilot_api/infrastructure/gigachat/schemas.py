from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr, model_validator


class OAuthTokenResponse(BaseModel):
    access_token: SecretStr
    expires_at: int = Field(gt=0)


class GigaChatAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: int = Field(ge=0, le=100)
    summary: str = Field(min_length=1)
    importance_reason: str = Field(min_length=1)
    next_step: str = Field(min_length=1)
    deadline_at: AwareDatetime | None = None
    deadline_text: str | None = Field(default=None, min_length=1, max_length=500)
    deadline_timezone: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def deadline_has_source_text(self) -> "GigaChatAnalysis":
        if self.deadline_at is not None and self.deadline_text is None:
            raise ValueError("deadline_at requires deadline_text")
        if self.deadline_timezone is not None and self.deadline_text is None:
            raise ValueError("deadline_timezone requires deadline_text")
        return self


class CompletionMessage(BaseModel):
    content: str


class CompletionChoice(BaseModel):
    message: CompletionMessage


class CompletionResponse(BaseModel):
    choices: list[CompletionChoice] = Field(min_length=1)
