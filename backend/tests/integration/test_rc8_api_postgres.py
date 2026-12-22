# ruff: noqa: F811  (pytest fixtures imported from rc8_support)
"""RC8.2 HTTP API on PostgreSQL: mock vertical slice, IDOR, CSRF, upload limits, Range."""

import asyncio
import os
import shutil
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from rc8_support import (  # noqa: F401
    PASSWORD,
    create_owner,
    database_url,
    factory,
    job_source,
    rc8_migrated,
    write_wav,
)

from copilot_api.core.config import Settings
from copilot_api.main import create_app
from copilot_api.transcription.runtime import build_pipeline
from copilot_api.transcription.settings import TranscriptionSettings
from copilot_api.transcription.storage import AudioStorage
from copilot_api.transcription.worker import JobOutcome, TranscriptionWorker

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg/ffprobe not installed"),
]
ORIGIN = {"Origin": "http://testserver"}
BASE = "/api/v1/meetings"


def transcription_settings(tmp_path: Path, **overrides: object) -> TranscriptionSettings:
    values: dict[str, object] = {
        "provider": "mock",
        "diarization": "mock",
        "storage_dir": tmp_path / "store",
        "work_dir": tmp_path / "work",
        "storage_min_free_percent": 0,
        "isolation": "inprocess",
        "max_upload_mb": 5,
    }
    values.update(overrides)
    return TranscriptionSettings(_env_file=None, **values)  # type: ignore[call-arg]


def client_for(settings: TranscriptionSettings) -> TestClient:
    app = create_app(
        Settings(
            _env_file=None,
            environment="test",
            database_url=os.environ["COPILOT_TEST_DATABASE_URL"],
            use_demo_repository=False,
            session_cookie_secure=False,
        )
    )
    app.state.transcription_settings = settings
    return TestClient(app, headers=ORIGIN)


def login(client: TestClient, principal) -> None:  # noqa: ANN001
    response = client.post(
        "/api/v1/auth/login",
        json={
            "organization_slug": principal.organization_slug,
            "email": principal.email,
            "password": PASSWORD,
        },
    )
    assert response.status_code == 200, response.text


def create_payload(size: int, **overrides: object) -> dict:
    payload = {
        "title": "Синтетическая планерка",
        "file_name": "planerka.wav",
        "size_bytes": size,
        "meeting_at": "2026-12-14T10:00:00+05:00",
        "consent_confirmed": True,
        "consent_text_version": "2026-12-14",
        "retention_policy": "keep_for_playback",
    }
    payload.update(overrides)
    return payload


async def run_worker(factory, settings: TranscriptionSettings) -> JobOutcome | None:  # noqa: ANN001
    storage = AudioStorage(settings.storage_dir, 0)
    worker = TranscriptionWorker(
        job_source(factory, storage), build_pipeline(settings, settings.work_dir)
    )
    return await worker.run_once()


