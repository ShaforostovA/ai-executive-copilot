import json
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr

from copilot_api.core.config import Settings
from copilot_api.infrastructure.gigachat.errors import (
    GigaChatAuthenticationError,
    GigaChatConfigurationError,
    GigaChatNetworkError,
    GigaChatRateLimitError,
    GigaChatResponseError,
    GigaChatServiceUnavailableError,
    GigaChatTimeoutError,
    LiveCompletionCounterError,
    LiveCompletionLimitError,
)
from copilot_api.infrastructure.gigachat.provider import GigaChatProvider
from copilot_api.schemas.common import DataOrigin
from copilot_api.schemas.dashboard import SourceDetail

_ANALYSIS = {
    "score": 82,
    "summary": "Synthetic summary from model",
    "importance_reason": "Synthetic deadline",
    "next_step": "Review the synthetic request",
}


@pytest.fixture
def provider_settings() -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        gigachat_credentials=SecretStr("test-credentials"),
        gigachat_timeout_seconds=1.0,
    )


@pytest.fixture
def synthetic_source() -> SourceDetail:
    return SourceDetail(
        source_id=UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
        tenant_id=UUID("11111111-1111-4111-8111-111111111111"),
        owner_id=UUID("22222222-2222-4222-8222-222222222222"),
        external_id="synthetic-test-001",
        source_type="synthetic",
        title="Synthetic title",
        content="Synthetic content only",
        source_timestamp=datetime(2026, 11, 25, 12, 0, tzinfo=UTC),
        source_url=None,
        data_origin=DataOrigin.DEMO,
    )


def oauth_response(
    token: str = "token-1",
    expires_at: int | None = None,
) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "access_token": token,
            "expires_at": expires_at or int(time.time()) + 1800,
        },
    )


def completion_response(analysis: dict[str, object] | str | None = None) -> httpx.Response:
    value = _ANALYSIS if analysis is None else analysis
    content = value if isinstance(value, str) else json.dumps(value)
    return httpx.Response(
        200,
        json={"choices": [{"message": {"role": "assistant", "content": content}}]},
    )


