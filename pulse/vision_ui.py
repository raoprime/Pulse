"""Fast Windows UI Automation grounding + Set-of-Mark image annotator for pinpoint clicking.

Gives Pulse exact element IDs, readable labels, and center pixel coordinates so the AI
stops wildly guessing coordinates on raw screenshots.
"""

from __future__ import annotations

import io
import time
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw, ImageFont

try:
    import uiautomation as auto
except ImportError:  # pragma: no cover
    auto = None  # type: ignore[assignment]

INTERACTIVE_TYPES = {
    "ButtonControl",
    "EditControl",
    "HyperlinkControl",
    "MenuItemControl",
    "TabItemControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "ComboBoxControl",
    "ListItemControl",
    "TreeItemControl",
    "DataItemControl",
    "SplitButtonControl",
    "MenuBarControl",
}

SHORT_TYPE = {
    "ButtonControl": "Btn",
    "EditControl": "Input",
    "HyperlinkControl": "Link",
    "MenuItemControl": "Menu",
    "TabItemControl": "Tab",
    "CheckBoxControl": "Check",
    "RadioButtonControl": "Radio",
    "ComboBoxControl": "Dropdown",
    "ListItemControl": "Item",
    "TreeItemControl": "Tree",
    "DataItemControl": "Row",
    "SplitButtonControl": "Btn",
    "MenuBarControl": "MenuBar",
}


@dataclass
class UIElement:
    mark_id: int
    control_type: str
    name: str
    left: int
    top: int
    right: int
    bottom: int
    cx: int
    cy: int

    def norm_center(self, screen_w: int, screen_h: int) -> tuple[int, int]:
        nx = int(max(0, min(1000, round(self.cx * 1000.0 / max(1, screen_w)))))
        ny = int(max(0, min(1000, round(self.cy * 1000.0 / max(1, screen_h)))))
        return nx, ny

    def prompt_line(self, screen_w: int, screen_h: int) -> str:
        short = SHORT_TYPE.get(self.control_type, self.control_type.replace("Control", ""))
        nx, ny = self.norm_center(screen_w, screen_h)
        clean_name = " ".join((self.name or "").split())[:52]
        label = f'"{clean_name}"' if clean_name else "(unlabeled)"
        return f"[{self.mark_id}] {short} {label} @({nx},{ny})"