async def test_mock_vertical_slice_with_isolation_and_range(factory, tmp_path) -> None:  # noqa: ANN001
    alice, _ = await create_owner(factory, "alice@example.test")
    mallory, _ = await create_owner(factory, "mallory@example.test")
    settings = transcription_settings(tmp_path)
    audio = write_wav(tmp_path / "synthetic.wav", 12.0, rate=8_000).read_bytes()

    with client_for(settings) as client:
        login(client, alice)
        caps = client.get(f"{BASE}/capabilities").json()
        assert caps["enabled"] and caps["mock_transcription"]
        assert [o["policy"] for o in caps["retention_options"]] == [
            "delete_after_processing",
            "keep_for_playback",
            "custom",
        ]
        # Consent is mandatory and versioned.
        no_consent = create_payload(len(audio))
        no_consent.pop("consent_confirmed")
        assert client.post(f"{BASE}/recordings", json=no_consent).status_code == 422
        stale = client.post(
            f"{BASE}/recordings", json=create_payload(len(audio), consent_text_version="old")
        )
        assert stale.json()["error"]["code"] == "consent_version_unknown"
        too_big = client.post(f"{BASE}/recordings", json=create_payload(6 * 1024 * 1024))
        assert too_big.status_code == 413

        created = client.post(
            f"{BASE}/recordings",
            json=create_payload(len(audio), meeting_at="2026-12-14T00:30:00+05:00"),
        )
        assert created.status_code == 201, created.text
        recording_id = created.json()["recording"]["recording_id"]
        url = created.json()["upload_url"]
        assert created.json()["recording"]["meeting_timezone"] == "+05:00"

        headers = {"Content-Type": "application/octet-stream"}
        no_origin = TestClient(client.app)
        no_origin.cookies = client.cookies
        assert no_origin.put(url, content=audio, headers=headers).status_code == 403
        assert client.put(url, content=audio).status_code == 415
        mismatch = client.put(url, content=audio[:-10], headers=headers)
        assert mismatch.json()["error"]["code"] == "size_mismatch"
        not_audio = client.put(url, content=b"%PDF" + b"\0" * (len(audio) - 4), headers=headers)
        assert not_audio.status_code == 422
        assert not list((settings.storage_dir / "incoming").iterdir())  # partial file removed

        uploaded = client.put(url, content=audio, headers=headers)
        assert uploaded.status_code == 202, uploaded.text
        assert uploaded.json()["status"] == "UPLOADED"
        assert client.put(url, content=audio, headers=headers).json()["error"]["code"] == (
            "already_uploaded"
        )

        # IDOR: another tenant sees nothing and can change nothing.
        login(client, mallory)
        assert client.get(f"{BASE}/recordings").json()["items"] == []
        for method, path in (
            ("GET", f"/recordings/{recording_id}"),
            ("GET", f"/recordings/{recording_id}/audio"),
            ("GET", f"/recordings/{recording_id}/transcript"),
            ("GET", f"/recordings/{recording_id}/minutes"),
            ("GET", f"/recordings/{recording_id}/export"),
            ("POST", f"/recordings/{recording_id}/cancel"),
            ("POST", f"/recordings/{recording_id}/retry"),
            ("DELETE", f"/recordings/{recording_id}"),
            ("DELETE", f"/recordings/{recording_id}/audio"),
        ):
            assert client.request(method, BASE + path).status_code == 404, path
        assert client.put(url, content=audio, headers=headers).status_code == 404
        login(client, alice)

    assert await run_worker(factory, settings) is JobOutcome.READY

    with client_for(settings) as client:
        login(client, alice)
        recording = client.get(f"{BASE}/recordings/{recording_id}").json()
        assert recording["status"] == "READY" and recording["mock_transcript"]
        assert recording["audio_available"] and recording["audio_retained_until"]
        transcript = client.get(f"{BASE}/recordings/{recording_id}/transcript").json()
        segments = transcript["segments"]
        assert segments and transcript["mock_transcript"]
        first = segments[0]
        edited = client.put(
            f"{BASE}/recordings/{recording_id}/segments/{first['segment_id']}",
            json={"text": "Исправленная фраза"},
        ).json()
        assert edited["segment_id"] == first["segment_id"] and edited["edited"]
        if transcript["speakers"]:
            label = transcript["speakers"][0]["label"]
            renamed = client.put(
                f"{BASE}/recordings/{recording_id}/speakers", json={"names": {label: "Анна"}}
            )
            assert renamed.json()[0]["display_name"] == "Анна"

        minutes = client.get(f"{BASE}/recordings/{recording_id}/minutes").json()
        assert minutes["schema_version"] == 1 and not minutes["stale"]
        added = client.post(
            f"{BASE}/recordings/{recording_id}/minutes/items",
            json={
                "kind": "action_item",
                "text": "Проверить расшифровку",
                "assignee": "Анна",
                "source_segment_ids": [first["segment_id"]],
            },
        )
        assert added.status_code == 201
        item = next(i for i in added.json()["action_items"] if i["origin"] == "user")
        assert item["review_status"] == "confirmed"
        assert item["sources"][0]["segment_id"] == first["segment_id"]
        foreign = client.post(
            f"{BASE}/recordings/{recording_id}/minutes/items",
            json={"kind": "decision", "text": "x", "source_segment_ids": [str(uuid4())]},
        )
        assert foreign.json()["error"]["code"] == "invalid_source"
        regenerated = client.post(f"{BASE}/recordings/{recording_id}/minutes/regenerate")
        assert any(i["item_id"] == item["item_id"] for i in regenerated.json()["action_items"])

        dashboard_items = client.get(f"{BASE}/action-items")
        assert dashboard_items.status_code == 200
        dashboard_item = next(
            value for value in dashboard_items.json() if value["item_id"] == item["item_id"]
        )
        assert dashboard_item["text"] == "Проверить расшифровку"
        assert dashboard_item["review_status"] == "confirmed"
        assert dashboard_item["mock_transcript"] is True
        path = f"{BASE}/recordings/{recording_id}/minutes/items/{item['item_id']}"
        assert client.post(f"{path}/complete").status_code == 200
        assert client.post(f"{path}/complete").status_code == 200
        assert client.get(f"{BASE}/action-items").json() == [
            x for x in dashboard_items.json() if x["item_id"] != item["item_id"]
        ]
        assert client.post(f"{path}/restore").status_code == 200
        restored = next(
            row
            for row in client.get(f"{BASE}/action-items").json()
            if row["item_id"] == item["item_id"]
        )
        assert restored["updated_at"] >= dashboard_item["updated_at"]
        assert {**dashboard_item, "updated_at": restored["updated_at"]} == restored
        login(client, mallory)
        assert client.get(f"{BASE}/action-items").json() == []
        login(client, alice)

        full = client.get(f"{BASE}/recordings/{recording_id}/audio")
        assert full.status_code == 200 and full.content == audio
        assert full.headers["cache-control"] == "private, no-store"
        part = client.get(
            f"{BASE}/recordings/{recording_id}/audio", headers={"Range": "bytes=0-99"}
        )
        assert part.status_code == 206 and part.content == audio[:100]
        assert part.headers["content-range"] == f"bytes 0-99/{len(audio)}"

        export = client.get(f"{BASE}/recordings/{recording_id}/export?format=md")
        assert export.status_code == 200 and "## Расшифровка" in export.text
        assert "Исправленная фраза" in export.text and "mock" in export.text
        assert "attachment" in export.headers["content-disposition"]
        plain = client.get(f"{BASE}/recordings/{recording_id}/export?format=txt")
        assert plain.status_code == 200 and "Исправленная фраза" in plain.text
        assert "## Расшифровка" not in plain.text
        assert (
            plain.headers["content-disposition"] == 'attachment; filename="meeting-2026-12-14.txt"'
        )
        assert (
            export.headers["content-disposition"] == 'attachment; filename="meeting-2026-12-14.md"'
        )
        assert "no-store" in plain.headers["cache-control"]

        assert client.delete(f"{BASE}/recordings/{recording_id}").status_code == 204
        assert client.get(f"{BASE}/recordings/{recording_id}").status_code == 404
        stored = list((settings.storage_dir / "audio").rglob("*"))
        assert [p for p in stored if p.is_file()] == []


