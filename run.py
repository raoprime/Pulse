"""Fast native Windows launcher for Pulse (pywebview Edge WebView2 — instant start & instant quit)."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

HOST = "127.0.0.1"
PORT = int(os.environ.get("PULSE_PORT", "8765"))
URL = f"http://{HOST}:{PORT}"


def _ensure_stdio() -> None:
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.15)
        return s.connect_ex((host, port)) == 0


def _wait_ready(timeout_s: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if _is_port_open(HOST, PORT):
            return True
        time.sleep(0.06)
    return False


def _post_quick(path: str, payload: bytes = b"{}") -> None:
    try:
        req = urllib.request.Request(
            f"{URL}{path}",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=0.6).read()
    except Exception:
        pass


def _apply_dark_titlebar(title: str = "Pulse") -> None:
    """Apply Windows 11 immersive dark titlebar and Mouse-Pulse window icon."""
    import ctypes
    from pathlib import Path

    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi
    ico_path = str(Path(__file__).resolve().parent / "assets" / "pulse.ico")
    WM_SETICON = 0x0080
    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x0010
    for _ in range(30):
        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            val = ctypes.c_int(1)
            for attr in (20, 19):
                try:
                    dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
                except Exception:
                    pass
            try:
                if os.path.exists(ico_path):
                    h_big = user32.LoadImageW(None, ico_path, IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
                    h_sm = user32.LoadImageW(None, ico_path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
                    if h_big:
                        user32.SendMessageW(hwnd, WM_SETICON, 1, h_big)
                    if h_sm:
                        user32.SendMessageW(hwnd, WM_SETICON, 0, h_sm)
            except Exception:
                pass
            return
        time.sleep(0.08)


def _open_native_window() -> bool:
    try:
        import webview

        webview.create_window(
            title="Pulse",
            url=URL,
            width=1120,
            height=740,
            min_size=(780, 560),
            background_color="#212121",
            resizable=True,
            text_select=True,
        )
        threading.Thread(target=_apply_dark_titlebar, args=("Pulse",), daemon=True).start()
        webview.start(debug=False)
        return True
    except Exception:
        return False


def _open_fallback_window() -> None:
    for exe in ("msedge", "chrome", "brave"):
        path = shutil.which(exe)
        if path:
            try:
                subprocess.Popen(
                    [path, f"--app={URL}", "--window-size=1060,720"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except Exception:
                pass
    webbrowser.open(URL)


def _run_server() -> None:
    import uvicorn

    uvicorn.run(
        "pulse.server:app",
        host=HOST,
        port=PORT,
        reload=False,
        log_level="critical",
        access_log=False,
    )


_instance_handles = []


def _claim_instance(role: str) -> bool:
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, f"Local\\Pulse.{PORT}.{role}")
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    if error == 183:  # ERROR_ALREADY_EXISTS
        kernel.CloseHandle(ctypes.c_void_p(handle))
        return False
    _instance_handles.append(handle)  # released by Windows on process exit
    return True


def _raise_window():
    import ctypes
    win = ctypes.WinDLL("user32")
    win.FindWindowW.restype = ctypes.c_void_p
    hwnd = ctypes.c_void_p(win.FindWindowW(None, "Pulse"))
    if hwnd:
        if win.IsIconic(hwnd):
            win.ShowWindow(hwnd, 9)
        win.SetForegroundWindow(hwnd)


def main() -> None:
    _ensure_stdio()
    from update_manager import activate
    activate(base="--base" in sys.argv)
    floating_mode = "--floating" in sys.argv
    no_window = os.environ.get("PULSE_NO_BROWSER") == "1"

    if floating_mode:
        os.environ["PULSE_START_FLOATING"] = "1"

    if not floating_mode and not no_window and not _claim_instance("window"):
        _raise_window()
        return

    # Separate roles allow a floating backend and one settings window.
    if _is_port_open(HOST, PORT) or not _claim_instance("backend"):
        if not _wait_ready():
            return
        if floating_mode:
            _post_quick("/api/session/start")
        elif not no_window:
            if not _open_native_window():
                _open_fallback_window()
        return

    if no_window or floating_mode:
        _run_server()
        return

    # Start backend immediately in daemon thread, then open real native app window
    t = threading.Thread(target=_run_server, name="pulse-backend", daemon=True)
    t.start()
    _wait_ready(8.0)

    if not _open_native_window():
        _open_fallback_window()
        t.join()
    else:
        # Clean instant shutdown when main window closes
        _post_quick("/api/quit")
        os._exit(0)


if __name__ == "__main__":
    main()
