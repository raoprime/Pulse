"""Local configuration persistence for Pulse (API keys stay on disk, masked in API responses)."""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .safety import DEFAULT_PROTECTED_APPS

DEFAULT_PROVIDERS: dict[str, dict[str, Any]] = {
    "google": {
        "name": "Google Gemini",
        "kind": "google",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "redirect_url": "",
        "api_key": "",
        "custom_headers": {},
        "enabled": True,
        "builtin": True,
    },
    "openai": {
        "name": "OpenAI",
        "kind": "openai",
        "base_url": "https://api.openai.com/v1",
        "redirect_url": "",
        "api_key": "",
        "custom_headers": {},
        "enabled": True,
        "builtin": True,
    },
    "anthropic": {
        "name": "Anthropic",
        "kind": "anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "redirect_url": "",
        "api_key": "",
        "custom_headers": {},
        "enabled": True,
        "builtin": True,
    },
    "openrouter": {
        "name": "OpenRouter",
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "redirect_url": "",
        "api_key": "",
        "custom_headers": {},
        "enabled": True,
        "builtin": True,
    },
    "groq": {
        "name": "Groq",
        "kind": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "redirect_url": "",
        "api_key": "",
        "custom_headers": {},
        "enabled": True,
        "builtin": True,
    },
    "ollama": {
        "name": "Ollama (Local)",
        "kind": "openai",
        "base_url": "http://localhost:11434/v1",
        "redirect_url": "",
        "api_key": "ollama",
        "custom_headers": {},
        "enabled": True,
        "builtin": True,
    },
    "custom": {
        "name": "Custom OpenAI-Compatible",
        "kind": "openai",
        "base_url": "",
        "redirect_url": "",
        "api_key": "",
        "custom_headers": {},
        "enabled": False,
        "builtin": True,
    },
}


def get_config_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata) / "Pulse"
    else:
        base = Path.home() / ".pulse"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


def mask_key(key: str) -> str:
    if not key:
        return ""
    if key == "ollama":
        return "ollama"
    if len(key) <= 8:
        return "•" * len(key)
    return f"{key[:4]}…{key[-4:]}"


def new_rule_id() -> str:
    return f"rule-{uuid.uuid4().hex[:8]}"


