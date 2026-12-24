"""`/api/v1/meetings` — RC8.2 backend API (session auth + Origin/CSRF of the main app).

All handlers are owner-scoped through `MeetingRepository`; a foreign recording answers 404.
Errors use the common envelope `{"error": {"code", "message", "request_id"}}` with stable
codes (see the contract). The FastAPI process never transcribes: it stores the upload and
queues a job for the separate worker.
"""

import base64
import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import ClientDisconnect

from copilot_api.infrastructure.gigachat.errors import GigaChatError
from copilot_api.infrastructure.gigachat.provider import GigaChatProvider
from copilot_api.schemas.auth import Principal
from copilot_api.schemas.errors import ErrorBody, ErrorResponse
from copilot_api.services.dependencies import get_current_principal, get_db_session
from copilot_api.transcription import api_schemas as api
from copilot_api.transcription.audio import AudioFormat, AudioValidationError, safe_display_name
from copilot_api.transcription.export import render
from copilot_api.transcription.gigachat_minutes import (
    GigaChatMinutesExtractor,
    MinutesBudgetError,
    gigachat_completion,
    owner_budget,
)
from copilot_api.transcription.indexing import NOOP_HOOKS, SemanticIndexHooks
from copilot_api.transcription.minutes import (
    MinutesContext,
    MockMinutesExtractor,
    ground_minutes_with_report,
)
from copilot_api.transcription.models import MeetingRecording
from copilot_api.transcription.repository import (
    MeetingError,
    MeetingRepository,
    NewRecording,
    Owner,
    Quotas,
    meeting_date,
)
from copilot_api.transcription.settings import TranscriptionSettings, get_transcription_settings
from copilot_api.transcription.storage import (
    AudioStorage,
    UploadIncompleteError,
    UploadTooLargeError,
)
from copilot_api.transcription.timezones import zone_label

logger = logging.getLogger(__name__)

_MEDIA_TYPES = {
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "m4a": "audio/mp4",
    "ogg": "audio/ogg",
    "flac": "audio/flac",
    "webm": "audio/webm",
}
_RETRYABLE = ("FAILED", "CANCELLED")


class MeetingsRoute(APIRoute):
    """Turns `MeetingError` (raised by dependencies or handlers) into the error envelope."""

    def get_route_handler(self):  # noqa: ANN201
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except MeetingError as error:
                return error_response(request, error.status, error.code, error.message)

        return handler


def error_response(request: Request, status: int, code: str, message: str) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "")
    body = ErrorResponse(error=ErrorBody(code=code, message=message, request_id=request_id))
    return JSONResponse(
        status_code=status,
        content=body.model_dump(mode="json", exclude_none=True),
        headers={"X-Request-ID": request_id},
    )


router = APIRouter(prefix="/meetings", tags=["meetings"], route_class=MeetingsRoute)


# --- dependencies ----------------------------------------------------------------------------


def get_settings(request: Request) -> TranscriptionSettings:
    override = getattr(request.app.state, "transcription_settings", None)
    return override if isinstance(override, TranscriptionSettings) else get_transcription_settings()


def get_storage(
    request: Request, settings: Annotated[TranscriptionSettings, Depends(get_settings)]
) -> AudioStorage:
    return AudioStorage(settings.storage_dir, settings.storage_min_free_percent)


def get_hooks(request: Request) -> SemanticIndexHooks:
    return getattr(request.app.state, "semantic_index_hooks", None) or NOOP_HOOKS


def enabled_settings(
    request: Request, settings: Annotated[TranscriptionSettings, Depends(get_settings)]
) -> TranscriptionSettings:
    if not settings.enabled:
        raise MeetingError(503, "transcription_disabled", "Meeting transcription is disabled.")
    try:
        settings.ensure_allowed_for_environment(request.app.state.settings.environment)
    except ValueError as error:
        raise MeetingError(503, "transcription_disabled", "Not allowed here.") from error
    return settings


PrincipalDep = Annotated[Principal, Depends(get_current_principal)]
SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
SettingsDep = Annotated[TranscriptionSettings, Depends(enabled_settings)]
StorageDep = Annotated[AudioStorage, Depends(get_storage)]
HooksDep = Annotated[SemanticIndexHooks, Depends(get_hooks)]


def owner_of(principal: Principal) -> Owner:
    return Owner(principal.organization_id, principal.user_id)


