"""True 32-bit per-pixel alpha Win32 layered window presenter (UpdateLayeredWindow).

Replaces Tkinter's jagged 1-bit `-transparentcolor` key with REAL 8-bit smooth
anti-aliased premultiplied BGRA compositing directly through Windows DWM:
  - ZERO stair-stepping / jagged pixels on curves & circles.
  - ZERO cursor flicker: atomic single-call position + pixels update.
  - Transparent pixels (alpha == 0) are natively click-through by Windows!
  - Works with pure Python ctypes + Pillow/NumPy (zero extra packages).
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

import numpy as np
from PIL import Image

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
BI_RGB = 0
DIB_RGB_COLORS = 0

SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


# Explicit 64-bit safe argtypes/restypes (critical on 64-bit Python/Windows!)
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(POINT), ctypes.POINTER(SIZE),
    wintypes.HDC, ctypes.POINTER(POINT), wintypes.COLORREF,
    ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD,
]
user32.UpdateLayeredWindow.restype = wintypes.BOOL
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL


def enable_layered_tool_style(hwnd: int) -> None:
    if not hwnd:
        return
    try:
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style = (style | WS_EX_LAYERED | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
    except Exception:
        pass


_DIB_CACHE: dict[int, tuple[int, int, int, int, int, ctypes.c_void_p]] = {}


def push_layered_rgba(hwnd: int, pil_rgba: Image.Image, x: int, y: int, opacity: int = 255) -> bool:
    """Atomically present a 32-bit RGBA Pillow image onto a layered Win32 HWND.

    Reuses a per-HWND DIB section when size matches to eliminate GDI churn & cursor flicker.
    Returns True on success. Zero flicker, real smooth 8-bit anti-aliased edges!
    """
    if not hwnd:
        return False
    rgba = pil_rgba.convert("RGBA") if pil_rgba.mode != "RGBA" else pil_rgba
    w, h = rgba.size
    if w <= 0 or h <= 0:
        return False

    arr = np.asarray(rgba, dtype=np.uint16)
    a = arr[..., 3:4]
    # Premultiply RGB by Alpha and reorder RGBA -> BGRA
    bgra = np.empty((h, w, 4), dtype=np.uint8)
    bgra[..., 0] = ((arr[..., 2:3] * a + 127) // 255)[..., 0].astype(np.uint8)
    bgra[..., 1] = ((arr[..., 1:2] * a + 127) // 255)[..., 0].astype(np.uint8)
    bgra[..., 2] = ((arr[..., 0:1] * a + 127) // 255)[..., 0].astype(np.uint8)
    bgra[..., 3] = arr[..., 3].astype(np.uint8)

    cached = _DIB_CACHE.get(int(hwnd))
    if cached is None or cached[0] != w or cached[1] != h:
        if cached is not None:
            _cw, _ch, old_dc, old_bmp, old_sel, _old_bits = cached
            try:
                gdi32.SelectObject(old_dc, old_sel)
                gdi32.DeleteObject(old_bmp)
                gdi32.DeleteDC(old_dc)
            except Exception:
                pass
            _DIB_CACHE.pop(int(hwnd), None)

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB

        hdc_screen = user32.GetDC(None)
        if not hdc_screen:
            return False
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(hdc_screen, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        user32.ReleaseDC(None, hdc_screen)
        if not hbmp or not bits:
            if hdc_mem:
                gdi32.DeleteDC(hdc_mem)
            return False
        old_sel = gdi32.SelectObject(hdc_mem, hbmp)
        cached = (w, h, hdc_mem, hbmp, old_sel, bits)
        _DIB_CACHE[int(hwnd)] = cached

    _w, _h, hdc_mem, _hbmp, _old_sel, bits = cached
    hdc_screen = user32.GetDC(None)
    if not hdc_screen:
        return False
    try:
        ctypes.memmove(bits.value, bgra.tobytes(), w * h * 4)
        pt_dst = POINT(int(x), int(y))
        sz = SIZE(w, h)
        pt_src = POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, max(0, min(255, int(opacity))), AC_SRC_ALPHA)
        return bool(
            user32.UpdateLayeredWindow(
                hwnd, hdc_screen, ctypes.byref(pt_dst), ctypes.byref(sz),
                hdc_mem, ctypes.byref(pt_src), 0, ctypes.byref(blend), ULW_ALPHA,
            )
        )
    finally:
        user32.ReleaseDC(None, hdc_screen)


def move_layered_fast(hwnd: int, x: int, y: int) -> None:
    if hwnd:
        user32.SetWindowPos(hwnd, 0, int(x), int(y), 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
