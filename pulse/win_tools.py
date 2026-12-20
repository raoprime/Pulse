"""1-step deterministic Windows OS tools for Pulse (launch apps, focus windows, URLs, media/volume)."""

from __future__ import annotations

import ctypes
import os
import subprocess
import urllib.parse
import webbrowser
from ctypes import wintypes

user32 = ctypes.WinDLL("user32")

APP_ALIASES: dict[str, str] = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "brave": "brave",
    "notepad": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "explorer": "explorer",
    "file explorer": "explorer",
    "files": "explorer",
    "terminal": "wt",
    "cmd": "cmd",
    "powershell": "powershell",
    "vscode": "code",
    "vs code": "code",
    "visual studio code": "code",
    "settings": "ms-settings:",
    "wifi": "ms-settings:network-wifi",
    "bluetooth": "ms-settings:bluetooth",
    "display": "ms-settings:display",
    "sound": "ms-settings:sound",
    "whatsapp": "whatsapp:",
    "spotify": "spotify:",
    "paint": "mspaint",
    "task manager": "taskmgr",
}

VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3
KEYEVENTF_KEYUP = 0x0002


def _tap_vk(vk: int, repeat: int = 1) -> None:
    for _ in range(max(1, repeat)):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


def open_app(target: str) -> tuple[bool, str]:
    """Launch a Windows app, executable, or ms-settings/protocol URI in 1 step."""
    raw = (target or "").strip()
    if not raw:
        return False, "No app name provided."
    mapped = APP_ALIASES.get(raw.lower(), raw)
    try:
        if ":" in mapped and not mapped.lower().startswith(("c:\\", "d:\\", "e:\\")):
            os.startfile(mapped)  # type: ignore[attr-defined]
            return True, f"Opened {raw}"
        subprocess.Popen(
            ["cmd", "/c", "start", "", mapped],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
        )
        return True, f"Launched {raw}"
    except Exception as exc:
        return False, f"Failed to open {raw}: {exc}"


def focus_window(title_query: str) -> tuple[bool, str]:
    """Bring the first visible window matching `title_query` to the foreground."""
    q = (title_query or "").strip().lower()
    if not q:
        return False, "No window title provided."
    matched: list[tuple[int, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _enum(hwnd: int, _lp: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if title and q in title.lower():
            matched.append((hwnd, title))
        return True

    user32.EnumWindows(_enum, 0)
    if not matched:
        return False, f"No open window matching '{title_query}'"
    hwnd, title = matched[0]
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True, f"Focused '{title}'"
    except Exception as exc:
        return False, f"Could not focus '{title}': {exc}"


def open_url(url: str) -> tuple[bool, str]:
    """Open a URL in the default browser."""
    u = (url or "").strip()
    if not u:
        return False, "No URL provided."
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    try:
        webbrowser.open(u)
        return True, f"Opened {u}"
    except Exception as exc:
        return False, f"Failed to open URL: {exc}"


def web_search(query: str) -> tuple[bool, str]:
    """Open a Google search for `query` in the default browser."""
    q = (query or "").strip()
    if not q:
        return False, "No search query provided."
    url = f"https://www.google.com/search?q={urllib.parse.quote_plus(q)}"
    return open_url(url)


def system_control(action: str) -> tuple[bool, str]:
    """Execute instant Windows media/volume controls."""
    act = (action or "").strip().lower()
    mapping = {
        "volume_up": (VK_VOLUME_UP, 3, "Volume increased"),
        "volume_down": (VK_VOLUME_DOWN, 3, "Volume decreased"),
        "volume_mute": (VK_VOLUME_MUTE, 1, "Volume mute toggled"),
        "media_play_pause": (VK_MEDIA_PLAY_PAUSE, 1, "Media play/pause toggled"),
        "media_next": (VK_MEDIA_NEXT_TRACK, 1, "Skipped to next track"),
        "media_prev": (VK_MEDIA_PREV_TRACK, 1, "Returned to previous track"),
    }
    if act not in mapping:
        return False, f"Unknown system_control action: {action}"
    vk, rep, msg = mapping[act]
    _tap_vk(vk, rep)
    return True, msg


def open_path(path_or_alias: str) -> tuple[bool, str]:
    """Open any local file or folder (supports aliases like downloads, desktop, documents)."""
    raw = (path_or_alias or "").strip().strip('"')
    if not raw:
        return False, "No path provided."
    home = os.path.expanduser("~")
    aliases = {
        "downloads": os.path.join(home, "Downloads"),
        "desktop": os.path.join(home, "Desktop"),
        "documents": os.path.join(home, "Documents"),
        "pictures": os.path.join(home, "Pictures"),
        "videos": os.path.join(home, "Videos"),
        "music": os.path.join(home, "Music"),
        "home": home,
    }
    target = aliases.get(raw.lower(), os.path.expandvars(os.path.expanduser(raw)))
    if not os.path.exists(target):
        return False, f"Path not found: {target}"
    try:
        os.startfile(target)  # type: ignore[attr-defined]
        return True, f"Opened {target}"
    except Exception as exc:
        return False, f"Failed to open {target}: {exc}"


def find_files(query: str, folder: str = "", limit: int = 8) -> tuple[bool, str]:
    """Fast local filename search in Downloads/Desktop/Documents (or a specified folder)."""
    q = (query or "").strip().lower()
    if not q:
        return False, "No search query provided."
    home = os.path.expanduser("~")
    if folder and folder.strip():
        roots = [os.path.expandvars(os.path.expanduser(folder.strip()))]
    else:
        roots = [
            os.path.join(home, "Downloads"),
            os.path.join(home, "Desktop"),
            os.path.join(home, "Documents"),
        ]
    hits: list[str] = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            # Skip heavy/hidden folders for speed
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in ("node_modules", "__pycache__", ".git")]
            for name in filenames:
                if q in name.lower():
                    hits.append(os.path.join(dirpath, name))
                    if len(hits) >= max(1, limit):
                        return True, "Found:\n" + "\n".join(hits)
    if not hits:
        return False, f"No files matching '{query}' found."
    return True, "Found:\n" + "\n".join(hits)


def list_open_windows(limit: int = 12) -> tuple[bool, str]:
    """Return titles of currently visible top-level desktop windows."""
    titles: list[str] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _enum(hwnd: int, _lp: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        t = buf.value.strip()
        if t and t not in titles and t not in ("Program Manager", "Settings"):
            titles.append(t)
        return len(titles) < max(1, limit)

    user32.EnumWindows(_enum, 0)
    if not titles:
        return False, "No visible windows found."
    return True, "Open windows: " + " | ".join(titles)



def create_local_item(action: dict) -> str:
    """Exclusive creation inside the user profile."""
    import shutil
    import os
    from pathlib import Path

    def local(raw):
        path = Path(str(raw or ""))
        if not path.is_absolute() or len(path.drive) != 2 or ":" in str(path)[2:] or ".." in path.parts or getattr(os.path, "isreserved", lambda p: p.is_reserved())(path):
            raise ValueError("Expected an absolute local path")
        home = Path.home().resolve()
        if not path.is_relative_to(home) or not path.resolve().is_relative_to(home):
            raise ValueError("Outside user home")
        return path

    dest = local(action.get("path"))
    if action["type"] == "create_folder":
        dest.mkdir()
        return f"Created {dest}"
    src = local(action.get("source"))
    if not src.is_file() or src.suffix.lower() != dest.suffix.lower():
        raise ValueError("Expected a regular file with unchanged extension")
    with src.open("rb") as inp, dest.open("xb") as out:
        shutil.copyfileobj(inp, out)
    return f"Copied {src} to {dest}"