def repo(session: AsyncSession, hooks: SemanticIndexHooks = NOOP_HOOKS) -> MeetingRepository:
    return MeetingRepository(session, hooks)


# --- views -----------------------------------------------------------------------------------


def recording_view(recording: MeetingRecording) -> api.RecordingView:
    active = recording.status in ("UPLOADING", "UPLOADED", "PROCESSING", "ANALYZING")
    audio = recording.audio_status == "present"
    return api.RecordingView(
        recording_id=recording.id,
        title=recording.title,
        file_name=recording.file_name,
        audio_format=recording.audio_format,
        size_bytes=recording.size_bytes,
        duration_seconds=(recording.duration_ms / 1000) if recording.duration_ms else None,
        meeting_at=recording.meeting_at,
        meeting_timezone=recording.meeting_timezone,
        language=recording.language,
        status=recording.status,
        stage=recording.stage,
        progress_percent=recording.progress_percent,
        error=recording.error_code,
        provider=recording.provider,
        transcript_provider=recording.transcript_provider,
        transcript_model=recording.transcript_model,
        mock_transcript=recording.transcript_provider == "mock",
        transcript_revision=recording.transcript_revision,
        warnings=list(recording.warnings or []),
        audio_available=audio,
        audio_retained_until=recording.audio_delete_after if audio else None,
        retention_policy=recording.retention_policy,  # type: ignore[arg-type]
        retention_hours=recording.retention_hours,
        can_cancel=active,
        can_retry=recording.status in _RETRYABLE and audio,
        can_retranscribe=recording.status == "READY" and audio,
        created_at=recording.created_at,
        updated_at=recording.updated_at,
        ready_at=recording.ready_at,
    )


def _cursor(recording: MeetingRecording) -> str:
    raw = f"{recording.created_at.isoformat()}|{recording.id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _parse_cursor(cursor: str | None) -> tuple[datetime, UUID] | None:
    if not cursor:
        return None
    try:
        created, recording_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(created), UUID(recording_id)
    except (ValueError, UnicodeDecodeError) as error:
        raise MeetingError(422, "invalid_cursor", "Invalid cursor.") from error


def _retention(settings: TranscriptionSettings, request: api.RecordingCreate) -> tuple[str, int]:
    if request.retention_policy == "delete_after_processing":
        return request.retention_policy, 0
    if request.retention_policy == "keep_for_playback":
        return request.retention_policy, settings.playback_retention_hours
    hours = request.retention_hours
    if hours is None or hours > settings.max_retention_hours:
        raise MeetingError(422, "invalid_retention", "Choose 1…max_retention_hours hours.")
    return "custom", hours


def consent_version(settings):
    return settings.consent_text_version + (
        "-speechkit" if settings.provider == "speechkit" else ""
    )


def _processor(settings: TranscriptionSettings) -> tuple[bool, str | None]:
    if settings.provider == "speechkit":
        return True, "Yandex SpeechKit"
    return False, None


# --- capabilities ------------------------------------------------------------------------------


@router.get("/capabilities", response_model=api.CapabilitiesView)
async def capabilities(
    request: Request,
    principal: PrincipalDep,
    session: SessionDep,
    settings: Annotated[TranscriptionSettings, Depends(get_settings)],
) -> api.CapabilitiesView:
    leaves, processor = _processor(settings)
    used = None
    if settings.enabled:
        from sqlalchemy import func, select

        stored = await session.scalar(
            select(func.coalesce(func.sum(MeetingRecording.size_bytes), 0)).where(
                MeetingRecording.organization_id == principal.organization_id,
                MeetingRecording.owner_id == principal.user_id,
                MeetingRecording.audio_status.in_(("pending", "present")),
            )
        )
        used = round(int(stored or 0) / 1024 / 1024, 1)
    from copilot_api.services.control import visible

    core = request.app.state.settings
    can_transcribe = settings.enabled and await visible(session, core, principal, "speech")
    can_extract = can_transcribe and await visible(session, core, principal, "minutes")
    return api.CapabilitiesView(
        enabled=can_transcribe,
        provider=settings.provider,
        mock_transcription=settings.provider == "mock",
        minutes_extractor=settings.minutes_extractor if can_extract else "none",
        formats=[f.value for f in AudioFormat],
        max_upload_mb=settings.max_upload_mb,
        max_duration_minutes=settings.max_duration_minutes,
        diarization=settings.diarization != "disabled",
        audio_leaves_infrastructure=leaves,
        processor=processor,
        consent_text_version=consent_version(settings),
        retention_options=[
            api.RetentionOption(
                policy="delete_after_processing",
                hours=0,
                label="Удалить аудио сразу после обработки",
            ),
            api.RetentionOption(
                policy="keep_for_playback",
                hours=settings.playback_retention_hours,
                label=f"Хранить {settings.playback_retention_hours} ч для прослушивания",
            ),
            api.RetentionOption(policy="custom", hours=None, label="Свой срок хранения"),
        ],
        default_retention_policy="delete_after_processing",
        max_retention_hours=settings.max_retention_hours,
        failed_audio_retention_hours=settings.failed_audio_retention_hours,
        owner_quota_mb=settings.owner_quota_mb,
        used_storage_mb=used,
    )


