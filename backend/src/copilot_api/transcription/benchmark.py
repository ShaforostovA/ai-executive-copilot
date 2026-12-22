"""Reproducible local benchmark of the real faster-whisper engine (CPU and CUDA).

* Audio is synthetic (Russian TTS by espeak-ng from a fixed invented meeting script, so the
  reference text is known exactly) or a file the operator explicitly declares as permitted test
  audio. Real meeting recordings are never used.
* Weights are never downloaded: the provider runs with `allow_download=False`
  (`local_files_only=True`); a model that is not on disk is reported as `unavailable`.
* Each model × device is loaded once (load time is measured separately) and then run through the
  same `TranscriptionPipeline` as the worker (normalize → chunks → transcribe), so the numbers
  include ffmpeg and chunking. Peak RSS of this process and, on CUDA, peak GPU memory used are
  sampled in the background.
* The JSON report contains no transcript text by default (only metrics), so it can be attached
  to an issue; `--keep-text` adds the hypothesis for manual inspection of synthetic audio.

CLI: `python backend/scripts/benchmark_transcription.py --help`.
"""

import asyncio
import hashlib
import importlib
import os
import platform
import shutil
import statistics
import subprocess  # noqa: S404 - fixed argument lists, no shell
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from copilot_api.transcription.audio import UploadLimits
from copilot_api.transcription.evaluation import char_error_rate, name_metrics, word_error_rate
from copilot_api.transcription.hardware import HardwareProfile, detect_hardware
from copilot_api.transcription.media import MediaTools
from copilot_api.transcription.pipeline import JobSpec, PipelineConfig, TranscriptionPipeline
from copilot_api.transcription.provider import TranscriptionError
from copilot_api.transcription.whisper import FasterWhisperProvider, WhisperConfig

try:  # POSIX only; on Windows the benchmark falls back to psutil / process_time
    import resource
except ImportError:  # pragma: no cover - Windows
    resource = None  # type: ignore[assignment]

# Invented meeting: names, numbers and dates are fictional; reused for CER/WER.
SYNTHETIC_SCRIPT: tuple[str, ...] = (
    "Коллеги, добрый день, начинаем планерку по запуску нового сервиса.",
    "Сначала короткий статус по бюджету первого квартала.",
    "Решение: бюджет на рекламу утверждаем в размере двух миллионов рублей.",
    "Мария, подготовь медиаплан до пятницы и отправь его всем участникам.",
    "Игорь, проверь договор с подрядчиком и согласуй сроки поставки.",
    "Нужно обновить презентацию для совета директоров к пятнадцатому декабря.",
    "Вопрос: переносим ли мы запуск мобильного приложения на январь?",
    "Договорились вернуться к этому вопросу на следующей неделе.",
    "Спасибо всем, встреча окончена.",
)


@dataclass(frozen=True)
class BenchmarkAudio:
    path: Path
    source: str  # "synthetic-espeak-ng" | "operator-provided"
    reference: str | None
    sha256: str


@dataclass
class RunMetrics:
    wall_seconds: float
    rtf: float
    cpu_seconds: float
    peak_rss_mb: float
    peak_gpu_mb: float | None
    segments: int
    chunks: int
    timings_ms: dict[str, int]
    warnings: list[str]
    wer: float | None = None
    cer: float | None = None
    names: dict[str, int] | None = None
    text: str | None = None


@dataclass
class CaseResult:
    model: str
    device_requested: str
    status: str  # "ok" | "refused" | "unavailable" | "failed"
    reason: str | None = None
    device: str | None = None
    compute_type: str | None = None
    cpu_threads: int | None = None
    load_seconds: float | None = None
    load_peak_rss_mb: float | None = None
    runs: list[RunMetrics] = field(default_factory=list)

    def summary(self) -> dict[str, float | None]:
        if not self.runs:
            return {}

        def median(values: Sequence[float | None]) -> float | None:
            present = [v for v in values if v is not None]
            return round(statistics.median(present), 4) if present else None

        return {
            "median_wall_seconds": median([r.wall_seconds for r in self.runs]),
            "median_rtf": median([r.rtf for r in self.runs]),
            "max_peak_rss_mb": max(r.peak_rss_mb for r in self.runs),
            "max_peak_gpu_mb": median([r.peak_gpu_mb for r in self.runs]),
            "median_wer": median([r.wer for r in self.runs]),
            "median_cer": median([r.cer for r in self.runs]),
        }