@pytest.mark.asyncio
async def test_successful_analysis_and_oauth_contract(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        return completion_response()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatProvider(provider_settings, client=client)
        result = await provider.analyze(synthetic_source)

    assert result.data_origin is DataOrigin.LIVE
    assert result.source_id == synthetic_source.source_id
    assert result.source_timestamp == synthetic_source.source_timestamp
    assert result.score == 82
    assert result.importance_reason == "Synthetic deadline"
    assert len(requests) == 2
    UUID(requests[0].headers["RqUID"])
    assert requests[0].headers["Authorization"] == "Basic test-credentials"
    completion_request = json.loads(requests[1].content)
    assert completion_request["model"] == "GigaChat-2"
    assert completion_request["response_format"]["type"] == "json_schema"
    assert completion_request["response_format"]["strict"] is True


@pytest.mark.asyncio
async def test_access_token_is_reused(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
) -> None:
    oauth_calls = 0
    completion_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls, completion_calls
        if request.url.path == "/api/v2/oauth":
            oauth_calls += 1
            return oauth_response()
        completion_calls += 1
        return completion_response()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatProvider(provider_settings, client=client)
        await provider.analyze(synthetic_source)
        await provider.analyze(synthetic_source)

    assert oauth_calls == 1
    assert completion_calls == 2


@pytest.mark.asyncio
async def test_access_token_is_refreshed_near_expiry(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
) -> None:
    oauth_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls
        if request.url.path == "/api/v2/oauth":
            oauth_calls += 1
            return oauth_response(
                token=f"token-{oauth_calls}",
                expires_at=int(time.time()) + 5,
            )
        return completion_response()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatProvider(provider_settings, client=client)
        await provider.analyze(synthetic_source)
        await provider.analyze(synthetic_source)

    assert oauth_calls == 2


@pytest.mark.asyncio
async def test_401_refreshes_token_and_retries_once(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
) -> None:
    oauth_calls = 0
    completion_calls = 0
    request_ids: list[str] = []
    bearer_tokens: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls, completion_calls
        if request.url.path == "/api/v2/oauth":
            oauth_calls += 1
            request_ids.append(request.headers["RqUID"])
            return oauth_response(token=f"token-{oauth_calls}")
        completion_calls += 1
        bearer_tokens.append(request.headers["Authorization"])
        if completion_calls == 1:
            return httpx.Response(401)
        return completion_response()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatProvider(provider_settings, client=client)
        result = await provider.analyze(synthetic_source)

    assert result.data_origin is DataOrigin.LIVE
    assert oauth_calls == 2
    assert completion_calls == 2
    assert len(set(request_ids)) == 2
    assert bearer_tokens == ["Bearer token-1", "Bearer token-2"]


@pytest.mark.asyncio
async def test_repeated_401_raises_authentication_error(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        return httpx.Response(401)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatProvider(provider_settings, client=client)
        with pytest.raises(GigaChatAuthenticationError):
            await provider.analyze(synthetic_source)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "expected_error"),
    [
        (429, GigaChatRateLimitError),
        (503, GigaChatServiceUnavailableError),
    ],
)
async def test_completion_http_errors_are_typed(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
    status: int,
    expected_error: type[Exception],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        return httpx.Response(status, text="confidential upstream body")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatProvider(provider_settings, client=client)
        with pytest.raises(expected_error) as error:
            await provider.analyze(synthetic_source)

    assert "confidential upstream body" not in str(error.value)


@pytest.mark.asyncio
async def test_timeout_is_typed(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        raise httpx.ReadTimeout("timeout", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatProvider(provider_settings, client=client)
        with pytest.raises(GigaChatTimeoutError):
            await provider.analyze(synthetic_source)


@pytest.mark.asyncio
async def test_network_error_is_typed(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        raise httpx.ConnectError("network unavailable", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatProvider(provider_settings, client=client)
        with pytest.raises(GigaChatNetworkError):
            await provider.analyze(synthetic_source)


@pytest.mark.asyncio
async def test_invalid_model_json_is_rejected(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        return completion_response("not-json")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatProvider(provider_settings, client=client)
        with pytest.raises(GigaChatResponseError):
            await provider.analyze(synthetic_source)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "analysis",
    [
        {"score": 50, "summary": "Summary", "next_step": "Next"},
        {**_ANALYSIS, "score": 101},
    ],
)
async def test_invalid_model_structure_is_rejected(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
    analysis: dict[str, object],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        return completion_response(analysis)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatProvider(provider_settings, client=client)
        with pytest.raises(GigaChatResponseError):
            await provider.analyze(synthetic_source)


def test_missing_credentials_are_rejected() -> None:
    settings = Settings(_env_file=None, gigachat_credentials=None)
    with pytest.raises(GigaChatConfigurationError):
        GigaChatProvider(settings)


@pytest.mark.asyncio
async def test_invalid_oauth_response_is_rejected(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not-json")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatProvider(provider_settings, client=client)
        with pytest.raises(GigaChatResponseError):
            await provider.analyze(synthetic_source)


@pytest.mark.asyncio
async def test_live_limit_counts_401_retry_before_second_http_attempt(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
    tmp_path: Path,
) -> None:
    settings = provider_settings.model_copy(
        update={
            "live_acceptance_completion_limit": 1,
            "live_acceptance_completion_counter_path": tmp_path / "counter.json",
        }
    )
    completion_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal completion_calls
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        completion_calls += 1
        return httpx.Response(401)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatProvider(settings, client=client)
        with pytest.raises(LiveCompletionLimitError):
            await provider.analyze(synthetic_source)

    assert completion_calls == 1


@pytest.mark.asyncio
async def test_live_limit_counts_failed_attempt_across_provider_restart(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
    tmp_path: Path,
) -> None:
    settings = provider_settings.model_copy(
        update={
            "live_acceptance_completion_limit": 1,
            "live_acceptance_completion_counter_path": tmp_path / "counter.json",
        }
    )
    completion_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal completion_calls
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        completion_calls += 1
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        first_provider = GigaChatProvider(settings, client=client)
        with pytest.raises(GigaChatServiceUnavailableError):
            await first_provider.analyze(synthetic_source)
        restarted_provider = GigaChatProvider(settings, client=client)
        with pytest.raises(LiveCompletionLimitError):
            await restarted_provider.analyze(synthetic_source)

    assert completion_calls == 1


@pytest.mark.asyncio
async def test_corrupt_live_counter_blocks_completion_http_request(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
    tmp_path: Path,
) -> None:
    counter_path = tmp_path / "counter.json"
    counter_path.write_text("corrupted", encoding="utf-8")
    settings = provider_settings.model_copy(
        update={
            "live_acceptance_completion_limit": 1,
            "live_acceptance_completion_counter_path": counter_path,
        }
    )
    completion_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal completion_calls
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        completion_calls += 1
        return completion_response()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatProvider(settings, client=client)
        with pytest.raises(LiveCompletionCounterError):
            await provider.analyze(synthetic_source)

    assert completion_calls == 0


def test_custom_ca_bundle_preserves_certificate_verification(
    provider_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import ssl

    import certifi

    ca_bundle = tmp_path / "gigachat-ca.pem"
    first_ca = Path(certifi.where()).read_bytes().split(b"-----END CERTIFICATE-----")[0]
    ca_bundle.write_bytes(first_ca + b"-----END CERTIFICATE-----\n")
    settings = provider_settings.model_copy(update={"gigachat_ca_bundle": ca_bundle})
    client_arguments: dict[str, object] = {}

    def client_factory(**kwargs: object) -> object:
        client_arguments.update(kwargs)
        return object()

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    GigaChatProvider(settings)

    context = client_arguments["verify"]
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert len(context.get_ca_certs()) == 1
    ca_bundle.write_text("invalid")
    with pytest.raises(ssl.SSLError):
        GigaChatProvider(settings)


def test_empty_ca_bundle_uses_system_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COPILOT_GIGACHAT_CA_BUNDLE", "")

    assert Settings(_env_file=None).gigachat_ca_bundle is None


@pytest.mark.asyncio
async def test_explicit_deadline_is_bounded_by_source_text_and_timezone(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
) -> None:
    synthetic_source.content = "Согласовать договор до 20.12.2026 15:30 +03:00."
    analysis = {
        **_ANALYSIS,
        "deadline_at": "2026-12-20T15:30:00+03:00",
        "deadline_text": "20.12.2026 15:30 +03:00",
        "deadline_timezone": "+03:00",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return (
            oauth_response()
            if request.url.path == "/api/v2/oauth"
            else completion_response(analysis)
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await GigaChatProvider(provider_settings, client=client).analyze(synthetic_source)
    assert result.deadline_at.isoformat() == "2026-12-20T15:30:00+03:00"
    assert result.deadline_text == "20.12.2026 15:30 +03:00"
    assert result.deadline_timezone == "+03:00"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "deadline",
    [
        {
            "deadline_at": "2026-12-20T15:30:00+03:00",
            "deadline_text": "выдуманный срок",
        },
        {
            "deadline_at": "2026-12-20T15:30:00",
            "deadline_text": "20.12.2026 15:30 +03:00",
        },
    ],
)
async def test_deadline_rejects_hallucinated_or_naive_values(
    provider_settings: Settings,
    synthetic_source: SourceDetail,
    deadline: dict[str, str],
) -> None:
    synthetic_source.content = "Согласовать договор до 20.12.2026 15:30 +03:00."

    def handler(request: httpx.Request) -> httpx.Response:
        return (
            oauth_response()
            if request.url.path == "/api/v2/oauth"
            else completion_response({**_ANALYSIS, **deadline})
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(GigaChatResponseError):
            await GigaChatProvider(provider_settings, client=client).analyze(synthetic_source)


@pytest.mark.asyncio
async def test_pilot_reserves_before_send_persists_and_blocks_ambiguous_retry(
    provider_settings, tmp_path
):
    settings = provider_settings.model_copy(
        update={"pilot_budget_dir": tmp_path, "pilot_completions": 2}
    )
    attempts = []

    def handler(request):
        attempts.append(request)
        assert json.loads((tmp_path / "completions.json").read_text())["count"] == 1
        raise httpx.ReadTimeout("unknown result")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        for error in (GigaChatTimeoutError, GigaChatConfigurationError):
            provider = GigaChatProvider(settings, client=client)
            with pytest.raises(error):
                await provider._post(str(settings.gigachat_chat_url), headers={}, json_payload={})
        with pytest.raises(LiveCompletionLimitError):
            await provider._post(str(settings.gigachat_embeddings_url), headers={}, json_payload={})
        assert len(attempts) == 1
        files = list((tmp_path / "usage").glob("*.json"))
        assert len(files) == 1
        assert json.loads(files[0].read_text())["result"] == "timeout"


def test_read_only_pilot_status(tmp_path):
    from copilot_api.infrastructure.gigachat.live_acceptance import LiveCompletionLimiter

    path = tmp_path / "oauth.json"
    assert "нулевой" in LiveCompletionLimiter(path, 0).problem()
    limiter = LiveCompletionLimiter(path, 1)
    assert limiter.problem() is None
    assert not path.exists()
    limiter.consume()
    assert "исчерпан" in limiter.problem()
    path.write_text("invalid")
    assert "формат" in limiter.problem()
    path.with_suffix(".pending").touch()
    assert "незавершённый" in limiter.problem()
    assert path.read_text() == "invalid"


@pytest.mark.asyncio
async def test_usage_tracks_refresh_and_private_owner_costs(
    provider_settings, synthetic_source, tmp_path
):
    import runpy
    from decimal import Decimal
    from uuid import uuid4

    summarize = runpy.run_path(str(Path(__file__).parents[1] / "scripts/ai_usage.py"))["summarize"]
    settings = provider_settings.model_copy(
        update={"pilot_budget_dir": tmp_path, "pilot_oauth": 2, "pilot_completions": 2}
    )
    calls = 0

    def handler(request):
        nonlocal calls
        if request.url.path == "/api/v2/oauth":
            return oauth_response("sensitive-test-token")
        calls += 1
        if calls == 1:
            return httpx.Response(401, text="secret exchange")
        return httpx.Response(
            200,
            json={
                **completion_response().json(),
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 3,
                    "private": "secret exchange",
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await GigaChatProvider(settings, client=client).analyze(synthetic_source)
    root = tmp_path / "usage"
    raw = [p.read_text() for p in root.glob("*.json")]
    for sensitive in (
        "secret exchange",
        "sensitive-test-token",
        "test-credentials",
        synthetic_source.content,
        synthetic_source.title,
        _ANALYSIS["summary"],
    ):
        assert sensitive not in "".join(raw)
    events = [json.loads(line) for line in raw]
    assert len(events) == len({e["request_id"] for e in events}) == 4
    assert len({e["operation_id"] for e in events}) == 1
    assert all(
        e["duration_ms"] >= 0 and e["organization_id"] == str(synthetic_source.tenant_id)
        for e in events
    )
    assert summarize(root, {}, uuid4()) == []
    assert summarize(root, {}, start=datetime(2099, 1, 1).date()) == []
    rows = summarize(root, {settings.gigachat_model: Decimal("2")}, synthetic_source.owner_id)
    row = next(r for r in rows if r["category"] == "completions")
    assert row["attempts"] == 2 and row["retries"] == 1 and row["missing_total"] == 1
    assert row["results"] == {"success": 1, "http_error": 1}
    assert row["total_tokens"] == 15 and row["estimated_rub"] == "0.03"
    assert json.loads((tmp_path / "completions.json").read_text())["count"] == 2


@pytest.mark.asyncio
async def test_shared_provider_owner_context_and_embedding_batches(provider_settings, tmp_path):
    import asyncio
    from uuid import uuid4

    from copilot_api.infrastructure.gigachat.usage import operation
    from copilot_api.infrastructure.semantic.gigachat import GigaChatEmbeddingProvider

    settings = provider_settings.model_copy(
        update={
            "ai_usage_dir": tmp_path,
            "gigachat_embedding_batch_size": 1,
            "gigachat_embedding_dimension": 2,
            "gigachat_embedding_max_attempts": 1,
        }
    )

    async def handler(request):
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        await asyncio.sleep(0)
        return httpx.Response(
            200,
            json={"data": [{"index": 0, "embedding": [0.0, 1.0], "usage": {"prompt_tokens": 5}}]},
        )

    org, a, b = uuid4(), uuid4(), uuid4()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatEmbeddingProvider(settings, client=client)

        async def run(owner, purpose, count):
            with operation(org, owner, purpose):
                return await provider.embed(["private"] * count)

        await asyncio.gather(run(a, "index", 2), run(b, "search", 1))
    events = [json.loads(p.read_text()) for p in tmp_path.glob("*.json")]
    batches = [e for e in events if e["category"] == "embeddings"]
    assert len(batches) == 3 and len({e["operation_id"] for e in batches}) == 3
    assert all(e["attempt"] == 1 and e["total_tokens"] == 5 for e in batches)
    assert sorted((e["purpose"], e["owner_id"]) for e in batches) == [
        ("index", str(a)),
        ("index", str(a)),
        ("search", str(b)),
    ]


@pytest.mark.asyncio
async def test_usage_failure_prevents_unrecorded_send(provider_settings, tmp_path):
    root = tmp_path / "bad"
    root.write_text("invalid")
    settings = provider_settings.model_copy(update={"ai_usage_dir": root})
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: pytest.fail("unrecorded send"))
    ) as client:
        with pytest.raises(GigaChatConfigurationError):
            await GigaChatProvider(settings, client=client)._get_access_token()


@pytest.mark.asyncio
async def test_invalid_ai_output_keeps_metered_tokens(
    provider_settings, synthetic_source, tmp_path
):
    settings = provider_settings.model_copy(update={"ai_usage_dir": tmp_path})

    def handler(request):
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        return httpx.Response(200, json={"usage": {"total_tokens": 8}, "choices": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(GigaChatResponseError):
            await GigaChatProvider(settings, client=client).analyze(synthetic_source)
    events = [json.loads(p.read_text()) for p in tmp_path.glob("*.json")]
    failed = next(e for e in events if e["category"] == "completions")
    assert failed["result"] == "invalid_response" and failed["total_tokens"] == 8
