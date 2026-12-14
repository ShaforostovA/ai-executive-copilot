"""Transcription worker: claims jobs from a JobSource and runs the pipeline outside FastAPI.

`JobSource` is the seam for storage and topology:
* `InMemoryJobSource` — tests and the local CLI (this stage, no database tables yet);
* PostgreSQL queue (RC8.2, after the RC4/RC5 migration merge) — `FOR UPDATE SKIP LOCKED`, lease;
* HTTP source for an external compute node (RC8.5) — the node talks to the API with a service
  token and never gets database access.

Cancellation: the owner's cancel request and the job timeout both set a CancellationToken that
the pipeline checks between steps, chunks, segments and while ffmpeg runs.
"""

import asyncio
import logging
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from copilot_api.transcription.pipeline import (
    JobSpec,
    PipelineResult,
    TranscriptionPipeline,
    sweep_stale_work_dirs,
)
from copilot_api.transcription.provider import (
    CancellationToken,
    TranscriptionCancelledError,
    TranscriptionError,
    TranscriptionUnavailableError,
)
from copilot_api.transcription.schemas import ProcessingStage

logger = logging.getLogger(__name__)


class JobOutcome(StrEnum):
    READY = "READY"
    FAILED = "FAILED"
    RETRY = "RETRY"
    CANCELLED = "CANCELLED"


@dataclass
class ClaimedJob:
    spec: JobSpec
    attempts: int = 0  # attempts already made before this one


class JobSource(Protocol):
    async def claim(self) -> ClaimedJob | None: ...

    async def progress(self, job_id: str, stage: ProcessingStage, percent: int) -> None: ...

    async def cancel_requested(self, job_id: str) -> bool: ...

    async def complete(self, job_id: str, result: PipelineResult) -> None: ...

    async def fail(self, job_id: str, outcome: JobOutcome, error_code: str) -> None: ...


@dataclass
class InMemoryJobSource:
    queue: deque[ClaimedJob] = field(default_factory=deque)
    cancelled: set[str] = field(default_factory=set)
    results: dict[str, PipelineResult] = field(default_factory=dict)
    failures: dict[str, tuple[JobOutcome, str]] = field(default_factory=dict)
    progress_log: list[tuple[str, ProcessingStage, int]] = field(default_factory=list)

    def submit(self, spec: JobSpec) -> None:
        self.queue.append(ClaimedJob(spec))

    async def claim(self) -> ClaimedJob | None:
        return self.queue.popleft() if self.queue else None

    async def progress(self, job_id: str, stage: ProcessingStage, percent: int) -> None:
        self.progress_log.append((job_id, stage, percent))

    async def cancel_requested(self, job_id: str) -> bool:
        return job_id in self.cancelled

    async def complete(self, job_id: str, result: PipelineResult) -> None:
        self.results[job_id] = result

    async def fail(self, job_id: str, outcome: JobOutcome, error_code: str) -> None:
        # A database source re-queues RETRY with backoff and attempts + 1.
        self.failures[job_id] = (outcome, error_code)


@dataclass(frozen=True)
class WorkerConfig:
    job_timeout_seconds: float = 2 * 60 * 60
    cancel_poll_seconds: float = 5.0
    idle_sleep_seconds: float = 5.0
    max_attempts: int = 3
    # Work root to sweep for directories orphaned by a killed worker (None: do not sweep).
    sweep_work_dir: Path | None = None


