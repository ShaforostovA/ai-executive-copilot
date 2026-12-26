import asyncio
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.core.security import hash_password, hash_session_token, verify_password
from copilot_api.infrastructure.database.models import (
    AuthSession,
    Connection,
    ControlEvent,
    Organization,
    SystemPolicy,
    User,
)
from copilot_api.schemas.auth import Principal
from copilot_api.services.control import (
    CATALOG,
    CHOICES,
    HEAVY,
    active,
    admission,
    cgroup,
    dependencies,
    lock,
    personal_pause,
    reason,
    sample,
)
from copilot_api.services.dependencies import get_current_principal, get_db_session
from copilot_api.services.work_time import ZONES, Weekdays
from copilot_api.telegram.models import NotificationSettingsRecord, TelegramLink

router = APIRouter(prefix="/settings", tags=["settings"])
DB = Annotated[AsyncSession, Depends(get_db_session)]
Actor = Annotated[Principal, Depends(get_current_principal)]


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal[
        "profile",
        "organization",
        "wizard",
        "toggle",
        "provider",
        "pause",
        "consent",
        "role",
        "access",
        "create",
        "password",
        "revoke",
        "credential",
        "probe",
    ]
    key: str = Field(default="", max_length=64)
    value: str = Field(default="", max_length=320)
    enabled: bool = False
    confirmed: bool = False
    target: UUID | None = None
    step: int = Field(default=0, ge=0, le=11)
    start: int = Field(default=9, ge=0, le=23)
    end: int = Field(default=18, ge=0, le=23)
    start_minute: int = Field(default=0, ge=0, le=59)
    end_minute: int = Field(default=0, ge=0, le=59)
    weekdays: Weekdays = Field(default_factory=lambda: list(range(5)))
    password: SecretStr | None = None
    current: SecretStr | None = None


def ensure(ok, detail="Недостаточно прав", status=403):
    if not ok:
        raise HTTPException(status, detail)


async def actor(db, p):
    user = await db.get(User, p.user_id, populate_existing=True)
    ensure(user and user.is_active and user.organization_id == p.organization_id)
    return user


async def resources(db, s):
    stats = (
        (
            await db.execute(
                text("""select
    (select count(*) from transcription_jobs where status in ('QUEUED','RETRY')) speech,
    (select count(*) from transcription_jobs where status='LEASED' and lease_until>now()) running,
    (select count(*) from pg_stat_activity where datname=current_database() and application_name='copilot-transcription') stt_connections,
    (select count(*) from pg_stat_activity where datname=current_database() and application_name in ('copilot-telegram-bot','copilot-telegram-all')) bot_connections,
    (select count(*) from pg_stat_activity where datname=current_database() and application_name in ('copilot-telegram-worker','copilot-telegram-all')) delivery_connections,
    (select count(*) from notification_outbox where status in ('PENDING','DEFERRED','RETRY')) delivery,
    (select count(*) from notification_outbox where status='SENDING' and lease_until>now()) sending,
    (select count(*) from semantic_index_jobs where status='LEASED' and lease_until>now()) vector_active,
    (select count(*) from semantic_index_jobs where status in ('QUEUED','RETRY')) indexing,
    (select count(*) from pg_locks where locktype='advisory' and objid=23122602 and granted) busy,
    (select count(*) from ai_requests where created_at>=current_date) ai_today""")
            )
        )
        .mappings()
        .one()
    )
    return dict(
        host=sample(s),
        api_cgroup=cgroup(),
        postgres="ok",
        queues=dict(stats),
        profile=s.deployment_profile,
        reserve=s.os_reserve_mib,
        disk_reserve=s.disk_reserve_mib,
        qdrant="Настроен, проверьте готовность" if s.semantic_enabled else "Отключён",
        text_model=s.gigachat_model if s.gigachat_enabled else None,
        stt=s.managed_stt,
        embedding=s.semantic_embedding_provider if s.semantic_enabled else None,
    )


