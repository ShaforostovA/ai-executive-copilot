"""CPU/GPU/RAM detection and a conservative plan for running a local Whisper model.

Container-aware: Docker CPU and memory limits (cgroup v2, then v1) win over host values, so the
worker on the 2 vCPU / 3.8 GiB VPS sees its real budget. CUDA is detected through ctranslate2
only when it is installed; torch is never imported. Detection is cheap and loads no model.
"""

import importlib
import math
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

FileReader = Callable[[str], str | None]


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None


@dataclass(frozen=True)
class HardwareProfile:
    cpu_count: int
    memory_total_mb: int
    memory_available_mb: int
    cuda_devices: int
    cuda_source: str  # "ctranslate2" | "not_installed" | "error"


def _cgroup_cpus(read: FileReader) -> int | None:
    raw = read("/sys/fs/cgroup/cpu.max")  # v2: "<quota> <period>" or "max <period>"
    if raw:
        quota, _, period = raw.partition(" ")
        if quota != "max" and period:
            try:
                return max(1, math.ceil(int(quota) / int(period)))
            except ValueError:
                return None
        return None
    quota = read("/sys/fs/cgroup/cpu/cpu.cfs_quota_us")  # v1
    period = read("/sys/fs/cgroup/cpu/cpu.cfs_period_us")
    try:
        if quota and period and int(quota) > 0:
            return max(1, math.ceil(int(quota) / int(period)))
    except ValueError:
        return None
    return None


def _cgroup_memory_mb(read: FileReader) -> int | None:
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        raw = read(path)
        if raw and raw != "max":
            try:
                value = int(raw)
            except ValueError:
                continue
            if value < 1 << 50:  # v1 reports a huge number when unlimited
                return value // (1024 * 1024)
    return None


def _windows_memory_mb() -> tuple[int, int]:
    if os.name != "nt":
        return 0, 0
    import ctypes
    from ctypes.wintypes import DWORD

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", DWORD),
            ("dwMemoryLoad", DWORD),
            ("ullTotalPhys", ctypes.c_uint64),
            ("ullAvailPhys", ctypes.c_uint64),
            ("ullTotalPageFile", ctypes.c_uint64),
            ("ullAvailPageFile", ctypes.c_uint64),
            ("ullTotalVirtual", ctypes.c_uint64),
            ("ullAvailVirtual", ctypes.c_uint64),
            ("ullAvailExtendedVirtual", ctypes.c_uint64),
        ]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return 0, 0
    return status.ullTotalPhys // (1024 * 1024), status.ullAvailPhys // (1024 * 1024)


def _meminfo_mb(read: FileReader) -> tuple[int, int]:
    total = available = 0
    for line in (read("/proc/meminfo") or "").splitlines():
        name, _, rest = line.partition(":")
        value = rest.strip().split(" ")[0]
        if name == "MemTotal" and value.isdigit():
            total = int(value) // 1024
        elif name == "MemAvailable" and value.isdigit():
            available = int(value) // 1024
    if total == 0:
        return _windows_memory_mb()
    return total, available or total


def _cuda_devices() -> tuple[int, str]:
    try:
        ctranslate2 = importlib.import_module("ctranslate2")
    except ImportError:
        return 0, "not_installed"
    try:
        return int(ctranslate2.get_cuda_device_count()), "ctranslate2"
    except Exception:  # noqa: BLE001 - a broken driver must not crash the worker
        return 0, "error"


def detect_hardware(
    read: FileReader = _read,
    cpu_affinity: Callable[[], int] | None = None,
    cuda_probe: Callable[[], tuple[int, str]] = _cuda_devices,
) -> HardwareProfile:
    if cpu_affinity is None:
        try:
            host_cpus = len(os.sched_getaffinity(0))
        except AttributeError:  # Windows/macOS development machines
            host_cpus = os.cpu_count() or 1
    else:
        host_cpus = cpu_affinity()
    limited_cpus = _cgroup_cpus(read)
    cpus = min(host_cpus, limited_cpus) if limited_cpus else host_cpus
    total, available = _meminfo_mb(read)
    limit = _cgroup_memory_mb(read)
    if limit is not None and (total == 0 or limit < total):
        total = limit
        available = min(available, limit) if available else limit
    devices, source = cuda_probe()
    return HardwareProfile(
        cpu_count=max(1, cpus),
        memory_total_mb=total,
        memory_available_mb=available,
        cuda_devices=devices,
        cuda_source=source,
    )


