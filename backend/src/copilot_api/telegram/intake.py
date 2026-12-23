"""Opt-in Telegram Bot API text imports. No access to account history."""

from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select

from copilot_api.infrastructure.database.models import Organization, User
from copilot_api.infrastructure.database.repository import PostgresDashboardRepository
from copilot_api.infrastructure.gigachat.provider import GigaChatProvider
from copilot_api.infrastructure.semantic.hooks import SemanticIndexHooks
from copilot_api.schemas.auth import Principal
from copilot_api.schemas.common import DataOrigin
from copilot_api.schemas.dashboard import SourceDetail
from copilot_api.services.workflow import AnalysisWorkflowService
from copilot_api.telegram.models import TelegramLink


class MessageIntake:
    def __init__(self, core, transport, mode, bot_username=None, provider_factory=GigaChatProvider):
        self.core = core
        self.transport = transport
        self.mode = mode
        self.bot_username = bot_username
        self.provider_factory = provider_factory

    async def accept(self, session, message):
        sender = message["from"]["id"]
        chat = message["chat"]
        group = chat["type"] in ("group", "supergroup")
        if not group and (chat["type"] != "private" or chat["id"] != sender):
            return None
        text = message["text"].strip()
        if not text or message.get("sender_chat") or message["from"].get("is_bot"):
            return None
        command = text.split("@", 1)[0].lower() if not message.get("forward_origin") else ""
        toggle = command in ("/import_on", "/import_off")
        if not toggle and text.startswith("/") and not message.get("forward_origin"):
            return None
        if (
            group
            and "@" in text
            and toggle
            and text.split("@", 1)[1].lower() != (self.bot_username or "").lower()
        ):
            return None
        query = (
            select(TelegramLink, User, Organization)
            .join(User, User.id == TelegramLink.owner_id)
            .join(Organization, Organization.id == TelegramLink.organization_id)
            .where(
                User.organization_id == Organization.id,
                User.is_active.is_(True),
                TelegramLink.status == "ACTIVE",
            )
        )
        if not group or toggle:
            query = query.where(
                TelegramLink.telegram_user_id == sender, TelegramLink.chat_id == sender
            )
        key = str(chat["id"])
        if not toggle:
            query = query.where(TelegramLink.import_chats.contains([key]))
        rows = (await session.execute(query)).all()
        accepted = False
        for link, user, org in rows:
            if self.core.deployment_profile != "legacy":
                from copilot_api.services.control import SystemPolicy, active, lock

                await lock(session)
                cfg = (await session.get(SystemPolicy, 1)).config
                if not active("telegram", cfg, user.preferences, self.core):
                    continue
            if (
                group
                and command != "/import_off"
                and not await self.transport.is_chat_admin(chat["id"], link.telegram_user_id)
            ):
                continue
            if toggle:
                allowed = set(link.import_chats)
                if command == "/import_on":
                    allowed.add(key)
                else:
                    allowed.discard(key)
                link.import_chats = sorted(allowed)
                await session.commit()
                return (
                    "Импорт текста в рабочее пространство и анализ AI разрешены. /import_off — отключить."
                    if command == "/import_on"
                    else "Импорт этого чата отключён."
                )
            external = f"telegram:{key}:{message['message_id']}"
            principal = Principal(
                organization_id=org.id,
                user_id=user.id,
                organization_slug=org.slug,
                email=user.email,
            )
            repo = PostgresDashboardRepository(
                session, SemanticIndexHooks() if self.core.semantic_enabled else None
            )
            source = SourceDetail(
                source_id=uuid5(NAMESPACE_URL, f"{org.id}:{user.id}:{external}"),
                owner_id=user.id,
                tenant_id=org.id,
                external_id=external,
                source_type="telegram",
                title="Telegram · " + text.splitlines()[0][:100],
                content=text,
                source_timestamp=datetime.fromtimestamp(message["date"], UTC),
                source_url=None,
                data_origin=DataOrigin.LIVE if self.mode == "live" else DataOrigin.DEMO,
            )
            # Do not retry a possibly billed analysis on redelivery.
            if await repo.get_source_by_id(source.source_id, org.id, user.id):
                continue
            if self.core.gigachat_enabled and self.core.deployment_profile == "legacy":
                async with self.provider_factory(self.core) as provider:
                    flow = AnalysisWorkflowService(
                        repo,
                        provider,
                        self.core.gigachat_model,
                        self.core.gigachat_requests_per_minute,
                        self.core.gigachat_daily_request_limit,
                    )
                    await flow.run_source(source, principal)
            else:
                await repo.record_source_message(source)
            accepted = True
        if group:
            return None
        if accepted:
            return (
                "Сообщение обработано."
                if (self.core.gigachat_enabled and self.core.deployment_profile == "legacy")
                else "Сохранено. AI отключён."
            )
        return "Проверьте привязку и разрешение /import_on. Дубли не импортируются."