@router.get("/resources")
async def metrics(request: Request, p: Actor, db: DB):
    ensure((await actor(db, p)).access_role == "system")
    snapshot = await resources(db, request.app.state.settings)
    snapshot["tasks"] = {
        key: "Выключено" if task is None else "Ошибка" if task.done() else "Работает"
        for key, task in getattr(request.app.state, "managed_tasks", {}).items()
    }
    if "memory" in (await db.get(SystemPolicy, 1)).config.get("enabled", []):
        try:
            await asyncio.wait_for(request.app.state.semantic_store.healthcheck(), 2)
            snapshot["qdrant"] = "Работает"
        except Exception:
            snapshot["qdrant"] = "Ошибка соединения"
    return snapshot


@router.get("")
async def view(request: Request, p: Actor, db: DB):
    user = await actor(db, p)
    org = await db.get(Organization, p.organization_id)
    s = request.app.state.settings
    system = user.access_role == "system"
    admin = user.access_role in {"system", "organization"}
    cfg = (await db.get(SystemPolicy, 1)).config
    prefs = user.preferences
    enabled = cfg.get("enabled", [])
    host = sample(s)
    modules = []
    connections = (
        await db.scalars(
            select(Connection).where(
                Connection.owner_id == p.user_id, Connection.organization_id == p.organization_id
            )
        )
    ).all()
    connected = {c.provider for c in connections if c.status == "CONNECTED"}
    if await db.scalar(
        select(TelegramLink.id).where(
            TelegramLink.owner_id == p.user_id,
            TelegramLink.organization_id == p.organization_id,
            TelegramLink.status == "ACTIVE",
        )
    ):
        connected.add("telegram")
    checked_at = datetime.now(UTC)
    for k, (title, description, _, api) in CATALOG.items():
        deps = dependencies(k, cfg)
        missing = [CATALOG[x][0] for x in deps if x not in enabled]
        why = reason(k, cfg, s) or ("Сначала включите: " + ", ".join(missing) if missing else "")
        verdict, hint = admission(s, host, k, enabled)
        paused = personal_pause(k, prefs, s)
        available = active(k, cfg, prefs, s)
        block = verdict == "BLOCKED" or verdict == "UNKNOWN" and k in HEAVY
        if s.deployment_profile == "legacy":
            status = "Управляется конфигурацией сервера"
        elif k not in enabled:
            status = "Не настроено" if why else "Недостаточно ресурсов" if block else "Выключено"
        elif paused:
            status = "Приостановлено"
        elif not available:
            status = (
                "Требуется действие администратора" if why else "Требуется согласие или зависимость"
            )
        elif block:
            status = "Недостаточно ресурсов"
        elif (
            k in {"mail", "calendar"}
            and ("yandex_email" if k == "mail" else "yandex_calendar") not in connected
        ):
            status = "Требуется подключение"
        elif k == "telegram" and "telegram" not in connected:
            status = "Требуется подключение"
        elif verdict == "WARNING":
            status = "Ограниченная производительность"
        else:
            status = "Разрешено"
        modules.append(
            dict(
                key=k,
                title=title,
                description=description,
                deps=[CATALOG[d][0] for d in deps],
                api=api,
                paid=api in CHOICES and cfg.get(api) in ("gigachat", "speechkit"),
                enabled=k in enabled,
                paused=paused,
                status=status,
                checked_at=checked_at,
                usable=bool(available and not block) if s.deployment_profile != "legacy" else True,
                check="Требуется подготовка"
                if why
                else "Не хватает ресурсов"
                if block
                else "Конфигурация проверена",
                resource_hint=hint if system else None,
                limits=s.module_limits.get(k) if system else None,
                blocked=bool(why or block),
                verdict=verdict if system else None,
                hint=(why or hint)
                if system
                else ("Обратитесь к администратору" if why or block else ""),
            )
        )
    audit = select(ControlEvent).order_by(ControlEvent.id.desc()).limit(50)
    if not system:
        audit = audit.where(ControlEvent.organization_id == p.organization_id)
    if not admin:
        audit = audit.where(ControlEvent.actor == p.user_id)
    events = (await db.scalars(audit)).all()
    users = (
        (
            await db.scalars(
                select(User).where(User.organization_id == p.organization_id).order_by(User.email)
            )
        ).all()
        if admin
        else []
    )
    return dict(
        role=user.access_role,
        organization=org.name,
        preferences=prefs,
        connected=sorted(connected),
        current_user=p.user_id,
        last_sync={c.provider: c.last_sync_at for c in connections if c.last_sync_at},
        managed=s.deployment_profile != "legacy",
        test_available=bool(
            system
            and s.deployment_profile != "legacy"
            and active("external", cfg, prefs, s)
            and cfg.get("text") == "gigachat"
            and not reason("mail_ai", cfg, s)
        ),
        modules=modules,
        credentials=list(cfg.get("keys", {})) if system else [],
        providers={k: cfg.get(k, "disabled") for k in CHOICES} if system else {},
        choices=CHOICES if system else {},
        members=[
            dict(id=u.id, email=u.email, active=u.is_active, role=u.access_role) for u in users
        ],
        events=[
            dict(
                time=e.created_at,
                action=e.action
                if e.organization_id in (p.organization_id, None)
                or not e.action.startswith(("access.", "role."))
                else "membership",
                actor=e.actor if e.organization_id == p.organization_id else None,
                foreign=e.organization_id not in (p.organization_id, None),
            )
            for e in events
        ],
        sessions=await db.scalar(
            text("select count(*) from auth_sessions where user_id=:id and expires_at>now()"),
            {"id": user.id},
        ),
    )