async def test_disabled_transcription_answers_503(factory, tmp_path) -> None:  # noqa: ANN001
    alice, _ = await create_owner(factory)
    with client_for(transcription_settings(tmp_path, provider="disabled")) as client:
        login(client, alice)
        assert client.get(f"{BASE}/capabilities").json()["enabled"] is False
        response = client.post(f"{BASE}/recordings", json=create_payload(1000))
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "transcription_disabled"


async def test_subprocess_isolation_kills_the_job_on_cancel(factory, tmp_path) -> None:  # noqa: ANN001
    from copilot_api.transcription.pipeline import JobSpec
    from copilot_api.transcription.provider import CancellationToken, TranscriptionCancelledError
    from copilot_api.transcription.runtime import SubprocessPipeline

    settings = transcription_settings(tmp_path)
    audio = write_wav(tmp_path / "isolated.wav", 12.0, rate=8_000)
    pipeline = SubprocessPipeline(settings, tmp_path / "work")
    result = await pipeline.run(JobSpec("isolated", audio))
    assert result.transcript.provider == "mock" and result.transcript.segments
    cancel = CancellationToken()
    asyncio.get_running_loop().call_later(0.05, cancel.cancel, "cancelled")
    with pytest.raises(TranscriptionCancelledError):
        await pipeline.run(JobSpec("killed", audio), cancel=cancel)
    assert list((tmp_path / "work").iterdir()) == []  # run dirs removed after the kill
