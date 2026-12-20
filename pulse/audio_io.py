"""Native Windows microphone capture (16 kHz PCM) and speaker playback (24 kHz PCM) via sounddevice.

Works straight from the floating pill with zero browser window required.
"""

from __future__ import annotations

import base64
import queue
import threading
from typing import Callable

import numpy as np

try:
    import sounddevice as sd
except ImportError:  # pragma: no cover
    sd = None  # type: ignore[assignment]

MIC_RATE = 16000
MIC_BLOCK = 1024  # 64 ms low-latency chunks
SPK_RATE = 24000


class NativeAudioEngine:
    """Real-time bidirectional PCM audio driver with live RMS meter and instant barge-in flush."""

    def __init__(self) -> None:
        self._mic_stream: object | None = None
        self._spk_stream: object | None = None
        self._spk_queue: queue.Queue[np.ndarray] = queue.Queue()
        self._spk_buf = np.zeros(0, dtype=np.int16)
        self._lock = threading.Lock()
        self._mic_active = False
        self._spk_active = False
        self._reference = np.zeros(0, dtype=np.int16)

    def _filter_echo(self, pcm: np.ndarray) -> np.ndarray:
        # Compare actual playback and mic at 8 kHz. Never mute on volume alone.
        ref = self._reference
        if not self._spk_active or len(pcm) < 256 or len(ref) < len(pcm)*3//2:
            return pcm
        n = len(pcm)//2
        mic = pcm[:2*n].astype(np.float32).reshape(-1,2).mean(axis=1)
        mic -= mic.mean()
        energy = float(mic @ mic)
        if energy < n*16:
            return pcm
        ref = ref[len(ref)%3:].astype(np.float32).reshape(-1,3).mean(axis=1)
        power = np.cumsum(np.r_[0., ref*ref], dtype=np.float64)
        windows = power[n:] - power[:-n]
        corr = np.correlate(ref, mic, mode="valid")
        if np.any((windows > n*100) & (corr*corr > .90**2 * energy * windows)):
            return np.zeros_like(pcm)
        return pcm

    @staticmethod
    def is_available() -> bool:
        return sd is not None

    @staticmethod
    def list_devices() -> dict[str, str]:
        if sd is None:
            return {"input": "", "output": ""}
        try:
            inp = str(sd.query_devices(kind="input").get("name", ""))
        except Exception:
            inp = ""
        try:
            out = str(sd.query_devices(kind="output").get("name", ""))
        except Exception:
            out = ""
        return {"input": inp, "output": out}

    def start_mic(
        self,
        on_pcm_b64: Callable[[str], None],
        on_level: Callable[[float], None] | None = None,
    ) -> tuple[bool, str]:
        if sd is None:
            return False, "Microphone engine (sounddevice) is not installed."
        self.stop_mic()

        def _cb(indata: np.ndarray, _frames: int, _time: object, _status: object) -> None:
            if not self._mic_active:
                return
            try:
                mono = indata[:, 0] if indata.ndim > 1 else indata
                pcm = mono  # InputStream already supplies int16
                try:
                    pcm = self._filter_echo(pcm)
                except Exception:
                    pass  # Keep mic delivery working if comparison fails.
                if on_level is not None:
                    rms = float(np.sqrt(np.mean(pcm.astype(np.float32) ** 2))) / 32768.0
                    # Boost quiet speech and apply silence gate for responsive stop
                    level = max(0.0, min(1.0, rms * 14.0))
                    # Smooth the meter only. Preserve quiet speech and silence timing.
                    if level < 0.08:
                        level = 0.0
                    on_level(level)
                b64 = base64.b64encode(np.ascontiguousarray(pcm)).decode("ascii")
                on_pcm_b64(b64)
            except Exception:
                pass

        try:
            self._mic_active = True
            stream = sd.InputStream(
                samplerate=MIC_RATE,
                channels=1,
                dtype="int16",
                blocksize=MIC_BLOCK,
                callback=_cb,
            )
            stream.start()
            self._mic_stream = stream
            return True, ""
        except Exception as exc:
            self._mic_active = False
            return False, f"Could not open microphone: {exc}"

    def stop_mic(self) -> None:
        self._mic_active = False
        s = self._mic_stream
        self._mic_stream = None
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception:
                pass

    def start_speaker(self) -> tuple[bool, str]:
        if sd is None:
            return False, "Speaker engine unavailable."
        self.stop_speaker()
        self._reference = np.zeros(0, dtype=np.int16)

        def _cb(outdata: np.ndarray, frames: int, _time: object, _status: object) -> None:
            out = outdata[:, 0]
            out.fill(0)
            pos = 0
            with self._lock:
                while pos < frames:
                    if len(self._spk_buf) == 0:
                        try:
                            self._spk_buf = self._spk_queue.get_nowait()
                        except queue.Empty:
                            break
                    take = min(frames - pos, len(self._spk_buf))
                    out[pos : pos + take] = self._spk_buf[:take]
                    self._spk_buf = self._spk_buf[take:]
                    pos += take
            if self._spk_active and (pos or self._reference.size):
                ref = np.concatenate((self._reference, out))[-SPK_RATE//2:]
                self._reference = ref if np.any(ref) else np.empty(0, dtype=np.int16)

        try:
            self._spk_active = True
            stream = sd.OutputStream(
                samplerate=SPK_RATE,
                channels=1,
                dtype="int16",
                blocksize=1024,
                callback=_cb,
            )
            stream.start()
            self._spk_stream = stream
            return True, ""
        except Exception as exc:
            self._spk_active = False
            return False, f"Could not open speaker: {exc}"

    def push_speaker_pcm_b64(self, b64_data: str) -> None:
        if not self._spk_active or not b64_data:
            return
        try:
            raw = base64.b64decode(b64_data)
            if len(raw) < 2:
                return
            samples = np.frombuffer(raw[: len(raw) - (len(raw) % 2)], dtype="<i2").copy()
            self._spk_queue.put_nowait(samples)
        except Exception:
            pass

    def flush_speaker(self) -> None:
        """Instant hardware barge-in: drop all queued spoken audio immediately."""
        with self._lock:
            self._spk_buf = np.zeros(0, dtype=np.int16)
            while True:
                try:
                    self._spk_queue.get_nowait()
                except queue.Empty:
                    break

    def stop_speaker(self) -> None:
        self._spk_active = False
        self._reference = np.zeros(0, dtype=np.int16)
        self.flush_speaker()
        s = self._spk_stream
        self._spk_stream = None
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception:
                pass

    def stop_all(self) -> None:
        self.stop_mic()
        self.stop_speaker()
