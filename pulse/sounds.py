"""Synthesized studio-grade subtle acoustic cues for Pulse (no harsh OS beeps, zero external audio files)."""

from __future__ import annotations

import io
import threading
import wave
from typing import Any

import numpy as np

try:
    import winsound
except ImportError:  # pragma: no cover
    winsound = None  # type: ignore[assignment]

SAMPLE_RATE = 44100


def _tone(
    freq: float,
    dur_s: float,
    amp: float = 0.25,
    attack_s: float = 0.012,
    release_s: float = 0.08,
    overtone: float = 0.22,
) -> np.ndarray:
    """Warm glassy sine + subtle soft 2nd harmonic with smooth cosine envelope (zero clicks)."""
    n = max(1, int(SAMPLE_RATE * dur_s))
    t = np.linspace(0.0, dur_s, n, endpoint=False)
    sig = np.sin(2.0 * np.pi * freq * t)
    if overtone > 0:
        sig += overtone * np.sin(2.0 * np.pi * (freq * 2.0) * t) * np.exp(-t * 9.0)
        sig /= 1.0 + overtone

    env = np.ones(n, dtype=np.float64)
    a = min(n, max(1, int(SAMPLE_RATE * attack_s)))
    r = min(n, max(1, int(SAMPLE_RATE * release_s)))
    env[:a] = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, a)))
    env[-r:] = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, r)))
    # Natural glassy decay
    decay = np.exp(-t * (4.2 / max(0.08, dur_s)))
    return sig * env * decay * amp


def _mix(*segments: tuple[float, np.ndarray]) -> np.ndarray:
    """Mix (start_time_s, waveform) pairs into a single normalized float64 array."""
    end_samples = max(int(s * SAMPLE_RATE) + len(w) for s, w in segments)
    out = np.zeros(end_samples, dtype=np.float64)
    for start_s, w in segments:
        idx = int(start_s * SAMPLE_RATE)
        out[idx : idx + len(w)] += w
    peak = float(np.max(np.abs(out))) if len(out) else 1.0
    if peak > 0.92:
        out = out * (0.92 / peak)
    return out


def _to_wav_bytes(samples: np.ndarray) -> bytes:
    pcm = np.clip(samples * 32767.0, -32768, 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def _pop_drop(f_start: float, f_end: float, dur_s: float, amp: float) -> np.ndarray:
    """Muted, soft tactile pop/water-drop pitch sweep for the top-edge notch."""
    n = max(1, int(SAMPLE_RATE * dur_s))
    t = np.linspace(0.0, dur_s, n, endpoint=False)
    phase = 2.0 * np.pi * (f_start * t + (f_end - f_start) * (t ** 2) / (2.0 * dur_s))
    sig = np.sin(phase) * 0.85 + np.sin(phase * 2.0) * 0.15 * np.exp(-t * 28.0)
    env = np.ones(n, dtype=np.float64)
    a = min(n, max(1, int(SAMPLE_RATE * 0.005)))
    env[:a] = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, a)))
    decay = np.exp(-t * (5.8 / max(0.04, dur_s)))
    return sig * env * decay * amp


