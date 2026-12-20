"""High-speed continuous screen video ring-buffer powered by mss (zero slow one-shot screenshots).

A tiny background thread watches the screen at 1 FPS into an in-memory rolling buffer.
Whenever Pulse needs to act, answer, or stream to Gemini 4 Live, it reads the latest
sequence of changed frames IMMEDIATELY (< 5 ms) so Pulse sees motion like a live video.
"""

from __future__ import annotations

import collections
import io
import threading
import time
from dataclasses import dataclass
from typing import Callable, Deque

from PIL import Image, ImageChops, ImageStat

try:
    import mss
except ImportError:  # pragma: no cover
    mss = None  # type: ignore[assignment]


@dataclass
class BufferedFrame:
    ts: float
    jpg: bytes
    size: tuple[int, int]
    changed: bool
    diff_score: float


class ScreenVideoBuffer:
    """Continuous in-memory ring buffer capturing real-time screen changes via mss."""

    def __init__(
        self,
        max_frames: int = 8,
        fps: float = 1.0,
        max_width: int = 1280,
        jpeg_quality: int = 72,
        change_threshold: float = 1.4,
        activity: Callable[[], str] | None = None,
    ) -> None:
        self._max_frames = max(3, int(max_frames))
        self._interval = 1.0 / max(1.0, float(fps))
        self._max_width = int(max_width)
        self._jpeg_quality = int(jpeg_quality)
        self._threshold = float(change_threshold)
        self._activity = activity
        self._period = self._interval

        self._all_screens = False
        self._running = False
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._frames: Deque[BufferedFrame] = collections.deque(maxlen=self._max_frames)
        self._last_thumb: Image.Image | None = None
        self.frames_captured = 0
        self.frames_changed = 0
        self.last_capture_ms = 0

    def configure(
        self,
        *,
        max_width: int | None = None,
        jpeg_quality: int | None = None,
        all_screens: bool | None = None,
    ) -> None:
        with self._lock:
            old = (self._all_screens, self._max_width, self._jpeg_quality)
            if max_width is not None:
                self._max_width = max(640, min(1920, int(max_width)))
            if jpeg_quality is not None:
                self._jpeg_quality = max(40, min(92, int(jpeg_quality)))
            if all_screens is not None:
                self._all_screens = bool(all_screens)
            if old != (self._all_screens, self._max_width, self._jpeg_quality):
                self._frames.clear()
                self._last_thumb = None

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._running or mss is None:
            return
        self._stop_evt.clear()
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="pulse-video-buf", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self._stop_evt.set()
        with self._lock:
            self._frames.clear()
            self._last_thumb = None

    def latest(self) -> BufferedFrame | None:
        with self._lock:
            return self._frames[-1] if self._frames else None

    def fresh(self, since: float = 0.0, *, max_age: float = .45) -> BufferedFrame | None:
        frame = self.latest()
        if self._running and frame and frame.ts >= since and time.monotonic() - frame.ts <= max_age:
            return frame
        return None

    def burst(self, count: int = 3) -> list[BufferedFrame]:
        """Return the last samples in chronological order (oldest -> newest)."""
        with self._lock:
            if not self._frames:
                return []
            items = list(self._frames)
        return items[-max(1, int(count)) :]

    def stats(self) -> dict[str, object]:
        with self._lock:
            return {
                "active": self._running,
                "backend": "mss" if mss is not None else "fallback",
                "buffered_frames": len(self._frames),
                "frames_captured": self.frames_captured,
                "frames_changed": self.frames_changed,
                "last_capture_ms": self.last_capture_ms,
                "target_fps": round(1 / self._period, 1) if self._running and self._period else 0,
                "fps": round(1.0 / self._interval, 1),
            }

    def _loop(self) -> None:
        try:
            with mss.mss() as sct:
                while not self._stop_evt.is_set() and self._thread is threading.current_thread():
                    t0 = time.monotonic()
                    try:
                        mode = self._activity() if self._activity else "active"
                        if mode == "idle":
                            with self._lock:
                                self._frames.clear()
                                self._last_thumb = None
                                self._period = 0
                            self._stop_evt.wait(.2)
                            continue
                        with self._lock:
                            previous = self._last_thumb
                            all_s = self._all_screens
                            max_w = self._max_width
                            qual = self._jpeg_quality
                        mon = sct.monitors[0] if all_s or len(sct.monitors) < 2 else sct.monitors[1]
                        shot = sct.grab(mon)
                        orig_size = (shot.width, shot.height)
                        raw = getattr(shot, "bgra", None)
                        img = (Image.frombytes("RGB", orig_size, raw, "raw", "BGRX")
                               if isinstance(raw, bytes) else Image.frombytes("RGB", orig_size, shot.rgb))

                        # Tiny thumbnail diff to detect real visual movement cheaply
                        thumb = img.resize((96, 54), Image.Resampling.NEAREST).convert("L")
                        score = (
                            255.0
                            if previous is None
                            else float(ImageStat.Stat(ImageChops.difference(previous, thumb)).mean[0])
                        )
                        changed = score >= self._threshold
                        self._period = self._interval
                        # Publish every sample, including small changes missed by the thumbnail.
                        if max_w > 0 and img.width > max_w:
                            new_h = max(1, round(img.height * max_w / img.width))
                            img = img.resize((max_w, new_h), Image.Resampling.BILINEAR)
                        buf = io.BytesIO()
                        img.save(buf, format="JPEG", quality=qual, optimize=False)
                        frame = BufferedFrame(t0, buf.getvalue(), orig_size, changed, round(score, 2))
                        with self._lock:
                            if not self._running or self._thread is not threading.current_thread():
                                return
                            if (all_s, max_w, qual) != (self._all_screens, self._max_width, self._jpeg_quality):
                                continue
                            self._frames.append(frame)
                            self._last_thumb = thumb
                            self.frames_captured += 1
                            self.frames_changed += int(changed)
                            self.last_capture_ms = int((time.monotonic() - t0) * 1000)
                    except Exception:
                        pass

                    elapsed = time.monotonic() - t0
                    wait_s = max(0.04, self._period - elapsed)
                    self._stop_evt.wait(timeout=wait_s)
        finally:
            if self._thread is threading.current_thread():
                self._running = False
