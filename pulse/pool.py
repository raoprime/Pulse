"""Multi-model live token pool & automatic failover router for Pulse.

On a single Google API key, each Gemini model maintains its own quota bucket.
Pulse scans which models genuinely have live tokens & fast latency, EXCLUDES
every 404/429/503/timeout model, and splits duties between:
  - Fast Screen/Judge pool  (lowest latency alive models)
  - Planner/Action pool     (smartest alive models, with instant failover)

If a model ever hits 429/503 mid-task, it enters automatic cooldown and the
next healthy model seamlessly takes over.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import threading
import time
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from .config import get_config_dir
from .providers import list_models_for_provider

SKIP_SUBSTRINGS = (
    "tts",
    "image",
    "banana",
    "lyria",
    "genie",
    "transcribe",
    "deep-research",
    "robotics",
    "live",
    "antigravity",
    "omni",
)

# Higher rank = fastest & smartest verified models (real latency measured with thinking off!)
PLANNER_RANK = (
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite-preview",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-flash-lite-latest",
    "gemma-4-26b-a4b-it",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-helium",
    "gemini-4-helium",
    "gemini-4-hydrogen",
)


def get_pool_path() -> Path:
    return get_config_dir() / "model_pool.json"


class ModelPool:
    """Thread-safe pool of verified alive models with per-model cooldown & round-robin."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or get_pool_path()
        self._lock = threading.Lock()
        self._rr_vision = 0
        self._rr_planner = 0
        self.alive: list[dict[str, Any]] = []  # [{"id": ..., "ms": ..., "last_ok": ...}]
        self.excluded: list[dict[str, Any]] = []  # [{"id": ..., "status": ..., "reason": ...}]
        self.cooldowns: dict[str, float] = {}  # model_id -> unix ts when eligible again
        self.usage: dict[str, int] = {}  # model_id -> calls served
        self.last_scan: float = 0.0
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            self.alive = list(raw.get("alive") or [])
            self.excluded = list(raw.get("excluded") or [])
            self.last_scan = float(raw.get("last_scan") or 0.0)
        except Exception:
            pass

    def _save(self) -> None:
        try:
            self._path.write_text(
                json.dumps(
                    {
                        "alive": self.alive,
                        "excluded": self.excluded,
                        "last_scan": self.last_scan,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _is_eligible(self, model_id: str) -> bool:
        return time.time() >= self.cooldowns.get(model_id, 0.0)

    def mark_ok(self, model_id: str) -> None:
        with self._lock:
            self.usage[model_id] = self.usage.get(model_id, 0) + 1
            self.cooldowns.pop(model_id, None)

    def mark_failed(self, model_id: str, error_text: str) -> None:
        low = (error_text or "").lower()
        if "404" in low or "no longer available" in low:
            cd = 3600.0  # removed model: bench 1 hour
        elif "429" in low or "quota" in low:
            cd = 120.0  # rate/quota limit: bench 2 minutes
        elif "503" in low or "high demand" in low or "timeout" in low:
            cd = 75.0
        else:
            cd = 45.0
        with self._lock:
            self.cooldowns[model_id] = time.time() + cd

    def vision_candidates(self, fallback_model: str = "") -> list[str]:
        """Fastest alive models rotated round-robin to spread token usage evenly."""
        with self._lock:
            ids = [m["id"] for m in sorted(self.alive, key=lambda x: x.get("ms", 9999)) if self._is_eligible(m["id"])]
            if not ids:
                return [fallback_model] if fallback_model else []
            start = self._rr_vision % len(ids)
            self._rr_vision += 1
            ordered = ids[start:] + ids[:start]
            return ordered

    def planner_candidates(self, fallback_model: str = "") -> list[str]:
        """Strongest alive models first, falling back to fastest healthy ones."""
        with self._lock:
            alive_ids = [m["id"] for m in self.alive if self._is_eligible(m["id"])]
            if not alive_ids:
                return [fallback_model] if fallback_model else []
            rank_map = {mid: i for i, mid in enumerate(PLANNER_RANK)}
            ms_map = {m["id"]: int(m.get("ms", 9999)) for m in self.alive}
            alive_ids.sort(key=lambda mid: (rank_map.get(mid, 99), ms_map.get(mid, 9999)))
            # Rotate gently among the top 3 equally capable models to balance tokens
            top_n = min(3, len(alive_ids))
            shift = self._rr_planner % top_n
            self._rr_planner += 1
            head = alive_ids[:top_n]
            head = head[shift:] + head[:shift]
            return head + alive_ids[top_n:]

    def summary(self) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            active = [
                {
                    "id": m["id"],
                    "ms": m.get("ms", 0),
                    "calls": self.usage.get(m["id"], 0),
                    "cooldown_s": max(0, int(self.cooldowns.get(m["id"], 0.0) - now)),
                }
                for m in self.alive
            ]
            return {
                "alive_count": len(self.alive),
                "excluded_count": len(self.excluded),
                "alive": active,
                "excluded": list(self.excluded),
                "last_scan": self.last_scan,
            }

    async def scan_google(self, provider_cfg: dict[str, Any], timeout: float = 12.0) -> dict[str, Any]:
        """Probe every candidate Gemini vision/video model & keep ONLY those with live tokens."""
        base = str(provider_cfg.get("redirect_url") or provider_cfg.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        key = str(provider_cfg.get("api_key") or "").strip()
        if not key:
            raise ValueError("No Google API key saved.")

        all_models = await list_models_for_provider("google", provider_cfg, timeout=20.0)
        cands = [
            m["id"]
            for m in all_models
            if m.get("supports_generate") and not any(s in m["id"].lower() for s in SKIP_SUBSTRINGS)
        ]

        img = Image.new("RGB", (128, 72), (30, 32, 38))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=70)
        jpg_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        async def _probe(client: httpx.AsyncClient, mid: str) -> tuple[bool, dict[str, Any]]:
            t0 = time.monotonic()
            url = f"{base}/models/{mid}:generateContent"
            payload = {
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {"text": "Say OK"},
                            {"inlineData": {"mimeType": "image/jpeg", "data": jpg_b64}},
                        ],
                    }
                ],
                "generationConfig": {"maxOutputTokens": 10},
            }
            try:
                r = await client.post(url, params={"key": key}, json=payload, timeout=timeout)
                ms = int((time.monotonic() - t0) * 1000)
                if r.status_code == 200:
                    return True, {"id": mid, "ms": ms, "last_ok": time.time()}
                reason = ""
                try:
                    reason = str(r.json().get("error", {}).get("message", ""))[:80]
                except Exception:
                    reason = r.text[:80]
                return False, {"id": mid, "status": f"HTTP {r.status_code}", "reason": reason.replace("\n", " ")}
            except Exception as exc:
                return False, {"id": mid, "status": "TIMEOUT", "reason": type(exc).__name__}

        alive: list[dict[str, Any]] = []
        excluded: list[dict[str, Any]] = []
        async with httpx.AsyncClient() as client:
            for i in range(0, len(cands), 6):
                batch = cands[i : i + 6]
                res = await asyncio.gather(*(_probe(client, m) for m in batch))
                for ok, info in res:
                    (alive if ok else excluded).append(info)

        alive.sort(key=lambda x: x.get("ms", 9999))
        with self._lock:
            self.alive = alive
            self.excluded = excluded
            self.cooldowns.clear()
            self.last_scan = time.time()
            self._save()
        return self.summary()