# --- recordings --------------------------------------------------------------------------------


@router.post("/recordings", status_code=201, response_model=api.RecordingCreated)
async def create_recording(
    body: api.RecordingCreate,
    request: Request,
    principal: PrincipalDep,
    session: SessionDep,
    settings: SettingsDep,
) -> api.RecordingCreated:
    if (
        settings.provider == "speechkit"
        and request.app.state.settings.deployment_profile == "legacy"
    ):
        raise MeetingError(403, "consent_required", "Managed consent required.")
    if body.consent_text_version != consent_version(settings):
        raise MeetingError(422, "consent_version_unknown", "Please re-read the consent text.")
    if body.size_bytes > settings.limits().max_bytes:
        raise MeetingError(413, "file_too_large", "The file exceeds the upload limit.")
    name = safe_display_name(body.file_name)
    suffix = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if suffix not in {f.value for f in AudioFormat}:
        raise MeetingError(422, "unsupported_format", "This file type is not supported.")
    timezone_name = zone_label(body.meeting_at, body.meeting_timezone)
    if body.meeting_timezone and timezone_name is None:
        raise MeetingError(422, "invalid_timezone", "Unknown time zone.")
    policy, hours = _retention(settings, body)
    leaves, processor = _processor(settings)
    recording = await repo(session).create_recording(
        owner_of(principal),
        NewRecording(
            title=body.title,
            file_name=name,
            audio_format=suffix,
            size_bytes=body.size_bytes,
            language=body.language,
            diarize=body.diarize,
            expected_speakers=body.expected_speakers,
            meeting_at=body.meeting_at,
            meeting_timezone=timezone_name,
            retention_policy=policy,
            retention_hours=hours,
            provider=settings.provider,
            consent_text_version=body.consent_text_version,
            audio_leaves_infrastructure=leaves,
            processor=processor,
        ),
        Quotas(settings.max_active_uploads, settings.owner_quota_bytes, settings.creates_per_hour),
    )
    prefix = request.app.state.settings.api_v1_prefix
    return api.RecordingCreated(
        recording=recording_view(recording),
        upload_url=f"{prefix}/meetings/recordings/{recording.id}/content",
    )


@router.put("/recordings/{recording_id}/content", status_code=202, response_model=api.RecordingView)
async def upload_content(
    recording_id: UUID,
    request: Request,
    principal: PrincipalDep,
    session: SessionDep,
    settings: SettingsDep,
    storage: StorageDep,
) -> api.RecordingView:
    """Streams the body to disk. The limit is enforced on the bytes actually received,
    independently of Content-Length and of any reverse proxy."""
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != "application/octet-stream":
        raise MeetingError(
            415, "unsupported_media_type", "Send the file as application/octet-stream."
        )
    length = request.headers.get("content-length")
    if length is None or not length.isdigit():
        raise MeetingError(411, "length_required", "Content-Length is required.")
    owner = owner_of(principal)
    repository = repo(session)
    recording = await repository.get(owner, recording_id)
    if int(length) != recording.size_bytes:
        raise MeetingError(422, "size_mismatch", "Content-Length differs from the declared size.")
    if int(length) > settings.limits().max_bytes:
        raise MeetingError(413, "file_too_large", "The file exceeds the upload limit.")
    if not storage.has_room_for(recording.size_bytes):
        raise MeetingError(507, "insufficient_storage", "The server has no room for this file now.")
    token, recording = await repository.begin_upload(
        owner, recording_id, timedelta(minutes=settings.upload_stale_minutes)
    )
    finished = False
    final_path = None
    try:
        received = await storage.receive(
            request.stream(),
            token,
            file_name=recording.file_name,
            expected_bytes=recording.size_bytes,
            limits=settings.limits(),
        )
        final_path = storage.commit(
            received.part_path, recording.organization_id, recording.storage_key
        )
        done = await repository.finish_upload(
            owner,
            recording_id,
            token,
            size_bytes=received.size_bytes,
            audio_format=received.audio_format.value,
            max_attempts=settings.max_attempts,
        )
        if done is None:
            raise MeetingError(409, "upload_aborted", "The recording was cancelled or deleted.")
        finished = True
        return recording_view(done)
    except UploadTooLargeError as error:
        raise MeetingError(413, "file_too_large", "More data than declared or allowed.") from error
    except UploadIncompleteError as error:
        raise MeetingError(400, "upload_incomplete", "The upload ended early.") from error
    except AudioValidationError as error:
        raise MeetingError(422, error.code, str(error)) from error
    except ClientDisconnect as error:
        raise MeetingError(400, "upload_incomplete", "The client disconnected.") from error
    finally:
        if not finished:
            if final_path is not None:  # file in place but no committed row: remove it now
                storage.discard(final_path)
            storage.discard(storage.part_path(token))
            try:
                await repository.release_upload(owner, recording_id, token)
            except Exception as error:  # noqa: BLE001 - the stale timeout frees the slot anyway
                logger.warning("Releasing an upload slot failed: %s", type(error).__name__)