# --- audio ---------------------------------------------------------------------------------------


def synthetic_reference(repeats: int) -> str:
    return " ".join(SYNTHETIC_SCRIPT * max(1, repeats))


def make_synthetic_audio(
    target: Path,
    repeats: int = 1,
    *,
    espeak: str = "espeak-ng",
    voice: str = "ru",
    words_per_minute: int = 150,
    runner: Callable[..., Any] = subprocess.run,
) -> BenchmarkAudio:
    """Synthesize the fixed script `repeats` times (≈ 40 s per repeat at 150 wpm)."""
    if shutil.which(espeak) is None and runner is subprocess.run:
        raise RuntimeError(
            f"{espeak} is not installed; install it (apt install espeak-ng) or pass --audio "
            "with --audio-permitted for an explicitly permitted test file."
        )
    reference = synthetic_reference(repeats)
    target.parent.mkdir(parents=True, exist_ok=True)
    runner(
        [espeak, "-v", voice, "-s", str(words_per_minute), "-w", str(target), reference],
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=600,
    )
    return BenchmarkAudio(target, "synthetic-espeak-ng", reference, _sha256(target))


def operator_audio(path: Path, reference_path: Path | None, *, permitted: bool) -> BenchmarkAudio:
    if not permitted:
        raise RuntimeError(
            "Pass --audio-permitted to confirm that this file is synthetic or explicitly "
            "permitted test audio (never a real meeting recording)."
        )
    reference = reference_path.read_text(encoding="utf-8-sig") if reference_path else None
    if reference is not None and not reference.strip():
        raise ValueError("Reference must contain speech.")
    return BenchmarkAudio(path, "operator-provided", reference, _sha256(path))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --- resource sampling ---------------------------------------------------------------------------


def _windows_rss_mb() -> float:
    if os.name != "nt":
        return 0.0
    import ctypes
    from ctypes.wintypes import DWORD

    class ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", DWORD),
            ("PageFaultCount", DWORD),
            *(
                (name, ctypes.c_size_t)
                for name in (
                    "PeakWorkingSetSize",
                    "WorkingSetSize",
                    "QuotaPeakPagedPoolUsage",
                    "QuotaPagedPoolUsage",
                    "QuotaPeakNonPagedPoolUsage",
                    "QuotaNonPagedPoolUsage",
                    "PagefileUsage",
                    "PeakPagefileUsage",
                )
            ),
        ]

    counters = ProcessMemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    get_process = ctypes.windll.kernel32.GetCurrentProcess
    get_process.restype = ctypes.c_void_p
    get_memory = ctypes.windll.psapi.GetProcessMemoryInfo
    get_memory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, DWORD]
    get_memory.restype = ctypes.c_int
    if get_memory(get_process(), ctypes.byref(counters), counters.cb):
        return counters.PeakWorkingSetSize / (1024 * 1024)
    return 0.0


def _rss_mb() -> float:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    except OSError:
        pass
    try:
        import psutil  # optional

        return psutil.Process().memory_info().rss / (1024 * 1024)
    except ImportError:
        pass
    if resource is None:  # pragma: no cover - Windows without psutil
        return _windows_rss_mb()
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


