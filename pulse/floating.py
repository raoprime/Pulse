"""MacBook-style Liquid Glass Top-Edge Live Notch for Pulse.

Features (built directly from the user's vision):
  1. Permanently anchored flush at the TOP-CENTER edge of the laptop (y = 0).
     Normally tucked UP inside the bezel with just a tiny sleek bouncy curve
     peeking down (~164x14). Hovering/clicking/speaking springs it smoothly
     downward with a gentle bounce!
  2. Restores TRUE Apple Liquid Glass optics INSIDE real 32-bit alpha
     (UpdateLayeredWindow — zero jagged pixels, zero hard outer border line,
     zero mouse pointer flicker!): cached frosted backdrop + saturate(190%) +
     delicate internal glass sheen & silky soft drop shadow.
  3. Live Mode features the user's custom Mouse-Pulse logo (`assets/logo_white.png`)
     right in the dead center, with gorgeous luminous dual-side voice wave
     ribbons flowing outward on BOTH left and right sides in real time!
  4. Soft tactile sound cues (`notch_open` drop pop / `notch_tuck` dull pop)
     and 0% idle CPU when tucked.
"""

from __future__ import annotations

import ctypes
import math
import os
import tkinter as tk
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .liquid_glass import BackdropSampler
from .win_layered import enable_layered_tool_style, push_layered_rgba
from .win_text import has_complex_script, render_text_rgba

user32 = ctypes.windll.user32
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

# Fixed layered window canvas anchored flush at top-center (y = 0)
MAX_WIN_W = 548
MAX_WIN_H = 128

# Tucked lip vs Expanded Notch dimensions (plush, customizable!)
LIP_PRESETS: dict[str, tuple[float, float]] = {
    "compact": (164.0, 16.0),
    "curvy": (198.0, 22.0),
    "wide": (232.0, 26.0),
}
NOTCH_SIZES: dict[str, dict[str, tuple[float, float]]] = {
    "compact": {"idle": (376.0, 68.0), "live": (396.0, 72.0), "work": (412.0, 68.0)},
    "standard": {"idle": (416.0, 76.0), "live": (436.0, 80.0), "work": (448.0, 76.0)},
    "wide": {"idle": (456.0, 82.0), "live": (472.0, 86.0), "work": (482.0, 82.0)},
}
EDGE_STYLES = ("smooth", "swept", "pill")
WAVE_STYLES = ("ribbon", "bars", "pulse")
DEFAULT_LIP_CURVE = "curvy"
LIP_W, LIP_H = LIP_PRESETS[DEFAULT_LIP_CURVE]
IDLE_W, IDLE_H = NOTCH_SIZES["standard"]["idle"]
LIVE_W, LIVE_H = NOTCH_SIZES["standard"]["live"]
WORK_W, WORK_H = NOTCH_SIZES["standard"]["work"]

TRAY_W = 456
TRAY_H = 64
CAPTION_H = 60
GAP = 10
AUTO_TUCK_MS = 3200

# Wave color presets (customizable from app Settings!)
WAVE_THEMES: dict[str, dict[str, Any]] = {
    "cyan": {
        "label": "Ocean",
        "ribbons": ((56, 189, 248), (124, 218, 255), (244, 250, 255)),
        "glow": (70, 194, 255),
        "tint": (32, 120, 192),
        "arc": (124, 216, 255),
    },
    "silver": {
        "label": "Silver",
        "ribbons": ((166, 178, 196), (214, 222, 234), (255, 255, 255)),
        "glow": (212, 220, 234),
        "tint": (132, 142, 160),
        "arc": (232, 236, 244),
    },
    "warm": {
        "label": "Amber",
        "ribbons": ((248, 168, 66), (255, 210, 130), (255, 249, 236)),
        "glow": (248, 176, 78),
        "tint": (176, 114, 38),
        "arc": (255, 210, 126),
    },
    "aurora": {
        "label": "Aurora",
        "ribbons": ((45, 212, 191), (118, 232, 222), (240, 254, 252)),
        "glow": (52, 211, 191),
        "tint": (24, 124, 118),
        "arc": (106, 232, 218),
    },
    "rose": {
        "label": "Coral",
        "ribbons": ((251, 126, 148), (255, 178, 192), (255, 244, 246)),
        "glow": (251, 132, 152),
        "tint": (168, 72, 92),
        "arc": (255, 174, 188),
    },
}

# Bouncy Apple spring physics (slightly underdamped for tactile bounce!)
SPRING_K = 310.0
SPRING_D = 19.5
SPRING_M = 0.88

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
LOGO_WHITE_PATH = ASSETS_DIR / "logo_white.png"
LOGO_BADGE_PATH = ASSETS_DIR / "logo.png"

USER_FONTS_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"
INTER_REG_PATH = str(USER_FONTS_DIR / "Inter-Regular.ttf")
INTER_MED_PATH = str(USER_FONTS_DIR / "Inter-Medium.ttf")
INTER_SEMI_PATH = str(USER_FONTS_DIR / "Inter-SemiBold.ttf")
INTER_BOLD_PATH = str(USER_FONTS_DIR / "Inter-Bold.ttf")

FONT_VAR_PATH = r"C:\Windows\Fonts\SegUIVar.ttf"
FONT_REG_PATH = r"C:\Windows\Fonts\segoeui.ttf"
FONT_SEMI_PATH = r"C:\Windows\Fonts\seguisb.ttf"
FONT_BOLD_PATH = r"C:\Windows\Fonts\segoeuib.ttf"

_LOGO_CACHE: dict[str, Image.Image] = {}
_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _get_logo(path: Path, size_px: int) -> Image.Image | None:
    key = str(path)
    if key not in _LOGO_CACHE and path.exists():
        try:
            _LOGO_CACHE[key] = Image.open(path).convert("RGBA")
        except Exception:
            return None
    base = _LOGO_CACHE.get(key)
    if base is None:
        return None
    return base.resize((size_px, size_px), Image.Resampling.LANCZOS)


def _load_font(size_px: int, weight: str = "med") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    key = (weight, int(size_px))
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    paths = {
        "bold": (INTER_BOLD_PATH, INTER_SEMI_PATH, FONT_BOLD_PATH, FONT_SEMI_PATH),
        "semi": (INTER_SEMI_PATH, INTER_MED_PATH, FONT_SEMI_PATH, FONT_REG_PATH),
        "med": (INTER_MED_PATH, INTER_SEMI_PATH, FONT_VAR_PATH, FONT_SEMI_PATH, FONT_REG_PATH),
        "reg": (INTER_REG_PATH, INTER_MED_PATH, FONT_VAR_PATH, FONT_REG_PATH),
    }.get(weight, (INTER_MED_PATH, FONT_REG_PATH))
    for p in paths:
        if p and os.path.exists(p):
            try:
                f = ImageFont.truetype(p, size_px)
                _FONT_CACHE[key] = f
                return f
            except Exception:
                pass
    return ImageFont.load_default()


def _draw_tracked_text(
    d: ImageDraw.ImageDraw,
    x: float,
    cy: float,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: tuple[int, int, int, int],
    tracking_px: float = 0.0,
) -> None:
    """Draw horizontally tracked crisp text vertically centered around cy."""
    if abs(tracking_px) < 0.05:
        d.text((x, cy), text, fill=fill, font=font, anchor="lm")
        return
    cur_x = x
    for ch in text:
        d.text((cur_x, cy), ch, fill=fill, font=font, anchor="lm")
        try:
            adv = d.textlength(ch, font=font)
        except Exception:
            adv = font.getlength(ch) if hasattr(font, "getlength") else 8
        cur_x += adv + tracking_px


def _get_cursor_xy() -> tuple[int, int]:
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def set_window_capture_exclusion(hwnd: int, exclude: bool) -> None:
    if not hwnd:
        return
    try:
        user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE)
    except Exception:
        pass


def _short(text: str, limit: int) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= limit else t[: limit - 1] + "…"


def _lip_curve_y(t: float, nh: float) -> float:
    """Graceful S-shoulder raised-cosine drop curve (zero slope at edges and center)."""
    c = 0.5 * (1.0 + math.cos(math.pi * (2.0 * t - 1.0)))
    return nh * (c ** 0.58)


