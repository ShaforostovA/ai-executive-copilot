"""SpeechKit v1, bounded PCM frames. Never replay a possibly accepted billable POST."""

import asyncio
from pathlib import Path

import httpx
from sqlalchemy import text

from copilot_api.transcription.audio import AudioFormat
from copilot_api.transcription.provider import (
    CancellationToken,
    NoAudioError,
    ProviderCapabilities,
    Transcript,
    TranscriptionRejectedError,
    TranscriptSegment,
)

URL = "https://stt.api.cloud.yandex.net/speech/v1/stt:recognize"
FRAME = 25 * 16000 * 2


class SpeechKit:
    name = "speechkit"
    capabilities = ProviderCapabilities(
        frozenset({AudioFormat.FLAC}),
        frozenset({"ru"}),
        480 * 60,
        1024**3,
        False,
        False,
        "Yandex SpeechKit",
    )

    def __init__(self, settings):
        self.settings = settings
        self.job = None
        self.factory = None
        self.index = 0

    async def reserve(self):
        if not self.job or not self.factory:
            raise TranscriptionRejectedError()
        async with self.factory() as db, db.begin():
            await db.execute(text("select pg_advisory_xact_lock(23122604)"))
            params = {
                "org": self.job.organization_id,
                "uid": self.job.owner_id,
                "op": f"speechkit.{self.job.job_id}.{self.index}",
            }
            if await db.scalar(
                text("select exists(select 1 from control_events where action=:op)"), params
            ):
                raise TranscriptionRejectedError()
            org, user = (
                await db.execute(
                    text("""select count(*),count(*) filter(where actor=:uid) from control_events
            where organization_id=:org and created_at>=current_date and action like 'speechkit.%'"""),
                    params,
                )
            ).one()
            if (
                user >= self.settings.speechkit_daily_chunks
                or org >= self.settings.speechkit_org_daily_chunks
            ):
                raise TranscriptionRejectedError()
            await db.execute(
                text(
                    "insert into control_events(actor,organization_id,action) values (:uid,:org,:op)"
                ),
                params,
            )
            self.index += 1

    async def recognize(self, client, pcm, cancel):
        await self.reserve()
        for attempt in range(3):
            cancel.raise_if_cancelled()
            try:
                reply = await client.post(
                    URL,
                    params={"lang": "ru-RU", "format": "lpcm", "sampleRateHertz": 16000},
                    content=pcm,
                )
                if reply.status_code != 429:
                    reply.raise_for_status()
                    result = reply.json()["result"]
                    if not isinstance(result, str):
                        raise TranscriptionRejectedError()
                    return result.strip()
            except (httpx.ConnectTimeout, httpx.ConnectError):
                pass
            except (httpx.HTTPError, ValueError, TypeError, KeyError):
                raise TranscriptionRejectedError() from None
            if attempt < 2:
                await asyncio.sleep(2**attempt)
        raise TranscriptionRejectedError()

    async def transcribe(self, request, *, cancel=None, progress=None):
        from copilot_api.services.control import key_for

        value = key_for("speechkit")
        token = value.get_secret_value() if value else None
        if not token or request.language not in ("ru", "ru-RU"):
            raise TranscriptionRejectedError()
        cancel = cancel or CancellationToken()
        pos = 0
        segments = []
        process = await asyncio.create_subprocess_exec(
            self.settings.ffmpeg_path,
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(Path(request.audio_path)),
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "pipe:1",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with httpx.AsyncClient(
                headers={
                    "Authorization": "Api-Key " + token,
                    "Content-Type": "application/octet-stream",
                },
                timeout=httpx.Timeout(45, connect=6),
                trust_env=False,
            ) as client:
                while True:
                    cancel.raise_if_cancelled()
                    try:
                        frame = await asyncio.wait_for(process.stdout.readexactly(FRAME), 30)
                    except asyncio.IncompleteReadError as exc:
                        frame = exc.partial
                    if not frame:
                        break
                    message = await self.recognize(client, frame, cancel)
                    end = pos + len(frame) // 32
                    if message:
                        segments.append(TranscriptSegment(pos, end, message))
                    pos = end
                    if progress:
                        progress(min(1, pos / (request.duration_ms or (pos + 25000))))
            if await asyncio.wait_for(process.wait(), 10):
                raise TranscriptionRejectedError()
        finally:
            if process.returncode is None:
                process.kill()
                await process.communicate()
        if not segments:
            raise NoAudioError()
        return Transcript("ru", pos, tuple(segments), self.name, "general")
