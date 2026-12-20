"""Windows native screen capture and input automation using Pillow + Win32 ctypes."""

from __future__ import annotations

import ctypes
import io
import math
import os
import subprocess
import time
import webbrowser
from ctypes import wintypes
from typing import Any

from PIL import Image, ImageGrab

# Make process DPI-aware on Windows so screenshot coordinates match SendInput/SetCursorPos exactly.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

user32 = ctypes.windll.user32

# Win32 SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "win": 0x5B,
    "super": 0x5B,
    "meta": 0x5B,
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
}


def desktop_origin(all_screens):
    return (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)) if all_screens else (0, 0)


def get_screen_size() -> tuple[int, int]:
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def get_active_window_title() -> str:
    """Return the title of the currently focused Windows application window."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = int(user32.GetWindowTextLengthW(hwnd))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def compute_image_diff(jpg_before: bytes, jpg_after: bytes) -> float:
    """Fraction of strong local changes, excluding narrow carets and compact animations."""
    from PIL import ImageChops
    try:
        a, b = (Image.open(io.BytesIO(data)).convert("RGB") for data in (jpg_before, jpg_after))
        if a.size != b.size:
            a = a.resize(b.size)
        r, g, blue = ImageChops.difference(a, b).split()
        mask = ImageChops.lighter(ImageChops.lighter(r, g), blue).point(lambda x: 255 if x >= 42 else 0)
        bounds = mask.getbbox()
        if not bounds:
            return 0.0
        width, height = bounds[2]-bounds[0], bounds[3]-bounds[1]
        count = mask.histogram()[255]
        if width <= 3 or height <= 2 or count < 22 or (max(width, height) <= 26 and abs(width-height) <= 6):
            return 0.0
        return count / (a.width * a.height)
    except (OSError, ValueError):
        return 0.0


class ChangeGate:
    """Pure-Pillow change gate (adapted from MIT-licensed Freefall capture/gate.py).

    Keeps a screen frame only when it differs enough from the previous kept frame
    or when heartbeat_s elapses so Pulse never burns tokens on static screens.
    """

    def __init__(self, threshold: float = 1.5, heartbeat_s: float = 2.0) -> None:
        self.threshold = threshold
        self.heartbeat_s = heartbeat_s
        self.last_thumb: Image.Image | None = None
        self.last_kept_t: float | None = None

    def check_jpeg(self, jpg_bytes: bytes, now: float | None = None) -> tuple[bool, bool, float]:
        from PIL import ImageChops, ImageStat

        t = time.monotonic() if now is None else now
        try:
            th = Image.open(io.BytesIO(jpg_bytes)).convert("L").resize((96, 60), Image.Resampling.BILINEAR)
        except Exception:
            return True, True, 255.0
        score = 255.0 if self.last_thumb is None else float(ImageStat.Stat(ImageChops.difference(self.last_thumb, th)).mean[0])
        changed = score >= self.threshold
        heartbeat = self.last_kept_t is None or (t - self.last_kept_t) >= self.heartbeat_s
        keep = changed or heartbeat
        if keep:
            self.last_thumb = th
            self.last_kept_t = t
        return keep, changed, score


def get_cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def is_escape_pressed() -> bool:
    return bool(user32.GetAsyncKeyState(0x1B) & 0x8000)


def norm_to_screen(x: float, y: float) -> tuple[int, int]:
    w, h = get_screen_size()
    sx = int(max(0, min(w - 1, round((float(x) / 1000.0) * w))))
    sy = int(max(0, min(h - 1, round((float(y) / 1000.0) * h))))
    return sx, sy


def capture_screen_jpeg(
    max_width: int = 1280, quality: int = 75, all_screens: bool = False
) -> tuple[bytes, tuple[int, int]]:
    img: Image.Image = ImageGrab.grab(all_screens=bool(all_screens))
    orig_size = img.size
    if img.mode != "RGB":
        img = img.convert("RGB")
    if max_width > 0 and img.width > max_width:
        ratio = max_width / float(img.width)
        new_h = max(1, int(round(img.height * ratio)))
        img = img.resize((max_width, new_h), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue(), orig_size


def _send_input(inp: INPUT) -> None:
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def _mouse_event(flags: int, data: int = 0) -> None:
    inp = INPUT(type=INPUT_MOUSE)
    inp.union.mi = MOUSEINPUT(dx=0, dy=0, mouseData=data, dwFlags=flags, time=0, dwExtraInfo=0)
    _send_input(inp)


def move_mouse_smooth(x: int, y: int, duration: float = 0.16, steps: int = 12) -> None:
    cx, cy = get_cursor_pos()
    if math.hypot(x - cx, y - cy) < 4 or steps <= 1:
        user32.SetCursorPos(int(x), int(y))
        return
    sleep_s = max(0.004, duration / steps)
    for i in range(1, steps + 1):
        t = i / steps
        eased = 1 - (1 - t) ** 3
        nx = int(round(cx + (x - cx) * eased))
        ny = int(round(cy + (y - cy) * eased))
        user32.SetCursorPos(nx, ny)
        time.sleep(sleep_s)


def _mouse_duration(speed: str) -> float:
    s = (speed or "default").lower()
    if s == "fast":
        return 0.06
    if s == "slow":
        return 0.34
    return 0.16


def click_at(x: int, y: int, button: str = "left", double: bool = False, speed: str = "default", guard=None, interrupt=None) -> bool:
    move_mouse_smooth(x, y, duration=_mouse_duration(speed))
    time.sleep(0.03)
    if guard and (not guard(x, y) or get_cursor_pos() != (x, y)):
        return False
    if interrupt and interrupt.is_set():
        return False
    btn = button.lower()
    if btn == "right":
        down, up = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
    elif btn == "middle":
        down, up = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
    else:
        down, up = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
    _mouse_event(down)
    time.sleep(0.025)
    _mouse_event(up)
    if double:
        time.sleep(0.06)
        if (interrupt and interrupt.is_set()) or get_cursor_pos() != (x, y):
            return False
        _mouse_event(down)
        time.sleep(0.025)
        _mouse_event(up)
    return True


def drag_between(x1: int, y1: int, x2: int, y2: int) -> None:
    move_mouse_smooth(x1, y1, duration=0.12)
    time.sleep(0.04)
    _mouse_event(MOUSEEVENTF_LEFTDOWN)
    time.sleep(0.05)
    move_mouse_smooth(x2, y2, duration=0.25, steps=18)
    time.sleep(0.05)
    _mouse_event(MOUSEEVENTF_LEFTUP)


def scroll_at(x: int, y: int, delta: int) -> None:
    move_mouse_smooth(x, y, duration=0.10, steps=8)
    wheel_amount = int(delta) * 120
    _mouse_event(MOUSEEVENTF_WHEEL, wheel_amount)


def _vk_from_name(name: str) -> int:
    k = name.strip().lower()
    if k in VK_MAP:
        return VK_MAP[k]
    if len(k) == 1:
        vk = user32.VkKeyScanW(ord(k))
        if vk != -1:
            return vk & 0xFF
    raise ValueError(f"Unknown key: {name!r}")


def press_key(key: str) -> None:
    vk = _vk_from_name(key)
    down = INPUT(type=INPUT_KEYBOARD)
    down.union.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)
    up = INPUT(type=INPUT_KEYBOARD)
    up.union.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
    _send_input(down)
    time.sleep(0.025)
    _send_input(up)


def press_hotkey(keys: list[str]) -> None:
    vks = [_vk_from_name(k) for k in keys if str(k).strip()]
    if not vks:
        return
    for vk in vks:
        down = INPUT(type=INPUT_KEYBOARD)
        down.union.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)
        _send_input(down)
        time.sleep(0.02)
    time.sleep(0.04)
    for vk in reversed(vks):
        up = INPUT(type=INPUT_KEYBOARD)
        up.union.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
        _send_input(up)
        time.sleep(0.02)


APP_ALIASES: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "paint": ["mspaint.exe"],
    "explorer": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "files": ["explorer.exe"],
    "recycle bin": ["explorer.exe shell:RecycleBinFolder"],
    "settings": ["ms-settings:"],
    "bluetooth": ["ms-settings:bluetooth"],
    "bluetooth settings": ["ms-settings:bluetooth"],
    "task manager": ["taskmgr.exe"],
    "cmd": ["cmd.exe"],
    "command prompt": ["cmd.exe"],
    "terminal": ["wt.exe", "powershell.exe"],
    "powershell": ["powershell.exe"],
    "chrome": ["chrome.exe"],
    "google chrome": ["chrome.exe"],
    "edge": ["msedge.exe"],
    "microsoft edge": ["msedge.exe"],
    "browser": ["https://"],
    "vscode": ["code"],
    "vs code": ["code"],
    "code": ["code"],
    "word": ["winword.exe"],
    "excel": ["excel.exe"],
    "powerpoint": ["powerpnt.exe"],
    "spotify": ["spotify:"],
    "whatsapp": ["whatsapp:"],
    "telegram": ["tg:"],
}


def notepad_state():
    from .vision_ui import notepad_snapshot
    hwnd = user32.GetForegroundWindow()
    pid, exe = _hwnd_process_info(hwnd)
    if not pid or exe != "notepad.exe":
        return None
    name = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, name, len(name))
    if name.value.lower() != "notepad":
        return None
    return notepad_snapshot(hwnd, pid)


def wait_notepad(interrupt, timeout=4.0):
    end = time.monotonic() + timeout
    while not (interrupt and interrupt.is_set()):
        if notepad_state() is not None:
            return True
        if time.monotonic() >= end:
            break
        time.sleep(.06)
    return False


def open_app(name: str, interrupt=None) -> str:
    raw = (name or "").strip()
    if not raw:
        raise ValueError("App name cannot be empty.")
    key = raw.lower()
    if key in ("notepad", "notepad.exe", "note pad"):
        subprocess.Popen(["notepad.exe"])
        if not wait_notepad(interrupt):
            return "FAILED: Notepad editor not ready. Check foreground before retrying."
        return "Notepad editor ready"
    targets = APP_ALIASES.get(key, [raw])
    for t in targets:
        try:
            if t.endswith(":") or t.startswith("http"):
                os.startfile(t)
                return f"Opened {raw}"
            subprocess.Popen(
                ["cmd", "/c", "start", "", t],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
            )
            return f"Opened {raw}"
        except Exception:
            continue
    raise RuntimeError(f"Could not open app: {raw}")


def open_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        raise ValueError("URL cannot be empty.")
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    webbrowser.open(u)
    return f"Opened {u}"


CLOSE_PROC_ALIASES: dict[str, tuple[str, ...]] = {
    "notepad": ("notepad.exe",),
    "calculator": ("calculatorapp.exe", "calc.exe", "applicationframehost.exe"),
    "calc": ("calculatorapp.exe", "calc.exe", "applicationframehost.exe"),
    "paint": ("mspaint.exe",),
    "chrome": ("chrome.exe",),
    "google chrome": ("chrome.exe",),
    "edge": ("msedge.exe",),
    "microsoft edge": ("msedge.exe",),
    "vscode": ("code.exe",),
    "vs code": ("code.exe",),
    "code": ("code.exe",),
    "word": ("winword.exe",),
    "excel": ("excel.exe",),
    "powerpoint": ("powerpnt.exe",),
    "spotify": ("spotify.exe",),
    "whatsapp": ("whatsapp.exe", "whatsapp.root.exe", "applicationframehost.exe"),
    "telegram": ("telegram.exe",),
    "task manager": ("taskmgr.exe",),
    "cmd": ("cmd.exe", "windowsterminal.exe"),
    "terminal": ("windowsterminal.exe", "wt.exe", "powershell.exe"),
    "powershell": ("powershell.exe", "pwsh.exe", "windowsterminal.exe"),
    "settings": ("systemsettings.exe", "applicationframehost.exe"),
}

_PROTECTED_SHELL_TITLES = {"program manager", "windows input experience", "default ime", "msctfime ui"}


def _hwnd_process_info(hwnd: int) -> tuple[int, str]:
    """Return (pid, lowercase exe basename) for a window handle."""
    pid = wintypes.DWORD(0)
    try:
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return 0, ""
        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not hproc:
            return int(pid.value), ""
        try:
            buf_len = wintypes.DWORD(512)
            buf = ctypes.create_unicode_buffer(512)
            if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(buf_len)):
                return int(pid.value), os.path.basename(buf.value).lower()
        finally:
            kernel32.CloseHandle(hproc)
    except Exception:
        pass
    return int(pid.value), ""


def _list_visible_windows() -> list[tuple[int, str, str, int, str]]:
    """Return list of (hwnd, title, class_name, pid, exe_name) for real visible top-level windows."""
    my_pid = os.getpid()
    items: list[tuple[int, str, str, int, str]] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _enum(hwnd: int, _lp: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        ln = user32.GetWindowTextLengthW(hwnd)
        if ln <= 0:
            return True
        buf = ctypes.create_unicode_buffer(ln + 1)
        user32.GetWindowTextW(hwnd, buf, ln + 1)
        title = buf.value.strip()
        if not title or title.lower() in _PROTECTED_SHELL_TITLES:
            return True
        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls_buf, 128)
        cls_name = cls_buf.value.strip()
        if cls_name in ("Shell_TrayWnd", "Progman", "WorkerW"):
            return True
        pid, exe = _hwnd_process_info(hwnd)
        if pid == my_pid:
            return True
        items.append((int(hwnd), title, cls_name, pid, exe))
        return True

    user32.EnumWindows(WNDENUMPROC(_enum), 0)
    return items


def _find_matching_windows(target: str) -> list[tuple[int, str, str, int, str]]:
    q = " ".join((target or "").strip().lower().split())
    if not q:
        return []
    # Strip filler words like "the recycle bin window" -> "recycle bin"
    q_clean = q
    for pref in ("the ", "this ", "open "):
        if q_clean.startswith(pref):
            q_clean = q_clean[len(pref):].strip()
    for suf in (" window", " app", " application", " program", " software"):
        if q_clean.endswith(suf) and len(q_clean) > len(suf):
            q_clean = q_clean[:-len(suf)].strip()

    all_wins = _list_visible_windows()
    if q_clean in ("current", "active", "this", "foreground"):
        fg = int(user32.GetForegroundWindow() or 0)
        return [w for w in all_wins if w[0] == fg]

    proc_hints = CLOSE_PROC_ALIASES.get(q_clean, ())
    # Special care: never close ALL explorer windows for "recycle bin" — match title!
    matched: list[tuple[int, str, str, int, str]] = []
    for w in all_wins:
        hwnd, title, cls_name, pid, exe = w
        tl = title.lower()
        if q_clean in tl:
            matched.append(w)
            continue
        # Only match by process name for non-UWP-host exes (avoid closing unrelated ApplicationFrameHost apps!)
        if exe and exe != "applicationframehost.exe" and exe in proc_hints:
            matched.append(w)
            continue
        # For explorer/file explorer, match File Explorer folder windows only (never taskbar/desktop)
        if q_clean in ("explorer", "file explorer", "files") and cls_name == "CabinetWClass":
            matched.append(w)
            continue
        # Friendly short alias matching (e.g., "chrome" matches "Google Chrome")
        if q_clean == "browser" and exe in ("chrome.exe", "msedge.exe", "brave.exe", "firefox.exe"):
            matched.append(w)
            continue
        if q_clean in ("vs code", "vscode") and "visual studio code" in tl:
            matched.append(w)
            continue
    return matched


def close_app(target: str) -> tuple[bool, str]:
    """Gracefully close matching Windows app/window(s) and VERIFY they actually disappeared."""
    raw = (target or "").strip()
    if not raw:
        return False, "No application name provided to close."

    matches = _find_matching_windows(raw)
    if not matches:
        return False, f"No open window found matching '{raw}'."

    WM_CLOSE = 0x0010
    WM_SYSCOMMAND = 0x0112
    SC_CLOSE = 0xF060
    sent_handles = [m[0] for m in matches]
    titles = [m[1][:40] for m in matches]

    for hwnd in sent_handles:
        try:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        except Exception:
            pass

    # Poll up to ~1.0s to verify windows actually closed!
    remaining = sent_handles
    for _ in range(10):
        time.sleep(0.10)
        remaining = [h for h in sent_handles if user32.IsWindow(h) and user32.IsWindowVisible(h)]
        if not remaining:
            break

    # One gentle retry via SC_CLOSE for stubborn windows
    if remaining:
        for hwnd in remaining:
            try:
                user32.PostMessageW(hwnd, WM_SYSCOMMAND, SC_CLOSE, 0)
            except Exception:
                pass
        for _ in range(5):
            time.sleep(0.10)
            remaining = [h for h in remaining if user32.IsWindow(h) and user32.IsWindowVisible(h)]
            if not remaining:
                break

    if not remaining:
        label = titles[0] if len(titles) == 1 else f"{len(titles)} windows matching '{raw}'"
        return True, f"Closed {label} (verified)."

    still_titles = []
    for h in remaining:
        ln = user32.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(max(1, ln + 1))
        user32.GetWindowTextW(h, buf, max(1, ln + 1))
        still_titles.append(buf.value.strip()[:40] or raw)
    return (
        False,
        f"Could not close '{still_titles[0]}' — it is still open (it may be waiting on a save prompt or confirmation).",
    )


def focus_window(title_query: str) -> str:
    q = (title_query or "").strip().lower()
    if not q:
        return "Ignored empty window title"
    matches = _find_matching_windows(q)
    if not matches:
        return f"FAILED: No open window matched {title_query!r}"
    hwnd = matches[0][0]
    try:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    for _ in range(20):
        if user32.GetForegroundWindow() == hwnd:
            return f"Focused window matching {title_query!r}"
        time.sleep(.04)
    return "FAILED: Windows did not switch to the requested window."


# Keep pointer-sized clipboard signatures private to this module.
_clip = ctypes.WinDLL("user32")
_mem = ctypes.WinDLL("kernel32")
_clip.GetClipboardData.restype = _clip.SetClipboardData.restype = ctypes.c_void_p
_clip.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
_mem.GlobalAlloc.restype = _mem.GlobalLock.restype = ctypes.c_void_p
_mem.GlobalLock.argtypes = _mem.GlobalUnlock.argtypes = _mem.GlobalFree.argtypes = [ctypes.c_void_p]


def get_clipboard_text() -> str | None:
    """Read current Unicode clipboard text safely without clearing it."""
    try:
        CF_UNICODETEXT = 13
        if not _clip.OpenClipboard(None):
            return None
        try:
            hmem = _clip.GetClipboardData(CF_UNICODETEXT)
            if not hmem:
                return None
            ptr = _mem.GlobalLock(hmem)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                _mem.GlobalUnlock(hmem)
        finally:
            _clip.CloseClipboard()
    except Exception:
        return None


def set_clipboard_text(text: str) -> bool:
    """Set Unicode clipboard text cleanly using Win32 GlobalAlloc/SetClipboardData."""
    try:
        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        data = text.encode("utf-16-le") + b"\x00\x00"
        if not _clip.OpenClipboard(None):
            return False
        try:
            hmem = _mem.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not hmem:
                return False
            ptr = _mem.GlobalLock(hmem)
            if not ptr:
                _mem.GlobalFree(hmem)
                return False
            ctypes.memmove(ptr, data, len(data))
            _mem.GlobalUnlock(hmem)
            if not _clip.EmptyClipboard() or not _clip.SetClipboardData(CF_UNICODETEXT, hmem):
                _mem.GlobalFree(hmem)
                return False
            return True
        finally:
            _clip.CloseClipboard()
    except Exception:
        return False


def _unicode_events(units):
    events = (INPUT * (len(units)*2))()
    for index, unit in enumerate(units):
        vk, scan, flags = (13, 0, 0) if unit == 10 else (0, unit, KEYEVENTF_UNICODE)
        for up in (0, 1):
            event = events[index*2+up]
            event.type = INPUT_KEYBOARD
            event.union.ki = KEYBDINPUT(vk, scan, flags | (KEYEVENTF_KEYUP if up else 0), 0, 0)
    return events


def type_unicode_text(text: str, guard=None, interrupt=None) -> None:
    def check():
        if (guard and not guard()) or (interrupt and interrupt.is_set()):
            raise RuntimeError("Focus changed or typing interrupted")

    if not text:
        return
    if "\0" in text:
        raise ValueError("Invalid text")
    multiline = "\n" in text or "\r" in text
    if multiline or len(text) > 512:
        previous = get_clipboard_text()
        check()
        if previous is not None and set_clipboard_text(text):
            try:
                check()
                if get_clipboard_text() != text:
                    raise RuntimeError("Clipboard changed before paste")
                keys = (INPUT * 4)()
                for event, vk, flags in zip(keys, (17, 86, 86, 17), (0, 0, KEYEVENTF_KEYUP, KEYEVENTF_KEYUP)):
                    event.type = INPUT_KEYBOARD
                    event.union.ki = KEYBDINPUT(vk, 0, flags, 0, 0)
                if user32.SendInput(4, keys, ctypes.sizeof(INPUT)) != 4:
                    raise RuntimeError("Incomplete paste shortcut")
                time.sleep(.08)
            finally:
                if get_clipboard_text() == text:
                    set_clipboard_text(previous)
            return
        if multiline:
            raise RuntimeError("Cannot safely paste multiple lines with this clipboard")
    for offset in range(0, len(text), 512):
        units = memoryview(text[offset:offset+512].encode("utf-16-le")).cast("H")
        events = _unicode_events(units)
        check()
        if user32.SendInput(len(events), events, ctypes.sizeof(INPUT)) != len(events):
            raise RuntimeError("Incomplete keyboard input")


def write_notepad(text, interrupt, guard):
    before = notepad_state()
    if not before or not text:
        return "FAILED: Notepad editor or input unavailable."
    hwnd, pid, rid, left, selected, right = before
    def ready():
        return (not (interrupt and interrupt.is_set()) and (not guard or guard())
                and notepad_state() == before)
    if not ready():
        return "FAILED: Notepad selection changed."
    def normalize(value):
        return value.replace("\r\n", "\n").replace("\r", "\n")
    expected = normalize(left + text + right)
    units = memoryview(normalize(text).encode("utf-16-le")).cast("H")
    if len(units) > 8192 or 0 in units:
        return "FAILED: Split the text into smaller plain-text sections."
    events = _unicode_events(units)
    if not ready() or any(user32.GetAsyncKeyState(k) & 0x8000 for k in (16,17,18,91,92)):
        return "FAILED: Editor focus or keyboard state changed."
    sent = user32.SendInput(len(events), events, ctypes.sizeof(INPUT))
    deadline = time.monotonic() + 1.2
    while sent == len(events) and time.monotonic() < deadline and not (interrupt and interrupt.is_set()):
        after = notepad_state()
        if not after or after[:3] != (hwnd, pid, rid):
            break
        if normalize("".join(after[3:])) == expected:
            return "Verified text in Notepad"
        time.sleep(.02)
    return "FAILED: Notepad input unverified. Inspect before retrying."


def execute_desktop_action(
    action: dict[str, Any],
    *,
    mouse_speed: str = "default",
    interrupt=None,
    click_guard=None,
    typing_guard=None,
    require_notepad=False,
    screen_rect=None,
    element_lookup: dict[int, tuple[int, int, str]] | None = None,
) -> tuple[str, tuple[int, int] | None]:
    """Execute a single desktop action. Returns (summary, final_cursor_pos)."""
    atype = str(action.get("type", "")).lower()

    if interrupt and interrupt.is_set():
        return "FAILED: Interrupted", None
    if atype in ("type", "type_element") or (atype == "hotkey" and
            "v" in [str(k).lower() for k in action.get("keys", [])]):
        title = get_active_window_title().strip().casefold()
        if title == "pulse" or title.startswith(("pulse - ", "pulse — ")):
            return "FAILED: Pulse has focus. Switch to the target app first.", None
        if require_notepad and atype == "hotkey":
            return "FAILED: Use verified Notepad text input instead of a paste shortcut."
        if require_notepad and not notepad_state():
            return "FAILED: Notepad editor does not have focus.", None
    if atype == "whatsapp_send":
        return "FAILED: Draft only. Manual sending required.", None
    if atype in ("create_folder", "copy_file"):
        from .win_tools import create_local_item
        try:
            return create_local_item(action), None
        except (ValueError, OSError) as exc:
            return f"FAILED: {exc}", None

    if atype == "open_app":
        return open_app(str(action.get("name") or action.get("app") or ""), interrupt), None

    if atype == "close_app":
        ok, msg = close_app(str(action.get("name") or action.get("app") or action.get("title") or ""))
        return (msg if ok else f"FAILED: {msg}"), None

    if atype == "open_url":
        return open_url(str(action.get("url") or "")), None

    if atype == "focus_window":
        return focus_window(str(action.get("title") or action.get("name") or "")), None

    if atype == "web_search":
        from .win_tools import web_search as _ws
        ok, msg = _ws(str(action.get("query") or action.get("text") or ""))
        return (msg if ok else f"FAILED: {msg}"), None

    if atype == "system_control":
        from .win_tools import system_control as _sc
        ok, msg = _sc(str(action.get("action") or action.get("name") or ""))
        return (msg if ok else f"FAILED: {msg}"), None

    if atype == "open_path":
        from .win_tools import open_path as _op
        ok, msg = _op(str(action.get("path") or action.get("name") or ""))
        return (msg if ok else f"FAILED: {msg}"), None

    if atype == "find_files":
        from .win_tools import find_files as _ff
        ok, msg = _ff(str(action.get("query") or ""), str(action.get("folder") or ""))
        return (msg if ok else f"FAILED: {msg}"), None

    if atype == "list_windows":
        from .win_tools import list_open_windows as _lw
        ok, msg = _lw()
        return (msg if ok else f"FAILED: {msg}"), None

    if atype == "click_element":
        raw_id = action.get("id")
        try:
            eid = int(raw_id)
        except Exception:
            raise ValueError(f"Invalid element id: {raw_id!r}")
        if not element_lookup or eid not in element_lookup:
            raise ValueError(f"Element [{eid}] not found on current screen. Use x,y or another visible element id.")
        sx, sy, label = element_lookup[eid]
        btn = str(action.get("button", "left"))
        double = bool(action.get("double", False))
        if not click_at(sx, sy, button=btn, double=double, speed=mouse_speed, guard=click_guard, interrupt=interrupt):
            return "FAILED: Target changed or input interrupted. Refresh screen.", (sx, sy)
        verb = "Double-clicked" if double else f"{btn.capitalize()}-clicked"
        return f"{verb} [{eid}] {label or ''} ({sx}, {sy})".strip(), (sx, sy)

    if atype == "type_element":
        raw_id = action.get("id")
        text = str(action.get("text", ""))
        try:
            eid = int(raw_id)
        except Exception:
            raise ValueError(f"Invalid element id: {raw_id!r}")
        if not element_lookup or eid not in element_lookup:
            raise ValueError(f"Element [{eid}] not found on current screen.")
        sx, sy, label = element_lookup[eid]
        if action.get("_chat_search"):
            from .vision_ui import replace_chat_search
            return replace_chat_search(sx, sy, text, interrupt), None
        if not click_at(sx, sy, button="left", double=False, speed=mouse_speed, guard=click_guard, interrupt=interrupt):
            return "FAILED: Target changed or input interrupted. Refresh screen.", (sx, sy)
        from .vision_ui import focused_input_at
        deadline = time.monotonic() + .10
        while not focused_input_at(sx, sy):
            if time.monotonic() >= deadline or (interrupt and interrupt.is_set()):
                return "FAILED: Input focus not verified. Refresh screen.", (sx, sy)
            time.sleep(.01)
        if typing_guard and not typing_guard():
            return "FAILED: Input focus not verified. Refresh screen.", (sx, sy)
        if interrupt and interrupt.is_set():
            return "FAILED: Interrupted", (sx, sy)
        if require_notepad:
            return write_notepad(text, interrupt, typing_guard), (sx, sy)
        type_unicode_text(text, typing_guard, interrupt)
        preview = text if len(text) <= 36 else text[:33] + "..."
        return f"Typed {preview!r} into [{eid}] {label or ''} ({sx}, {sy})".strip(), (sx, sy)

    if atype == "move":
        sx, sy = norm_to_screen(action.get("x", 500), action.get("y", 500))
        move_mouse_smooth(sx, sy, duration=_mouse_duration(mouse_speed))
        return f"Moved cursor to ({sx}, {sy})", (sx, sy)

    if atype in ("click", "double_click"):
        if screen_rect:
            left, top, width, height = screen_rect
            sx = left + max(0, min(width-1, round(float(action.get("x",500))*width/1000)))
            sy = top + max(0, min(height-1, round(float(action.get("y",500))*height/1000)))
        else:
            sx, sy = norm_to_screen(action.get("x", 500), action.get("y", 500))

    if atype == "click":
        btn = str(action.get("button", "left"))
        if not click_at(sx, sy, button=btn, double=False, speed=mouse_speed, guard=click_guard, interrupt=interrupt):
            return "FAILED: Target changed or input interrupted. Refresh screen.", (sx, sy)
        return f"{btn.capitalize()}-clicked ({sx}, {sy})", (sx, sy)

    if atype == "double_click":
        if not click_at(sx, sy, button="left", double=True, speed=mouse_speed, guard=click_guard, interrupt=interrupt):
            return "FAILED: Target changed or input interrupted. Refresh screen.", (sx, sy)
        return f"Double-clicked ({sx}, {sy})", (sx, sy)

    if atype == "drag":
        x1, y1 = norm_to_screen(action.get("x1", 500), action.get("y1", 500))
        x2, y2 = norm_to_screen(action.get("x2", 500), action.get("y2", 500))
        drag_between(x1, y1, x2, y2)
        return f"Dragged ({x1}, {y1}) -> ({x2}, {y2})", (x2, y2)

    if atype == "scroll":
        sx, sy = norm_to_screen(action.get("x", 500), action.get("y", 500))
        delta = int(action.get("delta", -4))
        scroll_at(sx, sy, delta)
        return f"Scrolled {delta} at ({sx}, {sy})", (sx, sy)

    if atype == "type":
        text = str(action.get("text", ""))
        if (typing_guard and not typing_guard()) or (interrupt and interrupt.is_set()):
            return "FAILED: Focus changed or interrupted", None
        if require_notepad:
            return write_notepad(text, interrupt, typing_guard), None
        type_unicode_text(text, typing_guard, interrupt)
        preview = text if len(text) <= 40 else text[:37] + "..."
        return f"Typed {preview!r}", None

    if atype == "key":
        key = str(action.get("key", ""))
        press_key(key)
        return f"Pressed {key}", None

    if atype == "hotkey":
        keys = [str(k) for k in action.get("keys", [])]
        press_hotkey(keys)
        return f"Pressed hotkey {'+'.join(keys)}", None

    if atype == "wait":
        ms = max(50, min(5000, int(action.get("ms", 500))))
        time.sleep(ms / 1000.0)
        return f"Waited {ms}ms", None

    return f"FAILED: Unknown action {atype!r}", None
