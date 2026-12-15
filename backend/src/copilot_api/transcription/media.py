"""ffprobe / ffmpeg wrapper for the transcription worker: probe, normalize, cut chunks.

Media parsing is the riskiest step, so it runs only in the worker, as a separate process with
an argument list (no shell), a file-only protocol whitelist (no network fetches from crafted
playlists), a single thread, a per-allocation memory cap, bounded output capture, a timeout and
cooperative cancellation (the whole process group is killed and reaped).

Container metadata is untrusted: a crafted header can claim one minute for hours of audio, so
`normalize` also caps the decoded duration (`-t`) and the output size (`-fs`), and the pipeline
re-probes the normalized FLAC (whose duration ffmpeg itself wrote) before transcribing.
"""

import asyncio
import contextlib
import json
import os
import signal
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
_STDOUT_LIMIT = 1_000_000  # ffprobe JSON for a sane file is a few KB
_MAX_ALLOC_BYTES = 256 * 1024 * 1024  # largest single allocation ffmpeg/ffprobe may make
_KILL_GRACE_SECONDS = 5.0
# 16 kHz mono 16-bit PCM; FLAC output is never larger than this plus small framing overhead.
PCM_BYTES_PER_SECOND = TARGET_SAMPLE_RATE * 2


class MediaTimeoutError(TranscriptionRejectedError):
    """ffmpeg/ffprobe ran far past any sane processing time: treated as a hostile/broken file.

    Normalizing an hour of audio takes ~15 s on one core, so the default 900 s limit is ~60×
    headroom; retrying such a file would only burn the VPS CPU again.
    """

    code = "media_timeout"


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
            "-max_alloc",
            str(_MAX_ALLOC_BYTES),
            "-threads",
            str(self.threads),
            "-protocol_whitelist",
            "file",
        ]

    async def normalize(
        self,
        source: Path,
        target: Path,
        cancel: CancellationToken | None = None,
        *,
        max_seconds: float | None = None,
    ) -> Path:
        """First audio stream → 16 kHz mono FLAC (lossless, ~2–3× smaller than PCM WAV).

        `max_seconds` caps the decoded audio regardless of what the container claims; the caller
        re-probes the result and rejects it if it reached the cap.
        """
        bounds: list[str] = []
        if max_seconds is not None:
            # One extra second so that "exactly at the limit" and "over the limit" differ.
            limit = max_seconds + 1
            bounds = [
                "-t",
                f"{limit:.3f}",
                "-fs",
                str(int(limit * PCM_BYTES_PER_SECOND) + 1_000_000),
            ]
        await self._run(
            [
                *self._ffmpeg_base(),
                "-i",
                str(source),
                *bounds,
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
                # Own process group: a kill reaches any helper the binary (or a wrapper script
                # configured as ffmpeg_path) may have spawned, not just the direct child.
                start_new_session=os.name == "posix",
            )
        except FileNotFoundError as error:
            raise TranscriptionUnavailableError(
                f"{Path(args[0]).name} is not installed."
            ) from error
        assert process.stdout is not None and process.stderr is not None
        # Bounded capture: a corrupt file can make ffmpeg print an error per packet (millions of
        # lines); keep the head and drain the rest so the pipe never blocks the process.
        stdout_task = asyncio.ensure_future(_read_bounded(process.stdout, _STDOUT_LIMIT))
        stderr_task = asyncio.ensure_future(_read_bounded(process.stderr, _STDERR_LIMIT))
        waiter = asyncio.ensure_future(process.wait())
        loop = asyncio.get_running_loop()
        deadline = loop.time() + limit
        try:
            while not waiter.done():
                if cancel is not None and cancel.cancelled:
                    raise TranscriptionCancelledError(cancel.reason or "cancelled")
                if loop.time() > deadline:
                    raise MediaTimeoutError("Media processing timed out.")
                await asyncio.wait({waiter}, timeout=_POLL_SECONDS)
            stdout, stdout_overflow = await stdout_task
            _stderr, _ = await stderr_task
        except BaseException:
            await _kill_and_reap(process, waiter)
            for task in (stdout_task, stderr_task):
                task.cancel()
            await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)
            raise
        if process.returncode != 0:
            # stderr may quote file metadata; it never goes into exception messages or logs.
            raise TranscriptionRejectedError("The audio file could not be decoded.")
        if stdout_overflow:
            raise TranscriptionRejectedError("The media description is too large.")
        return stdout


async def _read_bounded(stream: asyncio.StreamReader, limit: int) -> tuple[bytes, bool]:
    """Read a pipe to EOF keeping at most `limit` bytes; report whether anything was dropped."""
    kept = bytearray()
    overflow = False
    while chunk := await stream.read(65_536):
        room = limit - len(kept)
        if room > 0:
            kept += chunk[:room]
        if len(chunk) > room:
            overflow = True
    return bytes(kept), overflow


async def _kill_and_reap(process: asyncio.subprocess.Process, waiter: asyncio.Future) -> None:
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:  # pragma: no cover - Windows developer machines
                process.kill()
    # Reap the child even if our own task is being cancelled, so no zombie is left behind.
    with contextlib.suppress(BaseException):
        await asyncio.wait_for(asyncio.shield(waiter), _KILL_GRACE_SECONDS)
