import time
from unittest.mock import AsyncMock

import httpx
import pytest

from copilot_api.core.config import Settings
from copilot_api.services.control import CATALOG, active, admission, required
from copilot_api.transcription.provider import CancellationToken, TranscriptionRejectedError
from copilot_api.transcription.speechkit import FRAME, SpeechKit


def test_admission():
    s = Settings(_env_file=None, deployment_profile="lite")
    m = dict(
        memory=1968, available=900, average=5, peak=15, disk_free=18000, paused_until=0, cpus=1
    )
    for k in CATALOG:
        assert not active(k, {}, {}, s)
        assert not active(k, {"enabled": [k]}, {"paused": [k]}, s)
    for field, value in (
        ("disk_free", 1),
        ("average", 98),
        ("available", 100),
        ("paused_until", time.time() + 30),
    ):
        assert admission(s, {**m, field: value}, "mail", [])[0] == "BLOCKED"
    assert admission(s, None, "speech", [])[0] == "UNKNOWN"
    assert admission(s, m, "local", [])[0] == "BLOCKED"
    assert admission(s, {**m, "peak": 95}, "mail", [])[0] == "WARNING"
    assert admission(s, m, "mail", [])[0] == "ALLOWED"
    assert required("/calendar/planner/confirm", "POST") == "calendar"
    assert required("/integrations/yandex", "DELETE") is None


@pytest.mark.asyncio
async def test_stt_no_retry_after_ambiguous_timeout():
    stt = SpeechKit(None)
    stt.reserve = AsyncMock()
    client = AsyncMock()
    client.post.side_effect = httpx.ReadTimeout("timeout")
    with pytest.raises(TranscriptionRejectedError):
        await stt.recognize(client, b"audio", CancellationToken())
    assert client.post.call_count == 1 and FRAME < 1000000
    assert client.post.call_args.kwargs["params"]["lang"] == "ru-RU"


@pytest.mark.asyncio
async def test_speechkit_splitting(monkeypatch, tmp_path):
    import shutil
    import subprocess
    from types import SimpleNamespace

    from pydantic import SecretStr

    from copilot_api.services.control import vault
    from copilot_api.transcription.audio import AudioFormat
    from copilot_api.transcription.provider import TranscriptionRequest

    exe = shutil.which("ffmpeg")
    if not exe:
        pytest.skip("ffmpeg needed for FLAC framing test")
    recording = tmp_path / "test.flac"
    subprocess.run(
        [
            exe,
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono",
            "-t",
            "51",
            str(recording),
        ],
        check=True,
    )
    lengths = []

    def transport(req):
        assert req.url.host == "stt.api.cloud.yandex.net"
        assert req.headers["authorization"] == "Api-Key synthetic"
        lengths.append(len(req.content))
        return httpx.Response(200, json={"result": "тест"})

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(transport), **kw)
    )
    stt = SpeechKit(SimpleNamespace(ffmpeg_path=exe))
    stt.reserve = AsyncMock()
    token = vault.set({"speechkit": SecretStr("synthetic")})
    try:
        transcript = await stt.transcribe(TranscriptionRequest(recording, AudioFormat.FLAC))
        assert transcript.duration_ms == 51000 and len(transcript.segments) == 3
        assert lengths == [800000, 800000, 32000]
        assert stt.reserve.await_count == 3
    finally:
        vault.reset(token)


def test_all_module_dependencies_and_account_pauses(monkeypatch):
    from copilot_api.services import control

    monkeypatch.setattr(control, "reason", lambda *_: "")
    s = Settings(_env_file=None, deployment_profile="full")
    cfg = dict(text="gigachat", stt="speechkit", embedding="gigachat", enabled=list(CATALOG))
    for k in CATALOG:
        assert active(k, cfg, {"consent": True}, s)
        assert not active(k, cfg, {"consent": True, "paused": [k]}, s)
        for missing in [k, *control.dependencies(k, cfg)]:
            limited = {**cfg, "enabled": list(set(CATALOG) - {missing})}
            assert not active(k, limited, {"consent": True}, s)
    for k in [
        "speech",
        "mail_ai",
        "calendar_ai",
        "assistant",
        "planner",
        "minutes",
        "actions",
        "search",
    ]:
        assert not active(k, cfg, {}, s)


@pytest.mark.asyncio
async def test_minutes_without_action_extraction():
    from copilot_api.transcription.gigachat_minutes import GigaChatMinutesExtractor
    from copilot_api.transcription.minutes import MinutesContext
    from copilot_api.transcription.provider import Transcript, TranscriptSegment

    async def complete(messages, schema):
        assert "action_items" not in schema["properties"]
        return '{"summary":"Итог","action_items":[{"text":"Лишнее"}]}'

    service = GigaChatMinutesExtractor(complete, AsyncMock(), include_actions=False)
    result = await service.extract(
        Transcript("ru", 1000, (TranscriptSegment(0, 1000, "Итог"),), "stub", "stub"),
        MinutesContext(),
    )
    assert result.summary == "Итог" and result.action_items == []