class TranscriptionWorker:
    def __init__(
        self,
        source: JobSource,
        pipeline: TranscriptionPipeline,
        config: WorkerConfig | None = None,
    ) -> None:
        self.source = source
        self.pipeline = pipeline
        self.config = config or WorkerConfig()
        self.current: CancellationToken | None = None

    async def run_once(self) -> JobOutcome | None:
        try:
            job = await self.source.claim()
        except Exception as error:  # noqa: BLE001 - back off and try again, do not exit
            logger.warning("Claiming a transcription job failed: %s", type(error).__name__)
            return None
        if job is None:
            return None
        spec = job.spec
        cancel = CancellationToken()
        self.current = cancel
        watcher = asyncio.create_task(self._watch(spec.job_id, cancel))
        last_reported: list[int] = [-1]
        pending: set[asyncio.Task] = set()

        def report(stage: ProcessingStage, percent: int) -> None:
            if percent - last_reported[0] >= 5 or stage is ProcessingStage.DONE:
                last_reported[0] = percent
                task = asyncio.get_running_loop().create_task(
                    self.source.progress(spec.job_id, stage, percent)
                )
                pending.add(task)
                task.add_done_callback(pending.discard)

        try:
            result = await self.pipeline.run(spec, cancel=cancel, progress=report)
        except TranscriptionCancelledError:
            reason = cancel.reason or "cancelled"
            if reason == "timeout":
                outcome, code = JobOutcome.FAILED, "timeout"
            elif reason == "shutdown":  # worker stopping: the job is picked up again later
                outcome, code = JobOutcome.RETRY, "worker_shutdown"
            else:
                outcome, code = JobOutcome.CANCELLED, "cancelled"
        except TranscriptionUnavailableError as error:
            retry = job.attempts + 1 < self.config.max_attempts
            outcome, code = (JobOutcome.RETRY if retry else JobOutcome.FAILED), error.code
        except TranscriptionError as error:
            outcome, code = JobOutcome.FAILED, error.code
        except Exception as error:  # noqa: BLE001 - one bad job must not stop the worker
            logger.error("Transcription job crashed: %s", type(error).__name__)
            outcome, code = JobOutcome.FAILED, "unknown"
        else:
            await asyncio.gather(*pending, return_exceptions=True)
            try:
                await self.source.complete(spec.job_id, result)
            except Exception as error:  # noqa: BLE001 - e.g. the database is briefly down
                # The result is lost; the job is handed back and recomputed (writes are
                # idempotent per job in RC8.2). Never let a storage error stop the worker.
                logger.error("Saving a transcription result failed: %s", type(error).__name__)
                outcome, code = JobOutcome.RETRY, "result_store_failed"
            else:
                return JobOutcome.READY
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
            self.current = None
        await asyncio.gather(*pending, return_exceptions=True)
        try:
            await self.source.fail(spec.job_id, outcome, code)
        except Exception as error:  # noqa: BLE001 - the lease expires and the job is reclaimed
            logger.error("Recording a job outcome failed: %s", type(error).__name__)
        return outcome

    async def _watch(self, job_id: str, cancel: CancellationToken) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.config.job_timeout_seconds
        while not cancel.cancelled:
            if loop.time() >= deadline:
                cancel.cancel("timeout")
                return
            try:
                if await self.source.cancel_requested(job_id):
                    cancel.cancel("cancelled")
                    return
            except Exception:  # noqa: BLE001 - a flaky source must not kill the job
                logger.warning("Cancel check failed; will retry")
            await asyncio.sleep(min(self.config.cancel_poll_seconds, 1.0 + deadline - loop.time()))

    async def run_forever(self, stop: asyncio.Event) -> None:
        """Sequential by design: one heavy job at a time per worker process (VPS budget).

        On stop (SIGTERM) the running job is cancelled cooperatively and handed back as RETRY.
        """

        async def cancel_on_stop() -> None:
            await stop.wait()
            if self.current is not None:
                self.current.cancel("shutdown")

        if self.config.sweep_work_dir is not None:
            sweep_stale_work_dirs(
                self.config.sweep_work_dir, older_than_seconds=self.config.job_timeout_seconds * 2
            )
        stopper = asyncio.create_task(cancel_on_stop())
        try:
            while not stop.is_set():
                outcome = await self.run_once()
                if outcome is None:
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=self.config.idle_sleep_seconds)
                    except TimeoutError:
                        pass
        finally:
            stopper.cancel()
            await asyncio.gather(stopper, return_exceptions=True)