@router.get("/action-items", response_model=list[api.DashboardActionItem])
async def list_action_items(
    principal: PrincipalDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 12,
) -> list[api.DashboardActionItem]:
    rows = await repo(session).list_action_items(owner_of(principal), limit)
    return [
        api.DashboardActionItem(
            item_id=item.id,
            recording_id=item.recording_id,
            recording_title=title,
            text=item.text,
            assignee=item.assignee,
            due_date=item.due_date,
            due_text=item.due_text,
            origin=item.origin,
            review_status=item.review_status,
            mock_transcript=transcript_provider == "mock",
            updated_at=item.updated_at,
        )
        for item, title, transcript_provider in rows
    ]


@router.get("/recordings", response_model=api.RecordingList)
async def list_recordings(
    principal: PrincipalDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
) -> api.RecordingList:
    rows = await repo(session).list_recordings(
        owner_of(principal), limit + 1, _parse_cursor(cursor)
    )
    page = rows[:limit]
    return api.RecordingList(
        items=[recording_view(r) for r in page],
        next_cursor=_cursor(page[-1]) if len(rows) > limit else None,
    )


@router.get("/recordings/{recording_id}", response_model=api.RecordingView)
async def get_recording(
    recording_id: UUID, principal: PrincipalDep, session: SessionDep
) -> api.RecordingView:
    return recording_view(await repo(session).get(owner_of(principal), recording_id))


@router.post("/recordings/{recording_id}/cancel", response_model=api.RecordingView)
async def cancel_recording(
    recording_id: UUID, principal: PrincipalDep, session: SessionDep, settings: SettingsDep
) -> api.RecordingView:
    recording = await repo(session).request_cancel(
        owner_of(principal),
        recording_id,
        timedelta(hours=settings.failed_audio_retention_hours),
    )
    return recording_view(recording)


@router.post("/recordings/{recording_id}/retry", response_model=api.RecordingView)
async def retry_recording(
    recording_id: UUID, principal: PrincipalDep, session: SessionDep, settings: SettingsDep
) -> api.RecordingView:
    recording = await repo(session).enqueue_again(
        owner_of(principal), recording_id, allowed=_RETRYABLE, max_attempts=settings.max_attempts
    )
    return recording_view(recording)


@router.post("/recordings/{recording_id}/retranscribe", response_model=api.RecordingView)
async def retranscribe_recording(
    recording_id: UUID, principal: PrincipalDep, session: SessionDep, settings: SettingsDep
) -> api.RecordingView:
    recording = await repo(session).enqueue_again(
        owner_of(principal), recording_id, allowed=("READY",), max_attempts=settings.max_attempts
    )
    return recording_view(recording)


@router.delete("/recordings/{recording_id}", status_code=204)
async def delete_recording(
    recording_id: UUID,
    principal: PrincipalDep,
    session: SessionDep,
    storage: StorageDep,
    hooks: HooksDep,
) -> Response:
    repository = repo(session, hooks)
    key = await repository.delete(owner_of(principal), recording_id)
    if key is not None and storage.delete(*key):
        await repository.mark_audio_deleted(key[1])
    return Response(status_code=204)