async def test_provider(db, request, p, body):
    from copilot_api.infrastructure.database.repository import (
        AIRequestLimitError,
        PostgresDashboardRepository,
    )
    from copilot_api.infrastructure.gigachat.errors import GigaChatError
    from copilot_api.infrastructure.gigachat.provider import GigaChatProvider
    from copilot_api.infrastructure.gigachat.usage import operation
    from copilot_api.services.control import permit

    s = request.app.state.settings
    ensure(s.deployment_profile != "legacy" and body.confirmed and body.key == "gigachat")
    async with permit(request.app.state.session_factory, s, p.user_id, "external"):
        ensure((await actor(db, p)).access_role == "system")
        cfg = (await db.get(SystemPolicy, 1)).config
        ensure(
            cfg.get("text") == "gigachat" and not reason("mail_ai", cfg, s),
            "Сначала настройте GigaChat",
            409,
        )
        ensure(
            not await db.scalar(
                text("""select exists(select 1 from control_events
            where action='probe.gigachat' and organization_id=:org and created_at>=current_date)"""),
                {"org": p.organization_id},
            ),
            "Тест уже запрашивался сегодня. Повторно запрос не отправлен.",
            429,
        )
        db.add(
            ControlEvent(
                action="probe.gigachat", actor=p.user_id, organization_id=p.organization_id
            )
        )
        try:
            await PostgresDashboardRepository(db).consume_ai_request(
                p.organization_id,
                p.user_id,
                s.gigachat_requests_per_minute,
                s.gigachat_daily_request_limit,
            )
            await db.commit()
        except AIRequestLimitError:
            raise HTTPException(429, "Лимит AI исчерпан") from None

        class Answer(BaseModel):
            ok: Literal[True]

        try:
            limited = s.model_copy(update={"gigachat_max_tokens": min(32, s.gigachat_max_tokens)})
            with operation(p.organization_id, p.user_id, "settings_test"):
                async with GigaChatProvider(limited) as provider:
                    reply = await provider.structured_reply(
                        "Ответь JSON с ok=true", "Проверка подключения", Answer.model_json_schema()
                    )
                    Answer.model_validate_json(reply)
        except (GigaChatError, ValueError, TimeoutError):
            db.add(
                ControlEvent(
                    action="probe.error", actor=p.user_id, organization_id=p.organization_id
                )
            )
            await db.commit()
            raise HTTPException(
                503, "Ошибка проверки GigaChat. Проверьте ключ, сертификаты и лимиты."
            ) from None
        db.add(ControlEvent(action="probe.ok", actor=p.user_id, organization_id=p.organization_id))
        await db.commit()
        return {"ok": True}