def _notch_mask(
    w: int,
    h: int,
    nw: float,
    nh: float,
    ear_r: float,
    bot_r: float,
    *,
    is_lip: bool = False,
    edge_style: str = "swept",
    scale: float = 1.0,
) -> Image.Image:
    """Build a silky 4x-ready top-flush notch silhouette mask.

    edge_style:
      - "swept":  long graceful S-curve sloping sides flowing seamlessly into y=0.
      - "smooth": classic plush MacBook concave top ears + rounded bottom.
      - "pill":   floating ultra-rounded Liquid Glass droplet below the bezel.
    """
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    cx = w * 0.5
    half = nw * 0.5
    x0 = cx - half
    x1 = cx + half

    if is_lip:
        pts: list[tuple[float, float]] = [(x0, 0.0)]
        steps = 112
        for i in range(steps + 1):
            t = i / steps
            pts.append((x0 + nw * t, _lip_curve_y(t, nh)))
        pts.append((x1, 0.0))
        d.polygon(pts, fill=255)
        return mask

    if edge_style == "pill":
        top_off = min(10.0 * scale, max(4.0 * scale, nh * 0.12))
        pr = min((nh - top_off) * 0.5, half * 0.85)
        d.rounded_rectangle([x0, top_off, x1, nh], radius=pr, fill=255)
        return mask

    if edge_style == "swept":
        # Continuous smooth S-taper on BOTH sides — zero sharp vertical edge, zero tearing!
        flare = max(28.0 * scale, min(46.0 * scale, nh * 0.62))
        top_x0 = max(2.0 * scale, x0 - flare)
        top_x1 = min(w - 2.0 * scale, x1 + flare)
        br = min(nh * 0.58, half * 0.82)
        flat_half = max(0.0, half - br * 0.90)

        def _cubic(p0: float, p1: float, p2: float, p3: float, t: float) -> float:
            u = 1.0 - t
            return u*u*u*p0 + 3*u*u*t*p1 + 3*u*t*t*p2 + t*t*t*p3

        pts = [(top_x0, 0.0)]
        steps = 44
        # Left graceful S-curve sweeping from top bezel down to flat bottom tangent
        for i in range(1, steps + 1):
            t = i / steps
            lx = _cubic(top_x0, top_x0 + flare * 0.56, x0 - flare * 0.18, cx - flat_half, t)
            ly = _cubic(0.0, 0.0, nh, nh, t)
            pts.append((lx, ly))
        pts.append((cx + flat_half, nh))
        # Right mirror S-curve sweeping smoothly back up to top bezel
        for i in range(1, steps + 1):
            t = i / steps
            rx = _cubic(cx + flat_half, x1 + flare * 0.18, top_x1 - flare * 0.56, top_x1, t)
            ry = _cubic(nh, nh, 0.0, 0.0, t)
            pts.append((rx, ry))
        pts.append((top_x1, 0.0))
        d.polygon(pts, fill=255)
        return mask

    # Classic "smooth" MacBook concave ears
    er = max(6.0, min(ear_r, nh * 0.56))
    br = max(8.0, min(bot_r, nh * 0.62, half * 0.85))
    d.rectangle([x0, 0, x1, max(0.0, nh - br)], fill=255)
    d.rounded_rectangle([x0, 0, x1, nh], radius=br, fill=255)
    d.rectangle([x0 - er, 0, x0 + 1, er], fill=255)
    d.ellipse([x0 - er * 2, 0, x0, er * 2], fill=0)
    d.rectangle([x1 - 1, 0, x1 + er, er], fill=255)
    d.ellipse([x1, 0, x1 + er * 2, er * 2], fill=0)
    return mask


def _draw_faded_glow_line(
    d: ImageDraw.ImageDraw,
    cx: float,
    y: float,
    half_w: float,
    rgb: tuple[int, int, int],
    max_alpha: int,
    lw: int,
) -> None:
    """Draw a horizontal inner-glass sheen that fades smoothly to zero at both ends."""
    segs = 28
    for i in range(segs):
        t0 = i / segs
        t1 = (i + 1) / segs
        tm = 0.5 * (t0 + t1)
        a = int(round(max_alpha * (math.sin(tm * math.pi) ** 1.4)))
        if a <= 2:
            continue
        xa = cx - half_w + 2.0 * half_w * t0
        xb = cx - half_w + 2.0 * half_w * t1
        d.line([(xa, y), (xb, y)], fill=(rgb[0], rgb[1], rgb[2], a), width=lw)


def _glass_backdrop_layer(w: int, h: int, backdrop: Image.Image | None, tint: tuple[int, int, int], tint_a: float) -> Image.Image:
    """Authentic Apple Liquid Glass frost: blur(20px) + saturate(190%) + adaptive sheen."""
    if backdrop is not None and backdrop.size == (w, h):
        qw, qh = max(2, w // 4), max(2, h // 4)
        frost = (
            backdrop.convert("RGB")
            .resize((qw, qh), Image.Resampling.BILINEAR)
            .filter(ImageFilter.GaussianBlur(radius=4.5))
            .resize((w, h), Image.Resampling.BILINEAR)
        )
        arr = np.asarray(frost, dtype=np.float32)
        luma = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2])[..., None]
        # Apple Liquid Glass vibrancy boost!
        arr = np.clip(luma + (arr - luma) * 1.90, 0.0, 255.0)
        avg = float(np.mean(luma))
        # Keep rich smoked glass readable over bright white OR pure black windows
        if avg > 130.0:
            base = np.array([18.0, 20.0, 27.0], dtype=np.float32)
            mix = 0.66
        else:
            base = np.array([22.0, 25.0, 34.0], dtype=np.float32)
            mix = 0.52
        arr = arr * (1.0 - mix) + base * mix
    else:
        # Clean smoked crystal fallback (never flat muddy black!)
        arr = np.full((h, w, 3), (22.0, 25.0, 34.0), dtype=np.float32)
        yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
        arr = arr + (1.0 - yy) * np.array([14.0, 18.0, 26.0], dtype=np.float32)

    if tint_a > 0.01:
        arr = arr * (1.0 - tint_a) + np.array(tint, dtype=np.float32) * tint_a

    # Subtle internal vertical specular sheen (glass depth with ZERO hard outer border line!)
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
    sheen = np.exp(-((yy - 0.18) / 0.34) ** 2) * 16.0
    arr = np.clip(arr + sheen, 0.0, 255.0)

    rgba = Image.fromarray(arr.astype(np.uint8)).convert("RGBA")
    rgba.putalpha(242)  # rich subtle translucency (~95% opaque smoked glass)
    return rgba


def _draw_sf_mic(
    d: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    col: tuple[int, int, int, int],
    s: int,
    scale: float = 1.18,
) -> None:
    """Apple SF-Symbols precision filled-capsule microphone icon (scalable)."""
    k = s * scale
    # Upper rounded solid capsule
    cw, ch_top, ch_bot = 3.55 * k, 8.6 * k, 0.9 * k
    d.rounded_rectangle([cx - cw, cy - ch_top, cx + cw, cy + ch_bot], radius=cw, fill=col)

    # Smooth U-cradle arc surrounding the capsule with crisp round caps
    rx, ry = 6.9 * k, 6.9 * k
    lw = max(1, int(round(1.95 * k)))
    acy = cy - 0.6 * k
    bbox = [cx - rx, acy - ry, cx + rx, acy + ry]
    d.arc(bbox, start=10, end=170, fill=col, width=lw)
    cap_r = lw * 0.5
    for ang_deg in (10, 170):
        rad = math.radians(ang_deg)
        ex = cx + math.cos(rad) * (rx - lw * 0.5)
        ey = acy + math.sin(rad) * (ry - lw * 0.5)
        d.ellipse([ex - cap_r, ey - cap_r, ex + cap_r, ey + cap_r], fill=col)

    # Stem + sleek horizontal foot
    stem_top = acy + ry - lw * 0.5
    stem_bot = cy + 9.0 * k
    d.line([(cx, stem_top), (cx, stem_bot)], fill=col, width=lw)
    d.line([(cx - 3.6 * k, stem_bot), (cx + 3.6 * k, stem_bot)], fill=col, width=lw)
    for ex in (cx - 3.6 * k, cx + 3.6 * k):
        d.ellipse([ex - cap_r, stem_bot - cap_r, ex + cap_r, stem_bot + cap_r], fill=col)


def _draw_rounded_x(
    d: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    half: float,
    col: tuple[int, int, int, int],
    lw: int,
) -> None:
    """Refined minimal close cross with circular rounded endpoints."""
    cap = lw * 0.5
    d.line([(cx - half, cy - half), (cx + half, cy + half)], fill=col, width=lw)
    d.line([(cx + half, cy - half), (cx - half, cy + half)], fill=col, width=lw)
    for px, py in ((cx - half, cy - half), (cx + half, cy + half), (cx + half, cy - half), (cx - half, cy + half)):
        d.ellipse([px - cap, py - cap, px + cap, py + cap], fill=col)


def _draw_glass_capsule(
    d: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r: float,
    base_alpha: int,
    rim_alpha: int,
    s: int,
) -> None:
    """Apple-style specular micro-capsule with delicate top-arc catchlight."""
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255, base_alpha))
    if rim_alpha > 0:
        d.arc(
            [cx - r + 0.6 * s, cy - r + 0.6 * s, cx + r - 0.6 * s, cy + r - 0.6 * s],
            start=205,
            end=335,
            fill=(255, 255, 255, rim_alpha),
            width=max(1, int(round(1.1 * s))),
        )