def _gpu_used_mb() -> float | None:
    if shutil.which("nvidia-smi") is None:
        return None
    try:
        output = subprocess.run(  # noqa: S603, S607 - fixed argument list
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
        return float(sum(float(v) for v in output.split()))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


class PeakSampler:
    """Samples RSS (and GPU memory when asked) in a daemon thread; keeps the maxima."""

    def __init__(self, gpu: bool, interval: float = 0.1) -> None:
        self.gpu = gpu
        self.interval = interval
        self.peak_rss_mb = _rss_mb()
        self.peak_gpu_mb: float | None = _gpu_used_mb() if gpu else None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        tick = 0
        while not self._stop.wait(self.interval):
            self.peak_rss_mb = max(self.peak_rss_mb, _rss_mb())
            tick += 1
            if self.gpu and tick % 5 == 0 and (used := _gpu_used_mb()) is not None:
                self.peak_gpu_mb = max(self.peak_gpu_mb or 0.0, used)

    def __enter__(self) -> "PeakSampler":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self.peak_rss_mb = round(max(self.peak_rss_mb, _rss_mb()), 1)


def _cpu_seconds() -> float:
    if resource is None:  # pragma: no cover - Windows: own process only, ffmpeg not included
        return time.process_time()
    usage = resource.getrusage(resource.RUSAGE_SELF)
    children = resource.getrusage(resource.RUSAGE_CHILDREN)  # ffmpeg
    return usage.ru_utime + usage.ru_stime + children.ru_utime + children.ru_stime


# --- benchmark -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class BenchmarkOptions:
    models: tuple[str, ...]
    devices: tuple[str, ...]
    model_dir: Path | None = None
    model_paths: dict[str, Path] = field(default_factory=dict)
    repeats: int = 2
    beam_size: int = 1
    vad_filter: bool = True
    chunk_minutes: int = 10
    overlap_seconds: int = 2
    names: tuple[str, ...] = ()
    language: str = "ru"
    allow_slow_cpu: bool = False
    reserve_mb: int = 1024
    work_dir: Path = field(
        default_factory=lambda: Path(tempfile.gettempdir()) / "copilot-transcription-benchmark"
    )
    keep_text: bool = False
    max_eval_chars: int = 6_000  # CER is O(n²) in pure Python; longer texts report WER only


def run_benchmark(
    audio: BenchmarkAudio,
    options: BenchmarkOptions,
    *,
    hardware: HardwareProfile | None = None,
    module_loader: Callable[[str], Any] = importlib.import_module,
    media: MediaTools | None = None,
) -> dict[str, Any]:
    hardware = hardware or detect_hardware()
    media = media or MediaTools()
    duration = asyncio.run(media.probe(audio.path)).duration_seconds
    cases: list[CaseResult] = []
    for model in options.models:
        for device in options.devices:
            cases.append(
                _run_case(audio, duration, model, device, options, hardware, module_loader, media)
            )
    return {
        "schema": "copilot.rc8.transcription-benchmark/1",
        "environment": _environment(hardware, module_loader),
        "audio": {
            "source": audio.source,
            "sha256": audio.sha256,
            "duration_seconds": round(duration, 3),
            "has_reference": audio.reference is not None,
        },
        "options": {
            "models": list(options.models),
            "devices": list(options.devices),
            "repeats": options.repeats,
            "beam_size": options.beam_size,
            "vad_filter": options.vad_filter,
            "chunk_minutes": options.chunk_minutes,
            "overlap_seconds": options.overlap_seconds,
            "language": options.language,
            "allow_slow_cpu": options.allow_slow_cpu,
            "downloads": "disabled",
        },
        "cases": [{**asdict(case), "summary": case.summary()} for case in cases],
    }


def _run_case(
    audio: BenchmarkAudio,
    duration: float,
    model: str,
    device: str,
    options: BenchmarkOptions,
    hardware: HardwareProfile,
    module_loader: Callable[[str], Any],
    media: MediaTools,
) -> CaseResult:
    provider = FasterWhisperProvider(
        WhisperConfig(
            model=model,
            model_dir=options.model_dir,
            model_path=options.model_paths.get(model),
            device=device,
            allow_download=False,  # never, whatever the caller passes
            allow_slow_cpu=options.allow_slow_cpu,
            beam_size=options.beam_size,
            vad_filter=options.vad_filter,
            reserve_mb=options.reserve_mb,
        ),
        hardware=hardware,
        module_loader=module_loader,
    )
    plan = provider.plan()
    case = CaseResult(
        model=model,
        device_requested=device,
        status="ok",
        device=plan.device,
        compute_type=plan.compute_type,
        cpu_threads=plan.cpu_threads,
    )
    if not plan.allowed:
        case.status, case.reason = "refused", plan.reason
        return case
    use_gpu = plan.device == "cuda"
    started = time.perf_counter()
    try:
        with PeakSampler(use_gpu) as sampler:
            provider._load()  # noqa: SLF001 - load time is a metric of its own
    except TranscriptionError as error:
        case.status, case.reason = "unavailable", str(error)
        return case
    case.load_seconds = round(time.perf_counter() - started, 3)
    case.load_peak_rss_mb = sampler.peak_rss_mb

    pipeline = TranscriptionPipeline(
        provider,
        media,
        work_root=options.work_dir,
        config=PipelineConfig(
            limits=UploadLimits(max_duration_seconds=8 * 60 * 60),
            chunk_ms=options.chunk_minutes * 60_000,
            overlap_ms=options.overlap_seconds * 1000,
        ),
    )
    for index in range(max(1, options.repeats)):
        cpu_before = _cpu_seconds()
        started = time.perf_counter()
        try:
            with PeakSampler(use_gpu) as sampler:
                result = asyncio.run(
                    pipeline.run(
                        JobSpec(
                            f"bench-{model}-{device}-{index}", audio.path, language=options.language
                        )
                    )
                )
        except TranscriptionError as error:
            case.status, case.reason = "failed", f"{error.code}: {error}"
            break
        wall = time.perf_counter() - started
        hypothesis = result.transcript.text
        wer = cer = None
        if audio.reference is not None:
            if len(audio.reference) <= options.max_eval_chars * 4:
                wer = round(word_error_rate(audio.reference, hypothesis), 4)
            if len(audio.reference) <= options.max_eval_chars:
                cer = round(char_error_rate(audio.reference, hypothesis), 4)
        case.runs.append(
            RunMetrics(
                wall_seconds=round(wall, 3),
                rtf=round(wall / duration, 4),
                cpu_seconds=round(_cpu_seconds() - cpu_before, 3),
                peak_rss_mb=sampler.peak_rss_mb,
                peak_gpu_mb=sampler.peak_gpu_mb,
                segments=len(result.transcript.segments),
                chunks=result.chunks,
                timings_ms=dict(result.timings_ms),
                warnings=list(result.warnings),
                wer=wer,
                cer=cer,
                names=name_metrics(audio.reference, hypothesis, options.names)
                if options.names and audio.reference
                else None,
                text=hypothesis if options.keep_text else None,
            )
        )
    return case


def _version(module_loader: Callable[[str], Any], name: str) -> str | None:
    try:
        return str(getattr(module_loader(name), "__version__", "unknown"))
    except ImportError:
        return None


def _cpu_model() -> str | None:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or None


def _tool_version(tool: str, flag: str) -> str | None:
    if shutil.which(tool) is None:
        return None
    output = subprocess.run(  # noqa: S603 - fixed argument list
        [tool, flag], capture_output=True, text=True, timeout=10, check=False
    ).stdout
    return output.splitlines()[0].strip() if output else None


def _ffmpeg_version() -> str | None:
    return _tool_version("ffmpeg", "-version")


def _environment(hardware: HardwareProfile, module_loader: Callable[[str], Any]) -> dict:
    return {
        "hardware": asdict(hardware),
        "cpu_model": _cpu_model(),
        "os": platform.platform(),
        "python": platform.python_version(),
        "faster_whisper": _version(module_loader, "faster_whisper"),
        "ctranslate2": _version(module_loader, "ctranslate2"),
        "ffmpeg": _ffmpeg_version(),
        "espeak_ng": _tool_version("espeak-ng", "--version"),
        "omp_num_threads": os.environ.get("OMP_NUM_THREADS"),
    }
