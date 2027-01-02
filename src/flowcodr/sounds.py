"""Short sounds for notifications. They are worked out here, so no files have to come along."""

from __future__ import annotations

import io
import logging
import math
import sys
import threading
import wave
from array import array
from functools import lru_cache
from pathlib import Path

RATE = 44100
MAX_FILE = 20 * 1024 * 1024
NONE, WINDOWS, FILE = "none", "windows", "file"
# tones as (begin, length, pitch, strength), all in seconds and Hertz
TONES: dict[str, tuple[tuple[float, float, float, float], ...]] = {
    "drop": ((0.0, 0.16, 659.3, 0.8), (0.09, 0.42, 987.8, 0.9)),
    "chime": ((0.0, 0.5, 523.3, 0.6), (0.11, 0.5, 659.3, 0.6), (0.22, 0.7, 784.0, 0.7)),
    "bell": ((0.0, 1.0, 880.0, 0.8), (0.0, 0.7, 1760.0, 0.25), (0.0, 0.4, 2640.0, 0.12)),
    "pulse": ((0.0, 0.09, 740.0, 0.8), (0.14, 0.09, 740.0, 0.8)),
    "tick": ((0.0, 0.05, 1320.0, 0.7),),
    "low": ((0.0, 0.2, 392.0, 0.9), (0.16, 0.5, 293.7, 0.9)),
}
NAMES = (
    (NONE, "None"),
    ("drop", "Drop"),
    ("chime", "Chime"),
    ("bell", "Bell"),
    ("pulse", "Pulse"),
    ("tick", "Tick"),
    ("low", "Low"),
    (WINDOWS, "Windows"),
    (FILE, "Own file"),
)


@lru_cache(maxsize=16)
def _samples(name: str) -> array:
    """The sound at full strength."""
    tones = TONES[name]
    count = int(max(begin + length for begin, length, _, _ in tones) * RATE)
    mixed = [0.0] * count
    for begin, length, pitch, strength in tones:
        first, size = int(begin * RATE), int(length * RATE)
        step = 2 * math.pi * pitch / RATE
        rise = max(1, int(0.004 * RATE))
        for i in range(min(size, count - first)):
            # fast in, slowly out
            shape = min(1.0, i / rise) * (1 - i / size) ** 2.2
            wave_at = math.sin(step * i) + 0.18 * math.sin(2 * step * i)
            mixed[first + i] += strength * shape * wave_at
    top = max(1.0, max(map(abs, mixed)))
    return array("h", (int(value / top * 30000) for value in mixed))


def made(name: str, volume: int = 100) -> bytes:
    """One of the own sounds as a WAV file."""
    share = max(0, min(100, volume)) / 100
    # the ear hears half the strength as more than half as loud
    share = share**1.6
    samples = array("h", (int(value * share) for value in _samples(name)))
    return _packed(samples, 1, RATE)


def _packed(samples: array, channels: int, rate: int) -> bytes:
    if sys.byteorder == "big":
        samples.byteswap()
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(samples.tobytes())
    return out.getvalue()


def from_file(path: str, volume: int = 100) -> bytes:
    """A WAV file of the user. Raises OSError or ValueError when it is none."""
    file = Path(path)
    if file.stat().st_size > MAX_FILE:
        raise ValueError("The file is larger than 20 MB.")
    data = file.read_bytes()
    try:
        with wave.open(io.BytesIO(data)) as sound:
            width, channels, rate = sound.getsampwidth(), sound.getnchannels(), sound.getframerate()
            frames = sound.readframes(sound.getnframes())
    except (wave.Error, EOFError) as exc:
        raise ValueError("Not a WAV file.") from exc
    if width != 2 or volume >= 100:
        # other kinds are played as they are
        return data
    samples = array("h", frames[: len(frames) // 2 * 2])
    share = (max(0, volume) / 100) ** 1.6
    return _packed(array("h", (int(value * share) for value in samples)), channels, rate)


def play(name: str, volume: int = 100, file: str = "") -> threading.Thread | None:
    """Play a sound without waiting for it. A problem only goes to the log."""
    if name == NONE or volume <= 0 or (name not in TONES and name not in (WINDOWS, FILE)):
        return None

    def work():
        try:
            if name == WINDOWS:
                _out(None)
            else:
                _out(from_file(file, volume) if name == FILE else made(name, volume))
        except (OSError, ValueError, RuntimeError) as exc:
            logging.getLogger("flowcodr").info("Sound %s: %s", name, exc)

    thread = threading.Thread(target=work, name="sound", daemon=True)
    thread.start()
    return thread


def _out(data: bytes | None):
    """Hand a sound to Windows. Nothing at all stands for the one Windows has itself."""
    if sys.platform != "win32":
        return
    import winsound

    if data is None:
        winsound.PlaySound("SystemNotification", winsound.SND_ALIAS | winsound.SND_NODEFAULT)
    else:
        winsound.PlaySound(data, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