@router.put("")
async def change(body: Change, request: Request, p: Actor, db: DB):
    s = request.app.state.settings
    # Only controlled names are allowed in failure records.
    subject = body.key if body.key in {*CATALOG, *CHOICES, "gigachat", "speechkit"} else "settings"
    request.state.audit = (p, f"{body.action}.{subject}", False)
    if body.action == "probe":
        return await test_provider(db, request, p, body)
    await lock(db, write=True)
    user = await actor(db, p)
    system = user.access_role == "system"
    admin = system or user.access_role == "organization"
    policy = await db.get(SystemPolicy, 1, with_for_update=True)
    cfg = dict(policy.config)
    prefs = dict(user.preferences)
    key = body.key
    value = body.value.strip()
    action = body.action
    enabled = set(cfg.get("enabled", []))
    audit = action
    if action in ("toggle", "provider", "pause", "consent"):
        ensure(s.deployment_profile != "legacy", "Перейдите на управляемый профиль", 409)
    if action == "credential":
        from copilot_api.infrastructure.credentials import CredentialCipher

        ensure(system and key in ("gigachat", "speechkit") and s.deployment_profile != "legacy")
        ensure(
            body.confirmed and "external" not in enabled,
            "Сначала отключите внешние AI-провайдеры",
            409,
        )
        ensure(s.credential_encryption_key, "Проверьте ключ шифрования", 409)
        ensure(
            key != "gigachat" or not s.gigachat_credentials,
            "Ключ задан на сервере. Замените его в серверной конфигурации.",
            409,
        )
        credentials = dict(cfg.get("keys", {}))
        if body.enabled:
            secret = body.password.get_secret_value().strip() if body.password else ""
            ensure(
                12 <= len(secret) <= 4096 and secret.isascii() and secret.isprintable(),
                "Проверьте формат ключа",
                422,
            )
            credentials[key] = CredentialCipher(s.credential_encryption_key).encrypt_credentials(
                key, secret
            )
        else:
            credentials.pop(key, None)
        cfg["keys"] = credentials
        audit += f".{key}.{body.enabled}"
    elif action == "toggle":
        ensure(system and key in CATALOG)
        if body.enabled:
            ensure(
                all(d in enabled for d in dependencies(key, cfg)),
                "Сначала включите зависимости",
                409,
            )
            why = reason(key, cfg, s)
            ensure(not why, why, 409)
            verdict, hint = admission(s, sample(s), key, enabled)
            ensure(
                verdict != "BLOCKED"
                and not (verdict == "UNKNOWN" and key in HEAVY)
                and (verdict != "WARNING" or body.confirmed),
                hint,
                409,
            )
            if key == "external":
                ensure(body.confirmed, "Подтвердите возможные расходы", 409)
            enabled.add(key)
        else:
            enabled.discard(key)
            while missing := {k for k in enabled if not set(dependencies(k, cfg)) <= enabled}:
                enabled -= missing
        cfg["enabled"] = sorted(enabled)
        audit += f".{key}.{body.enabled}"
    elif action == "provider":
        ensure(system and key in CHOICES)
        ensure(value in CHOICES[key], "Неизвестный провайдер", 422)
        ensure(
            not any(CATALOG[k][3] == key for k in enabled),
            "Сначала отключите зависимые модули",
            409,
        )
        ensure(body.confirmed or value == "disabled", "Подтвердите выбор", 409)
        cfg[key] = value
        audit += f".{key}.{value}"
    elif action == "pause":
        ensure(key in CATALOG)
        if s.yandex_relay and key in {"mail_auto", "calendar_auto"}:
            automatic = set(prefs.get("automatic", []))
            ensure(
                body.enabled or (body.confirmed and key in enabled),
                "Подтвердите автоматическую синхронизацию",
                409,
            )
            (automatic.discard if body.enabled else automatic.add)(key)
            prefs["automatic"] = sorted(automatic)
        paused = set(prefs.get("paused", []))
        (paused.add if body.enabled else paused.discard)(key)
        prefs["paused"] = sorted(paused)
        audit += f".{key}.{body.enabled}"
    elif action == "consent":
        ensure(not body.enabled or body.confirmed, "Нужно явное согласие", 422)
        prefs["consent"] = body.enabled
        audit += f".{body.enabled}"
    elif action == "wizard":
        ensure(system)
        prefs["step"] = body.step
    elif action == "organization":
        ensure(admin)
        ensure(0 < len(value) <= 200, "Проверьте название", 422)
        (await db.get(Organization, p.organization_id)).name = value
    elif action == "profile":
        ensure(value in ZONES, "Выберите часовой пояс из списка", 422)
        ensure(
            (body.start, body.start_minute) < (body.end, body.end_minute),
            "Конец рабочего дня должен быть позже начала",
            422,
        )
        ensure(len(set(body.weekdays)) == len(body.weekdays), "Дни не должны повторяться", 422)
        notification = await db.get(
            NotificationSettingsRecord, (p.organization_id, p.user_id), with_for_update=True
        )
        if notification and notification.timezone == prefs.get("timezone", "Europe/Moscow"):
            notification.timezone = value
        prefs.update(
            timezone=value,
            start=body.start,
            end=body.end,
            start_minute=body.start_minute,
            end_minute=body.end_minute,
            weekdays=sorted(body.weekdays)
            if "weekdays" in body.model_fields_set
            else prefs.get("weekdays", list(range(5))),
        )
    elif action in ("access", "role"):
        ensure(admin and body.target and body.target != user.id)
        other = await db.get(User, body.target, with_for_update=True)
        ensure(
            other
            and other.organization_id == p.organization_id
            and other.access_role != "system"
            and (system or other.access_role == "user")
        )
        if action == "role":
            ensure(system and value in ("user", "organization"))
            other.access_role = value
        else:
            other.is_active = body.enabled
        await db.execute(delete(AuthSession).where(AuthSession.user_id == other.id))
        audit += f".{other.id}." + (value if action == "role" else str(body.enabled))
    elif action in ("password", "create"):
        ensure(action == "password" or admin)
        ensure(
            body.password and 12 <= len(body.password.get_secret_value()) <= 1024,
            "Пароль от 12 до 1024 символов",
            422,
        )
        if action == "password":
            ensure(
                request.app.state.login_rate_limiter.allow("password:" + str(user.id)),
                "Слишком много попыток",
                429,
            )
            ensure(
                body.current
                and await asyncio.to_thread(
                    verify_password, body.current.get_secret_value(), user.password_hash
                ),
                "Неверный текущий пароль",
            )
        else:
            ensure("@" in value and " " not in value, "Проверьте адрес", 422)
        encoded = await asyncio.to_thread(hash_password, body.password.get_secret_value())
        if action == "create":
            db.add(
                User(organization_id=p.organization_id, email=value.lower(), password_hash=encoded)
            )
        else:
            user.password_hash = encoded
    if action in ("password", "revoke"):
        token = request.cookies[s.session_cookie_name]
        await db.execute(
            delete(AuthSession).where(
                AuthSession.user_id == p.user_id,
                AuthSession.token_hash != hash_session_token(token),
            )
        )
    if action == "toggle" and not body.enabled and "vectors" not in enabled:
        stop = getattr(request.app.state.semantic_embeddings, "stop", None)
        if stop:
            await stop()
    if action in ("organization", "profile", "credential") and "step" in body.model_fields_set:
        ensure(system)
        prefs["step"] = body.step
    policy.config = cfg
    user.preferences = prefs
    db.add(ControlEvent(action=audit, actor=user.id, organization_id=user.organization_id))
    try:
        await db.commit()
    except IntegrityError:
        raise HTTPException(409, "Пользователь уже существует") from None
    return {"ok": True}
