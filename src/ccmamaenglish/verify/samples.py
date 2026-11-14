"""Generate and read local smoke-test audio.

The samples are synthesized with macOS ``say`` and deliberately contain a
pause so the same files exercise both ASR sentence splitting and Silero VAD.
"""

from __future__ import annotations

import platform
import subprocess
import wave
from pathlib import Path

import numpy as np

from ..config import PROJECT_ROOT

SAMPLES_DIR = PROJECT_ROOT / "samples"

# kind -> (spoken text, macOS voice locale); the pause makes one file exercise
# both ASR sentence splitting and VAD segmentation.
SAMPLES = {
    "zh": ("你好。这是一个红色的苹果。[[slnc 1200]] 你喜欢苹果吗？", "zh_CN"),
    "en": ("Hello! It's a red apple. [[slnc 1200]] Do you like apples?", "en_US"),
}


def sample_path(kind: str) -> Path:
    return SAMPLES_DIR / f"hello_{kind}.wav"


def ensure_sample(kind: str = "en") -> Path:
    """Return a 16 kHz mono WAV, synthesizing it on first use (macOS only)."""
    try:
        text, language = SAMPLES[kind]
    except KeyError:
        raise ValueError(
            f"unknown sample kind: {kind!r} (expected one of {', '.join(SAMPLES)})"
        ) from None
    path = sample_path(kind)
    if path.exists():
        return path
    if platform.system() != "Darwin":
        raise RuntimeError(
            f"{path} does not exist; generate a 16 kHz mono WAV there "
            "or pass --audio with your own recording"
        )

    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    aiff = SAMPLES_DIR / f"hello_{kind}.aiff"
    command = ["say", "-o", str(aiff)]
    voice = _voice_for(language)
    if voice:
        command += ["-v", voice]
    command.append(text)
    subprocess.run(command, check=True)
    subprocess.run(
        ["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(path)],
        check=True,
    )
    aiff.unlink(missing_ok=True)
    return path


def _voice_for(language: str) -> str | None:
    """Pick an installed macOS voice for ``language``, if any."""
    try:
        listing = subprocess.run(
            ["say", "-v", "?"], check=True, capture_output=True, text=True
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    for line in listing.splitlines():
        columns = line.split()
        if len(columns) >= 2 and columns[1].startswith(language):
            return columns[0]
    return None


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    """Read a mono 16-bit PCM WAV into an int16 array."""
    with wave.open(str(path)) as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise ValueError(f"{path} must be mono 16-bit PCM")
        sample_rate = handle.getframerate()
        samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16)
    return samples, sample_rate


def write_wav(path: Path, pcm: bytes, sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm)
