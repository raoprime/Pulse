"""Native Win32 global hotkey manager (RegisterHotKey) to toggle Pulse's floating board anywhere."""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from typing import Callable

user32 = ctypes.WinDLL("user32", use_last_error=True)

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_APP_RELOAD = 0x8001

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

HOTKEY_ID = 0x5055  # "PU"

VK_SPECIAL: dict[str, int] = {
    "space": 0x20,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
    "`": 0xC0,
    "tilde": 0xC0,
    "/": 0xBF,
    ".": 0xBE,
    ",": 0xBC,
}


def parse_hotkey(combo: str) -> tuple[int, int]:
    """Parse strings like 'alt+shift+space' or 'ctrl+space' into (modifiers, vk)."""
    raw = (combo or "").strip().lower()
    if not raw:
        raise ValueError("Hotkey cannot be empty.")
    parts = [p.strip() for p in raw.replace("-", "+").split("+") if p.strip()]
    if not parts:
        raise ValueError("Hotkey cannot be empty.")

    mods = MOD_NOREPEAT
    vk = 0
    for p in parts:
        if p in ("alt", "option"):
            mods |= MOD_ALT
        elif p in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif p == "shift":
            mods |= MOD_SHIFT
        elif p in ("win", "super", "meta"):
            mods |= MOD_WIN
        elif p in VK_SPECIAL:
            vk = VK_SPECIAL[p]
        elif len(p) == 1 and ("a" <= p <= "z" or "0" <= p <= "9"):
            vk = ord(p.upper())
        else:
            raise ValueError(f"Unsupported key in hotkey: {p!r}")

    if vk == 0:
        raise ValueError(f"Hotkey {combo!r} needs a main key (e.g. Space, P, F9).")
    if mods == MOD_NOREPEAT:
        raise ValueError("Hotkey must include at least one modifier (Ctrl, Alt, Shift, or Win).")
    return mods, vk


class GlobalHotkeyManager:
    """Runs a dedicated lightweight Win32 message loop for toggling the floating board."""

    def __init__(self, on_trigger: Callable[[], None]) -> None:
        self._on_trigger = on_trigger
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._desired_combo = "alt+shift+space"
        self.active_combo = ""
        self.registered = False
        self.last_error = ""

    def start(self, combo: str) -> tuple[bool, str]:
        self._desired_combo = combo
        if self._thread is None or not self._thread.is_alive():
            self._ready.clear()
            self._thread = threading.Thread(target=self._loop, name="pulse-hotkey", daemon=True)
            self._thread.start()
            self._ready.wait(timeout=2.0)
        return self.set_hotkey(combo)

    def set_hotkey(self, combo: str) -> tuple[bool, str]:
        try:
            parse_hotkey(combo)
        except ValueError as exc:
            with self._lock:
                self.last_error = str(exc)
            return False, str(exc)

        with self._lock:
            self._desired_combo = combo
            tid = self._thread_id

        if not tid:
            return False, "Hotkey listener not running."

        done_evt = threading.Event()
        self._reload_done = done_evt
        user32.PostThreadMessageW(tid, WM_APP_RELOAD, 0, 0)
        done_evt.wait(timeout=1.5)
        with self._lock:
            return self.registered, self.last_error

    def stop(self) -> None:
        with self._lock:
            tid = self._thread_id
        if tid:
            user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)

    def status(self) -> dict[str, object]:
        with self._lock:
            return {
                "combo": self._desired_combo,
                "active_combo": self.active_combo,
                "registered": self.registered,
                "error": self.last_error,
            }

    def _register_current(self) -> None:
        user32.UnregisterHotKey(None, HOTKEY_ID)
        with self._lock:
            combo = self._desired_combo
        try:
            mods, vk = parse_hotkey(combo)
        except ValueError as exc:
            with self._lock:
                self.registered = False
                self.active_combo = ""
                self.last_error = str(exc)
            return

        ok = bool(user32.RegisterHotKey(None, HOTKEY_ID, mods, vk))
        with self._lock:
            if ok:
                self.registered = True
                self.active_combo = combo
                self.last_error = ""
            else:
                err = ctypes.get_last_error()
                self.registered = False
                self.active_combo = ""
                self.last_error = f"Hotkey '{combo}' is already in use by another app (Win32 {err})."

    def _loop(self) -> None:
        kernel32 = ctypes.windll.kernel32
        with self._lock:
            self._thread_id = int(kernel32.GetCurrentThreadId())
        self._reload_done = threading.Event()

        # Force creation of a thread message queue before signaling ready.
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self._register_current()
        self._ready.set()

        while True:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                try:
                    self._on_trigger()
                except Exception:
                    pass
            elif msg.message == WM_APP_RELOAD:
                self._register_current()
                self._reload_done.set()

        user32.UnregisterHotKey(None, HOTKEY_ID)
        with self._lock:
            self.registered = False
            self._thread_id = 0
