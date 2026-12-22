"""Private GigaChat transport ledger. No prompts, payloads, response text or headers."""

import asyncio
import json
import os
import time
from collections import Counter
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx

from copilot_api.infrastructure.gigachat.errors import (
    GigaChatConfigurationError,
    GigaChatResponseError,
)


@dataclass
class Operation:
    organization_id: UUID | None
    owner_id: UUID | None
    purpose: str
    id: UUID = field(default_factory=uuid4)
    attempts: Counter = field(default_factory=Counter)
    last: tuple[Path, dict] | None = None


_current: ContextVar[Operation | None] = ContextVar("ai_operation", default=None)


@contextmanager
def batch():
    parent = _current.get()
    with operation(
        parent.organization_id if parent else None,
        parent.owner_id if parent else None,
        parent.purpose if parent else "embeddings",
    ):
        yield


@contextmanager
def operation(organization_id, owner_id, purpose):
    op = Operation(organization_id, owner_id, purpose)
    token = _current.set(op)
    try:
        yield
    except GigaChatResponseError:
        if op.last is not None:
            path, event = op.last
            if event["result"] == "success":
                event["result"] = "invalid_response"
                _save(path, event)
        raise
    finally:
        _current.reset(token)


def journal_dir(settings):
    if settings.ai_usage_dir:
        return settings.ai_usage_dir
    if settings.pilot_budget_dir:
        return settings.pilot_budget_dir / "usage"
    if settings.environment == "production":
        return Path.home() / ".copilot-ai-usage"
    return None


def _save(path, event):
    temp = path.with_suffix(".tmp")
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with temp.open("x", encoding="utf8") as file:
            os.chmod(temp, 0o600)
            json.dump(event, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    except OSError as exc:
        raise GigaChatConfigurationError(
            "Cannot persist AI usage. Check storage before retry."
        ) from exc


def _tokens(payload):
    if not isinstance(payload, dict):
        return {}

    def valid(value):
        return type(value) is int and 0 <= value < 2**63

    usage = payload.get("usage")
    fields = ("prompt_tokens", "completion_tokens", "total_tokens")
    result = {k: usage[k] for k in fields if isinstance(usage, dict) and valid(usage.get(k))}
    if "total_tokens" not in result:
        if all(k in result for k in fields[:2]):
            result["total_tokens"] = result[fields[0]] + result[fields[1]]
        elif isinstance(payload.get("data"), list) and payload["data"]:
            counts = [v.get("usage") for v in payload["data"] if isinstance(v, dict)]
            if len(counts) == len(payload["data"]) and all(
                isinstance(v, dict) and valid(v.get("prompt_tokens")) for v in counts
            ):
                result["total_tokens"] = result["prompt_tokens"] = sum(
                    v["prompt_tokens"] for v in counts
                )
    return result


@asynccontextmanager
async def attempt(settings, url):
    root = journal_dir(settings)
    if root is None:
        yield lambda response: None
        return
    op = _current.get() or Operation(None, None, "unattributed")
    category = "completions"
    model = settings.gigachat_model
    if url == str(settings.gigachat_oauth_url):
        category, model = "oauth", None
    elif url == str(settings.gigachat_embeddings_url):
        category, model = "embeddings", settings.gigachat_embedding_model
    op.attempts[category] += 1
    request_id = str(uuid4())
    path = root / (request_id + ".json")
    event = dict(
        request_id=request_id,
        operation_id=str(op.id),
        organization_id=str(op.organization_id) if op.organization_id else None,
        owner_id=str(op.owner_id) if op.owner_id else None,
        purpose=op.purpose,
        category=category,
        model=model,
        attempt=op.attempts[category],
        started_at=datetime.now(UTC).isoformat(),
        result="pending",
    )
    await asyncio.to_thread(_save, path, event)
    started = time.monotonic()

    def received(response):
        event.update(
            status=response.status_code, result="success" if response.is_success else "http_error"
        )
        if category != "oauth":
            try:
                payload = response.json()
            except (ValueError, RecursionError):
                if response.is_success:
                    event["result"] = "invalid_json"
            else:
                event.update(_tokens(payload))
                if category == "embeddings" and "prompt_tokens" in event:
                    event.setdefault("total_tokens", event["prompt_tokens"])

    try:
        yield received
    except httpx.TimeoutException:
        event["result"] = "timeout"
        raise
    except httpx.RequestError:
        event["result"] = "network_error"
        raise
    except asyncio.CancelledError:
        event["result"] = "cancelled"
        raise
    finally:
        event["duration_ms"] = round((time.monotonic() - started) * 1000)
        await asyncio.to_thread(_save, path, event)
        op.last = (path, event)