def normalize_headers(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        ks = str(k).strip()
        if ks:
            out[ks] = str(v).strip()
    return out


def normalize_redirect_rule(raw: dict[str, Any]) -> dict[str, Any]:
    mode = str(raw.get("mode", "fallback") or "fallback").lower()
    if mode not in ("redirect", "fallback"):
        mode = "fallback"
    return {
        "id": str(raw.get("id") or new_rule_id()),
        "name": str(raw.get("name") or "Redirect Rule").strip() or "Redirect Rule",
        "enabled": bool(raw.get("enabled", True)),
        "match_provider": str(raw.get("match_provider") or "*").strip() or "*",
        "match_model": str(raw.get("match_model") or "").strip(),
        "mode": mode,
        "target_provider": str(raw.get("target_provider") or "custom").strip() or "custom",
        "target_kind": str(raw.get("target_kind") or "").strip().lower(),
        "target_url": str(raw.get("target_url") or "").strip(),
        "target_api_key": str(raw.get("target_api_key") or "").strip(),
        "target_model": str(raw.get("target_model") or "").strip(),
        "custom_headers": normalize_headers(raw.get("custom_headers")),
    }


def _public_rule(rule: dict[str, Any]) -> dict[str, Any]:
    raw_key = str(rule.get("target_api_key", "") or "")
    return {
        "id": rule.get("id", ""),
        "name": rule.get("name", "Redirect Rule"),
        "enabled": bool(rule.get("enabled", True)),
        "match_provider": rule.get("match_provider", "*"),
        "match_model": rule.get("match_model", ""),
        "mode": rule.get("mode", "fallback"),
        "target_provider": rule.get("target_provider", "custom"),
        "target_kind": rule.get("target_kind", ""),
        "target_url": rule.get("target_url", ""),
        "has_target_key": bool(raw_key.strip()),
        "target_api_key_masked": mask_key(raw_key),
        "target_model": rule.get("target_model", ""),
        "custom_headers": rule.get("custom_headers", {}),
    }


@dataclass
class PulseConfig:
    active_provider: str = "google"
    active_model: str = ""
    mode: str = "act"  # "act" | "guide" | "ask"
    reasoning_level: str = "balanced"  # "fast" | "balanced" | "deep"
    mouse_speed: str = "default"  # "slow" | "default" | "fast"
    type_while_working: str = "automatic"  # "automatic" | "pause" | "ask"
    custom_instructions: str = ""
    max_steps: int = 15
    step_delay_ms: int = 250
    screenshot_max_width: int = 1280
    jpeg_quality: int = 75
    require_approval_for_sensitive: bool = True
    dry_run: bool = False  # Freefall-style dry-run: preview actions without clicking/typing
    show_overlay: bool = True
    takeover_mouse_delta_px: int = 45
    # Screen permission & privacy
    screen_permission: str = "ask"  # "ask" | "session" | "always"
    screen_capture_mode: str = "primary"  # "primary" | "all"
    exclude_from_capture: bool = True
    # Safety policy
    protected_apps: list[str] = field(default_factory=lambda: list(DEFAULT_PROTECTED_APPS))
    # Subtle studio sound design
    sound_enabled: bool = True
    sound_volume: float = 0.45
    # Two-way Voice & Live Gemini session
    voice_replies_enabled: bool = True
    voice_id: str = "Kore"
    live_model: str = "gemini-4-live"
    live_share_screen: bool = False
    # Skydive-style floating board settings
    theme: str = "dark"  # "dark" | "light"
    # Default OFF on launch — user turns Pulse ON/OFF cleanly from the root switch
    floating_on_startup: bool = False
    floating_hotkey: str = "alt+shift+space"
    floating_start_mode: str = "composer"  # "composer" | "orb"
    floating_opacity: float = 0.96
    floating_position: dict[str, int] | None = None
    # Top-Edge Live Notch customization
    notch_wave_theme: str = "cyan"  # "cyan" | "silver" | "warm" | "aurora" | "rose"
    notch_wave_style: str = "ribbon"  # "ribbon" | "bars" | "pulse"
    notch_edge_style: str = "swept"  # "smooth" | "swept" | "pill"
    notch_size: str = "standard"  # "compact" | "standard" | "wide"
    notch_lip_curve: str = "curvy"  # "compact" | "curvy" | "wide"
    notch_auto_hide_s: float = 3.2  # 0 = keep open
    notch_sound_enabled: bool = True
    # API Key Redirect & Fallback Router
    redirect_enabled: bool = False
    proxy_enabled: bool = True
    redirect_rules: list[dict[str, Any]] = field(default_factory=list)
    providers: dict[str, dict[str, Any]] = field(
        default_factory=lambda: json.loads(json.dumps(DEFAULT_PROVIDERS))
    )

    def to_disk_dict(self) -> dict[str, Any]:
        return {
            "active_provider": self.active_provider,
            "active_model": self.active_model,
            "mode": self.mode,
            "reasoning_level": self.reasoning_level,
            "mouse_speed": self.mouse_speed,
            "type_while_working": self.type_while_working,
            "custom_instructions": self.custom_instructions,
            "max_steps": self.max_steps,
            "step_delay_ms": self.step_delay_ms,
            "screenshot_max_width": self.screenshot_max_width,
            "jpeg_quality": self.jpeg_quality,
            "require_approval_for_sensitive": self.require_approval_for_sensitive,
            "dry_run": self.dry_run,
            "show_overlay": self.show_overlay,
            "takeover_mouse_delta_px": self.takeover_mouse_delta_px,
            "screen_permission": self.screen_permission,
            "screen_capture_mode": self.screen_capture_mode,
            "exclude_from_capture": self.exclude_from_capture,
            "protected_apps": self.protected_apps,
            "sound_enabled": self.sound_enabled,
            "sound_volume": self.sound_volume,
            "voice_replies_enabled": self.voice_replies_enabled,
            "voice_id": self.voice_id,
            "live_model": self.live_model,
            "live_share_screen": self.live_share_screen,
            "floating_on_startup": self.floating_on_startup,
            "theme": self.theme,
            "floating_hotkey": self.floating_hotkey,
            "floating_start_mode": self.floating_start_mode,
            "floating_opacity": self.floating_opacity,
            "floating_position": self.floating_position,
            "notch_wave_theme": self.notch_wave_theme,
            "notch_wave_style": self.notch_wave_style,
            "notch_edge_style": self.notch_edge_style,
            "notch_size": self.notch_size,
            "notch_lip_curve": self.notch_lip_curve,
            "notch_auto_hide_s": self.notch_auto_hide_s,
            "notch_sound_enabled": self.notch_sound_enabled,
            "redirect_enabled": self.redirect_enabled,
            "proxy_enabled": self.proxy_enabled,
            "redirect_rules": self.redirect_rules,
            "providers": self.providers,
        }

    def to_public_dict(self) -> dict[str, Any]:
        masked_providers: dict[str, dict[str, Any]] = {}
        for pid, pdata in self.providers.items():
            raw_key = str(pdata.get("api_key", "") or "")
            masked_providers[pid] = {
                "id": pid,
                "name": pdata.get("name", pid),
                "kind": pdata.get("kind", "openai"),
                "base_url": pdata.get("base_url", ""),
                "redirect_url": pdata.get("redirect_url", ""),
                "custom_headers": normalize_headers(pdata.get("custom_headers")),
                "enabled": bool(pdata.get("enabled", True)),
                "builtin": bool(pdata.get("builtin", pid in DEFAULT_PROVIDERS)),
                "has_key": bool(raw_key.strip()),
                "api_key_masked": mask_key(raw_key),
            }
        return {
            "active_provider": self.active_provider,
            "active_model": self.active_model,
            "mode": self.mode,
            "reasoning_level": self.reasoning_level,
            "mouse_speed": self.mouse_speed,
            "type_while_working": self.type_while_working,
            "custom_instructions": self.custom_instructions,
            "max_steps": self.max_steps,
            "step_delay_ms": self.step_delay_ms,
            "screenshot_max_width": self.screenshot_max_width,
            "jpeg_quality": self.jpeg_quality,
            "require_approval_for_sensitive": self.require_approval_for_sensitive,
            "dry_run": self.dry_run,
            "show_overlay": self.show_overlay,
            "takeover_mouse_delta_px": self.takeover_mouse_delta_px,
            "screen_permission": self.screen_permission,
            "screen_capture_mode": self.screen_capture_mode,
            "exclude_from_capture": self.exclude_from_capture,
            "protected_apps": list(self.protected_apps),
            "sound_enabled": self.sound_enabled,
            "sound_volume": self.sound_volume,
            "voice_replies_enabled": self.voice_replies_enabled,
            "voice_id": self.voice_id,
            "live_model": self.live_model,
            "live_share_screen": self.live_share_screen,
            "floating_on_startup": self.floating_on_startup,
            "theme": self.theme,
            "floating_hotkey": self.floating_hotkey,
            "floating_start_mode": self.floating_start_mode,
            "floating_opacity": self.floating_opacity,
            "floating_position": self.floating_position,
            "notch_wave_theme": self.notch_wave_theme,
            "notch_wave_style": self.notch_wave_style,
            "notch_edge_style": self.notch_edge_style,
            "notch_size": self.notch_size,
            "notch_lip_curve": self.notch_lip_curve,
            "notch_auto_hide_s": self.notch_auto_hide_s,
            "notch_sound_enabled": self.notch_sound_enabled,
            "redirect_enabled": self.redirect_enabled,
            "proxy_enabled": self.proxy_enabled,
            "redirect_rules": [_public_rule(r) for r in self.redirect_rules],
            "providers": masked_providers,
            "config_path": str(get_config_path()),
        }


def load_config() -> PulseConfig:
    path = get_config_path()
    cfg = PulseConfig()
    if not path.exists():
        return cfg
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        for key in (
            "active_provider",
            "active_model",
            "mode",
            "reasoning_level",
            "mouse_speed",
            "type_while_working",
            "custom_instructions",
            "max_steps",
            "step_delay_ms",
            "screenshot_max_width",
            "jpeg_quality",
            "require_approval_for_sensitive",
            "dry_run",
            "show_overlay",
            "takeover_mouse_delta_px",
            "screen_permission",
            "screen_capture_mode",
            "exclude_from_capture",
            "protected_apps",
            "sound_enabled",
            "sound_volume",
            "voice_replies_enabled",
            "voice_id",
            "live_model",
            "live_share_screen",
            "floating_on_startup",
            "theme",
            "floating_hotkey",
            "floating_start_mode",
            "floating_opacity",
            "floating_position",
            "notch_wave_theme",
            "notch_wave_style",
            "notch_edge_style",
            "notch_size",
            "notch_lip_curve",
            "notch_auto_hide_s",
            "notch_sound_enabled",
            "redirect_enabled",
            "proxy_enabled",
        ):
            if key in raw:
                setattr(cfg, key, raw[key])
        if isinstance(raw.get("redirect_rules"), list):
            cfg.redirect_rules = [
                normalize_redirect_rule(r) for r in raw["redirect_rules"] if isinstance(r, dict)
            ]
        # Auto-migrate deprecated edge_tts voice IDs to valid Gemini studio voice
        if cfg.voice_id not in ("Kore", "Aoede", "Puck", "Charon", "Zephyr"):
            cfg.voice_id = "Kore"
        if isinstance(raw.get("providers"), dict):
            for pid, pdata in raw["providers"].items():
                if not isinstance(pdata, dict):
                    continue
                if pid in cfg.providers:
                    cfg.providers[pid].update(pdata)
                    cfg.providers[pid].setdefault("redirect_url", "")
                    cfg.providers[pid]["custom_headers"] = normalize_headers(
                        cfg.providers[pid].get("custom_headers")
                    )
                    cfg.providers[pid]["builtin"] = pid in DEFAULT_PROVIDERS
                else:
                    cfg.providers[pid] = {
                        "name": str(pdata.get("name") or pid),
                        "kind": str(pdata.get("kind") or "openai").lower(),
                        "base_url": str(pdata.get("base_url") or ""),
                        "redirect_url": str(pdata.get("redirect_url") or ""),
                        "api_key": str(pdata.get("api_key") or ""),
                        "custom_headers": normalize_headers(pdata.get("custom_headers")),
                        "enabled": bool(pdata.get("enabled", True)),
                        "builtin": False,
                    }
    except Exception:
        pass
    return cfg


def save_config(cfg: PulseConfig) -> None:
    path = get_config_path()
    path.write_text(json.dumps(cfg.to_disk_dict(), indent=2), encoding="utf-8")