@dataclass(frozen=True)
class ModelRequirement:
    """Approximate peak memory of faster-whisper int8 inference incl. runtime (to be measured)."""

    cpu_ram_mb: int
    gpu_vram_mb: int
    min_cpus_for_cpu_mode: int


MODEL_REQUIREMENTS: dict[str, ModelRequirement] = {
    "tiny": ModelRequirement(cpu_ram_mb=600, gpu_vram_mb=600, min_cpus_for_cpu_mode=1),
    "base": ModelRequirement(cpu_ram_mb=800, gpu_vram_mb=800, min_cpus_for_cpu_mode=1),
    "small": ModelRequirement(cpu_ram_mb=1600, gpu_vram_mb=1200, min_cpus_for_cpu_mode=2),
    "medium": ModelRequirement(cpu_ram_mb=3200, gpu_vram_mb=2200, min_cpus_for_cpu_mode=4),
    "large-v3-turbo": ModelRequirement(cpu_ram_mb=3500, gpu_vram_mb=1800, min_cpus_for_cpu_mode=8),
    "large-v3": ModelRequirement(cpu_ram_mb=5000, gpu_vram_mb=3500, min_cpus_for_cpu_mode=8),
}
# Kept free for PostgreSQL, the API and the OS when the worker shares a host with them.
DEFAULT_RESERVE_MB = 1024


@dataclass(frozen=True)
class EnginePlan:
    allowed: bool
    device: str  # "cpu" | "cuda"
    compute_type: str
    cpu_threads: int
    reason: str


def plan_local_engine(
    profile: HardwareProfile,
    model: str,
    *,
    device: str = "auto",
    reserve_mb: int = DEFAULT_RESERVE_MB,
    allow_slow_cpu: bool = False,
) -> EnginePlan:
    """Decide whether and how a model may run here; refuse instead of risking OOM on the VPS."""
    requirement = MODEL_REQUIREMENTS.get(model)
    if requirement is None:
        return EnginePlan(False, "cpu", "int8", 1, f"unknown model '{model}'")
    use_cuda = device == "cuda" or (device == "auto" and profile.cuda_devices > 0)
    if device == "cuda" and profile.cuda_devices == 0:
        return EnginePlan(False, "cuda", "int8_float16", 1, "CUDA requested but no GPU detected")
    if use_cuda:
        # VRAM is not visible without NVML; the requirement table is the documented minimum.
        if profile.memory_available_mb < 1500 + reserve_mb:
            return EnginePlan(False, "cuda", "int8_float16", 1, "not enough RAM for the runtime")
        return EnginePlan(
            True,
            "cuda",
            "int8_float16",
            min(4, profile.cpu_count),
            f"GPU; model needs about {requirement.gpu_vram_mb} MB VRAM",
        )
    needed = requirement.cpu_ram_mb + reserve_mb
    if profile.memory_available_mb < needed:
        return EnginePlan(
            False,
            "cpu",
            "int8",
            1,
            f"needs ~{needed} MB available RAM, have {profile.memory_available_mb} MB",
        )
    if profile.cpu_count < requirement.min_cpus_for_cpu_mode and not allow_slow_cpu:
        return EnginePlan(
            False,
            "cpu",
            "int8",
            profile.cpu_count,
            f"needs ≥{requirement.min_cpus_for_cpu_mode} CPUs for usable speed, have "
            f"{profile.cpu_count}",
        )
    # Leave one core to the rest of the host when there is more than one.
    threads = max(1, profile.cpu_count - 1) if profile.cpu_count > 2 else 1
    return EnginePlan(True, "cpu", "int8", threads, "CPU int8")