def _draw_center_waves(
    draw_layer: Image.Image,
    x_start: float,
    x_end: float,
    cy: float,
    phase: float,
    energy: float,
    s: int,
    wave_theme: str = "cyan",
    wave_style: str = "ribbon",
) -> None:
    """Render live voice visualization across the center span (between logo & right mic orb)."""
    d = ImageDraw.Draw(draw_layer)
    e = max(0.22, min(1.0, energy))
    pal = WAVE_THEMES.get(wave_theme, WAVE_THEMES["cyan"])
    c0, c1, c2 = pal["ribbons"]
    span = max(30.0, x_end - x_start)

    if wave_style == "bars":
        n_bars = 17
        gap = span / n_bars
        bw = max(2.2 * s, min(5.4 * s, gap * 0.48))
        for i in range(n_bars):
            t = (i + 0.5) / n_bars
            env = math.sin(t * math.pi) ** 0.85
            wave = 0.5 + 0.5 * math.sin(t * 9.5 - phase * 3.1 + i * 0.42)
            bh = (4.5 + 17.5 * e * env * wave) * s
            bx = x_start + t * span
            mix_col = (
                int(c0[0] + (c2[0] - c0[0]) * wave),
                int(c0[1] + (c2[1] - c0[1]) * wave),
                int(c0[2] + (c2[2] - c0[2]) * wave),
                int(175 + 75 * wave),
            )
            d.rounded_rectangle(
                [bx - bw * 0.5, cy - bh, bx + bw * 0.5, cy + bh],
                radius=bw * 0.5,
                fill=mix_col,
            )
        return

    if wave_style == "pulse":
        steps = 46
        pts_hi: list[tuple[float, float]] = []
        pts_lo: list[tuple[float, float]] = []
        for i in range(steps + 1):
            t = i / steps
            x = x_start + t * span
            env = math.sin(t * math.pi) ** 1.4
            amp = (5.0 + 18.0 * e * (0.55 + 0.45 * math.sin(phase * 2.4 + t * 5.2))) * env * s
            pts_hi.append((x, cy - amp))
            pts_lo.append((x, cy + amp))
        d.polygon(pts_hi + list(reversed(pts_lo)), fill=(c0[0], c0[1], c0[2], int(82 + 52 * e)))
        d.line(
            [(x_start + (i / steps) * span, cy + math.sin((i / steps) * 11.0 - phase * 3.2) * 11.5 * e * (math.sin((i / steps) * math.pi) ** 1.2) * s) for i in range(steps + 1)],
            fill=(c2[0], c2[1], c2[2], 240),
            width=max(1, int(round(2.1 * s))),
            joint="curve",
        )
        return

    # Default: "ribbon" — 3 layered translucent Siri/Liquid-Glass harmonic ribbons
    ribbons = (
        (1.0, 0.0, 17.5, (c0[0], c0[1], c0[2], int(125 * (0.55 + 0.45 * e))), 4.4),
        (1.45, 1.25, 13.5, (c1[0], c1[1], c1[2], int(202 * (0.55 + 0.45 * e))), 2.8),
        (1.9, 2.5, 9.5, (c2[0], c2[1], c2[2], int(244 * (0.60 + 0.40 * e))), 1.9),
    )
    steps = 48
    for freq, off, max_amp, col, lw in ribbons:
        pts: list[tuple[float, float]] = []
        for i in range(steps + 1):
            t = i / steps
            x = x_start + t * span
            env = math.sin(t * math.pi) ** 1.15
            y = cy + math.sin(t * 9.8 * freq - phase * 2.9 + off) * max_amp * e * env * s
            pts.append((x, y))
        d.line(pts, fill=col, width=max(1, int(round(lw * s))), joint="curve")


def render_notch_rgba(
    nw: float,
    nh: float,
    *,
    mode: str,  # "tucked" | "idle" | "live" | "work" | "warn"
    label: str = "Ask Pulse",
    backdrop: Image.Image | None = None,
    phase: float = 0.0,
    voice_energy: float = 0.35,
    spinner_deg: float = 0.0,
    show_close: bool = False,
    close_hovered: bool = False,
    mic_hovered: bool = False,
    wave_theme: str = "cyan",
    wave_style: str = "ribbon",
    edge_style: str = "swept",
) -> Image.Image:
    """Render the 4x supersampled borderless Apple Liquid Glass top-edge notch."""
    nw = max(110.0, min(float(MAX_WIN_W - 60), float(nw)))
    nh = max(8.0, min(float(MAX_WIN_H - 22), float(nh)))

    is_lip = nh <= 32.0
    pal = WAVE_THEMES.get(wave_theme, WAVE_THEMES["cyan"])
    ear_r = 0.0 if is_lip else 26.0
    bot_r = nh if is_lip else min(42.0, nh * 0.60)
    top_pad = 6.0 if (not is_lip and edge_style == "pill") else 0.0

    # 1. Soft real 8-bit ambient shadow underneath notch (zero jaggedness!)
    sh_mask = _notch_mask(
        MAX_WIN_W, MAX_WIN_H, nw + 6, nh + 5, ear_r + 1, bot_r + 1,
        is_lip=is_lip, edge_style=edge_style, scale=1.0,
    )
    shadow = Image.new("RGBA", (MAX_WIN_W, MAX_WIN_H), (0, 0, 0, 0))
    sh_fill = Image.new("RGBA", (MAX_WIN_W, MAX_WIN_H), (0, 0, 0, 60 if is_lip else 94))
    shadow.paste(sh_fill, (0, 0), sh_mask)
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=5.2 if is_lip else 10.5))

    # 2. 4x supersampled silhouette & Liquid Glass body for razor-smooth sloped edges!
    s = 4
    SW, SH = MAX_WIN_W * s, MAX_WIN_H * s
    mask_hi = _notch_mask(
        SW, SH, nw * s, nh * s, ear_r * s, bot_r * s,
        is_lip=is_lip, edge_style=edge_style, scale=float(s),
    )

    tint_map = {
        "live": (pal["tint"], 0.16),
        "warn": ((188, 130, 32), 0.18),
        "work": ((78, 108, 152), 0.10),
    }
    tint_rgb, tint_a = tint_map.get(mode, ((255, 255, 255), 0.04))
    glass_1x = _glass_backdrop_layer(MAX_WIN_W, MAX_WIN_H, backdrop, tint_rgb, tint_a)
    glass_hi = glass_1x.resize((SW, SH), Image.Resampling.BILINEAR)

    body_hi = Image.new("RGBA", (SW, SH), (0, 0, 0, 0))
    body_hi.paste(glass_hi, (0, 0), mask_hi)

    fg = Image.new("RGBA", (SW, SH), (0, 0, 0, 0))
    d = ImageDraw.Draw(fg)
    cx = SW * 0.5
    cy = (top_pad + (nh - top_pad) * 0.49) * s
    x0 = cx - nw * 0.5 * s
    x1 = cx + nw * 0.5 * s

    if is_lip:
        steps_hi = 32
        peak_gl = 135 + int(45 * math.sin(phase * 1.4))
        for i in range(steps_hi):
            f0 = i / steps_hi
            f1 = (i + 1) / steps_hi
            fm = 0.5 * (f0 + f1)
            t0 = 0.30 + 0.40 * f0
            t1 = 0.30 + 0.40 * f1
            a = int(round(peak_gl * (math.sin(fm * math.pi) ** 1.35)))
            if a <= 3:
                continue
            p0 = (x0 + nw * s * t0, _lip_curve_y(t0, nh * s) - 3.8 * s)
            p1 = (x0 + nw * s * t1, _lip_curve_y(t1, nh * s) - 3.8 * s)
            d.line([p0, p1], fill=(244, 249, 255, a), width=max(1, int(round(2.0 * s))))
    else:
        fade = max(0.0, min(1.0, (nh - 32.0) / 28.0))
        alpha = int(round(255 * fade))
        logo_w = _get_logo(LOGO_WHITE_PATH, int(42 * s))
        gc = pal["glow"]

        # Subtle glowing inner lower-rim sheen fading smoothly at both ends
        glow_hw = nw * 0.30 * s
        gy = (nh - 2.2) * s
        if mode == "live":
            _draw_faded_glow_line(d, cx, gy, glow_hw, gc, int(136 * fade), max(1, int(1.6 * s)))
        else:
            _draw_faded_glow_line(d, cx, gy, glow_hw, (255, 255, 255), int(62 * fade), max(1, int(1.4 * s)))

        # Generous balanced horizontal padding inside notch
        inset = 44.0 * s if edge_style == "swept" else 41.0 * s
        lcx = x0 + inset
        rcx = x1 - inset

        if mode == "live":
            # ── LIVE MODE: Logo LEFT · Animated Waves CENTER · Animated Glowing Mic Orb RIGHT ──
            lr = 23 * s
            _draw_glass_capsule(d, lcx, cy, lr, int(26 * fade), int(92 * fade), s)
            if logo_w is not None:
                l_sm = logo_w.resize((int(30 * s), int(30 * s)), Image.Resampling.LANCZOS)
                fg.alpha_composite(l_sm, (int(lcx - l_sm.width * 0.5), int(cy - l_sm.height * 0.5)))

            # Live center visualization spanning cleanly between logo capsule and right mic orb
            _draw_center_waves(
                fg, lcx + 32 * s, rcx - 34 * s, cy, phase, voice_energy, s,
                wave_theme=wave_theme, wave_style=wave_style,
            )

            # Right-side ANIMATED Mic Orb (expands glowing aura rings with live voice!)
            e = max(0.24, min(1.0, voice_energy))
            pulse_r = (24.5 + 8.5 * e * (0.65 + 0.35 * math.sin(phase * 3.0))) * s
            d.ellipse([rcx - pulse_r, cy - pulse_r, rcx + pulse_r, cy + pulse_r], fill=(gc[0], gc[1], gc[2], int(56 * fade)))
            ring_r = (27.0 + 10.0 * ((phase * 0.45) % 1.0)) * s
            ring_a = int((1.0 - ((phase * 0.45) % 1.0)) * 125 * fade)
            d.ellipse([rcx - ring_r, cy - ring_r, rcx + ring_r, cy + ring_r], outline=(gc[0], gc[1], gc[2], ring_a), width=max(1, int(round(1.6 * s))))

            mr = 23.5 * s
            d.ellipse([rcx - mr, cy - mr, rcx + mr, cy + mr], fill=(gc[0], gc[1], gc[2], int(218 * fade)))
            d.arc([rcx - mr + 0.8 * s, cy - mr + 0.8 * s, rcx + mr - 0.8 * s, cy + mr - 0.8 * s], start=205, end=335, fill=(255, 255, 255, int(185 * fade)), width=max(1, int(round(1.3 * s))))
            _draw_sf_mic(d, rcx, cy, (255, 255, 255, alpha), s, scale=1.24)

        elif mode in ("work", "warn"):
            sr = 22.5 * s
            d.ellipse([lcx - sr, cy - sr, lcx + sr, cy + sr], outline=(255, 255, 255, int(28 * fade)), width=int(2.4 * s))
            arc_rgb = (255, 210, 108) if mode == "warn" else pal["arc"]
            d.arc([lcx - sr, cy - sr, lcx + sr, cy + sr], start=spinner_deg, end=spinner_deg + 135, fill=(arc_rgb[0], arc_rgb[1], arc_rgb[2], alpha), width=int(2.8 * s))
            if logo_w is not None:
                l_sm = logo_w.resize((int(28 * s), int(28 * s)), Image.Resampling.LANCZOS)
                fg.alpha_composite(l_sm, (int(lcx - l_sm.width * 0.5), int(cy - l_sm.height * 0.5)))
            if has_complex_script(label):
                lbl_img = render_text_rgba(
                    _short(label, 28), 16.5, max_width=240, color=(248, 250, 254, alpha), weight="semi", supersample=2,
                )
                lbl_hi = lbl_img.resize((int(lbl_img.width * s), int(lbl_img.height * s)), Image.Resampling.LANCZOS)
                fg.alpha_composite(lbl_hi, (int(lcx + 34 * s), int(cy - lbl_hi.height * 0.5)))
            else:
                _draw_tracked_text(
                    d, lcx + 36 * s, cy - 0.5 * s, _short(label, 22),
                    _load_font(int(16.8 * s), "semi"), (248, 250, 254, alpha), tracking_px=0.12 * s,
                )
            rr = 22 * s
            d.ellipse([rcx - rr, cy - rr, rcx + rr, cy + rr], fill=(248, 250, 254, int(250 * fade)))
            sp = 6.4 * s
            d.rounded_rectangle([rcx - sp, cy - sp, rcx + sp, cy + sp], radius=2.8 * s, fill=(14, 16, 22, alpha))

        else:
            # ── HOVER / IDLE OPEN: Specular Logo + Two-Tone "Ask Pulse" + Spacious Close + Larger Mic ──
            lr = 23.5 * s
            _draw_glass_capsule(d, lcx, cy, lr, int(26 * fade), int(88 * fade), s)
            if logo_w is not None:
                l_sm = logo_w.resize((int(30 * s), int(30 * s)), Image.Resampling.LANCZOS)
                fg.alpha_composite(l_sm, (int(lcx - l_sm.width * 0.5), int(cy - l_sm.height * 0.5)))

            txt = _short(label, 18)
            tx = lcx + 36 * s
            if txt.lower() == "ask pulse":
                f_ask = _load_font(int(18.0 * s), "reg")
                f_pulse = _load_font(int(18.5 * s), "bold")
                d.text((tx, cy - 0.5 * s), "Ask ", fill=(224, 232, 245, int(220 * fade)), font=f_ask, anchor="lm")
                try:
                    adv = d.textlength("Ask ", font=f_ask)
                except Exception:
                    adv = 36 * s
                _draw_tracked_text(
                    d, tx + adv, cy - 0.5 * s, "Pulse",
                    f_pulse, (255, 255, 255, int(252 * fade)), tracking_px=0.22 * s,
                )
            else:
                _draw_tracked_text(
                    d, tx, cy - 0.5 * s, txt,
                    _load_font(int(17.8 * s), "semi"), (248, 250, 254, int(248 * fade)), tracking_px=0.16 * s,
                )

            # Generous, comfortable Mic button (never cramped!)
            rr = 23.5 * s
            _draw_glass_capsule(
                d, rcx, cy, rr,
                int((68 if mic_hovered else 36) * fade),
                int((152 if mic_hovered else 102) * fade),
                s,
            )
            _draw_sf_mic(d, rcx, cy, (252, 253, 255, alpha), s, scale=1.24)

            if show_close:
                ccx = rcx - 48 * s
                cr = 15.5 * s
                _draw_glass_capsule(
                    d, ccx, cy, cr,
                    int((74 if close_hovered else 24) * fade),
                    int((118 if close_hovered else 58) * fade),
                    s,
                )
                _draw_rounded_x(
                    d, ccx, cy, 4.7 * s,
                    (250, 252, 255, int((252 if close_hovered else 210) * fade)),
                    max(1, int(round(1.85 * s))),
                )

    fg_clipped = Image.new("RGBA", (SW, SH), (0, 0, 0, 0))
    fg_clipped.paste(fg, (0, 0), mask_hi)
    comp_hi = Image.alpha_composite(body_hi, fg_clipped)
    return Image.alpha_composite(shadow, comp_hi.resize((MAX_WIN_W, MAX_WIN_H), Image.Resampling.LANCZOS))


