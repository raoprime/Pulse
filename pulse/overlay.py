"""Unified single-thread Tkinter host for Pulse's sleek AI pointer, screen markers, and minimal Floating Pill."""

from __future__ import annotations

import ctypes
import queue
import threading
import tkinter as tk
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageTk

from .desktop import get_screen_size, norm_to_screen
from .floating import FloatingBoard, set_window_capture_exclusion

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

TRANSPARENT_KEY = "#010203"
ACCENT_SKY = "#5fb8ff"
ACCENT_GUIDE = "#f5a524"


def _render_sleek_cursor(size: int = 34) -> ImageTk.PhotoImage:
    """4x supersampled anti-aliased Skydive-inspired pointer (soft dark rim + sky-blue glass fill)."""
    s = 4
    n = size * s
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Modern curved tapered pointer silhouette (matches Skydive's refined arrow proportions)
    outer = [
        (n * 0.14, n * 0.10),
        (n * 0.14, n * 0.80),
        (n * 0.34, n * 0.62),
        (n * 0.48, n * 0.88),
        (n * 0.60, n * 0.82),
        (n * 0.46, n * 0.56),
        (n * 0.72, n * 0.56),
    ]
    # Crisp dark halo outline for high visibility on both light & dark apps
    d.polygon(outer, fill="#1a1f29", outline="#0c0f14", width=int(2.2 * s))
    # Inner sky-to-white glossy fill
    inner = [
        (n * 0.19, n * 0.18),
        (n * 0.19, n * 0.70),
        (n * 0.35, n * 0.55),
        (n * 0.50, n * 0.81),
        (n * 0.54, n * 0.79),
        (n * 0.40, n * 0.52),
        (n * 0.62, n * 0.52),
    ]
    d.polygon(inner, fill="#73c2ff")
    # Crisp white leading edge specular
    d.line([(n * 0.19, n * 0.18), (n * 0.19, n * 0.62)], fill="#e6f4ff", width=int(1.6 * s))
    d.line([(n * 0.19, n * 0.18), (n * 0.58, n * 0.50)], fill="#d8eeff", width=int(1.2 * s))

    bg = Image.new("RGB", (n, n), TRANSPARENT_KEY)
    bg.paste(img, mask=img.split()[3])
    return ImageTk.PhotoImage(bg.resize((size, size), Image.Resampling.LANCZOS))


class ScreenOverlay:
    """Thread-safe host driving both the sleek click-through AI cursor/markers and the minimal pill."""

    def __init__(self) -> None:
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._started = False
        self._enabled = True
        self._exclude_capture = True
        self._board_callbacks: dict[str, Callable[..., Any]] = {}
        self._board_visible = False
        self._board_view = "composer"
        self._ready = threading.Event()

    def set_board_callbacks(self, callbacks: dict[str, Callable[..., Any]]) -> None:
        self._board_callbacks = callbacks

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._thread = threading.Thread(target=self._run_tk, name="pulse-ui-host", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        if not enabled:
            self.clear_all()

    def set_exclude_from_capture(self, exclude: bool) -> None:
        self._exclude_capture = bool(exclude)
        self._queue.put({"cmd": "set_exclude_capture", "exclude": self._exclude_capture})

    # ── Sleek AI Pointer & Click Ripple ────────────────────────────────────

    def show_cursor(self, x_norm: float, y_norm: float, label: str = "") -> None:
        if not self._enabled:
            return
        sx, sy = norm_to_screen(x_norm, y_norm)
        self._queue.put({"cmd": "cursor_px", "x": sx, "y": sy, "ripple": False})

    def show_cursor_px(self, x: int, y: int, ripple: bool = False) -> None:
        if not self._enabled:
            return
        self._queue.put({"cmd": "cursor_px", "x": int(x), "y": int(y), "ripple": bool(ripple)})

    def hide_cursor(self) -> None:
        self._queue.put({"cmd": "hide_cursor"})

    # ── Guide Annotations ──────────────────────────────────────────────────

    def add_circle(self, x_norm: float, y_norm: float, radius: int = 42, label: str = "") -> None:
        if not self._enabled:
            return
        sx, sy = norm_to_screen(x_norm, y_norm)
        self._queue.put({"cmd": "circle", "x": sx, "y": sy, "r": max(20, int(radius)), "label": label})

    def add_box(
        self, x1_norm: float, y1_norm: float, x2_norm: float, y2_norm: float, label: str = ""
    ) -> None:
        if not self._enabled:
            return
        x1, y1 = norm_to_screen(x1_norm, y1_norm)
        x2, y2 = norm_to_screen(x2_norm, y2_norm)
        self._queue.put({"cmd": "box", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "label": label})

    def add_arrow(
        self, x1_norm: float, y1_norm: float, x2_norm: float, y2_norm: float, label: str = ""
    ) -> None:
        if not self._enabled:
            return
        x1, y1 = norm_to_screen(x1_norm, y1_norm)
        x2, y2 = norm_to_screen(x2_norm, y2_norm)
        self._queue.put({"cmd": "arrow", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "label": label})

    def clear_annotations(self) -> None:
        self._queue.put({"cmd": "clear_annotations"})

    def clear_all(self) -> None:
        self._queue.put({"cmd": "clear_all"})

    # ── Floating Pill Thread-Safe Controls ─────────────────────────────────

    def board_show(self, view: str | None = None, focus_input: bool = False) -> None:
        self._board_visible = True
        if view:
            self._board_view = view
        self._queue.put({"cmd": "board_show", "view": view, "focus": focus_input})

    def board_hide(self) -> None:
        self._board_visible = False
        self._queue.put({"cmd": "board_hide"})

    def board_toggle(self) -> None:
        self._queue.put({"cmd": "board_toggle"})

    def board_set_view(self, view: str) -> None:
        self._board_view = view
        self._queue.put({"cmd": "board_view", "view": view})

    def board_apply_config(self, cfg_public: dict[str, Any]) -> None:
        self._queue.put({"cmd": "board_config", "config": cfg_public})

    def board_set_status(self, status: str, goal: str = "", subtitle: str = "") -> None:
        self._queue.put({"cmd": "board_status", "status": status, "goal": goal, "subtitle": subtitle})

    def board_show_approval(self, reason: str) -> None:
        self._queue.put({"cmd": "board_approval", "reason": reason})

    def board_show_consent(self) -> None:
        self._queue.put({"cmd": "board_consent"})

    def board_show_notice(self, title: str, text: str, kind: str = "info", auto_hide_ms: int | None = None) -> None:
        self._queue.put({"cmd": "board_notice", "title": title, "text": text, "kind": kind, "auto_hide_ms": auto_hide_ms})

    def board_clear_notice(self) -> None:
        self._queue.put({"cmd": "board_clear_notice"})

    def board_set_route(self, redirected: bool, label: str = "") -> None:
        self._queue.put({"cmd": "board_route", "redirected": redirected, "label": label})

    def board_set_live(self, active: bool, caption: str = "") -> None:
        self._queue.put({"cmd": "board_live", "active": bool(active), "caption": caption})

    def board_set_mic_level(self, level: float) -> None:
        self._queue.put({"cmd": "board_mic_level", "level": float(level)})

    def board_preview_waves(self, duration_ms: int = 3200, mode: str = "live") -> None:
        self._queue.put({"cmd": "board_preview_waves", "duration_ms": int(duration_ms), "mode": str(mode or "live")})

    def board_state(self) -> dict[str, Any]:
        return {"visible": self._board_visible, "view": self._board_view}

    # ── Win32 helper ───────────────────────────────────────────────────────

    def _apply_click_through(self, hwnd: int) -> None:
        try:
            user32 = ctypes.windll.user32
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(
                hwnd,
                GWL_EXSTYLE,
                style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            )
        except Exception:
            pass

    def _run_tk(self) -> None:
        try:
            root = tk.Tk()
        except Exception:
            self._ready.set()
            return

        root.withdraw()

        w, h = get_screen_size()
        ov = tk.Toplevel(root)
        ov.overrideredirect(True)
        ov.geometry(f"{w}x{h}+0+0")
        ov.configure(bg=TRANSPARENT_KEY)
        ov.wm_attributes("-topmost", True)
        ov.wm_attributes("-transparentcolor", TRANSPARENT_KEY)

        canvas = tk.Canvas(ov, width=w, height=h, bg=TRANSPARENT_KEY, highlightthickness=0, bd=0)
        canvas.pack(fill=tk.BOTH, expand=True)

        ov.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(ov.winfo_id()) or ov.winfo_id()
        self._apply_click_through(hwnd)
        set_window_capture_exclusion(int(hwnd), self._exclude_capture)

        cursor_img = _render_sleek_cursor(34)
        cursor_item: int | None = None
        cursor_pos = [w // 2, h // 2]
        cursor_target = [w // 2, h // 2]
        cursor_visible = False
        ripples: list[dict[str, Any]] = []
        ann_items: list[int] = []

        orig_vis_cb = self._board_callbacks.get("visibility_changed")

        def wrapped_vis_cb(visible: bool, view: str) -> None:
            self._board_visible = visible
            self._board_view = view
            if orig_vis_cb:
                try:
                    orig_vis_cb(visible, view)
                except Exception:
                    pass

        board_cbs = dict(self._board_callbacks)
        board_cbs["visibility_changed"] = wrapped_vis_cb
        board = FloatingBoard(root, board_cbs)

        def draw_label(x: int, y: int, text: str) -> list[int]:
            if not text:
                return []
            tid = canvas.create_text(
                x + 8, y + 4, text=text, fill="#f4f5f7", font=("Segoe UI", 9, "bold"), anchor="nw"
            )
            bbox = canvas.bbox(tid)
            if not bbox:
                return [tid]
            bg = canvas.create_rectangle(
                bbox[0] - 8, bbox[1] - 4, bbox[2] + 8, bbox[3] + 4,
                fill="#1d2026", outline="#4a4e57", width=1,
            )
            canvas.tag_raise(tid)
            return [bg, tid]

        def animate_overlay() -> None:
            nonlocal cursor_item
            # Smooth exponential glide of AI pointer (60fps silky feel!)
            if cursor_visible and cursor_item is not None:
                dx = cursor_target[0] - cursor_pos[0]
                dy = cursor_target[1] - cursor_pos[1]
                if abs(dx) > 0.6 or abs(dy) > 0.6:
                    cursor_pos[0] += dx * 0.34
                    cursor_pos[1] += dy * 0.34
                    # Offset hotspot to pointer tip (0.14 * 34 ≈ 5, 0.10 * 34 ≈ 3)
                    canvas.coords(cursor_item, cursor_pos[0] - 5, cursor_pos[1] - 3)

            # Expanding click ripples
            alive: list[dict[str, Any]] = []
            for rp in ripples:
                rp["r"] += 3.2
                if rp["r"] >= 28:
                    canvas.delete(rp["id"])
                    continue
                x, y, r = rp["x"], rp["y"], rp["r"]
                canvas.coords(rp["id"], x - r, y - r, x + r, y + r)
                alive.append(rp)
            ripples[:] = alive
            root.after(16 if (cursor_visible or ripples) else 90, animate_overlay)

        def poll() -> None:
            nonlocal cursor_item, cursor_visible
            try:
                while True:
                    msg = self._queue.get_nowait()
                    cmd = msg.get("cmd")
                    if cmd == "cursor_px":
                        tx, ty = int(msg["x"]), int(msg["y"])
                        cursor_target[0], cursor_target[1] = tx, ty
                        if cursor_item is None:
                            cursor_pos[0], cursor_pos[1] = tx, ty
                            cursor_item = canvas.create_image(
                                tx - 5, ty - 3, anchor="nw", image=cursor_img
                            )
                        canvas.tag_raise(cursor_item)
                        cursor_visible = True
                        if msg.get("ripple"):
                            rid = canvas.create_oval(
                                tx - 4, ty - 4, tx + 4, ty + 4,
                                outline=ACCENT_SKY, width=2.2,
                            )
                            ripples.append({"id": rid, "x": tx, "y": ty, "r": 4.0})
                    elif cmd == "hide_cursor":
                        if cursor_item is not None:
                            canvas.delete(cursor_item)
                            cursor_item = None
                        cursor_visible = False
                    elif cmd == "circle":
                        x, y, r = int(msg["x"]), int(msg["y"]), int(msg["r"])
                        ann_items.append(
                            canvas.create_oval(x - r, y - r, x + r, y + r, outline=ACCENT_GUIDE, width=3)
                        )
                        ann_items.extend(draw_label(x + r + 8, y - 12, str(msg.get("label", ""))))
                    elif cmd == "box":
                        x1, y1, x2, y2 = int(msg["x1"]), int(msg["y1"]), int(msg["x2"]), int(msg["y2"])
                        ann_items.append(canvas.create_rectangle(x1, y1, x2, y2, outline=ACCENT_GUIDE, width=2.5))
                        ann_items.extend(draw_label(x1, max(4, y1 - 28), str(msg.get("label", ""))))
                    elif cmd == "arrow":
                        x1, y1, x2, y2 = int(msg["x1"]), int(msg["y1"]), int(msg["x2"]), int(msg["y2"])
                        ann_items.append(
                            canvas.create_line(
                                x1, y1, x2, y2, fill=ACCENT_GUIDE, width=3, arrow=tk.LAST, arrowshape=(13, 15, 5)
                            )
                        )
                        ann_items.extend(draw_label(x1 + 6, y1 - 26, str(msg.get("label", ""))))
                    elif cmd == "clear_annotations":
                        for i in ann_items:
                            canvas.delete(i)
                        ann_items.clear()
                    elif cmd == "clear_all":
                        if cursor_item is not None:
                            canvas.delete(cursor_item)
                            cursor_item = None
                        cursor_visible = False
                        for i in ann_items:
                            canvas.delete(i)
                        ann_items.clear()
                    elif cmd == "board_show":
                        board.show(view=msg.get("view"), focus_input=bool(msg.get("focus", False)))
                    elif cmd == "board_hide":
                        board.hide()
                    elif cmd == "board_toggle":
                        board.toggle()
                    elif cmd == "board_view":
                        board.set_view(str(msg.get("view", "composer")))
                    elif cmd == "board_config":
                        board.apply_config(msg.get("config") or {})
                    elif cmd == "board_status":
                        board.set_status(
                            str(msg.get("status", "idle")),
                            goal=str(msg.get("goal", "")),
                            subtitle=str(msg.get("subtitle", "")),
                        )
                    elif cmd == "board_approval":
                        board.show_approval(str(msg.get("reason", "Sensitive action")))
                    elif cmd == "board_consent":
                        board.show_consent()
                    elif cmd == "board_notice":
                        board.show_notice(
                            str(msg.get("title", "Pulse")),
                            str(msg.get("text", "")),
                            kind=str(msg.get("kind", "info")),
                            auto_hide_ms=msg.get("auto_hide_ms"),
                        )
                    elif cmd == "board_clear_notice":
                        board.clear_notice()
                    elif cmd == "board_route":
                        board.set_route_indicator(
                            bool(msg.get("redirected", False)),
                            str(msg.get("label", "")),
                        )
                    elif cmd == "board_live":
                        board.set_live_state(bool(msg.get("active", False)), str(msg.get("caption", "")))
                    elif cmd == "board_mic_level":
                        board.set_mic_level(float(msg.get("level", 0.0)))
                    elif cmd == "board_preview_waves":
                        board.preview_mode(str(msg.get("mode", "live")), int(msg.get("duration_ms", 3200)))
                    elif cmd == "set_exclude_capture":
                        excl = bool(msg.get("exclude", True))
                        set_window_capture_exclusion(int(hwnd), excl)
                        board.set_capture_exclusion(excl)
            except queue.Empty:
                pass
            root.after(15, poll)

        self._ready.set()
        root.after(16, animate_overlay)
        root.after(15, poll)
        try:
            root.mainloop()
        except Exception:
            pass
