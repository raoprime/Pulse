"""Host-side deterministic safety policy engine (independent of what the AI model claims)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# Hotkeys that always warrant confirmation because they close apps, run commands, or delete permanently
RISKY_HOTKEYS: dict[tuple[str, ...], str] = {
    ("shift", "delete"): "Permanently deletes selected items without Recycle Bin.",
    ("win", "r"): "Opens the Windows Run command dialog.",
    ("win", "x"): "Opens the Windows power-user system menu.",
    ("alt", "f4"): "Closes the currently active window.",
    ("ctrl", "alt", "delete"): "Triggers Windows security options.",
    ("ctrl", "shift", "delete"): "Clears browsing/history data.",
}

# Destructive command patterns detected when Pulse tries to type text
DANGEROUS_TEXT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\brm\s+-[a-z]*r[a-z]*f|\brm\s+-rf\b", re.I), "Deletes files recursively."),
    (re.compile(r"\bdel\s+/[sqf]|\berase\s+/[sqf]", re.I), "Deletes files from the command line."),
    (re.compile(r"\brmdir\s+/s|\brd\s+/s", re.I), "Removes an entire folder tree."),
    (re.compile(r"\bremove-item\b.*(-recurse|-force)", re.I), "Removes files/folders with PowerShell."),
    (re.compile(r"\bformat\s+[a-z]:|\bdiskpart\b", re.I), "Modifies disk partitions or formats a drive."),
    (re.compile(r"\breg\s+(delete|add)\b", re.I), "Modifies the Windows Registry."),
    (re.compile(r"\bshutdown\b|\brestart-computer\b", re.I), "Shuts down or restarts the PC."),
    (re.compile(r"\bnet\s+(user|localgroup)\b", re.I), "Changes Windows user accounts or permissions."),
    (re.compile(r"\b(curl|wget|irm)\b.*\|\s*(sh|bash|iex|powershell)", re.I), "Downloads and executes remote code."),
    (re.compile(r"\binvoke-expression\b|\biex\s*\(", re.I), "Executes dynamic PowerShell code."),
    (re.compile(r"\bgit\s+(push\s+--force|reset\s+--hard|clean\s+-fd)\b", re.I), "Runs a destructive Git command."),
]

# Keywords in action reason/label indicating real-world side effects
SENSITIVE_INTENT_RE = re.compile(
    r"\b(delete|remove|uninstall|erase|format|send|email|mail|post|publish|tweet|submit|"
    r"pay|payment|checkout|buy|purchase|order|transfer|bank|upi|password|otp|login|sign\s*in|"
    r"security|permission|admin|confirm|reset|overwrite|wipe)\b",
    re.I,
)

# Default protected window titles that trigger extra confirmation before clicks/typing
DEFAULT_PROTECTED_APPS = [
    "1password",
    "bitwarden",
    "keepass",
    "lastpass",
    "bank",
    "paypal",
    "stripe",
    "razorpay",
    "registry editor",
    "regedit",
    "disk management",
]


@dataclass
class SafetyVerdict:
    decision: str  # "allow" | "confirm" | "block"
    reason: str = ""
    rule: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"decision": self.decision, "reason": self.reason, "rule": self.rule}


def _norm_combo(keys: list[str]) -> tuple[str, ...]:
    aliases = {"control": "ctrl", "del": "delete", "super": "win", "meta": "win", "esc": "escape"}
    cleaned = [aliases.get(str(k).strip().lower(), str(k).strip().lower()) for k in keys if str(k).strip()]
    return tuple(sorted(set(cleaned)))


def draft_only(goal: str, window: str) -> bool:
    """Messaging always ends at the draft, including explicit send requests."""
    if re.search(r"\b(send|draft|write|bhej\w*|likh\w*|watsapp|whats\s*app)\b|भेज|लिख|टाइप|टाईप|पेस्ट", goal, re.I):
        return True
    return bool(re.search(r"whatsapp|discord|telegram|messenger|teams|slack|gmail|outlook|chatgpt|codex|claude|"
                          r"\b(message|msg|chat|reply|email|type|compose|paste)\b|मैसेज|संदेश",
                          goal + " " + window, re.I))


def evaluate_action(
    action: dict[str, Any],
    active_window_title: str = "",
    protected_apps: list[str] | None = None,
    require_approval: bool = True,
    draft: bool = False,
) -> SafetyVerdict:
    """Inspect a proposed desktop action and decide allow / confirm / block on the host side."""
    atype = str(action.get("type", "")).lower()

    # Non-mutating annotations & waits never need approval
    if atype in ("annotate_circle", "annotate_box", "annotate_arrow", "clear_annotations", "wait", "move"):
        return SafetyVerdict("allow")

    # Always honor model's own sensitive flag when approval is enabled
    reason_field = str(action.get("reason") or "")
    label_field = str(action.get("label") or "")

    keys = action.get("keys", []) if atype == "hotkey" else [action.get("key")]
    names = {str(k).strip().lower() for k in keys}
    click = atype in ("click", "click_element", "double_click", "type_element")
    chat = draft_only("", active_window_title)
    draft = draft or chat
    send_button = click and re.search(r"\bsend\b|भेज", label_field, re.I)
    if atype == "whatsapp_send" or send_button or (draft and (
            names & {"enter", "return", "numpadenter", "v", "insert"}
            or (click and (not label_field.strip() or re.search(r"\b(submit|post|publish)\b", label_field, re.I))))):
        return SafetyVerdict("block", "Draft only. Use labeled fields and leave sending to the user.", "draft_only")
    if atype in ("key", "hotkey") and names & {"del", "delete"}:
        return SafetyVerdict("confirm", f"Delete selection in {active_window_title}?", "delete")
    if atype in ("copy_file", "create_folder"):
        return SafetyVerdict("confirm", f"{atype} {action.get('source', '')} → {action.get('path', '')}?", "file_write")
    if click and re.search(r"\b(delete|send|pay|purchase|permanently remove)\b", label_field, re.I):
        return SafetyVerdict("confirm", f"Activate {label_field[:90]} in {active_window_title}?", "control_label")

    # 1. Check destructive hotkeys
    if atype == "hotkey":
        combo = _norm_combo([str(k) for k in action.get("keys", [])])
        for risky_keys, risky_reason in RISKY_HOTKEYS.items():
            if _norm_combo(list(risky_keys)) == combo:
                if require_approval:
                    return SafetyVerdict(
                        "confirm",
                        f"Hotkey {'+'.join(k.upper() for k in risky_keys)}: {risky_reason}",
                        "risky_hotkey",
                    )

    # 2. Check dangerous typed text / terminal commands
    if atype in ("type", "type_element"):
        text = str(action.get("text") or "")
        for pat, desc in DANGEROUS_TEXT_PATTERNS:
            if pat.search(text):
                if require_approval:
                    preview = text.strip()
                    if len(preview) > 70:
                        preview = preview[:67] + "…"
                    return SafetyVerdict(
                        "confirm",
                        f"{desc} Text: “{preview}”",
                        "dangerous_command",
                    )

    # 3. Check protected window titles before clicks/typing/keys or closing protected apps
    if atype == "close_app" and require_approval:
        tlow = str(action.get("name") or action.get("title") or "").lower()
        apps = [a.strip().lower() for a in (protected_apps or DEFAULT_PROTECTED_APPS) if a.strip()]
        for app_kw in apps:
            if app_kw and app_kw in tlow:
                return SafetyVerdict(
                    "confirm",
                    f"Close protected app “{action.get('name')}”? Unsaved work could be lost.",
                    "protected_app",
                )

    if active_window_title and atype in ("click_element", "type_element", "click", "double_click", "drag", "type", "key", "hotkey"):
        title_low = active_window_title.lower()
        apps = [a.strip().lower() for a in (protected_apps or DEFAULT_PROTECTED_APPS) if a.strip()]
        for app_kw in apps:
            if app_kw in title_low:
                if require_approval:
                    return SafetyVerdict(
                        "confirm",
                        f"Protected window active (“{active_window_title[:60]}”). Confirm this {atype} action.",
                        "protected_app",
                    )

    # 4. Check model-declared sensitive flag or risky intent wording
    if require_approval and bool(action.get("sensitive", False)):
        return SafetyVerdict(
            "confirm",
            reason_field or f"Sensitive action requested: {atype}",
            "model_flagged",
        )

    if require_approval and atype in ("click_element", "type_element", "click", "double_click", "key") and SENSITIVE_INTENT_RE.search(
        f"{reason_field} {label_field}"
    ):
        return SafetyVerdict(
            "confirm",
            reason_field or f"Action may have a lasting effect ({atype}).",
            "sensitive_intent",
        )

    return SafetyVerdict("allow")