def _trim_caption(text: str, limit: int = 128) -> str:
    """Keep the most recent complete words when streaming long live captions."""
    t = " ".join(str(text or "").split())
    if len(t) <= limit:
        return t
    tail = t[-(limit - 1):]
    if " " in tail:
        tail = tail.split(" ", 1)[1]
    return "…" + tail.lstrip()


def measure_caption_box(text: str) -> tuple[int, int, Image.Image]:
    """Render shaped Hindi/English caption text and return (box_w, box_h, text_rgba)."""
    display = _trim_caption(text, 128)
    is_hi = has_complex_script(display)
    font_sz = 17.5 if is_hi else 16.5
    text_img = render_text_rgba(
        display,
        font_sz,
        max_width=470,
        color=(250, 252, 255, 255),
        weight="semi",
        supersample=2,
    )
    # Clamp height gracefully so huge blobs never cover the screen
    if text_img.height > 74:
        display = _trim_caption(text, 84)
        text_img = render_text_rgba(
            display, font_sz, max_width=470, color=(250, 252, 255, 255), weight="semi", supersample=2,
        )
    nw = max(220, min(560, text_img.width + 68))
    nh = max(56, min(104, text_img.height + 28))
    return nw, nh, text_img


def render_caption_rgba(
    nw: int,
    nh: int,
    text: str,
    kind: str = "info",
    backdrop: Image.Image | None = None,
    text_img: Image.Image | None = None,
) -> Image.Image:
    """Render an Apple Liquid Glass live caption pill with native shaped Hindi + English text."""
    tcol = (255, 224, 222, 255) if kind == "error" else (250, 252, 255, 255)
    if text_img is None:
        display = _trim_caption(text, 128)
        is_hi = has_complex_script(display)
        text_img = render_text_rgba(
            display,
            17.5 if is_hi else 16.5,
            max_width=max(120, nw - 68),
            color=tcol,
            weight="semi",
            supersample=2,
        )
    elif kind == "error":
        r, g, b, _ = tcol
        t_arr = text_img.copy()
        a_ch = t_arr.getchannel("A")
        text_img = Image.new("RGBA", t_arr.size, (r, g, b, 255))
        text_img.putalpha(a_ch)

    px, pt, pb = 18, 8, 18
    cw, ch = nw + px * 2, nh + pt + pb
    radius = nh * 0.5 if nh <= 64 else 26.0

    sh = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle(
        [px + 1, pt + 7, px + nw - 1, pt + nh + 8], radius=radius, fill=(0, 0, 0, 92)
    )
    sh = sh.filter(ImageFilter.GaussianBlur(radius=9.5))

    s = 3
    mask = Image.new("L", (cw * s, ch * s), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [px * s, pt * s, (px + nw) * s, (pt + nh) * s], radius=radius * s, fill=255
    )
    tint_rgb = {
        "error": (196, 56, 52),
        "warn": (188, 130, 32),
        "success": (36, 152, 78),
        "info": (28, 92, 168),
    }.get(kind, (28, 92, 168))
    glass = _glass_backdrop_layer(cw, ch, backdrop, tint_rgb, 0.09).resize(
        (cw * s, ch * s), Image.Resampling.BILINEAR
    )
    body = Image.new("RGBA", (cw * s, ch * s), (0, 0, 0, 0))
    body.paste(glass, (0, 0), mask)

    dot_rgb = {
        "error": (255, 105, 97),
        "warn": (255, 196, 61),
        "success": (48, 209, 88),
        "info": (100, 210, 255),
    }.get(kind, (100, 210, 255))

    ov = Image.new("RGBA", (cw * s, ch * s), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)

    # Subtle internal top specular sheen for Liquid Glass depth (no hard border!)
    _draw_faded_glow_line(
        od, (px + nw * 0.5) * s, (pt + 1.8) * s, nw * 0.34 * s, (255, 255, 255), 76, max(1, int(1.2 * s))
    )

    cy = (pt + nh * 0.5) * s
    dx = (px + 26) * s
    od.ellipse([dx - 10.0 * s, cy - 10.0 * s, dx + 10.0 * s, cy + 10.0 * s], fill=(dot_rgb[0], dot_rgb[1], dot_rgb[2], 62))
    od.ellipse([dx - 4.6 * s, cy - 4.6 * s, dx + 4.6 * s, cy + 4.6 * s], fill=(dot_rgb[0], dot_rgb[1], dot_rgb[2], 255))

    base = Image.alpha_composite(sh, Image.alpha_composite(body, ov).resize((cw, ch), Image.Resampling.LANCZOS))
    tx = px + 46
    ty = int(round(pt + (nh - text_img.height) * 0.5))
    base.alpha_composite(text_img, (tx, ty))
    return base


