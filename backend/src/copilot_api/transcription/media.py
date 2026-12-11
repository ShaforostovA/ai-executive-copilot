"""ffprobe / ffmpeg wrapper for the transcription worker: probe, normalize, cut chunks.

Media parsing is the riskiest step, so it runs only in the worker, as a separate process with
an argument list (no shell), a file-only protocol whitelist (no network fetches from crafted
playlists), a single thread, a timeout and cooperative cancellation (the process is killed).
"""

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path

from copilot_api.transcription.provider import (
    CancellationToken,
    NoAudioError,
    TranscriptionCancelledError,
    TranscriptionRejectedError,
    TranscriptionUnavailableError,
)

TARGET_SAMPLE_RATE = 16_000
_POLL_SECONDS = 0.2
_STDERR_LIMIT = 4_000


@dataclass(frozen=True)
class MediaInfo:
    duration_seconds: float
    audio_codec: str | None
    sample_rate: int | None
    channels: int | None
    has_video: bool

    @property
    def duration_ms(self) -> int:
        return int(round(self.duration_seconds * 1000))


def parse_probe(payload: dict) -> MediaInfo:
    """Pure parser of `ffprobe -print_format json -show_format -show_streams` output."""
    streams = payload.get("streams") or []
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    if not audio:
        raise NoAudioError("The file contains no audio stream.")
    first = audio[0]
    duration = None
    for source in (payload.get("format") or {}, first):
        try:
            duration = float(source.get("duration"))
            break
        except (TypeError, ValueError):
            continue
    if duration is None or duration <= 0:
        raise NoAudioError("The audio stream has no measurable duration.")

    def _int(value) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    return MediaInfo(
        duration_seconds=duration,
        audio_codec=first.get("codec_name"),
        sample_rate=_int(first.get("sample_rate")),
        channels=_int(first.get("channels")),
        has_video=any(
            s.get("codec_type") == "video"
            and not (s.get("disposition") or {}).get("attached_pic")  # cover art is not video
            for s in streams
        ),
    )


class MediaTools:
    def __init__(
        self,
        ffmpeg: str = "ffmpeg",
        ffprobe: str = "ffprobe",
        *,
        timeout_seconds: float = 900,
        threads: int = 1,
    ) -> None:
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        self.timeout_seconds = timeout_seconds
        self.threads = threads

    async def probe(self, source: Path, cancel: CancellationToken | None = None) -> MediaInfo:
        stdout = await self._run(
            [
                self.ffprobe,
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(source),
            ],
            cancel,
            timeout=60,
        )
        try:
            payload = json.loads(stdout or b"{}")
        except json.JSONDecodeError as error:
            raise TranscriptionRejectedError(
                "ffprobe returned an unreadable description."
            ) from error
        return parse_probe(payload)

    def _ffmpeg_base(self) -> list[str]:
        return [
            self.ffmpeg,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-threads",
            str(self.threads),
            "-protocol_whitelist",
            "file",
        ]

    async def normalize(
        self, source: Path, target: Path, cancel: CancellationToken | None = None
    ) -> Path:
        """First audio stream → 16 kHz mono FLAC (lossless, ~3× smaller than PCM WAV)."""
        await self._run(
            [
                *self._ffmpeg_base(),
                "-i",
                str(source),
                "-map",
                "0:a:0",
                "-vn",
                "-sn",
                "-dn",
                "-ac",
                "1",
                "-ar",
                str(TARGET_SAMPLE_RATE),
                "-c:a",
                "flac",
                str(target),
            ],
            cancel,
        )
        return target

    async def cut(
        self,
        source: Path,
        target: Path,
        start_ms: int,
        end_ms: int,
        cancel: CancellationToken | None = None,
    ) -> Path:
        """Sample-accurate cut of the normalized file (re-encode, FLAC is cheap)."""
        await self._run(
            [
                *self._ffmpeg_base(),
                "-i",
                str(source),
                "-ss",
                f"{start_ms / 1000:.3f}",
                "-to",
                f"{end_ms / 1000:.3f}",
                "-ac",
                "1",
                "-ar",
                str(TARGET_SAMPLE_RATE),
                "-c:a",
                "flac",
                str(target),
            ],
            cancel,
        )
        return target

    async def _run(
        self, args: list[str], cancel: CancellationToken | None, timeout: float | None = None
    ) -> bytes:
        limit = timeout or self.timeout_seconds
        try:
            process = await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as error:
            raise TranscriptionUnavailableError(
                f"{Path(args[0]).name} is not installed."
            ) from error
        communicate = asyncio.ensure_future(process.communicate())
        loop = asyncio.get_running_loop()
        deadline = loop.time() + limit
        try:
            while not communicate.done():
                if cancel is not None and cancel.cancelled:
                    raise TranscriptionCancelledError(cancel.reason or "cancelled")
                if loop.time() > deadline:
                    raise TranscriptionUnavailableError("Media processing timed out.")
                await asyncio.wait({communicate}, timeout=_POLL_SECONDS)
        except BaseException:
            if process.returncode is None:
                process.kill()
            await asyncio.gather(communicate, return_exceptions=True)
            raise
        stdout, stderr = communicate.result()
        if process.returncode != 0:
            # stderr may quote file metadata; keep it out of exception messages and logs.
            _ = stderr[:_STDERR_LIMIT]
            raise TranscriptionRejectedError("The audio file could not be decoded.")
        return stdout
