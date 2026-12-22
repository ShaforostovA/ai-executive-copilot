"""Synthetic test audio for RC8 (generated tones and silence; no real meeting recordings)."""

import math
import struct
import wave
from pathlib import Path


def write_wav(
    path: Path,
    seconds: float,
    *,
    rate: int = 16_000,
    channels: int = 1,
    frequency: float = 440.0,
) -> Path:
    frames = int(seconds * rate)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(channels)
        output.setsampwidth(2)
        output.setframerate(rate)
        chunk = []
        for i in range(frames):
            value = int(6000 * math.sin(2 * math.pi * frequency * i / rate))
            chunk.append(struct.pack("<" + "h" * channels, *([value] * channels)))
        output.writeframes(b"".join(chunk))
    return path


def directory_link(link: Path, target: Path) -> None:
    """Use a real NTFS directory junction when Windows denies unprivileged symlinks."""
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
        assert link.is_junction()