def collect_interactive_elements(
    screen_w: int,
    screen_h: int,
    max_elements: int = 55,
    max_seconds: float = 0.45,
) -> list[UIElement]:
    """Walk the foreground Windows window (+ Taskbar) with COM thread init to find real clickable controls."""
    if auto is None:
        return []

    deadline = time.monotonic() + max_seconds
    results: list[UIElement] = []
    seen_centers: set[tuple[int, int]] = set()

    def _walk(ctrl: Any, depth: int) -> None:
        if len(results) >= max_elements or time.monotonic() >= deadline or depth > 28:
            return
        try:
            children = ctrl.GetChildren()
        except Exception:
            return

        for child in children:
            if len(results) >= max_elements or time.monotonic() >= deadline:
                return
            try:
                if child.IsOffscreen:
                    continue
                ctype = child.ControlTypeName
                rect = child.BoundingRectangle
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if w < 10 or h < 10:
                    if ctype not in INTERACTIVE_TYPES:
                        _walk(child, depth + 1)
                    continue
                if rect.right <= 0 or rect.bottom <= 0 or rect.left >= screen_w or rect.top >= screen_h:
                    continue
                # Recurse through large container panes (Chrome/Electron nest deeply!)
                if w > screen_w * 0.92 or h > screen_h * 0.90:
                    _walk(child, depth + 1)
                    continue

                if ctype in INTERACTIVE_TYPES and child.IsEnabled and not child.IsPassword:
                    if not (0 <= (rect.left+rect.right)//2 < screen_w and 0 <= (rect.top+rect.bottom)//2 < screen_h):
                        continue
                    name = (child.Name or "").strip()
                    cx = max(0, min(screen_w - 1, (rect.left + rect.right) // 2))
                    cy = max(0, min(screen_h - 1, (rect.top + rect.bottom) // 2))
                    bucket = (cx // 14, cy // 14)
                    if (name or ctype == "EditControl") and bucket not in seen_centers:
                        seen_centers.add(bucket)
                        results.append(
                            UIElement(
                                mark_id=len(results) + 1,
                                control_type=ctype,
                                name=name,
                                left=int(rect.left),
                                top=int(rect.top),
                                right=int(rect.right),
                                bottom=int(rect.bottom),
                                cx=int(cx),
                                cy=int(cy),
                            )
                        )
                        if ctype not in ("ListItemControl", "DataItemControl"):
                            continue
            except Exception:
                continue

            try:
                _walk(child, depth + 1)
            except Exception:
                pass

    try:
        # Required on Windows when called from FastAPI/asyncio worker threads!
        with auto.UIAutomationInitializerInThread():
            fg = auto.GetForegroundControl()
            if fg:
                _walk(fg, 0)
            # Also include Windows Taskbar buttons if budget remains
            if len(results) < max_elements and time.monotonic() < deadline:
                tb = auto.PaneControl(ClassName="Shell_TrayWnd", searchDepth=1)
                if tb.Exists(0, 0):
                    _walk(tb, 0)
    except Exception:
        pass
    return results


def format_elements_for_prompt(
    elements: list[UIElement], screen_w: int, screen_h: int
) -> str:
    if not elements:
        return ""
    lines = [
        "Visible interactive UI elements (use click_element with `id` for exact pinpoint clicks!):"
    ]
    for el in elements[:55]:
        lines.append(el.prompt_line(screen_w, screen_h))
    return "\n".join(lines)


def annotate_screenshot_for_ai(
    jpg_bytes: bytes,
    elements: list[UIElement],
    screen_size: tuple[int, int],
) -> bytes:
    """Overlay subtle Set-of-Mark ID tags + faint 0-1000 coordinate rulers onto the AI frame.

    The user's real screen is NEVER altered by this — only the JPEG sent to the vision model.
    """
    try:
        img = Image.open(io.BytesIO(jpg_bytes)).convert("RGBA")
        iw, ih = img.size
        sw, sh = max(1, screen_size[0]), max(1, screen_size[1])
        sx = iw / float(sw)
        sy = ih / float(sh)

        overlay = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
        d = ImageDraw.Draw(overlay)
        font = ImageFont.load_default()

        # Subtle faint 0..1000 coordinate ticks along top & left edges for fallback precision
        for n in range(100, 1000, 100):
            gx = int(iw * n / 1000.0)
            gy = int(ih * n / 1000.0)
            d.line([(gx, 0), (gx, ih)], fill=(255, 255, 255, 18), width=1)
            d.line([(0, gy), (iw, gy)], fill=(255, 255, 255, 18), width=1)
            d.rectangle([gx - 12, 0, gx + 14, 12], fill=(15, 18, 24, 165))
            d.text((gx - 10, 1), str(n), fill=(180, 220, 255, 230), font=font)
            d.rectangle([0, gy - 6, 22, gy + 7], fill=(15, 18, 24, 165))
            d.text((2, gy - 5), str(n), fill=(180, 220, 255, 230), font=font)

        # Crisp Set-of-Mark badges on discovered interactive controls
        for el in elements:
            x1 = max(0, int(el.left * sx))
            y1 = max(0, int(el.top * sy))
            x2 = min(iw - 1, int(el.right * sx))
            y2 = min(ih - 1, int(el.bottom * sy))
            d.rectangle([x1, y1, x2, y2], outline=(98, 183, 255, 145), width=1)
            tag = str(el.mark_id)
            tw = 7 * len(tag) + 6
            th = 13
            bx = max(0, min(iw - tw - 1, x1))
            by = max(0, y1 - th if y1 >= th else y1)
            d.rounded_rectangle([bx, by, bx + tw, by + th], radius=3, fill=(24, 108, 220, 225))
            d.text((bx + 3, by + 1), tag, fill=(255, 255, 255, 255), font=font)

        merged = Image.alpha_composite(img, overlay).convert("RGB")
        buf = io.BytesIO()
        merged.save(buf, format="JPEG", quality=78, optimize=True)
        return buf.getvalue()
    except Exception:
        return jpg_bytes


def visual_boxes(jpg, size, elements):
    """Pair aligned horizontal edges to suggest unlabelled controls on sparse screens."""
    import re
    from PIL import ImageChops
    img = Image.open(io.BytesIO(jpg)).convert("L")
    img.thumbnail((800, 600))
    w, h = img.size
    rows = ImageChops.difference(img, ImageChops.offset(img, 0, 1)).point(
        lambda v: 255 if v > 28 else 0).tobytes()
    edges = {}
    out = list(elements)
    for y in range(1, h):
        for run in re.finditer(b"\xff{32,}", rows[y*w:(y+1)*w]):
            a, b = run.span()
            if b-a > w*.55:
                continue
            key = (round(a/4), round(b/4))
            top = edges.setdefault(key, y)
            if y-top < 12:
                continue
            edges[key] = y
            if y-top > 60 or b-a < y-top:
                continue
            l, r = a*size[0]//w, b*size[0]//w
            t, bottom = top*size[1]//h, y*size[1]//h
            x, cy = (l+r)//2, (t+bottom)//2
            if any(abs(e.cx-x)<16 and abs(e.cy-cy)<16 for e in out):
                continue
            out.append(UIElement(len(out)+1, "VisualCandidate", "", l,t,r,bottom,x,cy))
            if len(out) >= len(elements)+12:
                return out
    return out


def replace_chat_search(x, y, query, interrupt):
    """Only modify an accessible WhatsApp search edit, never paste into unknown focus."""
    try:
        with auto.UIAutomationInitializerInThread():
            field = auto.ControlFromPoint(x, y)
            if ("whatsapp" not in auto.GetForegroundControl().Name.lower()
                    or field.ControlTypeName != "EditControl"
                    or "search" not in field.Name.lower() or field.IsPassword):
                return "FAILED: WhatsApp search field not verified"
            value = field.GetValuePattern()
            if interrupt and interrupt.is_set():
                return "FAILED: Interrupted"
            value.SetValue(query)
            if value.Value == query:
                return f"Search field verified for {query!r}. Inspect exact result before opening."
    except Exception:
        pass
    return "FAILED: Cannot verify accessible search value. Inspect current screen."


def send_verified_draft(action, lookup, interrupt):
    """Re-read the header, draft and button after approval, invoking only that button."""
    try:
        with auto.UIAutomationInitializerInThread():
            window = auto.GetForegroundControl()
            if "whatsapp" not in window.Name.casefold():
                return "FAILED: WhatsApp is not active"
            header, edit, button = [auto.ControlFromPoint(*lookup[i][:2]) for i in action["ids"]]
            rect = window.BoundingRectangle
            height = rect.bottom - rect.top
            title, field, send = (c.BoundingRectangle for c in (header, edit, button))
            if not (height > 0 and title.bottom <= rect.top + height*.25
                    and field.top >= rect.top + height*.65 and title.left >= field.left - 100
                    and send.top <= field.bottom and send.bottom >= field.top
                    and all(c.ProcessId == window.ProcessId and not c.IsOffscreen
                            for c in (header, edit, button))
                    and header.Name.strip() == action["recipient"]
                    and edit.ControlTypeName == "EditControl" and not edit.IsPassword
                    and "search" not in edit.Name.lower()
                    and edit.GetValuePattern().Value == action["draft"]
                    and button.ControlTypeName == "ButtonControl" and button.IsEnabled
                    and button.Name.strip().casefold() in ("send", "send message", "भेजें")):
                return "FAILED: Chat header, draft or Send control not verified"
            invoke = button.GetInvokePattern()
            if auto.GetForegroundControl().NativeWindowHandle != window.NativeWindowHandle or (interrupt and interrupt.is_set()):
                return "FAILED: Interrupted or focus changed"
            try:
                invoke.Invoke()
            except Exception:
                return "FAILED: Send outcome unknown. Do not retry."
            return "Invoked Send once. Verify the outgoing bubble before DONE."
    except Exception:
        return "FAILED: WhatsApp controls unavailable. Inspect chat before proceeding."


def _classic_selection(handle):
    import ctypes as ct
    from ctypes import wintypes as wt
    send = ct.WinDLL("user32").SendMessageTimeoutW
    send.argtypes = [wt.HWND, wt.UINT, ct.c_size_t, ct.c_ssize_t, wt.UINT, wt.UINT,
                     ct.POINTER(ct.c_size_t)]
    def message(code, first=0, second=0):
        result = ct.c_size_t()
        if not send(handle, code, first, second, 2, 200, ct.byref(result)):
            raise TimeoutError
        return result.value
    size = message(14)
    if size >= 65536:
        return None
    buf = ct.create_unicode_buffer(size+1)
    if message(13, size+1, ct.addressof(buf)) != size:
        return None
    start, end = wt.DWORD(), wt.DWORD()
    message(0xB0, ct.addressof(start), ct.addressof(end))
    if not 0 <= start.value <= end.value <= size:
        return None
    # Edit control offsets count UTF-16 code units, including surrogate pairs.
    return tuple(ct.wstring_at(ct.addressof(buf)+2*i, j-i)
                 for i,j in ((0,start.value),(start.value,end.value),(end.value,size)))


def notepad_snapshot(hwnd, pid):
    """Read text split at the selection. Never persist document contents."""
    try:
        with auto.UIAutomationInitializerInThread():
            field = auto.GetFocusedControl()
            if (auto.GetForegroundControl().NativeWindowHandle != hwnd or not field
                    or field.ProcessId != pid or not field.HasKeyboardFocus
                    or field.IsPassword or field.IsOffscreen or not field.IsEnabled
                    or field.ControlTypeName not in ("DocumentControl", "EditControl")):
                return None
            # Exclude Find, Rename, Save As and other secondary editors.
            klass = field.ClassName.lower()
            if not (klass.startswith("richedit") or
                    (klass == "edit" and field.AutomationId == "15")):
                return None
            if klass == "edit":
                parts = _classic_selection(field.NativeWindowHandle)
                rid = tuple(field.GetRuntimeId())
                return (hwnd, pid, rid, *parts) if parts and rid else None
            pattern = field.GetTextPattern()
            selections = pattern.GetSelection()
            if len(selections) != 1:
                return None
            selection = selections[0]
            left = pattern.DocumentRange
            right = pattern.DocumentRange
            left.MoveEndpointByRange(1, selection, 0, waitTime=0)
            right.MoveEndpointByRange(0, selection, 1, waitTime=0)
            parts = tuple(r.GetText(65537) for r in (left, selection, right))
            rid = tuple(field.GetRuntimeId())
            if not rid or any(len(part) >= 65536 for part in parts):
                return None
            return (hwnd, pid, rid, *parts)
    except Exception:
        return None


def focused_input_id():
    """Return a comparable identity without reading or recording field contents."""
    try:
        with auto.UIAutomationInitializerInThread():
            field = auto.GetFocusedControl()
            if (field and field.HasKeyboardFocus and field.IsEnabled and not field.IsOffscreen
                    and not field.IsPassword):
                runtime_id = tuple(field.GetRuntimeId())
                if runtime_id:
                    return (field.ProcessId, runtime_id)
    except Exception:
        pass
    return None


def focused_input_at(x, y):
    """Require the focused field and clicked point to identify the same input."""
    try:
        with auto.UIAutomationInitializerInThread():
            focused = auto.GetFocusedControl()
            if (not focused or focused.IsPassword or not focused.IsEnabled
                    or focused.IsOffscreen or not focused.HasKeyboardFocus):
                return False
            point = auto.ControlFromPoint(x, y)
            for _ in range(5):
                if not point or point.IsPassword:
                    return False
                if auto.ControlsAreSame(focused, point):
                    return focused.ControlTypeName in ("EditControl", "DocumentControl", "ComboBoxControl")
                point = point.GetParentControl()
    except Exception:
        return False
    return False


def target_matches(jpg, size, x, y, element=None, origin=(0, 0)):
    """Compare the intended control with the live point after pointer movement."""
    from PIL import ImageGrab, ImageChops
    try:
        if not (0 <= x-origin[0] < size[0] and 0 <= y-origin[1] < size[1]):
            return False
        if element and element.name and auto is not None:
            with auto.UIAutomationInitializerInThread():
                control = auto.ControlFromPoint(x, y)
                for _ in range(5):
                    if not control:
                        break
                    if (control.ControlTypeName == element.control_type and
                            (control.Name or "").strip() == element.name):
                        rect = control.BoundingRectangle
                        return (control.IsEnabled and not control.IsOffscreen and
                                rect.left <= x < rect.right and rect.top <= y < rect.bottom)
                    control = control.GetParentControl()
                return False
        # Unlabelled / visual targets have no stable identity. Compare the local patch.
        old = Image.open(io.BytesIO(jpg)).convert("RGB")
        sx, sy = old.width / size[0], old.height / size[1]
        x, y = x-origin[0], y-origin[1]
        box = (max(0, x-88), max(0, y-22), min(size[0], x+88), min(size[1], y+22))
        prior = old.crop(tuple(round(v * scale) for v, scale in zip(box, (sx,sy,sx,sy))))
        bounds = tuple(v + offset for v, offset in zip(box, origin*2))
        live = ImageGrab.grab(bbox=bounds, all_screens=True).convert("RGB").resize(prior.size, Image.Resampling.BILINEAR)
        diff = ImageChops.difference(prior, live).convert("L")
        return sum(diff.histogram()[55:]) < max(10, prior.width * prior.height * .012)
    except Exception:
        return False
