"""Freefall-style ~1ms local reflex/shortcut grammar (bypasses the LLM for instant commands).

Supports both English and Hinglish natural commands. Every matched action still goes
through Pulse's host-side Safety Gate before touching Windows.
"""

from __future__ import annotations

import re
from typing import Any

KNOWN_SITES: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "whatsapp web": "https://web.whatsapp.com",
    "reddit": "https://www.reddit.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "instagram": "https://www.instagram.com",
    "netflix": "https://www.netflix.com",
    "spotify web": "https://open.spotify.com",
}

KNOWN_APPS: dict[str, str] = {
    "notepad": "notepad",
    "note pad": "notepad",
    "calculator": "calculator",
    "calc": "calculator",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "edge",
    "browser": "chrome",
    "explorer": "explorer",
    "file explorer": "explorer",
    "files": "explorer",
    "recycle bin": "recycle bin",
    "settings": "settings",
    "bluetooth": "bluetooth settings",
    "bluetooth settings": "bluetooth settings",
    "paint": "paint",
    "task manager": "task manager",
    "terminal": "terminal",
    "powershell": "powershell",
    "cmd": "cmd",
    "vs code": "vscode",
    "vscode": "vscode",
    "word": "word",
    "excel": "excel",
    "powerpoint": "powerpoint",
    "spotify": "spotify",
    "whatsapp": "whatsapp",
    "telegram": "telegram",
}


def _match_open_target(target: str) -> dict[str, Any] | None:
    t = re.sub(r"\s+(app|website|site|page|window|browser)$", "", target.strip().lower()).strip()
    if t in KNOWN_SITES:
        return {"type": "open_url", "url": KNOWN_SITES[t], "reason": f"Open {t}"}
    if t in KNOWN_APPS:
        return {"type": "open_app", "name": KNOWN_APPS[t], "reason": f"Open {t}"}
    if re.fullmatch(r"[a-z0-9-]+\.(com|org|net|in|io|dev|ai|co)(/\S*)?", t):
        return {"type": "open_url", "url": f"https://{t}", "reason": f"Open {t}"}
    return None


def _clean_close_target(target: str) -> str:
    t = re.sub(r"^(?:the|a|an|my|mera|meri|mere|ye|yeh)\s+", "", target.strip().lower()).strip()
    t = re.sub(r"\s+(?:app|application|window|program|software|ko)$", "", t).strip()
    t = re.sub(r"\s+ko$", "", t).strip()
    return KNOWN_APPS.get(t, t)


