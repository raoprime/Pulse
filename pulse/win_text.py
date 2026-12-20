"""Native Windows Uniscribe/GDI text renderer for crisp Hindi (Devanagari) + English captions.

Pillow on Windows often ships without HarfBuzz/raqm, which breaks Devanagari matras
and conjuncts. Rendering through Win32 DrawTextW into a 32-bit DIB section gives
perfect native shaping, automatic font fallback, and clean anti-aliased RGBA output.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

import numpy as np
from PIL import Image

gdi32 = ctypes.WinDLL("gdi32")
user32 = ctypes.WinDLL("user32")

# GDI / DrawText constants
FW_NORMAL = 400
FW_MEDIUM = 500
FW_SEMIBOLD = 600
FW_BOLD = 700
DEFAULT_CHARSET = 1
OUT_TT_PRECIS = 4
CLIP_DEFAULT_PRECIS = 0
ANTIALIASED_QUALITY = 4
DEFAULT_PITCH = 0
FF_SWISS = 0x20
BI_RGB = 0
DIB_RGB_COLORS = 0
TRANSPARENT = 1

DT_LEFT = 0x0000
DT_CENTER = 0x0001
DT_RIGHT = 0x0002
DT_WORDBREAK = 0x0010
DT_CALCRECT = 0x0400
DT_NOPREFIX = 0x0800
DT_EDITCONTROL = 0x2000


class _BITMAPINFOHEADER(ctypes.Structure):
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


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


# Explicit Win32 signatures for 64-bit handle safety
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetBkMode.restype = ctypes.c_int
gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
gdi32.SetTextColor.restype = wintypes.COLORREF
gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC,
    ctypes.POINTER(_BITMAPINFO),
    wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p),
    wintypes.HANDLE,
    wintypes.DWORD,
]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateFontW.argtypes = [
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPCWSTR,
]
gdi32.CreateFontW.restype = wintypes.HFONT
user32.DrawTextW.argtypes = [
    wintypes.HDC,
    wintypes.LPCWSTR,
    ctypes.c_int,
    ctypes.POINTER(_RECT),
    wintypes.UINT,
]
user32.DrawTextW.restype = ctypes.c_int


def has_complex_script(text: str) -> bool:
    """Return True if text contains Devanagari or other Indic/RTL characters."""
    for ch in text:
        cp = ord(ch)
        if 0x0900 <= cp <= 0x097F:  # Devanagari (Hindi, Marathi, Sanskrit, etc.)
            return True
        if 0x0980 <= cp <= 0x0DFF:  # Other Indic scripts
            return True
        if 0x0600 <= cp <= 0x06FF:  # Arabic/Urdu
            return True
    return False


def pick_font_family(text: str) -> str:
    """Choose the cleanest native font family for the given script mix."""
    if has_complex_script(text):
        return "Nirmala UI"
    return "Segoe UI"


def render_text_rgba(
    text: str,
    font_size: float = 16.0,
    *,
    max_width: int = 520,
    color: tuple[int, int, int, int] = (248, 250, 254, 255),
    weight: str = "semi",
    align: str = "left",
    font_family: str | None = None,
    supersample: int = 2,
) -> Image.Image:
    """Render shaped multi-line text to a transparent RGBA Pillow Image.

    Always renders at `supersample`x scale using Win32 DrawTextW (perfect Hindi matras)
    and downsamples with LANCZOS for silky retina-quality edges.
    """
    txt = str(text or "").strip()
    if not txt:
        return Image.new("RGBA", (1, 1), (0, 0, 0, 0))

    ss = max(1, min(3, int(supersample)))
    fam = font_family or pick_font_family(txt)
    fw = {
        "reg": FW_NORMAL,
        "med": FW_MEDIUM,
        "semi": FW_SEMIBOLD,
        "bold": FW_BOLD,
    }.get(weight, FW_SEMIBOLD)
    # Nirmala UI's bold looks slightly crisp/heavy on dark glass; semibold is cleanest
    if fam == "Nirmala UI" and fw == FW_SEMIBOLD:
        fw = FW_NORMAL if font_size < 15.5 else FW_BOLD

    px_h = -int(round(font_size * ss))
    flags = DT_WORDBREAK | DT_NOPREFIX | DT_EDITCONTROL
    if align == "center":
        flags |= DT_CENTER
    elif align == "right":
        flags |= DT_RIGHT
    else:
        flags |= DT_LEFT

    hdc = gdi32.CreateCompatibleDC(None)
    if not hdc:
        return Image.new("RGBA", (1, 1), (0, 0, 0, 0))

    hfont = None
    old_font = None
    hbmp = None
    old_bmp = None
    try:
        hfont = gdi32.CreateFontW(
            px_h,
            0,
            0,
            0,
            fw,
            0,
            0,
            0,
            DEFAULT_CHARSET,
            OUT_TT_PRECIS,
            CLIP_DEFAULT_PRECIS,
            ANTIALIASED_QUALITY,
            DEFAULT_PITCH | FF_SWISS,
            fam,
        )
        old_font = gdi32.SelectObject(hdc, hfont)
        gdi32.SetBkMode(hdc, TRANSPARENT)
        # Render pure white on black so luminance becomes an exact anti-aliased alpha mask
        gdi32.SetTextColor(hdc, 0x00FFFFFF)

        pad_x = 4 * ss
        pad_y = 4 * ss
        max_w_hi = max(16 * ss, int(round(max_width * ss)))

        rc = _RECT(0, 0, max_w_hi, 0)
        user32.DrawTextW(hdc, txt, len(txt), ctypes.byref(rc), flags | DT_CALCRECT)
        tw = max(4 * ss, min(max_w_hi, int(rc.right - rc.left)))
        th = max(8 * ss, int(rc.bottom - rc.top))

        w_hi = tw + pad_x * 2
        h_hi = th + pad_y * 2

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w_hi
        bmi.bmiHeader.biHeight = -h_hi  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB

        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(
            hdc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0
        )
        if not hbmp or not bits.value:
            return Image.new("RGBA", (1, 1), (0, 0, 0, 0))

        old_bmp = gdi32.SelectObject(hdc, hbmp)

        draw_rc = _RECT(pad_x, pad_y, pad_x + tw, pad_y + th)
        user32.DrawTextW(hdc, txt, len(txt), ctypes.byref(draw_rc), flags)

        # Read BGRA buffer and convert white-on-black luminance into clean RGBA mask
        buf_size = w_hi * h_hi * 4
        raw = (ctypes.c_ubyte * buf_size).from_address(bits.value)
        arr = np.frombuffer(raw, dtype=np.uint8).reshape((h_hi, w_hi, 4))
        # Take max channel as coverage (handles antialiased greyscale cleanly)
        cov = np.max(arr[..., :3], axis=2).astype(np.float32) / 255.0

        r, g, b, a = color
        out = np.zeros((h_hi, w_hi, 4), dtype=np.uint8)
        out[..., 0] = r
        out[..., 1] = g
        out[..., 2] = b
        out[..., 3] = np.clip(cov * float(a), 0.0, 255.0).astype(np.uint8)

        img_hi = Image.fromarray(out, mode="RGBA")
        out_w = max(1, int(round(w_hi / ss)))
        out_h = max(1, int(round(h_hi / ss)))
        return img_hi.resize((out_w, out_h), Image.Resampling.LANCZOS)
    finally:
        if old_bmp:
            gdi32.SelectObject(hdc, old_bmp)
        if hbmp:
            gdi32.DeleteObject(hbmp)
        if old_font:
            gdi32.SelectObject(hdc, old_font)
        if hfont:
            gdi32.DeleteObject(hfont)
        gdi32.DeleteDC(hdc)