def _build_bank(volume: float) -> dict[str, bytes]:
    v = max(0.05, min(1.0, float(volume)))
    return {
        # Soft bouncy drop-down pop when the notch glides out of the top bezel
        "notch_open": _to_wav_bytes(
            _mix(
                (0.00, _pop_drop(220.0, 420.0, 0.095, 0.24 * v)),
                (0.035, _tone(587.33, 0.11, 0.08 * v, attack_s=0.006, release_s=0.07, overtone=0.10)),
            )
        ),
        # Muted soft dull tuck-up pop when the notch slips back into the top edge
        "notch_tuck": _to_wav_bytes(
            _mix(
                (0.00, _pop_drop(340.0, 155.0, 0.085, 0.22 * v)),
            )
        ),
        # Crisp airy ascending fifth when opening the floating pill
        "open": _to_wav_bytes(
            _mix(
                (0.00, _tone(523.25, 0.14, 0.22 * v, attack_s=0.008, release_s=0.09, overtone=0.25)),
                (0.045, _tone(783.99, 0.19, 0.20 * v, attack_s=0.008, release_s=0.13, overtone=0.22)),
            )
        ),
        # Soft whisper descending interval when hiding
        "close": _to_wav_bytes(
            _mix(
                (0.00, _tone(659.25, 0.11, 0.16 * v, attack_s=0.006, release_s=0.07, overtone=0.14)),
                (0.04, _tone(440.00, 0.14, 0.14 * v, attack_s=0.006, release_s=0.10, overtone=0.10)),
            )
        ),
        # Clean crystalline pulse when a task starts
        "start": _to_wav_bytes(
            _mix(
                (0.00, _tone(659.25, 0.16, 0.22 * v, attack_s=0.006, release_s=0.11, overtone=0.28)),
                (0.02, _tone(987.77, 0.20, 0.14 * v, attack_s=0.008, release_s=0.14, overtone=0.15)),
            )
        ),
        # Quick gentle confirmation ping when a mid-task steer is queued
        "steer": _to_wav_bytes(
            _mix(
                (0.00, _tone(880.00, 0.11, 0.18 * v, attack_s=0.005, release_s=0.08, overtone=0.18)),
            )
        ),
        # Soft low tick on pause / toggle
        "pause": _to_wav_bytes(
            _mix(
                (0.00, _tone(329.63, 0.11, 0.18 * v, attack_s=0.006, release_s=0.08, overtone=0.10)),
            )
        ),
        # Warm attentive two-beat chime for sensitive action / consent prompts
        "approval": _to_wav_bytes(
            _mix(
                (0.00, _tone(587.33, 0.16, 0.24 * v, attack_s=0.008, release_s=0.10, overtone=0.22)),
                (0.11, _tone(440.00, 0.24, 0.22 * v, attack_s=0.008, release_s=0.16, overtone=0.16)),
            )
        ),
        # Warm major-9th harmonic bloom when a task finishes cleanly
        "complete": _to_wav_bytes(
            _mix(
                (0.00, _tone(523.25, 0.28, 0.20 * v, attack_s=0.010, release_s=0.20, overtone=0.16)),
                (0.055, _tone(659.25, 0.30, 0.19 * v, attack_s=0.010, release_s=0.22, overtone=0.16)),
                (0.11, _tone(783.99, 0.34, 0.18 * v, attack_s=0.010, release_s=0.24, overtone=0.18)),
                (0.17, _tone(1174.66, 0.40, 0.12 * v, attack_s=0.012, release_s=0.30, overtone=0.10)),
            )
        ),
        # Muted soft minor interval on error (calm, never startling)
        "error": _to_wav_bytes(
            _mix(
                (0.00, _tone(311.13, 0.18, 0.20 * v, attack_s=0.008, release_s=0.12, overtone=0.10)),
                (0.09, _tone(277.18, 0.24, 0.18 * v, attack_s=0.010, release_s=0.17, overtone=0.08)),
            )
        ),
    }


class SoundEngine:
    """Thread-safe non-blocking cue player backed by pre-rendered harmonic WAV buffers."""

    def __init__(self, enabled: bool = True, volume: float = 0.45) -> None:
        self._lock = threading.Lock()
        self.enabled = bool(enabled)
        self.volume = max(0.05, min(1.0, float(volume)))
        self._bank: dict[str, bytes] = {}
        self._bank_vol = -1.0

    def configure(self, enabled: bool | None = None, volume: float | None = None) -> None:
        with self._lock:
            if enabled is not None:
                self.enabled = bool(enabled)
            if volume is not None:
                self.volume = max(0.05, min(1.0, float(volume)))

    def _get_wav(self, name: str) -> bytes | None:
        with self._lock:
            if abs(self._bank_vol - self.volume) > 0.02 or not self._bank:
                self._bank = _build_bank(self.volume)
                self._bank_vol = self.volume
            return self._bank.get(name)

    def play(self, name: str, force: bool = False) -> bool:
        if winsound is None:
            return False
        with self._lock:
            if not self.enabled and not force:
                return False
        wav = self._get_wav(name)
        if not wav:
            return False

        def _run() -> None:
            try:
                winsound.PlaySound(wav, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
            except Exception:
                pass

        threading.Thread(target=_run, daemon=True, name=f"pulse-snd-{name}").start()
        return True

    @staticmethod
    def available_cues() -> list[str]:
        return ["notch_open", "notch_tuck", "open", "close", "start", "steer", "pause", "approval", "complete", "error"]