def match_reflex(goal: str) -> tuple[list[dict[str, Any]], str] | None:
    """If the command is a simple direct action, return (actions, reply) for ~1ms execution."""
    raw = " ".join((goal or "").strip().split())
    low = raw.lower().rstrip(".!?।")
    if not low or len(low) > 64:
        return None

    # Ignore compound / multi-step sentences ("open notepad and write hello") — let Planner handle them!
    if any(sep in low for sep in (" and ", " aur ", " then ", " phir ", " karke ", " kar ke ", " likh", " write ", " type ", " search ", " dhund")):
        return None

    # Scroll commands
    if re.fullmatch(r"(scroll down|go down|down|neeche scroll( karo)?|niche scroll( karo)?|thoda neeche)", low):
        return ([{"type": "scroll", "x": 500, "y": 500, "delta": -6}], "Scrolled down.")
    if re.fullmatch(r"(scroll up|go up|up|upar scroll( karo)?|thoda upar)", low):
        return ([{"type": "scroll", "x": 500, "y": 500, "delta": 6}], "Scrolled up.")

    # Direct shortcut commands
    shortcuts: list[tuple[str, list[str], str]] = [
        (r"(new tab|open new tab|nayi tab( kholo)?|new tab kholo)", ["ctrl", "t"], "Opened new tab."),
        (r"(close tab|tab band karo|close this tab)", ["ctrl", "w"], "Closed tab."),
        (r"(next tab|agli tab|switch tab)", ["ctrl", "tab"], "Switched to next tab."),
        (r"(prev(ious)? tab|pichli tab)", ["ctrl", "shift", "tab"], "Switched to previous tab."),
        (r"(refresh|reload|page refresh karo|reload karo)", ["ctrl", "r"], "Refreshed page."),
        (r"(go back|back|peeche jao|piche jao)", ["alt", "left"], "Went back."),
        (r"(go forward|forward|aage jao)", ["alt", "right"], "Went forward."),
        (r"(copy|copy karo)", ["ctrl", "c"], "Copied."),
        (r"(paste|paste karo)", ["ctrl", "v"], "Pasted."),
        (r"(cut|cut karo)", ["ctrl", "x"], "Cut."),
        (r"(undo|undo karo|wapas lo)", ["ctrl", "z"], "Undone."),
        (r"(redo|redo karo)", ["ctrl", "y"], "Redone."),
        (r"(select all|sab select karo)", ["ctrl", "a"], "Selected all."),
        (r"(save|save karo)", ["ctrl", "s"], "Saved."),
        (r"(show desktop|desktop dikhao|minimize all)", ["win", "d"], "Showing desktop."),
        (r"(switch window|next window|alt tab|dusri window)", ["alt", "tab"], "Switched window."),
        (r"(maximize|bada karo|full window)", ["win", "up"], "Maximized window."),
        (r"(minimize|chhota karo|neeche bhejo)", ["win", "down"], "Minimized window."),
        (r"(find|search box|dhundo)", ["ctrl", "f"], "Opened Find."),
    ]
    for pattern, keys, msg in shortcuts:
        if re.fullmatch(pattern, low):
            return ([{"type": "hotkey", "keys": keys}], msg)

    # Single key presses
    for pat, key in (
        (r"(press enter|enter dabao|enter)", "enter"),
        (r"(press esc(ape)?|escape)", "escape"),
        (r"(press space|pause video|play video|space dabao)", "space"),
        (r"(press tab|tab)", "tab"),
    ):
        if re.fullmatch(pat, low):
            return ([{"type": "key", "key": key}], f"Pressed {key}.")

    # Close app / window ("close chrome", "notepad band kar", "close the recycle bin window")
    # Ignore "close tab" (handled above as ctrl+w!)
    if not re.search(r"\btab\b", low):
        m_cl_en = re.fullmatch(r"(?:close|quit|exit)\s+(.+)", low)
        if m_cl_en:
            tgt = _clean_close_target(m_cl_en.group(1))
            if tgt and tgt not in ("pulse", "yourself", "it", "down", "pc", "computer", "laptop", "system"):
                return (
                    [{"type": "close_app", "name": tgt, "reason": f"Close {tgt}"}],
                    f"Closing {tgt}.",
                )
        m_cl_hi = re.fullmatch(r"(.+?)\s+(?:band karo|band kar do|band kar de|band kar|close karo|close kar do|close kar|hatao|hata do|off karo)", low)
        if m_cl_hi:
            tgt = _clean_close_target(m_cl_hi.group(1))
            if tgt and tgt not in ("pulse", "khud ko"):
                return (
                    [{"type": "close_app", "name": tgt, "reason": f"Close {tgt}"}],
                    f"Closing {tgt}.",
                )
        m_cl_hi2 = re.fullmatch(r"(?:band karo|band kar do|band kar de|band kar|band)\s+(.+)", low)
        if m_cl_hi2:
            tgt = _clean_close_target(m_cl_hi2.group(1))
            if tgt and tgt not in ("pulse", "khud ko"):
                return (
                    [{"type": "close_app", "name": tgt, "reason": f"Close {tgt}"}],
                    f"Closing {tgt}.",
                )

    # Open app / site ("open notepad", "chrome kholo", "launch youtube")
    m_en = re.fullmatch(r"(?:open|launch|start)\s+(.+)", low)
    if m_en:
        act = _match_open_target(m_en.group(1))
        if act:
            return ([act], f"{act['reason']}.")
    m_hi = re.fullmatch(r"(.+?)\s+(?:kholo|khol de|chalu karo|open karo)", low)
    if m_hi:
        act = _match_open_target(m_hi.group(1))
        if act:
            return ([act], f"{act['reason']}.")

    return None