def render_tray_rgba(nw: int, nh: int, backdrop: Image.Image | None = None) -> Image.Image:
    px, pt, pb = 14, 6, 14
    cw, ch = nw + px * 2, nh + pt + pb
    sh = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([px + 1, pt + 5, px + nw - 1, pt + nh + 6], radius=nh * 0.5, fill=(0, 0, 0, 82))
    sh = sh.filter(ImageFilter.GaussianBlur(radius=8.0))

    s = 3
    mask = Image.new("L", (cw * s, ch * s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([px * s, pt * s, (px + nw) * s, (pt + nh) * s], radius=nh * 0.5 * s, fill=255)
    glass = _glass_backdrop_layer(cw, ch, backdrop, (255, 255, 255), 0.04).resize((cw * s, ch * s), Image.Resampling.BILINEAR)
    body = Image.new("RGBA", (cw * s, ch * s), (0, 0, 0, 0))
    body.paste(glass, (0, 0), mask)

    ov = Image.new("RGBA", (cw * s, ch * s), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    cy = (pt + nh * 0.5) * s
    od.rounded_rectangle([(px + 8) * s, (pt + 8) * s, (px + nw - 54) * s, (pt + nh - 8) * s], radius=22 * s, fill=(10, 12, 16, 185))
    rcx = (px + nw - 27) * s
    rr = 19 * s
    od.ellipse([rcx - rr, cy - rr, rcx + rr, cy + rr], fill=(248, 250, 255, 255))
    w = int(2.5 * s)
    od.line([(rcx, cy + 7.2 * s), (rcx, cy - 7.2 * s)], fill=(14, 16, 22, 255), width=w)
    od.line([(rcx - 6.0 * s, cy - 1.4 * s), (rcx, cy - 7.2 * s)], fill=(14, 16, 22, 255), width=w)
    od.line([(rcx + 6.0 * s, cy - 1.4 * s), (rcx, cy - 7.2 * s)], fill=(14, 16, 22, 255), width=w)
    return Image.alpha_composite(sh, Image.alpha_composite(body, ov).resize((cw, ch), Image.Resampling.LANCZOS))


def render_dialog_rgba(nw: int, nh: int, title: str, text: str, kind: str, buttons: list[tuple[str, str, int, int]], backdrop: Image.Image | None = None) -> Image.Image:
    px, pt, pb = 14, 6, 14
    cw, ch = nw + px * 2, nh + pt + pb
    sh = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([px + 1, pt + 5, px + nw - 1, pt + nh + 6], radius=24, fill=(0, 0, 0, 86))
    sh = sh.filter(ImageFilter.GaussianBlur(radius=8.5))

    s = 3
    mask = Image.new("L", (cw * s, ch * s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([px * s, pt * s, (px + nw) * s, (pt + nh) * s], radius=24 * s, fill=255)
    glass = _glass_backdrop_layer(cw, ch, backdrop, (255, 255, 255), 0.04).resize((cw * s, ch * s), Image.Resampling.BILINEAR)
    body = Image.new("RGBA", (cw * s, ch * s), (0, 0, 0, 0))
    body.paste(glass, (0, 0), mask)

    acc = (255, 196, 61) if kind == "approval" else (90, 200, 250)
    ov = Image.new("RGBA", (cw * s, ch * s), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    od.ellipse([(px + 20) * s, (pt + 22) * s, (px + 30) * s, (pt + 32) * s], fill=(acc[0], acc[1], acc[2], 255))
    od.text(((px + 42) * s, (pt + 27) * s), title, fill=(248, 250, 255, 255), font=_load_font(int(14.5 * s), "bold"), anchor="lm")
    od.text(((px + 20) * s, (pt + 53) * s), _short(text, 54), fill=(220, 224, 232, 255), font=_load_font(int(12.5 * s), "reg"), anchor="lm")
    bf = _load_font(int(12 * s), "semi")
    for label, style, bx, bw in buttons:
        by, bh = pt + nh - 42, 30
        fill = (248, 250, 255, 255) if style == "primary" else ((180, 52, 52, 215) if style == "danger" else (255, 255, 255, 36))
        fg = (14, 16, 22, 255) if style == "primary" else (248, 250, 255, 255)
        od.rounded_rectangle([(px + bx) * s, by * s, (px + bx + bw) * s, (by + bh) * s], radius=15 * s, fill=fill)
        od.text(((px + bx + bw * 0.5) * s, (by + bh * 0.5) * s - 1), label, fill=fg, font=bf, anchor="mm")
    return Image.alpha_composite(sh, Image.alpha_composite(body, ov).resize((cw, ch), Image.Resampling.LANCZOS))


class FloatingBoard:
    """MacBook-style Liquid Glass Top-Edge Live Notch with Logo + Dual-Side Voice Waves."""

    def __init__(self, root: tk.Tk, callbacks: dict[str, Callable[..., Any]]) -> None:
        self._root = root
        self._cb = callbacks
        self._visible = False
        self._expanded = False
        self._hovered = False
        self._close_hovered = False
        self._mic_hovered = False
        self._tray_open = False
        self._live_active = False
        self._preview_waves = False
        self._preview_job: str | None = None
        self._wave_theme = "cyan"
        self._wave_style = "ribbon"
        self._edge_style = "swept"
        self._notch_size = "standard"
        self._lip_curve = DEFAULT_LIP_CURVE
        self._lip_w, self._lip_h = LIP_PRESETS[DEFAULT_LIP_CURVE]
        self._auto_tuck_ms = AUTO_TUCK_MS
        self._notch_sound = True
        self._mic_level = 0.0
        self._voice_energy = 0.30
        self._status = "idle"
        self._mode = "act"
        self._goal_text = ""
        self._subtitle = ""
        self._exclude_capture = True
        self._opacity = 255
        self._notice: dict[str, Any] | None = None
        self._has_placeholder = True
        self._phase = 0.0

        # Centered top-edge flush anchor (y = 0)
        try:
            sw = int(user32.GetSystemMetrics(0))
        except Exception:
            sw = 1280
        self._win_x = max(0, (sw - MAX_WIN_W) // 2)
        self._win_y = 0

        # Spring morph targets (width & height bounce together!)
        self._cur_w = LIP_W
        self._cur_h = LIP_H
        self._target_w = LIP_W
        self._target_h = LIP_H
        self._vw = 0.0
        self._vh = 0.0

        self._morph_job: str | None = None
        self._anim_job: str | None = None
        self._hover_job: str | None = None
        self._tuck_job: str | None = None
        self._notice_job: str | None = None
        self._dialog_rects: list[tuple[int, int, int, int, Callable[[], Any]]] = []
        self._tray_geom: tuple[int, int, int, int] = (0, 0, TRAY_W + 28, TRAY_H + 20)

        self._sampler = BackdropSampler()
        self._backdrop: Image.Image | None = None

        # Window 1: Fixed-size 32-bit layered Top-Edge Notch (zero resize/cursor flicker!)
        self._win = tk.Toplevel(root)
        self._win.withdraw()
        self._win.overrideredirect(True)
        self._win.wm_attributes("-topmost", True)
        self._win.geometry(f"{MAX_WIN_W}x{MAX_WIN_H}+{self._win_x}+0")
        self._win_cursor = "arrow"
        self._win_hwnd = self._setup_layered_hwnd(self._win)
        self._win.bind("<ButtonRelease-1>", self._on_click)
        self._win.bind("<Button-3>", self._popup_menu)
        self._win.bind("<Escape>", self._on_escape)

        # Window 2: 32-bit layered Caption / Tray / Dialog
        self._notice_win = tk.Toplevel(root)
        self._notice_win.withdraw()
        self._notice_win.overrideredirect(True)
        self._notice_win.wm_attributes("-topmost", True)
        self._notice_cursor = "arrow"
        self._notice_hwnd = self._setup_layered_hwnd(self._notice_win)
        self._notice_win.bind("<Motion>", self._on_tray_motion)
        self._notice_win.bind("<Button-1>", self._on_tray_click)
        self._notice_win.bind("<Escape>", self._on_escape)

        # Window 3: Frameless Entry overlay inside typing tray
        self._entry_win = tk.Toplevel(root)
        self._entry_win.withdraw()
        self._entry_win.overrideredirect(True)
        self._entry_win.wm_attributes("-topmost", True)
        self._entry_win.configure(bg="#0a0c10")
        self._entry_hwnd = self._setup_entry_hwnd(self._entry_win)
        self._entry_var = tk.StringVar()
        self._entry = tk.Entry(
            self._entry_win,
            textvariable=self._entry_var,
            bg="#0a0c10",
            fg="#a1a1aa",
            insertbackground="#5AC8FA",
            relief=tk.FLAT,
            bd=0,
            font=("Segoe UI", 12),
            highlightthickness=0,
        )
        self._entry.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)
        self._entry.bind("<FocusIn>", lambda _e: self._clear_placeholder())
        self._entry.bind("<FocusOut>", lambda _e: self._show_placeholder() if not self._entry_var.get().strip() else None)
        self._entry.bind("<Return>", self._on_submit)
        self._entry.bind("<Escape>", self._on_escape)

        self._menu = tk.Menu(
            self._win, tearoff=0, bg="#1C1C22", fg="#F5F5F7",
            activebackground="#2E2E36", activeforeground="#FFFFFF",
            relief=tk.FLAT, bd=1, font=("Segoe UI", 9),
        )
        self._menu.add_command(label="Open Pulse App…   Ctrl+,", command=lambda: self._fire("open_settings"))
        self._menu.add_command(label="Type Command", command=self._open_tray)
        self._menu.add_separator()
        self._menu.add_command(label="Toggle Mic", command=lambda: self._fire("toggle_live_voice"))
        self._menu.add_command(label="Allow Screen (This Session)", command=lambda: self._fire("screen_consent", "session"))
        self._menu.add_command(label="Revoke Screen Access", command=lambda: self._fire("screen_consent", "revoke"))
        self._menu.add_separator()
        self._menu.add_command(label="Clear Markers", command=lambda: self._fire("clear_overlay"))
        self._menu.add_command(label="Hide Notch", command=self.hide)
        self._menu.add_command(label="Quit Pulse", command=lambda: self._fire("quit"))

    def _setup_layered_hwnd(self, win: tk.Toplevel) -> int:
        win.update_idletasks()
        hwnd = int(user32.GetParent(win.winfo_id()) or win.winfo_id())
        enable_layered_tool_style(hwnd)
        set_window_capture_exclusion(hwnd, self._exclude_capture)
        return hwnd

    def _setup_entry_hwnd(self, win: tk.Toplevel) -> int:
        win.update_idletasks()
        hwnd = int(user32.GetParent(win.winfo_id()) or win.winfo_id())
        try:
            style = user32.GetWindowLongW(hwnd, -20)
            user32.SetWindowLongW(hwnd, -20, (style | 0x00000080) & ~0x00040000)
        except Exception:
            pass
        set_window_capture_exclusion(hwnd, self._exclude_capture)
        return hwnd

    def _recenter_top(self) -> None:
        try:
            sw = int(user32.GetSystemMetrics(0))
        except Exception:
            sw = 1280
        self._win_x = max(0, (sw - MAX_WIN_W) // 2)
        self._win_y = 0

    def _popup_menu(self, event: tk.Event) -> None:
        try:
            self._menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._menu.grab_release()

    def _fire(self, name: str, *args: Any) -> None:
        fn = self._cb.get(name)
        if fn:
            try:
                fn(*args)
            except Exception:
                pass

    def _is_working(self) -> bool:
        return self._status in ("running", "paused", "waiting_approval", "waiting_consent", "stopping")

    def _target_mode(self) -> tuple[str, str, float, float]:
        if (
            not self._expanded
            and not self._is_working()
            and not self._live_active
            and not self._preview_waves
            and not self._tray_open
            and not self._notice
        ):
            return "tucked", "", self._lip_w, self._lip_h
        sz = NOTCH_SIZES.get(self._notch_size, NOTCH_SIZES["standard"])
        if self._status in ("waiting_approval", "waiting_consent"):
            return "warn", self._subtitle or "Confirm action", sz["work"][0], sz["work"][1]
        if self._is_working():
            return "work", self._goal_text if self._status == "running" else (self._subtitle or "Paused"), sz["work"][0], sz["work"][1]
        if self._live_active or self._preview_waves:
            return "live", self._subtitle or "Listening…", sz["live"][0], sz["live"][1]
        return "idle", "Ask Pulse", sz["idle"][0], sz["idle"][1]

    def _grab_backdrop(self) -> None:
        g = self._sampler.grab(self._win_x, self._win_y, MAX_WIN_W, MAX_WIN_H)
        if g is not None:
            self._backdrop = g

    def _present(self) -> None:
        mode, label, _, _ = self._target_mode()
        if self._cur_h <= 30:
            mode = "tucked"
        show_close = self._hovered and mode == "idle" and self._cur_h >= 48
        img = render_notch_rgba(
            self._cur_w,
            self._cur_h,
            mode=mode,
            label=label,
            backdrop=self._backdrop,
            phase=self._phase,
            voice_energy=self._voice_energy,
            spinner_deg=(-self._phase * 115.0) % 360.0,
            show_close=show_close,
            close_hovered=self._close_hovered,
            mic_hovered=self._mic_hovered,
            wave_theme=self._wave_theme,
            wave_style=self._wave_style,
            edge_style=self._edge_style,
        )
        push_layered_rgba(self._win_hwnd, img, self._win_x, self._win_y, self._opacity)

    # ── Bouncy Drop / Tuck Spring Engine ───────────────────────────────────

    def _morph_to_mode(self, *, play_sound: bool = True) -> None:
        mode, _, tw, th = self._target_mode()
        was_tucked = self._target_h <= self._lip_h + 2
        now_tucked = th <= self._lip_h + 2
        self._target_w = tw
        self._target_h = th
        if play_sound and self._notch_sound and self._visible and was_tucked != now_tucked:
            self._fire("sound", "notch_tuck" if now_tucked else "notch_open")
        if self._visible and self._morph_job is None:
            self._step_morph()

    def _step_morph(self) -> None:
        self._morph_job = None
        if not self._visible:
            return
        dt = 0.020
        aw = (-SPRING_K * (self._cur_w - self._target_w) - SPRING_D * self._vw) / SPRING_M
        ah = (-SPRING_K * (self._cur_h - self._target_h) - SPRING_D * self._vh) / SPRING_M
        self._vw += aw * dt
        self._vh += ah * dt
        self._cur_w += self._vw * dt
        self._cur_h += self._vh * dt

        settled = (
            abs(self._cur_w - self._target_w) < 0.9
            and abs(self._cur_h - self._target_h) < 0.6
            and abs(self._vw) < 6.0
            and abs(self._vh) < 5.0
        )
        if settled:
            self._cur_w = self._target_w
            self._cur_h = self._target_h
            self._vw = 0.0
            self._vh = 0.0
            self._present()
            if self._tray_open or self._notice:
                self._draw_tray()
            return
        self._present()
        self._morph_job = self._root.after(16, self._step_morph)

    def _stop_morph(self) -> None:
        if self._morph_job is not None:
            try:
                self._root.after_cancel(self._morph_job)
            except Exception:
                pass
            self._morph_job = None

    def _schedule_tuck(self, delay_ms: int | None = None) -> None:
        self._cancel_tuck()
        wait = self._auto_tuck_ms if delay_ms is None else delay_ms
        if wait <= 0:
            return
        if (
            self._is_working()
            or self._live_active
            or self._preview_waves
            or self._tray_open
            or self._hovered
            or self._notice
        ):
            return
        self._tuck_job = self._root.after(wait, self._do_tuck)

    def _cancel_tuck(self) -> None:
        if self._tuck_job is not None:
            try:
                self._root.after_cancel(self._tuck_job)
            except Exception:
                pass
            self._tuck_job = None

    def _do_tuck(self) -> None:
        self._tuck_job = None
        if (
            self._is_working()
            or self._live_active
            or self._preview_waves
            or self._tray_open
            or self._hovered
            or self._notice
        ):
            return
        self._expanded = False
        self._morph_to_mode(play_sound=True)

    # ── Flicker-Free GetCursorPos Top-Edge Hover Polling ───────────────────

    def _start_hover_poll(self) -> None:
        if self._hover_job is None and self._visible:
            self._poll_hover()

    def _stop_hover_poll(self) -> None:
        if self._hover_job is not None:
            try:
                self._root.after_cancel(self._hover_job)
            except Exception:
                pass
            self._hover_job = None

    def _poll_hover(self) -> None:
        self._hover_job = None
        if not self._visible:
            return
        mx, my = _get_cursor_xy()
        cx = self._win_x + MAX_WIN_W * 0.5
        # Hysteresis cushion prevents edge ping-ponging & cursor flicker!
        pad_x = 16.0 if self._hovered else 4.0
        pad_y = 14.0 if self._hovered else 4.0
        half = max(self._lip_w * 0.5, self._cur_w * 0.5) + pad_x
        hit_h = max(24.0, self._cur_h + pad_y)
        inside = (cx - half <= mx <= cx + half) and (0 <= my <= hit_h)

        # True visible body check for rock-steady hand cursor (never on empty shadow!)
        body_half = max(self._lip_w * 0.48, self._cur_w * 0.5)
        over_body = (cx - body_half <= mx <= cx + body_half) and (0 <= my <= self._cur_h + 2)
        want_cursor = "hand2" if over_body else "arrow"
        if want_cursor != self._win_cursor:
            self._win_cursor = want_cursor
            try:
                self._win.configure(cursor=want_cursor)
            except Exception:
                pass

        close_h = False
        mic_h = False
        if inside and not self._is_working() and not self._live_active and not self._preview_waves and self._cur_h >= 48:
            inset = 44.0 if self._edge_style == "swept" else 41.0
            mcx = cx + self._cur_w * 0.5 - inset
            ccx = mcx - 48.0
            ccy = self._cur_h * 0.49
            close_h = math.hypot(mx - ccx, my - ccy) <= 18
            mic_h = math.hypot(mx - mcx, my - ccy) <= 26

        if inside != self._hovered or close_h != self._close_hovered or mic_h != self._mic_hovered:
            prev_inside = self._hovered
            self._hovered = inside
            self._close_hovered = close_h
            self._mic_hovered = mic_h
            if inside:
                self._cancel_tuck()
                if not self._expanded:
                    self._grab_backdrop()
                    self._expanded = True
                    self._morph_to_mode(play_sound=True)
                elif prev_inside:
                    self._present()
            else:
                self._present()
                self._schedule_tuck()

        self._hover_job = self._root.after(55, self._poll_hover)

    # ── Live Wave & Spinner Animation Loop (stops cleanly when tucked!) ────

    def _ensure_anim(self) -> None:
        if (self._live_active or self._preview_waves or self._is_working()) and self._anim_job is None and self._visible:
            self._tick_anim()

    def _stop_anim(self) -> None:
        if self._anim_job is not None:
            try:
                self._root.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None

    def _tick_anim(self) -> None:
        self._anim_job = None
        if not self._visible or not (self._live_active or self._preview_waves or self._is_working()):
            return
        self._phase += 0.16
        # Smooth organic voice energy envelope (gentle demo swell during preview)
        if self._preview_waves and not self._live_active:
            target_e = 0.52 + 0.34 * abs(math.sin(self._phase * 0.55))
        elif self._live_active:
            target_e = max(0.24, min(1.0, self._mic_level))
        else:
            target_e = 0.0
        self._voice_energy += (target_e - self._voice_energy) * (0.32 if target_e > self._voice_energy else 0.12)
        if self._morph_job is None:
            self._present()
        quiet = self._live_active and self._mic_level < .08 and not self._is_working()
        self._anim_job = self._root.after(150 if quiet else 42, self._tick_anim)

    # ── Lower Liquid Glass Caption / Tray / Dialog ─────────────────────────

    def _show_placeholder(self) -> None:
        self._has_placeholder = True
        self._entry_var.set("Update instruction…" if self._is_working() else "Ask Pulse anything…")
        self._entry.configure(fg="#a1a1aa")

    def _clear_placeholder(self) -> None:
        if self._has_placeholder:
            self._has_placeholder = False
            self._entry_var.set("")
            self._entry.configure(fg="#f5f5f7")

    def _open_tray(self) -> None:
        self._cancel_tuck()
        self._grab_backdrop()
        self._expanded = True
        self._tray_open = True
        self._show_placeholder()
        self._morph_to_mode(play_sound=True)
        self._draw_tray()
        self._root.after(20, lambda: (self._entry.focus_force(), self._clear_placeholder(), self._entry.icursor(tk.END)))

    def _close_tray(self) -> None:
        self._tray_open = False
        self._has_placeholder = True
        self._entry_var.set("")
        self._entry_win.withdraw()
        self._draw_tray()
        self._schedule_tuck()

    def _draw_tray(self) -> None:
        self._dialog_rects = []
        if not self._visible or (not self._tray_open and not self._notice):
            self._entry_win.withdraw()
            self._notice_win.withdraw()
            return

        cx = self._win_x + MAX_WIN_W // 2
        top_y = int(round(max(self._cur_h, self._target_h))) + GAP

        cap_text_img: Image.Image | None = None
        if self._notice and self._notice.get("kind") in ("consent", "approval"):
            nw, nh = 420, 118
            cw, ch = nw + 28, nh + 20
        elif self._tray_open:
            nw, nh = TRAY_W, TRAY_H
            cw, ch = nw + 28, nh + 20
        else:
            txt = str((self._notice or {}).get("text") or "")
            nw, nh, cap_text_img = measure_caption_box(txt)
            cw, ch = nw + 36, nh + 26

        tx, ty = cx - cw // 2, top_y
        bd = self._sampler.grab(tx, ty, cw, ch)

        if self._notice and self._notice.get("kind") in ("consent", "approval"):
            kind = self._notice["kind"]
            if kind == "consent":
                btns = [("Not now", "ghost", 122, 82), ("This session", "primary", 212, 108), ("Always", "ghost", 328, 72)]
                cbs = [lambda: self._respond_consent("deny"), lambda: self._respond_consent("session"), lambda: self._respond_consent("always")]
            else:
                btns = [("Deny", "danger", 238, 76), ("Allow", "primary", 322, 80)]
                cbs = [lambda: self._respond_approval(False), lambda: self._respond_approval(True)]
            img = render_dialog_rgba(nw, nh, str(self._notice.get("title") or ""), str(self._notice.get("text") or ""), kind, btns, backdrop=bd)
            for (_, _, bx, bw), fn in zip(btns, cbs):
                self._dialog_rects.append((14 + bx, 6 + nh - 44, 14 + bx + bw, 6 + nh - 10, fn))
            self._entry_win.withdraw()
        elif self._tray_open:
            img = render_tray_rgba(nw, nh, backdrop=bd)
        else:
            txt = str((self._notice or {}).get("text") or "")
            img = render_caption_rgba(
                nw, nh, txt, str((self._notice or {}).get("kind") or "info"),
                backdrop=bd, text_img=cap_text_img,
            )
            self._entry_win.withdraw()

        self._tray_geom = (tx, ty, cw, ch)
        self._notice_win.deiconify()
        push_layered_rgba(self._notice_hwnd, img, tx, ty, self._opacity)

        if self._tray_open:
            self._entry_win.geometry(f"{nw - 90}x28+{tx + 34}+{ty + 6 + (nh - 28) // 2}")
            self._entry_win.deiconify()
            self._entry_win.lift()

    # ── Click Handling ─────────────────────────────────────────────────────

    def _on_click(self, event: tk.Event) -> None:
        mx, my = event.x_root, event.y_root
        cx = self._win_x + MAX_WIN_W * 0.5
        right = cx + self._cur_w * 0.5

        if self._cur_h <= 30:
            self._grab_backdrop()
            self._expanded = True
            self._morph_to_mode(play_sound=True)
            return

        if not self._is_working() and not self._live_active and self._hovered:
            if math.hypot(mx - (right - 92), my - self._cur_h * 0.49) <= 19:
                self.hide()
                return

        if self._is_working() and mx >= right - 72:
            self._fire("stop")
            return
        if not self._is_working() and not self._live_active and mx >= right - 72:
            self._fire("toggle_live_voice")
            return
        if self._live_active:
            # Clicking the RIGHT-SIDE animated Mic Orb toggles Live Voice off
            if mx >= right - 76:
                self._fire("toggle_live_voice")
                return

        if self._tray_open:
            self._close_tray()
        else:
            self._open_tray()

    def _on_tray_motion(self, event: tk.Event) -> None:
        want = "arrow"
        if self._dialog_rects:
            for x0, y0, x1, y1, _fn in self._dialog_rects:
                if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                    want = "hand2"
                    break
        elif self._tray_open:
            _, _, cw, _ = self._tray_geom
            if event.x >= cw - 66:
                want = "hand2"
        elif self._notice:
            want = "hand2"
        if want != self._notice_cursor:
            self._notice_cursor = want
            try:
                self._notice_win.configure(cursor=want)
            except Exception:
                pass

    def _on_tray_click(self, event: tk.Event) -> None:
        if self._dialog_rects:
            for x0, y0, x1, y1, fn in self._dialog_rects:
                if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                    fn()
                    return
            return
        if self._tray_open:
            _, _, cw, _ = self._tray_geom
            if event.x >= cw - 66:
                self._on_submit()
            return
        if self._notice:
            self.clear_notice()

    def _respond_consent(self, scope: str) -> None:
        self.clear_notice()
        self._fire("screen_consent", scope)

    def _respond_approval(self, approved: bool) -> None:
        self.clear_notice()
        self._fire("approve", approved)

    def _on_submit(self, _e: Any = None) -> str:
        raw = "" if self._has_placeholder else self._entry_var.get().strip()
        self._close_tray()
        if not raw:
            return "break"
        if self._is_working():
            self._fire("steer", raw)
        elif self._live_active:
            self._fire("live_text", raw)
        else:
            self._goal_text = raw
            self._fire("run_goal", raw, self._mode)
        return "break"

    def _on_escape(self, _e: Any = None) -> str:
        if self._tray_open:
            self._close_tray()
        elif self._live_active:
            self._fire("toggle_live_voice")
        elif self._is_working():
            self._fire("stop")
        else:
            self.hide()
        return "break"

    # ── Public API ─────────────────────────────────────────────────────────

    def is_visible(self) -> bool:
        return self._visible

    def current_view(self) -> str:
        return "composer" if self._cur_h > 26 else "orb"

    def set_capture_exclusion(self, exclude: bool) -> None:
        self._exclude_capture = bool(exclude)
        set_window_capture_exclusion(self._win_hwnd, self._exclude_capture)
        set_window_capture_exclusion(self._notice_hwnd, self._exclude_capture)
        set_window_capture_exclusion(self._entry_hwnd, self._exclude_capture)

    def set_live_state(self, active: bool, caption: str = "") -> None:
        self._live_active = bool(active)
        if caption:
            self._subtitle = caption
        elif not active:
            self._subtitle = ""
        if self._visible:
            if active:
                self._cancel_tuck()
                self._grab_backdrop()
                self._expanded = True
                self._morph_to_mode(play_sound=True)
                self._ensure_anim()
            else:
                self._stop_anim()
                self._expanded = False
                self._morph_to_mode(play_sound=True)

    def set_mic_level(self, level: float) -> None:
        """Set mic level with fast decay for responsive stop detection."""
        v = max(0.0, min(1.0, float(level)))
        # Faster decay when below threshold - instant stop feel
        decay = 0.65 if v < 0.15 else 0.42
        self._mic_level = v if v > self._mic_level else (self._mic_level * decay + v * (1.0 - decay))

    def show(self, view: str | None = None, focus_input: bool = False) -> None:
        was = self._visible
        self._visible = True
        self._recenter_top()
        self._grab_backdrop()
        # Start tucked into bezel or spring open briefly if requested
        if focus_input:
            self._expanded = True
        else:
            self._expanded = (view != "orb")
        _, _, tw, th = self._target_mode()
        self._cur_w, self._cur_h = self._lip_w, self._lip_h
        self._target_w, self._target_h = tw, th
        self._win.deiconify()
        self._present()
        self._start_hover_poll()
        if self._expanded:
            if self._notch_sound:
                self._fire("sound", "notch_open")
            self._morph_to_mode(play_sound=False)
            if focus_input:
                self._open_tray()
            else:
                self._schedule_tuck()
        self._ensure_anim()
        if not was:
            self._fire("visibility_changed", True, self.current_view())

    def preview_mode(self, mode: str = "live", duration_ms: int = 3200) -> None:
        """Preview any notch state live on the top edge (live, idle, tucked, caption)."""
        m = (mode or "live").lower()
        if self._preview_job is not None:
            try:
                self._root.after_cancel(self._preview_job)
            except Exception:
                pass
            self._preview_job = None
        if not self._visible:
            self.show(view="orb", focus_input=False)
        self._cancel_tuck()
        self._grab_backdrop()

        if m == "tucked":
            self._preview_waves = False
            self._stop_anim()
            self._expanded = False
            self._morph_to_mode(play_sound=True)
            return

        if m == "idle":
            self._preview_waves = False
            self._stop_anim()
            self._expanded = True
            self._morph_to_mode(play_sound=True)
            self._present()
            self._schedule_tuck(max(1600, int(duration_ms)))
            return

        if m == "caption":
            self._preview_waves = False
            self._stop_anim()
            self.show_notice("Pulse", "नमस्ते! Chrome खोल रहा हूँ — ready.", kind="info", auto_hide_ms=max(2000, int(duration_ms)))
            return

        # Default: "live" animated waves preview
        self._preview_waves = True
        self._expanded = True
        self._morph_to_mode(play_sound=True)
        self._ensure_anim()

        def _end_preview() -> None:
            self._preview_job = None
            self._preview_waves = False
            if not self._live_active and not self._is_working():
                self._stop_anim()
                self._schedule_tuck(600)
            self._present()

        self._preview_job = self._root.after(max(1200, int(duration_ms)), _end_preview)

    def preview_waves(self, duration_ms: int = 3200) -> None:
        """Briefly drop the notch into Live Wave preview so users can tune colors/lip."""
        self.preview_mode("live", duration_ms)

    def hide(self) -> None:
        if not self._visible:
            return
        self._visible = False
        self._tray_open = False
        self._hovered = False
        self._close_hovered = False
        self._mic_hovered = False
        self._preview_waves = False
        if self._preview_job is not None:
            try:
                self._root.after_cancel(self._preview_job)
            except Exception:
                pass
            self._preview_job = None
        self._stop_hover_poll()
        self._cancel_tuck()
        self._cancel_notice_hide()
        self._stop_morph()
        self._stop_anim()
        self._entry_win.withdraw()
        self._notice_win.withdraw()
        self._win.withdraw()
        self._fire("visibility_changed", False, self.current_view())

    def toggle(self) -> None:
        self.hide() if self._visible else self.show(focus_input=False)

    def set_view(self, view: str) -> None:
        if view == "orb":
            self._expanded = False
            self._morph_to_mode(play_sound=True)
        else:
            self._expanded = True
            self._morph_to_mode(play_sound=True)
        if self._visible:
            self._fire("visibility_changed", True, view)

    def apply_config(self, cfg_public: dict[str, Any]) -> None:
        self._mode = str(cfg_public.get("mode") or "act")
        excl = cfg_public.get("exclude_from_capture")
        if excl is not None:
            self.set_capture_exclusion(bool(excl))
        op = float(cfg_public.get("floating_opacity") or 1.0)
        self._opacity = max(220, min(255, int(round(op * 255))))

        wt = str(cfg_public.get("notch_wave_theme") or self._wave_theme).lower()
        if wt in WAVE_THEMES:
            self._wave_theme = wt

        ws = str(cfg_public.get("notch_wave_style") or self._wave_style).lower()
        if ws in WAVE_STYLES:
            self._wave_style = ws

        es = str(cfg_public.get("notch_edge_style") or self._edge_style).lower()
        if es in EDGE_STYLES:
            self._edge_style = es

        ns = str(cfg_public.get("notch_size") or self._notch_size).lower()
        size_changed = False
        if ns in NOTCH_SIZES:
            size_changed = ns != self._notch_size
            self._notch_size = ns

        lc = str(cfg_public.get("notch_lip_curve") or self._lip_curve).lower()
        lip_changed = False
        if lc in LIP_PRESETS:
            lip_changed = lc != self._lip_curve
            self._lip_curve = lc
            self._lip_w, self._lip_h = LIP_PRESETS[lc]

        if "notch_auto_hide_s" in cfg_public and cfg_public.get("notch_auto_hide_s") is not None:
            try:
                sec = float(cfg_public["notch_auto_hide_s"])
                self._auto_tuck_ms = 0 if sec <= 0 else max(1200, int(round(sec * 1000)))
            except Exception:
                pass

        if "notch_sound_enabled" in cfg_public and cfg_public.get("notch_sound_enabled") is not None:
            self._notch_sound = bool(cfg_public["notch_sound_enabled"])

        if self._visible:
            if (lip_changed or size_changed) and not self._is_working():
                self._morph_to_mode(play_sound=False)
            else:
                self._present()

    def set_status(self, status: str, goal: str = "", subtitle: str = "") -> None:
        self._status = status or "idle"
        if goal:
            self._goal_text = goal
        if subtitle:
            self._subtitle = subtitle
        if not self._visible:
            return
        if self._is_working():
            self._cancel_tuck()
            self._grab_backdrop()
            self._expanded = True
            self._morph_to_mode(play_sound=True)
            self._ensure_anim()
        else:
            self._stop_anim()
            self._present()
            self._schedule_tuck()

    def _cancel_notice_hide(self) -> None:
        if self._notice_job is not None:
            try:
                self._root.after_cancel(self._notice_job)
            except Exception:
                pass
            self._notice_job = None

    def _schedule_notice_hide(self, delay_ms: int) -> None:
        self._cancel_notice_hide()
        if delay_ms > 0 and self._visible:
            self._notice_job = self._root.after(int(delay_ms), self._auto_clear_notice)

    def _auto_clear_notice(self) -> None:
        self._notice_job = None
        if self._notice and self._notice.get("kind") not in ("consent", "approval"):
            self.clear_notice()

    def show_consent(self) -> None:
        self._cancel_notice_hide()
        self._notice = {"kind": "consent", "title": "Allow screen access?", "text": "Pulse watches your screen only while you allow it."}
        self._cancel_tuck()
        self._expanded = True
        self._morph_to_mode(play_sound=True)
        self._draw_tray()

    def show_approval(self, reason: str) -> None:
        self._cancel_notice_hide()
        self._notice = {"kind": "approval", "title": "Confirm action", "text": reason}
        self._cancel_tuck()
        self._expanded = True
        self._morph_to_mode(play_sound=True)
        self._draw_tray()

    def show_notice(self, title: str, text: str, kind: str = "info", auto_hide_ms: int | None = None) -> None:
        if not self._visible:
            return
        was_open = self._expanded
        self._notice = {"kind": kind, "title": title, "text": text}
        self._cancel_tuck()
        self._expanded = True
        self._morph_to_mode(play_sound=not was_open)
        self._draw_tray()
        if auto_hide_ms is None:
            delay = 4200 if kind in ("error", "warn") else (0 if kind in ("consent", "approval") else 3000)
        else:
            delay = int(auto_hide_ms)
        self._schedule_notice_hide(delay)

    def clear_notice(self) -> None:
        self._cancel_notice_hide()
        self._notice = None
        self._draw_tray()
        self._schedule_tuck()

    def set_route_indicator(self, redirected: bool, label: str = "") -> None:
        if redirected and label:
            self._subtitle = label
