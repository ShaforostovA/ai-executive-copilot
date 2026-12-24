from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.credentials import CredentialCipher, CredentialEncryptionError
from copilot_api.infrastructure.database.repository import (
    AIRequestLimitError,
    PostgresDashboardRepository,
)
from copilot_api.infrastructure.gigachat.errors import (
    GigaChatError,
    GigaChatRateLimitError,
)
from copilot_api.infrastructure.yandex_imap import (
    YandexIMAPAuthenticationError,
    YandexIMAPClient,
    YandexIMAPError,
)
from copilot_api.schemas.auth import Principal
from copilot_api.schemas.yandex import (
    YandexConnectRequest,
    YandexConnectResponse,
    YandexSchedulerStatus,
    YandexSyncResponse,
)
from copilot_api.services.dependencies import (
    get_analysis_provider,
    get_current_principal,
    get_db_session,
)
from copilot_api.services.interfaces import AnalysisProvider
from copilot_api.services.workflow import AnalysisWorkflowError, AnalysisWorkflowService
from copilot_api.services.yandex_mail import YandexIntegrationError, YandexMailService

router = APIRouter(prefix="/integrations/yandex", tags=["integrations"])


def _service(request: Request, session: AsyncSession) -> YandexMailService:
    settings = request.app.state.settings
    return YandexMailService(
        session,
        PostgresDashboardRepository(
            session,
            getattr(request.app.state, "semantic_index_hooks", None),
        ),
        YandexIMAPClient(settings.yandex_imap_host, settings.yandex_imap_port),
        CredentialCipher(settings.credential_encryption_key),
        settings.allowed_folder_set,
    )


@router.get("/folders")
async def allowed_folders(
    request: Request, principal: Annotated[Principal, Depends(get_current_principal)]
) -> list[str]:
    return sorted(request.app.state.settings.allowed_folder_set)


@router.post("/connect", response_model=YandexConnectResponse)
async def connect_yandex(
    payload: YandexConnectRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> YandexConnectResponse:
    try:
        integration = await _service(request, session).connect(
            principal,
            payload.email,
            payload.password.get_secret_value(),
            payload.folder,
            payload.folders,
            payload.initial_days,
        )
    except (YandexIntegrationError, CredentialEncryptionError):
        raise HTTPException(
            status_code=400, detail="Yandex Mail configuration is invalid."
        ) from None
    return YandexConnectResponse(integration=integration)


@router.post("/verify", response_model=YandexConnectResponse)
async def verify_yandex(
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> YandexConnectResponse:
    rate_limit_key = f"{principal.organization_id}:{principal.user_id}"
    if not request.app.state.yandex_verify_rate_limiter.allow(rate_limit_key):
        raise HTTPException(
            status_code=429,
            detail="Too many credential verification attempts.",
        )
    try:
        integration = await _service(request, session).verify(principal)
    except YandexIMAPAuthenticationError:
        raise HTTPException(status_code=502, detail="Mailbox authentication failed.") from None
    except (YandexIntegrationError, YandexIMAPError, CredentialEncryptionError):
        raise HTTPException(status_code=503, detail="Mailbox verification failed.") from None
    return YandexConnectResponse(integration=integration)


@router.get("/scheduler", response_model=YandexSchedulerStatus)
async def get_yandex_scheduler_status(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> YandexSchedulerStatus:
    settings = request.app.state.settings
    from copilot_api.services.control import visible

    allowed = await visible(session, settings, principal, "mail_auto")
    return YandexSchedulerStatus(
        enabled=allowed and settings.yandex_auto_sync_enabled,
        active=(
            allowed
            and settings.yandex_auto_sync_enabled
            and (settings.gigachat_enabled or settings.deployment_profile != "legacy")
            and not settings.use_demo_repository
        ),
        interval_seconds=settings.yandex_auto_sync_interval_seconds,
        max_concurrent_syncs=settings.yandex_auto_sync_max_concurrent,
    )


@router.post("/sync", response_model=YandexSyncResponse)
async def sync_yandex(
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    provider: Annotated[AnalysisProvider | None, Depends(get_analysis_provider)],
) -> YandexSyncResponse:
    settings = request.app.state.settings
    workflow = (
        None
        if provider is None
        else AnalysisWorkflowService(
            PostgresDashboardRepository(
                session,
                getattr(request.app.state, "semantic_index_hooks", None),
            ),
            provider,
            settings.gigachat_model,
            settings.gigachat_requests_per_minute,
            settings.gigachat_daily_request_limit,
        )
    )
    try:
        return await _service(request, session).sync(principal, workflow)
    except (AIRequestLimitError, GigaChatRateLimitError):
        raise HTTPException(status_code=429, detail="Analysis request limit exceeded.") from None
    except YandexIMAPAuthenticationError:
        raise HTTPException(status_code=502, detail="Mailbox authentication failed.") from None
    except (GigaChatError, AnalysisWorkflowError):
        raise HTTPException(
            status_code=503,
            detail="Analysis provider could not produce a validated result.",
        ) from None
    except (YandexIntegrationError, YandexIMAPError, CredentialEncryptionError):
        raise HTTPException(status_code=503, detail="Mailbox synchronization failed.") from None


@router.delete("", status_code=204)
async def revoke_yandex(
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    try:
        await _service(request, session).revoke(principal)
    except CredentialEncryptionError:
        raise HTTPException(status_code=503, detail="Credential storage is unavailable.") from None
    return Response(status_code=204)
