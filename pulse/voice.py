"""Studio-quality spoken replies powered by Gemini 3.8 Flash TTS (with instant barge-in)."""

from __future__ import annotations

import asyncio
import base64
import threading
from typing import Any, Callable

import httpx

try:
    import winsound
except ImportError:  # pragma: no cover
    winsound = None  # type: ignore[assignment]

VOICE_PRESETS: dict[str, dict[str, str]] = {
    "Kore": {"id": "Kore", "label": "Kore (Warm & Clear)"},
    "Aoede": {"id": "Aoede", "label": "Aoede (Soft & Friendly)"},
    "Puck": {"id": "Puck", "label": "Puck (Crisp & Natural)"},
    "Charon": {"id": "Charon", "label": "Charon (Calm & Deep)"},
    "Zephyr": {"id": "Zephyr", "label": "Zephyr (Bright & Light)"},
}

DEFAULT_VOICE = "Kore"
DEFAULT_TTS_MODEL = "gemini-3.8-flash-tts"


def _clean_text_for_speech(text: str) -> str:
    t = " ".join(str(text or "").replace("*", "").replace("`", "").replace("#", "").split())
    if len(t) > 360:
        t = t[:357].rsplit(" ", 1)[0] + "…"
    return t


class VoiceSpeaker:
    """Non-blocking neural TTS speaker using Gemini 3.8 Flash TTS with instant barge-in."""

    def __init__(
        self,
        enabled: bool = True,
        voice: str = DEFAULT_VOICE,
        get_google_creds: Callable[[], tuple[str, str]] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.live_active = False
        self.enabled = bool(enabled)
        self.voice = voice if voice in VOICE_PRESETS else DEFAULT_VOICE
        self.speaking = False
        self._generation = 0
        self._get_google_creds = get_google_creds

    def set_creds_provider(self, fn: Callable[[], tuple[str, str]]) -> None:
        self._get_google_creds = fn

    def configure(self, enabled: bool | None = None, voice: str | None = None) -> None:
        with self._lock:
            if enabled is not None:
                self.enabled = bool(enabled)
            if voice is not None and voice.strip():
                self.voice = voice.strip()

    def stop(self) -> None:
        """Immediately cut off playback (instant barge-in)."""
        with self._lock:
            self._generation += 1
            self.speaking = False
        if winsound is not None:
            try:
                winsound.PlaySound(None, 0)
            except Exception:
                pass

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "voice": self.voice,
            "model": DEFAULT_TTS_MODEL,
            "speaking": self.speaking,
            "presets": VOICE_PRESETS,
        }

    async def synthesize_gemini_wav(self, text: str, voice_id: str) -> bytes | None:
        if not self._get_google_creds:
            return None
        base_url, api_key = self._get_google_creds()
        base_url = (base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        api_key = (api_key or "").strip()
        if not api_key:
            return None
        url = f"{base_url}/models/{DEFAULT_TTS_MODEL}:generateContent"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_id or DEFAULT_VOICE}}
                },
            },
        }
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                r = await client.post(url, params={"key": api_key}, json=payload)
                if r.status_code != 200:
                    return None
                data = r.json()
                parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                for p in parts:
                    inline = p.get("inlineData") or {}
                    if inline.get("data"):
                        return base64.b64decode(inline["data"])
        except Exception:
            return None
        return None

    async def speak(self, text: str, force: bool = False) -> bool:
        spoken = _clean_text_for_speech(text)
        if not spoken or winsound is None:
            return False
        with self._lock:
            if self.live_active or (not self.enabled and not force):
                return False
            self._generation += 1
            gen = self._generation
            voice_id = self.voice if self.voice in VOICE_PRESETS else DEFAULT_VOICE

        try:
            winsound.PlaySound(None, 0)
        except Exception:
            pass

        wav_bytes = await self.synthesize_gemini_wav(spoken, voice_id)
        if not wav_bytes or gen != self._generation:
            return False

        def _play() -> None:
            with self._lock:
                if gen != self._generation:
                    return
                self.speaking = True
            try:
                winsound.PlaySound(wav_bytes, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
            except Exception:
                pass
            finally:
                with self._lock:
                    if gen == self._generation:
                        self.speaking = False

        threading.Thread(target=_play, daemon=True, name="pulse-tts").start()
        return True