@router.delete("/recordings/{recording_id}/audio", response_model=api.RecordingView)
async def delete_audio(
    recording_id: UUID, principal: PrincipalDep, session: SessionDep, storage: StorageDep
) -> api.RecordingView:
    repository = repo(session)
    owner = owner_of(principal)
    key = await repository.delete_audio(owner, recording_id)
    if storage.delete(*key):
        await repository.mark_audio_deleted(key[1])
    return recording_view(await repository.get(owner, recording_id))


@router.get("/recordings/{recording_id}/audio")
async def stream_audio(
    recording_id: UUID, principal: PrincipalDep, session: SessionDep, storage: StorageDep
) -> Response:
    """Owner-only playback with HTTP Range (206) support; never cached by shared caches."""
    recording = await repo(session).get(owner_of(principal), recording_id)
    path = storage.audio_path(recording.organization_id, recording.storage_key)
    if recording.audio_status != "present" or not path.is_file():
        raise MeetingError(404, "audio_not_available", "The audio is not stored.")
    return FileResponse(
        path,
        media_type=_MEDIA_TYPES.get(recording.audio_format, "application/octet-stream"),
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )


# --- transcript -------------------------------------------------------------------------------


@router.get("/recordings/{recording_id}/transcript", response_model=api.TranscriptView)
async def transcript(
    recording_id: UUID,
    principal: PrincipalDep,
    session: SessionDep,
    cursor: Annotated[int, Query(ge=-1)] = -1,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> api.TranscriptView:
    owner = owner_of(principal)
    repository = repo(session)
    recording = await repository.get(owner, recording_id)
    if recording.status != "READY" and recording.transcript_revision == 0:
        raise MeetingError(409, "not_ready", "The transcript is not ready yet.")
    rows = await repository.segments(owner, recording_id, cursor, limit + 1)
    page = rows[:limit]
    speakers = await repository.speakers(owner, recording_id)
    return api.TranscriptView(
        recording_id=recording.id,
        revision=recording.transcript_revision,
        language=recording.language,
        duration_ms=recording.duration_ms,
        provider=recording.transcript_provider,
        model=recording.transcript_model,
        mock_transcript=recording.transcript_provider == "mock",
        speakers=[
            api.SpeakerView(
                label=s.label, display_name=s.display_name, speaking_seconds=s.speaking_ms / 1000
            )
            for s in speakers
        ],
        segments=[
            api.SegmentView(
                segment_id=r.id,
                index=r.idx,
                start_ms=r.start_ms,
                end_ms=r.end_ms,
                speaker=r.speaker_label,
                text=r.text,
                edited=r.edited_at is not None,
                original_text=r.original_text,
                confidence=r.confidence,
            )
            for r in page
        ],
        next_cursor=page[-1].idx if len(rows) > limit else None,
    )


@router.put("/recordings/{recording_id}/segments/{segment_id}", response_model=api.SegmentView)
async def edit_segment(
    recording_id: UUID,
    segment_id: UUID,
    body: api.SegmentEdit,
    principal: PrincipalDep,
    session: SessionDep,
    hooks: HooksDep,
) -> api.SegmentView:
    row = await repo(session, hooks).edit_segment(
        owner_of(principal), recording_id, segment_id, body.text.strip()
    )
    return api.SegmentView(
        segment_id=row.id,
        index=row.idx,
        start_ms=row.start_ms,
        end_ms=row.end_ms,
        speaker=row.speaker_label,
        text=row.text,
        edited=row.edited_at is not None,
        original_text=row.original_text,
        confidence=row.confidence,
    )


@router.put("/recordings/{recording_id}/speakers", response_model=list[api.SpeakerView])
async def rename_speakers(
    recording_id: UUID,
    body: api.SpeakerRename,
    principal: PrincipalDep,
    session: SessionDep,
    hooks: HooksDep,
) -> list[api.SpeakerView]:
    speakers = await repo(session, hooks).rename_speakers(
        owner_of(principal), recording_id, body.names
    )
    return [
        api.SpeakerView(
            label=s.label, display_name=s.display_name, speaking_seconds=s.speaking_ms / 1000
        )
        for s in speakers
    ]


# --- minutes ----------------------------------------------------------------------------------


async def _minutes_view(
    repository: MeetingRepository, owner: Owner, recording_id: UUID
) -> api.MinutesView:
    recording = await repository.get(owner, recording_id)
    bundle = await repository.minutes(owner, recording_id)
    if bundle.minutes is None:
        raise MeetingError(409, "not_ready", "The minutes are not ready yet.")
    segments = {s.id: s for s in await repository.segments(owner, recording_id, -1, 100_000)}

    def item_view(item: Any) -> api.ItemView:
        sources = [segments[s] for s in bundle.sources.get(item.id, []) if s in segments]
        return api.ItemView(
            item_id=item.id,
            kind=item.kind,
            text=item.text,
            assignee=item.assignee,
            due_date=item.due_date,
            due_text=item.due_text,
            origin=item.origin,
            review_status=item.review_status,
            completed=item.completed,
            edited=item.edited,
            needs_review=item.needs_review,
            sources=[
                api.SourceView(segment_id=s.id, index=s.idx, start_ms=s.start_ms) for s in sources
            ],
        )

    minutes = bundle.minutes
    return api.MinutesView(
        recording_id=recording.id,
        schema_version=minutes.schema_version,
        summary=minutes.summary,
        summary_origin=minutes.summary_origin,  # type: ignore[arg-type]
        open_questions=list(minutes.open_questions or []),
        generated_by=minutes.generated_by,
        generated_at=minutes.generated_at,
        transcript_revision=minutes.transcript_revision,
        stale=minutes.transcript_revision < recording.transcript_revision,
        warnings=list(minutes.warnings or []),
        decisions=[item_view(i) for i in bundle.items if i.kind == "decision"],
        action_items=[item_view(i) for i in bundle.items if i.kind == "action_item"],
    )


@router.get("/recordings/{recording_id}/minutes", response_model=api.MinutesView)
async def get_minutes(
    recording_id: UUID, principal: PrincipalDep, session: SessionDep
) -> api.MinutesView:
    return await _minutes_view(repo(session), owner_of(principal), recording_id)


@router.put("/recordings/{recording_id}/minutes/summary", response_model=api.MinutesView)
async def edit_summary(
    recording_id: UUID,
    body: api.SummaryEdit,
    principal: PrincipalDep,
    session: SessionDep,
    hooks: HooksDep,
) -> api.MinutesView:
    repository = repo(session, hooks)
    owner = owner_of(principal)
    await repository.update_summary(owner, recording_id, body.summary.strip())
    return await _minutes_view(repository, owner, recording_id)


@router.post(
    "/recordings/{recording_id}/minutes/items", status_code=201, response_model=api.MinutesView
)
async def add_item(
    recording_id: UUID,
    body: api.ItemCreate,
    principal: PrincipalDep,
    session: SessionDep,
    hooks: HooksDep,
) -> api.MinutesView:
    repository = repo(session, hooks)
    owner = owner_of(principal)
    values = body.model_dump(exclude={"kind", "source_segment_ids"})
    if body.kind == "decision" and any(values.get(k) for k in ("assignee", "due_date", "due_text")):
        raise MeetingError(422, "invalid_item", "Decisions have no assignee or deadline.")
    await repository.add_item(
        owner, recording_id, kind=body.kind, values=values, source_ids=body.source_segment_ids
    )
    return await _minutes_view(repository, owner, recording_id)


@router.put("/recordings/{recording_id}/minutes/items/{item_id}", response_model=api.MinutesView)
async def edit_item(
    recording_id: UUID,
    item_id: UUID,
    body: api.ItemEdit,
    principal: PrincipalDep,
    session: SessionDep,
    hooks: HooksDep,
) -> api.MinutesView:
    repository = repo(session, hooks)
    owner = owner_of(principal)
    values = body.model_dump(exclude={"source_segment_ids"}, exclude_unset=True)
    await repository.update_item(
        owner, recording_id, item_id, values=values, source_ids=body.source_segment_ids
    )
    return await _minutes_view(repository, owner, recording_id)


@router.post(
    "/recordings/{recording_id}/minutes/items/{item_id}/{verdict}",
    response_model=api.MinutesView,
)
async def review_item(
    recording_id: UUID,
    item_id: UUID,
    verdict: str,
    principal: PrincipalDep,
    session: SessionDep,
    hooks: HooksDep,
) -> api.MinutesView:
    states = {
        "complete": "completed",
        "restore": "restored",
        "confirm": "confirmed",
        "reject": "rejected",
        "reopen": "proposed",
    }
    if verdict not in states:
        raise MeetingError(404, "not_found", "Unknown action.")
    repository = repo(session, hooks)
    owner = owner_of(principal)
    await repository.review_item(owner, recording_id, item_id, states[verdict])
    return await _minutes_view(repository, owner, recording_id)


@router.delete("/recordings/{recording_id}/minutes/items/{item_id}", response_model=api.MinutesView)
async def delete_item(
    recording_id: UUID,
    item_id: UUID,
    principal: PrincipalDep,
    session: SessionDep,
    hooks: HooksDep,
) -> api.MinutesView:
    repository = repo(session, hooks)
    owner = owner_of(principal)
    await repository.delete_item(owner, recording_id, item_id)
    return await _minutes_view(repository, owner, recording_id)


@router.post("/recordings/{recording_id}/minutes/regenerate", response_model=api.MinutesView)
async def regenerate_minutes(
    request: Request,
    recording_id: UUID,
    principal: PrincipalDep,
    session: SessionDep,
    settings: SettingsDep,
    hooks: HooksDep,
) -> api.MinutesView:
    """Explicit reanalysis of an existing transcript, without re-upload or speech processing."""
    if settings.minutes_extractor == "none":
        raise MeetingError(501, "not_configured", "No minutes extractor is configured.")
    repository = repo(session, hooks)
    owner = owner_of(principal)
    recording = await repository.get(owner, recording_id)
    transcript_data = await repository.transcript_for_minutes(owner, recording_id)
    context = MinutesContext(meeting_date=meeting_date(recording), title=recording.title)
    if recording.status != "READY" or not transcript_data.segments:
        raise MeetingError(409, "invalid_state", "No finished transcript.")
    generated_by = "mock-rules"
    if settings.minutes_extractor == "gigachat":
        core = request.app.state.settings
        if not core.gigachat_enabled:
            raise MeetingError(503, "not_configured", "GigaChat is disabled.")
        generated_by = "gigachat"
        try:
            async with GigaChatProvider(core) as provider:
                extractor = GigaChatMinutesExtractor(
                    gigachat_completion(provider, principal.organization_id, principal.user_id),
                    owner_budget(
                        request.app.state.session_factory,
                        principal.organization_id,
                        principal.user_id,
                        core.gigachat_requests_per_minute,
                        core.gigachat_daily_request_limit,
                    ),
                    max_chunk_chars=settings.minutes_max_chunk_chars,
                    max_chunks=settings.minutes_max_chunks,
                    include_actions="actions" in getattr(request.state, "permissions", {"actions"}),
                )
                extracted = await extractor.extract(transcript_data, context)
        except MinutesBudgetError as exc:
            raise MeetingError(429, "rate_limit_exceeded", "Minutes budget exhausted.") from exc
        except (GigaChatError, ValueError) as exc:
            raise MeetingError(503, "analysis_failed", "Minutes extraction failed.") from exc
    else:
        extracted = await MockMinutesExtractor().extract(transcript_data, context)
    grounded, report = ground_minutes_with_report(extracted, transcript_data, context)
    await repository.replace_ai_minutes(
        owner, recording_id, grounded, generated_by, report.warnings()
    )
    return await _minutes_view(repository, owner, recording_id)


# --- export -----------------------------------------------------------------------------------


@router.get("/recordings/{recording_id}/export")
async def export_meeting(
    recording_id: UUID,
    principal: PrincipalDep,
    session: SessionDep,
    format: Annotated[str, Query(pattern="^(md|txt)$")] = "md",  # noqa: A002
) -> PlainTextResponse:
    owner = owner_of(principal)
    repository = repo(session)
    recording = await repository.get(owner, recording_id)
    if recording.status != "READY":
        raise MeetingError(409, "not_ready", "The meeting is not processed yet.")
    bundle = await repository.minutes(owner, recording_id)
    segments = await repository.segments(owner, recording_id, -1, 100_000)
    speakers = await repository.speakers(owner, recording_id)
    body = render(recording, bundle, segments, speakers, markdown=format == "md")
    stamp = (
        meeting_date(recording)
        or (recording.meeting_at or recording.created_at).astimezone(UTC).date()
    )
    return PlainTextResponse(
        body,
        media_type="text/markdown; charset=utf-8"
        if format == "md"
        else "text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="meeting-{stamp}.{format}"',
            "Cache-Control": "private, no-store",
        },
    )
