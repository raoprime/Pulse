"""FastAPI backend + WebSocket live stream + Skydive FloatingBoard + Steering + Tasks + API Redirect Proxy."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shutil
import subprocess
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .agent import PulseAgent
from .audio_io import NativeAudioEngine
from .capture_stream import ScreenVideoBuffer
from .config import (
    PulseConfig,
    load_config,
    new_rule_id,
    normalize_headers,
    normalize_redirect_rule,
    save_config,
)
from .desktop import ChangeGate, capture_screen_jpeg, get_screen_size
from .hotkey import GlobalHotkeyManager
from .live import GeminiLiveSession, voice_command
from .overlay import ScreenOverlay
from .pool import ModelPool
from .providers import (
    list_models_for_provider,
    proxy_chat_completion,
    resolve_routes,
    test_provider_connection,
)
from .sounds import SoundEngine
from .tasks import TaskStore
from .voice import VoiceSpeaker

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
HOST = "127.0.0.1"
PORT = int(os.environ.get("PULSE_PORT", "8765"))
APP_URL = f"http://{HOST}:{PORT}"

_config: PulseConfig = load_config()
_sounds = SoundEngine(enabled=_config.sound_enabled, volume=_config.sound_volume)
_audio = NativeAudioEngine()
def _capture_activity():
    if not _agent.has_screen_access():
        return "idle"
    if _agent.is_running:
        return "active"
    return "live" if _live.is_active else "idle"


_video_buf = ScreenVideoBuffer(activity=_capture_activity, max_frames=8, fps=1.0, max_width=_config.screenshot_max_width, jpeg_quality=_config.jpeg_quality)
_native_live_audio_on = False
_live_screen_task: asyncio.Task[None] | None = None
_live_out_buf = ""
_live_out_turn_done = False


async def _live_screen_stream_loop() -> None:
    """When Live Voice is active AND screen access is granted, stream changed video frames straight from RAM."""
    gate = ChangeGate(threshold=1.5, heartbeat_s=2.8)
    while _live.is_active:
        try:
            if _agent.has_screen_access():
                bf = _video_buf.fresh(max_age=1.25)
                if bf is not None:
                    jpg = bf.jpg
                elif _video_buf.is_running:
                    await asyncio.sleep(.1)
                    continue
                else:
                    all_s = str(_config.screen_capture_mode or "primary").lower() == "all"
                    jpg, _ = await asyncio.to_thread(capture_screen_jpeg, 768, 55, all_s)
                keep, _, _ = gate.check_jpeg(jpg)
                if keep:
                    await _live.send_video_jpeg(jpg)
        except Exception:
            pass
        await asyncio.sleep(1.0)
def _google_creds() -> tuple[str, str]:
    g = _config.providers.get("google", {})
    url = str(g.get("redirect_url") or g.get("base_url") or "https://generativelanguage.googleapis.com/v1beta")
    return url, str(g.get("api_key") or "")


_voice = VoiceSpeaker(
    enabled=_config.voice_replies_enabled,
    voice=_config.voice_id,
    get_google_creds=_google_creds,
)
_tasks = TaskStore()
_pool = ModelPool()
_overlay = ScreenOverlay()
_agent = PulseAgent(lambda: _config, _overlay, _sounds, _tasks, _voice, _pool, _video_buf)
_models_cache: dict[str, list[dict[str, Any]]] = {}
_main_loop: asyncio.AbstractEventLoop | None = None


async def _handle_live_desktop_task(goal: str, mode: str) -> str:
    clean = (goal or "").strip()
    intent = voice_command(clean)
    if not intent:
        return "No direct command. Take no action."
    try:
        if _agent.is_running and (intent == "draft" or getattr(_agent, "voice_intent", "") != intent):
            await _agent.stop_and_join()
        if _agent.is_running:
            if _agent.status == "paused" and _agent.voice_paused:
                await _agent.steer(clean)
                if _agent.voice_paused and _agent.status == "paused":
                    _agent.toggle_pause()
                    await _agent.emit({"type":"status", "status":_agent.status})
                return "Correction queued. Wait for [TASK RESULT]."
            if _agent.status in ("waiting_approval", "waiting_consent", "paused"):
                await _agent.stop_and_join()
            else:
                await _agent.steer(clean)
                return "Correction queued. Do not repeat the instruction."
        await _agent.start(clean, mode or "act", voice_intent=intent)
        return "Task started. Stay silent and do not repeat the instruction."
    except Exception as exc:
        return f"FAILED to start task: {exc}"


async def _forward_task_result_to_live(event: dict[str, Any]) -> None:
    if event.get("type") != "task_result" or not _live.is_active or event.get("quiet_draft"):
        return
    status = str(event.get("status") or "unknown")
    summary = str(event.get("summary") or "").strip()
    ok = bool(event.get("ok"))
    tag = "COMPLETED" if ok else f"FAILED ({status})"
    msg = f"[TASK RESULT] {tag} | Details: {summary or status}. Report this exact outcome honestly and briefly."
    try:
        await _live.send_text(msg)
    except Exception:
        pass


_agent.add_listener(_forward_task_result_to_live)


async def _live_event_bridge(event: dict[str, Any]) -> None:
    """Fan out Gemini Live events to both WebSocket UI clients AND native speaker/pill."""
    global _live_out_buf, _live_out_turn_done
    etype = event.get("type")
    if etype == "live_audio" and _native_live_audio_on:
        _audio.push_speaker_pcm_b64(str(event.get("data") or ""))
    elif etype == "live_interrupted":
        if _agent.is_running and _agent.status == "running":
            _agent.toggle_pause()
            _agent.voice_paused = True
            await _agent.emit({"type":"status", "status":"paused"})
        elif _agent.status == "waiting_approval":
            _agent.resolve_approval(False)
        _audio.flush_speaker()
        _live_out_buf = ""
        _live_out_turn_done = True
        _overlay.board_clear_notice()
    elif etype == "live_turn_complete":
        _live_out_turn_done = True
        if _live_out_buf.strip():
            _overlay.board_show_notice("Pulse", _live_out_buf.strip(), kind="info", auto_hide_ms=2200)
    elif etype == "live_transcript_in":
        txt = str(event.get("text") or "").strip()
        if txt:
            _overlay.board_set_live(True, txt[:26])
    elif etype == "live_transcript_out":
        raw_chunk = str(event.get("text") or "")
        if raw_chunk.strip():
            if _live_out_turn_done:
                _live_out_buf = ""
                _live_out_turn_done = False
            if _live_out_buf and not _live_out_buf.endswith((" ", "\n")) and not raw_chunk.startswith((" ", ".", ",", "!", "?", "।", ":", ";")):
                _live_out_buf += " " + raw_chunk.lstrip()
            else:
                _live_out_buf += raw_chunk
            _live_out_buf = " ".join(_live_out_buf.split())
            if len(_live_out_buf) > 220:
                tail = _live_out_buf[-180:]
                _live_out_buf = tail.split(" ", 1)[1] if " " in tail else tail
            _overlay.board_show_notice("Pulse", _live_out_buf, kind="info", auto_hide_ms=3400)
    elif etype == "live_status":
        active = bool(event.get("active"))
        _voice.live_active = active
        if not active:
            _audio.stop_all()
            _live_out_buf = ""
            _live_out_turn_done = False
            _overlay.board_clear_notice()
        _overlay.board_set_live(active, "Listening…" if active else "")
    elif etype == "live_error":
        _audio.stop_all()
        _live_out_buf = ""
        _live_out_turn_done = False
        _overlay.board_set_live(False)
        _overlay.board_show_notice("Voice", str(event.get("error") or "Voice error"), kind="error", auto_hide_ms=4200)
    await _agent.emit(event)


_live = GeminiLiveSession(_live_event_bridge, _handle_live_desktop_task)


_live_transition = asyncio.Lock()


async def _start_native_live_voice() -> dict[str, Any]:
    async with _live_transition:
        return await _start_voice_locked()


async def _start_voice_locked() -> dict[str, Any]:
    """Start TRUE native Windows mic + speaker + Gemini 4 Live session (zero browser needed!)."""
    global _native_live_audio_on
    if _live.is_active and _native_live_audio_on:
        return {"ok": True, "already_active": True, "model": _live.model}
    gcfg = _config.providers.get("google", {})
    key = str(gcfg.get("api_key") or "").strip()
    if not key:
        msg = "Add a Google API key in Settings first."
        _sounds.play("error")
        _overlay.board_show_notice("Voice", msg, kind="error")
        return {"ok": False, "error": msg}

    _voice.stop()
    ok_spk, spk_err = _audio.start_speaker()
    if not ok_spk:
        _overlay.board_show_notice("Voice", spk_err, kind="error")
        return {"ok": False, "error": spk_err}

    _voice.live_active = True
    _native_live_audio_on = True
    try:
        res = await asyncio.wait_for(_live.start(
            key,
            model=_config.live_model or "gemini-4-live",
            voice_name=_config.voice_id or "Kore",
            custom_instructions=_config.custom_instructions or "",
        ), timeout=15)
    except Exception as exc:
        _native_live_audio_on = False
        _voice.live_active = False
        _audio.stop_all()
        _sounds.play("error")
        _overlay.board_set_live(False)
        message = "Voice connection timed out. Try again." if isinstance(exc, TimeoutError) else str(exc)
        _overlay.board_show_notice("Voice", message[:60], kind="error")
        return {"ok": False, "error": message}

    _on_pcm = _live.native_mic_callback()

    def _on_level(level: float) -> None:
        _overlay.board_set_mic_level(level)

    ok_mic, mic_err = _audio.start_mic(_on_pcm, _on_level)
    if not ok_mic:
        _native_live_audio_on = False
        await _live.stop()
        _audio.stop_all()
        _overlay.board_show_notice("Voice", mic_err, kind="error")
        return {"ok": False, "error": mic_err}

    global _live_screen_task
    if _live_screen_task and not _live_screen_task.done():
        _live_screen_task.cancel()
    _live_screen_task = asyncio.create_task(_live_screen_stream_loop())

    _sounds.play("start")
    _overlay.board_set_live(True, "Listening…")
    return res


async def _stop_native_live_voice() -> None:
    async with _live_transition:
        await _stop_voice_locked()


async def _stop_voice_locked() -> None:
    global _native_live_audio_on, _live_screen_task
    _native_live_audio_on = False
    if _live_screen_task and not _live_screen_task.done():
        _live_screen_task.cancel()
    _live_screen_task = None
    _audio.stop_all()
    _overlay.board_set_live(False)
    _sounds.play("close")
    if _live.is_active:
        await _live.stop()


def _open_full_app_window() -> None:
    """Open or focus the full Pulse settings/control app window."""
    import sys
    launcher = Path(__file__).resolve().parent.parent / "run.py"
    if launcher.is_file():
        env = os.environ.copy()
        env.pop("PULSE_NO_BROWSER", None)
        env.pop("PULSE_START_FLOATING", None)
        subprocess.Popen([sys.executable, str(launcher)], env=env)
        return
    for exe in ("msedge", "chrome", "brave"):
        path = shutil.which(exe)
        if path:
            try:
                subprocess.Popen(
                    [path, f"--app={APP_URL}", "--window-size=1120,760"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except Exception:
                pass
    webbrowser.open(APP_URL)


def _schedule_coro(coro: Any) -> None:
    if _main_loop and _main_loop.is_running():
        asyncio.run_coroutine_threadsafe(coro, _main_loop)


def _on_hotkey_pressed() -> None:
    _overlay.board_toggle()


_hotkey = GlobalHotkeyManager(_on_hotkey_pressed)


def _apply_screen_consent_action(scope: str) -> None:
    s = (scope or "deny").lower()
    if s == "always":
        _config.screen_permission = "always"
        save_config(_config)
    elif s == "revoke":
        if _config.screen_permission == "always":
            _config.screen_permission = "ask"
            save_config(_config)
    _agent.set_screen_permission_runtime(s)
    if _agent.has_screen_access():
        _video_buf.configure(
            max_width=_config.screenshot_max_width,
            jpeg_quality=_config.jpeg_quality,
            all_screens=(str(_config.screen_capture_mode or "primary").lower() == "all"),
        )
        _video_buf.start()
    else:
        _video_buf.stop()
    snap = _public_snapshot()
    _overlay.board_apply_config(snap)
    _schedule_coro(_agent.emit({"type": "config", "config": snap}))


def _wire_board_callbacks() -> None:
    def on_run_goal(goal: str, mode: str) -> None:
        async def _go() -> None:
            try:
                await _agent.start(goal, mode)
            except Exception as exc:
                _sounds.play("error")
                _overlay.board_show_notice("Pulse", str(exc), kind="error")
                await _agent.emit({"type": "log", "level": "error", "text": str(exc)})

        _schedule_coro(_go())

    def on_steer(text: str) -> None:
        async def _go() -> None:
            try:
                await _agent.steer(text)
            except Exception as exc:
                _sounds.play("error")
                _overlay.board_show_notice("Pulse", str(exc), kind="error")

        _schedule_coro(_go())

    def on_stop() -> None:
        _schedule_coro(_agent.stop())

    def on_toggle_pause() -> None:
        async def _pause() -> None:
            _agent.toggle_pause()
            await _agent.emit({"type": "status", "status": _agent.status})

        _schedule_coro(_pause())

    def on_approve(approved: bool) -> None:
        _agent.resolve_approval(bool(approved))

    def on_screen_consent(scope: str) -> None:
        _apply_screen_consent_action(scope)

    def on_set_mode(mode: str) -> None:
        _config.mode = mode
        save_config(_config)
        _schedule_coro(_agent.emit({"type": "config", "config": _public_snapshot()}))

    def on_open_settings() -> None:
        _open_full_app_window()

    def on_trigger_voice() -> None:
        _voice.stop()
        _schedule_coro(_agent.emit({"type": "trigger_voice"}))

    def on_toggle_live_voice() -> None:
        async def _tgl() -> None:
            if _live.is_active:
                await _stop_native_live_voice()
            else:
                await _start_native_live_voice()

        _schedule_coro(_tgl())

    def on_live_text(text: str) -> None:
        _schedule_coro(_live.send_text(text))

    def on_clear_overlay() -> None:
        _overlay.clear_all()

    def on_sound(name: str) -> None:
        _sounds.play(name)

    def on_position_changed(x: int, y: int) -> None:
        _config.floating_position = {"x": int(x), "y": int(y)}
        save_config(_config)

    _last_vis = {"open": False}

    def on_visibility_changed(visible: bool, view: str) -> None:
        v = bool(visible)
        if v != _last_vis["open"]:
            _last_vis["open"] = v
            _sounds.play("open" if v else "close")
            if not v and _live.is_active:
                _schedule_coro(_stop_native_live_voice())
        _schedule_coro(
            _agent.emit({"type": "floating", "visible": v, "view": str(view)})
        )

    def on_quit() -> None:
        os._exit(0)

    _overlay.set_board_callbacks(
        {
            "run_goal": on_run_goal,
            "steer": on_steer,
            "stop": on_stop,
            "toggle_pause": on_toggle_pause,
            "approve": on_approve,
            "screen_consent": on_screen_consent,
            "set_mode": on_set_mode,
            "open_settings": on_open_settings,
            "trigger_voice": on_trigger_voice,
            "toggle_live_voice": on_toggle_live_voice,
            "live_text": on_live_text,
            "clear_overlay": on_clear_overlay,
            "sound": on_sound,
            "position_changed": on_position_changed,
            "visibility_changed": on_visibility_changed,
            "quit": on_quit,
        }
    )


def _public_snapshot() -> dict[str, Any]:
    data = _config.to_public_dict()
    data["floating"] = _overlay.board_state()
    data["hotkey"] = _hotkey.status()
    data["proxy_url"] = f"{APP_URL}/v1"
    data["screen_access_active"] = _agent.has_screen_access()
    data["current_task_id"] = _agent.current_task_id
    data["voice"] = _voice.status()
    data["audio_devices"] = _audio.list_devices()
    data["model_pool"] = _pool.summary()
    data["video_buffer"] = _video_buf.stats()
    data["live"] = {"active": _live.is_active, "model": _live.model}
    data["session_active"] = bool(
        data["floating"]["visible"] or _video_buf.is_running or _live.is_active
    )
    return data


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _main_loop
    _main_loop = asyncio.get_running_loop()
    _wire_board_callbacks()
    _overlay.start()
    _overlay.set_enabled(_config.show_overlay)
    _overlay.set_exclude_from_capture(_config.exclude_from_capture)
    _overlay.board_apply_config(_public_snapshot())
    _hotkey.start(_config.floating_hotkey or "alt+shift+space")

    async def _auto_mic_boot() -> None:
        if os.environ.get("PULSE_NO_AUTO_MIC") == "1":
            return
        gkey = str((_config.providers.get("google") or {}).get("api_key") or "").strip()
        if not gkey:
            return
        await asyncio.sleep(0.18)
        if _overlay.board_state()["visible"] and not _live.is_active:
            await _start_native_live_voice()

    force_floating = os.environ.get("PULSE_START_FLOATING") == "1"
    if _config.floating_on_startup or force_floating:
        _agent.session_screen_allowed = True
        _video_buf.configure(
            max_width=_config.screenshot_max_width,
            jpeg_quality=_config.jpeg_quality,
            all_screens=(str(_config.screen_capture_mode or "primary").lower() == "all"),
        )
        _video_buf.start()
        _overlay.board_show(view=_config.floating_start_mode or "composer", focus_input=False)
        _overlay.board_apply_config(_public_snapshot())
        asyncio.create_task(_auto_mic_boot())
    else:
        # Strict OFF standby on launch: no pill, no video capture, no mic until user clicks Start
        _agent.session_screen_allowed = False
        _video_buf.stop()
    try:
        yield
    finally:
        _video_buf.stop()
        _hotkey.stop()


from . import __version__
from update_manager import update as manage_update

app = FastAPI(title="Pulse — BYOK Skydive Desktop Agent", version=__version__, lifespan=lifespan)


@app.post("/api/updates/{action}")
async def app_update(action: str, request: Request, approved: str = ""):
    if (request.headers.get("origin") != APP_URL or request.headers.get("host") != APP_URL.split("//")[1]
            or request.headers.get("x-pulse-update") != "1"):
        raise HTTPException(403, "Open Pulse from its desktop launcher.")
    try:
        return await asyncio.to_thread(manage_update, action, __version__, approved)
    except ValueError as exc:
        raise HTTPException(400, str(exc)[:200]) from exc
    except Exception as exc:
        raise HTTPException(400, "Cannot read release. Check the source, files and connection.") from exc

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
if ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")


# ── Request models ─────────────────────────────────────────────────────────

class ProviderUpdate(BaseModel):
    api_key: str | None = None
    clear_key: bool = False
    base_url: str | None = None
    redirect_url: str | None = None
    custom_headers: dict[str, str] | None = None
    kind: str | None = None
    enabled: bool | None = None
    name: str | None = None


class ConfigUpdate(BaseModel):
    active_provider: str | None = None
    active_model: str | None = None
    mode: str | None = None
    reasoning_level: str | None = None
    mouse_speed: str | None = None
    type_while_working: str | None = None
    custom_instructions: str | None = None
    max_steps: int | None = None
    step_delay_ms: int | None = None
    screenshot_max_width: int | None = None
    jpeg_quality: int | None = None
    require_approval_for_sensitive: bool | None = None
    dry_run: bool | None = None
    show_overlay: bool | None = None
    takeover_mouse_delta_px: int | None = None
    screen_permission: str | None = None
    screen_capture_mode: str | None = None
    exclude_from_capture: bool | None = None
    protected_apps: list[str] | None = None
    sound_enabled: bool | None = None
    sound_volume: float | None = None
    voice_replies_enabled: bool | None = None
    voice_id: str | None = None
    live_model: str | None = None
    live_share_screen: bool | None = None
    floating_on_startup: bool | None = None
    theme: str | None = None
    floating_hotkey: str | None = None
    floating_start_mode: str | None = None
    floating_opacity: float | None = None
    notch_wave_theme: str | None = None
    notch_wave_style: str | None = None
    notch_edge_style: str | None = None
    notch_size: str | None = None
    notch_lip_curve: str | None = None
    notch_auto_hide_s: float | None = None
    notch_sound_enabled: bool | None = None
    redirect_enabled: bool | None = None
    proxy_enabled: bool | None = None


class RedirectRulePayload(BaseModel):
    id: str | None = None
    name: str = "Redirect Rule"
    enabled: bool = True
    match_provider: str = "*"
    match_model: str = ""
    mode: str = "fallback"
    target_provider: str = "custom"
    target_kind: str = ""
    target_url: str = ""
    target_api_key: str | None = None
    clear_target_key: bool = False
    target_model: str = ""
    custom_headers: dict[str, str] | None = None


class RoutePreviewRequest(BaseModel):
    provider_id: str | None = None
    model: str | None = None


class FloatingShowRequest(BaseModel):
    view: str | None = None


class RunRequest(BaseModel):
    goal: str
    mode: str | None = None


class SteerRequest(BaseModel):
    instruction: str


class ApprovalRequest(BaseModel):
    approved: bool


class ScreenPermissionRequest(BaseModel):
    scope: str  # "session" | "always" | "revoke" | "deny"


class SoundTestRequest(BaseModel):
    cue: str = "complete"


class VoiceTestRequest(BaseModel):
    text: str = "Namaste! Main Pulse hoon — bol kar ya likh kar jo kaam dena hai batao."
    voice: str | None = None


# ── Core Routes ────────────────────────────────────────────────────────────

@app.get("/")
async def index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/health")
async def health() -> dict[str, Any]:
    w, h = get_screen_size()
    return {
        "ok": True,
        "status": _agent.status,
        "screen": {"width": w, "height": h},
        "active_provider": _config.active_provider,
        "active_model": _config.active_model,
        "mode": _config.mode,
        "screen_access_active": _agent.has_screen_access(),
        "session_active": bool(
            _overlay.board_state()["visible"] or _video_buf.is_running or _live.is_active
        ),
        "floating": _overlay.board_state(),
        "hotkey": _hotkey.status(),
    }


@app.get("/api/config")
async def get_cfg() -> dict[str, Any]:
    return _public_snapshot()


@app.post("/api/config")
async def update_cfg(body: ConfigUpdate) -> dict[str, Any]:
    global _config
    patch = body.model_dump(exclude_none=True)
    hotkey_result: tuple[bool, str] | None = None

    for field_name, value in patch.items():
        if field_name == "floating_hotkey":
            hotkey_result = _hotkey.set_hotkey(str(value))
            if hotkey_result[0]:
                _config.floating_hotkey = str(value).strip().lower()
        elif hasattr(_config, field_name):
            setattr(_config, field_name, value)

    if body.show_overlay is not None:
        _overlay.set_enabled(body.show_overlay)
    if body.exclude_from_capture is not None:
        _overlay.set_exclude_from_capture(body.exclude_from_capture)
    if body.sound_enabled is not None or body.sound_volume is not None:
        _sounds.configure(enabled=body.sound_enabled, volume=body.sound_volume)
    if body.voice_replies_enabled is not None or body.voice_id is not None:
        _voice.configure(enabled=body.voice_replies_enabled, voice=body.voice_id)

    save_config(_config)
    snap = _public_snapshot()
    if hotkey_result is not None and not hotkey_result[0]:
        snap["hotkey_warning"] = hotkey_result[1]
    _overlay.board_apply_config(snap)
    await _agent.emit({"type": "config", "config": snap})
    return snap


# ── Screen Permission & Sound Endpoints ────────────────────────────────────

@app.post("/api/screen/permission")
async def set_screen_permission(body: ScreenPermissionRequest) -> dict[str, Any]:
    _apply_screen_consent_action(body.scope)
    return {
        "ok": True,
        "screen_permission": _config.screen_permission,
        "screen_access_active": _agent.has_screen_access(),
    }


@app.post("/api/session/start")
async def session_start() -> dict[str, Any]:
    """Instant one-tap Start Pulse: enables video buffer + shows floating pill + auto-starts live mic."""
    _agent.session_screen_allowed = True
    _video_buf.configure(
        max_width=_config.screenshot_max_width,
        jpeg_quality=_config.jpeg_quality,
        all_screens=(str(_config.screen_capture_mode or "primary").lower() == "all"),
    )
    _video_buf.start()
    _overlay.board_show(view="composer", focus_input=False)
    snap = _public_snapshot()
    _overlay.board_apply_config(snap)
    asyncio.create_task(_agent.emit({"type": "config", "config": snap}))
    if (
        os.environ.get("PULSE_NO_AUTO_MIC") != "1"
        and str((_config.providers.get("google") or {}).get("api_key") or "").strip()
        and not _live.is_active
    ):
        asyncio.create_task(_start_native_live_voice())
    return {"ok": True, "config": snap}


@app.post("/api/session/stop")
async def session_stop() -> dict[str, Any]:
    """Instant root-level OFF: kills pill, video buffer, mic/speaker, TTS, and any active/stuck task."""
    _agent.session_screen_allowed = False
    _overlay.board_hide()
    _overlay.hide_cursor()
    _overlay.clear_all()
    _video_buf.stop()
    _audio.stop_all()
    _voice.stop()
    if _live.is_active:
        asyncio.create_task(_stop_native_live_voice())
    if _agent.is_running:
        # Cancel any stuck LLM/wait task immediately so Stop never hangs
        if getattr(_agent, "_task", None) and not _agent._task.done():
            _agent._task.cancel()
        asyncio.create_task(_agent.stop("Root stopped by user."))
    snap = _public_snapshot()
    snap["session_active"] = False
    asyncio.create_task(_agent.emit({"type": "config", "config": snap}))
    return {"ok": True, "config": snap}


@app.post("/api/sound/test")
async def test_sound(body: SoundTestRequest) -> dict[str, Any]:
    cue = body.cue if body.cue in SoundEngine.available_cues() else "complete"
    played = _sounds.play(cue, force=True)
    return {"ok": True, "cue": cue, "played": played}


# ── Multi-Model Live Token Pool Endpoints ──────────────────────────────────

@app.get("/api/pool")
async def get_pool() -> dict[str, Any]:
    return _pool.summary()


@app.post("/api/pool/scan")
async def scan_pool() -> dict[str, Any]:
    gcfg = _config.providers.get("google", {})
    if not str(gcfg.get("api_key") or "").strip():
        return JSONResponse(status_code=400, content={"error": "Add a Google API key first."})
    try:
        summary = await _pool.scan_google(gcfg)
        # Ensure active model points at a healthy alive model when possible
        alive_ids = [m["id"] for m in summary.get("alive", [])]
        if alive_ids and _config.active_provider == "google" and _config.active_model not in alive_ids:
            best = _pool.planner_candidates(alive_ids[0])[0]
            _config.active_model = best
            save_config(_config)
        await _agent.emit({"type": "config", "config": _public_snapshot()})
        return summary
    except Exception as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


# ── Voice Replies & Live Two-Way Voice Endpoints ───────────────────────────

@app.post("/api/voice/test")
async def test_voice(body: VoiceTestRequest) -> dict[str, Any]:
    if body.voice:
        _voice.configure(voice=body.voice)
    ok = await _voice.speak(body.text, force=True)
    return {"ok": ok, "voice": _voice.voice}


@app.post("/api/voice/stop")
async def stop_voice() -> dict[str, Any]:
    _voice.stop()
    return {"ok": True}


@app.get("/api/live/status")
async def live_status() -> dict[str, Any]:
    return {"active": _live.is_active, "model": _live.model}


@app.post("/api/live/start")
async def live_start() -> dict[str, Any]:
    res = await _start_native_live_voice()
    if not res.get("ok"):
        return JSONResponse(status_code=400, content=res)
    return res


@app.post("/api/live/stop")
async def live_stop() -> dict[str, Any]:
    await _stop_native_live_voice()
    return {"ok": True, "active": False}


# ── Provider Management ────────────────────────────────────────────────────

@app.post("/api/providers/{provider_id}")
async def update_provider(provider_id: str, body: ProviderUpdate) -> dict[str, Any]:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "-", provider_id.strip().lower()).strip("-")
    if not safe_id:
        raise HTTPException(status_code=400, detail="Invalid provider ID.")
    if safe_id not in _config.providers:
        _config.providers[safe_id] = {
            "name": (body.name or safe_id).strip(),
            "kind": (body.kind or "openai").lower(),
            "base_url": (body.base_url or "").strip(),
            "redirect_url": (body.redirect_url or "").strip(),
            "api_key": "",
            "custom_headers": {},
            "enabled": True,
            "builtin": False,
        }
    p = _config.providers[safe_id]
    if body.clear_key:
        p["api_key"] = ""
        _models_cache.pop(safe_id, None)
    elif body.api_key is not None and body.api_key.strip():
        p["api_key"] = body.api_key.strip()
        _models_cache.pop(safe_id, None)
    if body.base_url is not None:
        p["base_url"] = body.base_url.strip()
        _models_cache.pop(safe_id, None)
    if body.redirect_url is not None:
        p["redirect_url"] = body.redirect_url.strip()
        _models_cache.pop(safe_id, None)
    if body.custom_headers is not None:
        p["custom_headers"] = normalize_headers(body.custom_headers)
    if body.kind is not None and body.kind.lower() in ("openai", "google", "anthropic"):
        p["kind"] = body.kind.lower()
        _models_cache.pop(safe_id, None)
    if body.enabled is not None:
        p["enabled"] = bool(body.enabled)
    if body.name is not None and body.name.strip():
        p["name"] = body.name.strip()

    save_config(_config)
    snap = _public_snapshot()
    _overlay.board_apply_config(snap)
    await _agent.emit({"type": "config", "config": snap})
    return snap


@app.delete("/api/providers/{provider_id}")
async def delete_provider(provider_id: str) -> dict[str, Any]:
    if provider_id not in _config.providers:
        raise HTTPException(status_code=404, detail="Provider not found.")
    if _config.providers[provider_id].get("builtin"):
        raise HTTPException(status_code=400, detail="Built-in providers cannot be deleted.")
    _config.providers.pop(provider_id, None)
    _models_cache.pop(provider_id, None)
    if _config.active_provider == provider_id:
        _config.active_provider = "google"
        _config.active_model = ""
    save_config(_config)
    snap = _public_snapshot()
    _overlay.board_apply_config(snap)
    await _agent.emit({"type": "config", "config": snap})
    return snap


@app.post("/api/providers/{provider_id}/test")
async def test_provider(provider_id: str) -> dict[str, Any]:
    if provider_id not in _config.providers:
        raise HTTPException(status_code=404, detail=f"Unknown provider: {provider_id}")
    try:
        return await test_provider_connection(provider_id, _config.providers[provider_id])
    except Exception as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})


@app.get("/api/providers/{provider_id}/models")
async def fetch_models(provider_id: str, refresh: bool = False) -> dict[str, Any]:
    if provider_id not in _config.providers:
        raise HTTPException(status_code=404, detail=f"Unknown provider: {provider_id}")
    if not refresh and provider_id in _models_cache:
        return {"provider": provider_id, "models": _models_cache[provider_id], "cached": True}
    try:
        models = await list_models_for_provider(provider_id, _config.providers[provider_id])
        _models_cache[provider_id] = models
        return {"provider": provider_id, "models": models, "cached": False}
    except Exception as exc:
        return JSONResponse(status_code=400, content={"error": str(exc), "provider": provider_id, "models": []})


# ── API Key Redirect & Fallback Rules ──────────────────────────────────────

@app.post("/api/redirect/rules")
async def upsert_redirect_rule(body: RedirectRulePayload) -> dict[str, Any]:
    existing_idx = next(
        (i for i, r in enumerate(_config.redirect_rules) if body.id and r.get("id") == body.id),
        None,
    )
    existing = _config.redirect_rules[existing_idx] if existing_idx is not None else {}

    raw_key = existing.get("target_api_key", "")
    if body.clear_target_key:
        raw_key = ""
    elif body.target_api_key is not None and body.target_api_key.strip():
        raw_key = body.target_api_key.strip()

    rule = normalize_redirect_rule(
        {
            "id": body.id or new_rule_id(),
            "name": body.name,
            "enabled": body.enabled,
            "match_provider": body.match_provider,
            "match_model": body.match_model,
            "mode": body.mode,
            "target_provider": body.target_provider,
            "target_kind": body.target_kind,
            "target_url": body.target_url,
            "target_api_key": raw_key,
            "target_model": body.target_model,
            "custom_headers": body.custom_headers if body.custom_headers is not None else existing.get("custom_headers", {}),
        }
    )

    if existing_idx is not None:
        _config.redirect_rules[existing_idx] = rule
    else:
        _config.redirect_rules.append(rule)

    save_config(_config)
    snap = _public_snapshot()
    _overlay.board_apply_config(snap)
    await _agent.emit({"type": "config", "config": snap})
    return snap


@app.delete("/api/redirect/rules/{rule_id}")
async def delete_redirect_rule(rule_id: str) -> dict[str, Any]:
    before = len(_config.redirect_rules)
    _config.redirect_rules = [r for r in _config.redirect_rules if r.get("id") != rule_id]
    if len(_config.redirect_rules) == before:
        raise HTTPException(status_code=404, detail="Rule not found.")
    save_config(_config)
    snap = _public_snapshot()
    _overlay.board_apply_config(snap)
    await _agent.emit({"type": "config", "config": snap})
    return snap


@app.post("/api/redirect/preview")
async def preview_route(body: RoutePreviewRequest) -> dict[str, Any]:
    pid = body.provider_id or _config.active_provider
    model = body.model if body.model is not None else _config.active_model
    routes = resolve_routes(
        provider_id=pid,
        model=model,
        providers=_config.providers,
        redirect_enabled=_config.redirect_enabled,
        redirect_rules=_config.redirect_rules,
    )
    return {
        "input": {"provider_id": pid, "model": model, "redirect_enabled": _config.redirect_enabled},
        "routes": [r.to_public_dict() for r in routes],
    }


# ── Local OpenAI-Compatible API Redirect Proxy (/v1/*) ─────────────────────

@app.get("/v1/models")
async def proxy_list_models() -> dict[str, Any]:
    if not _config.proxy_enabled:
        raise HTTPException(status_code=403, detail="Local redirect proxy is disabled.")
    items = []
    for pid, cached in _models_cache.items():
        for m in cached:
            items.append({"id": m["id"], "object": "model", "owned_by": pid})
    if _config.active_model and not any(i["id"] == _config.active_model for i in items):
        items.insert(0, {"id": _config.active_model, "object": "model", "owned_by": _config.active_provider})
    return {"object": "list", "data": items}


@app.post("/v1/chat/completions")
async def proxy_chat(request: Request) -> JSONResponse:
    if not _config.proxy_enabled:
        raise HTTPException(status_code=403, detail="Local redirect proxy is disabled.")
    body = await request.json()
    provider_id = request.headers.get("X-Pulse-Provider") or _config.active_provider
    try:
        data, meta = await proxy_chat_completion(
            body=body,
            provider_id=provider_id,
            providers=_config.providers,
            redirect_enabled=_config.redirect_enabled,
            redirect_rules=_config.redirect_rules,
        )
        await _agent.emit(
            {
                "type": "log",
                "level": "info",
                "text": f"Proxy → {meta['provider_name']}/{meta['model']}"
                + (" (redirected)" if meta.get("redirected") else ""),
            }
        )
        return JSONResponse(
            content=data,
            headers={
                "X-Pulse-Routed-Provider": str(meta.get("provider_id", "")),
                "X-Pulse-Routed-Model": str(meta.get("model", "")),
                "X-Pulse-Redirected": "true" if meta.get("redirected") else "false",
            },
        )
    except Exception as exc:
        return JSONResponse(status_code=502, content={"error": {"message": str(exc), "type": "proxy_error"}})


# ── Floating Board Controls ────────────────────────────────────────────────

@app.get("/api/floating/status")
async def floating_status() -> dict[str, Any]:
    return {"floating": _overlay.board_state(), "hotkey": _hotkey.status()}


@app.post("/api/floating/show")
async def floating_show(body: FloatingShowRequest | None = None) -> dict[str, Any]:
    view = body.view if body else None
    _overlay.board_show(view=view, focus_input=True)
    return {"ok": True, "view": view or _overlay.board_state()["view"]}


@app.post("/api/floating/hide")
async def floating_hide() -> dict[str, Any]:
    _overlay.board_hide()
    return {"ok": True}


@app.post("/api/floating/toggle")
async def floating_toggle() -> dict[str, Any]:
    _overlay.board_toggle()
    return {"ok": True}


class FloatingPreviewRequest(BaseModel):
    mode: str = "live"
    duration_ms: int = 3200


@app.post("/api/floating/preview")
async def floating_preview(body: FloatingPreviewRequest | None = None) -> dict[str, Any]:
    mode = (body.mode if body else "live").lower()
    if mode not in ("live", "idle", "tucked", "caption"):
        mode = "live"
    dur = max(1200, min(8000, int(body.duration_ms if body else 3200)))
    _overlay.board_preview_waves(dur, mode=mode)
    return {"ok": True, "mode": mode}


@app.get("/api/floating/preview_image")
async def floating_preview_image(
    mode: str = "live",
    bg: str = "color",
    wave_theme: str | None = None,
    wave_style: str | None = None,
    edge_style: str | None = None,
    notch_size: str | None = None,
    lip_curve: str | None = None,
    opacity: float | None = None,
) -> Response:
    """Render the EXACT real notch / lip / caption PNG for live Settings preview."""
    import io
    import math
    from PIL import Image, ImageDraw
    from .floating import (
        CAPTION_H,
        EDGE_STYLES,
        LIP_PRESETS,
        MAX_WIN_H,
        MAX_WIN_W,
        NOTCH_SIZES,
        WAVE_STYLES,
        WAVE_THEMES,
        measure_caption_box,
        render_caption_rgba,
        render_notch_rgba,
    )

    wt = (wave_theme or _config.notch_wave_theme or "cyan").lower()
    if wt not in WAVE_THEMES:
        wt = "cyan"
    ws = (wave_style or _config.notch_wave_style or "ribbon").lower()
    if ws not in WAVE_STYLES:
        ws = "ribbon"
    es = (edge_style or _config.notch_edge_style or "swept").lower()
    if es not in EDGE_STYLES:
        es = "swept"
    ns = (notch_size or _config.notch_size or "standard").lower()
    if ns not in NOTCH_SIZES:
        ns = "standard"
    lc = (lip_curve or _config.notch_lip_curve or "curvy").lower()
    if lc not in LIP_PRESETS:
        lc = "curvy"
    op_f = _config.floating_opacity if opacity is None else float(opacity)
    op_i = max(220, min(255, int(round(max(0.86, min(1.0, op_f)) * 255))))

    def _make_bg(w: int, h: int, kind: str) -> Image.Image:
        img = Image.new("RGB", (w, h))
        dr = ImageDraw.Draw(img)
        if kind == "light":
            for y in range(h):
                t = y / max(1, h - 1)
                dr.line([(0, y), (w, y)], fill=(int(242 - 16 * t), int(244 - 14 * t), int(250 - 8 * t)))
        elif kind == "dark":
            for y in range(h):
                t = y / max(1, h - 1)
                dr.line([(0, y), (w, y)], fill=(int(18 + 14 * t), int(20 + 16 * t), int(28 + 18 * t)))
        else:
            for y in range(h):
                t = y / max(1, h - 1)
                dr.line([(0, y), (w, y)], fill=(int(26 + 170 * (1 - t) * 0.52), int(84 + 124 * math.sin(t * 3.14)), int(192 - 48 * t)))
            dr.ellipse([int(w * 0.10), int(-h * 0.35), int(w * 0.54), int(h * 1.05)], fill=(255, 166, 90))
            dr.ellipse([int(w * 0.48), int(-h * 0.25), int(w * 0.92), int(h * 1.12)], fill=(66, 198, 232))
        return img

    m = (mode or "live").lower()
    if m == "caption":
        cw, ch = 548, 128
        base = _make_bg(cw, ch, bg)
        sample_txt = "नमस्ते! Chrome खोल रहा हूँ — ready."
        nw, nh, txt_img = measure_caption_box(sample_txt)
        cap = render_caption_rgba(nw, nh, sample_txt, "info", backdrop=base.crop((30, 22, 518, 106)), text_img=txt_img)
        comp = base.convert("RGBA")
        if op_i < 255:
            cap_a = cap.getchannel("A").point(lambda v: int(v * op_i / 255))
            cap.putalpha(cap_a)
        comp.alpha_composite(cap, ((cw - cap.width) // 2, (ch - cap.height) // 2))
    else:
        base = _make_bg(MAX_WIN_W, MAX_WIN_H, bg)
        if m == "tucked":
            nw, nh = LIP_PRESETS[lc]
            rmode, rlbl = "tucked", ""
        elif m == "idle":
            nw, nh = NOTCH_SIZES[ns]["idle"]
            rmode, rlbl = "idle", "Ask Pulse"
        else:
            nw, nh = NOTCH_SIZES[ns]["live"]
            rmode, rlbl = "live", "Listening…"
        fg = render_notch_rgba(
            nw, nh, mode=rmode, label=rlbl, backdrop=base,
            phase=1.35, voice_energy=0.80, show_close=(m == "idle"),
            wave_theme=wt, wave_style=ws, edge_style=es,
        )
        if op_i < 255:
            fg_a = fg.getchannel("A").point(lambda v: int(v * op_i / 255))
            fg.putalpha(fg_a)
        comp = base.convert("RGBA")
        comp.alpha_composite(fg, (0, 0))

    buf = io.BytesIO()
    comp.convert("RGB").save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/api/app/open")
async def open_app_endpoint() -> dict[str, Any]:
    _open_full_app_window()
    return {"ok": True}


@app.post("/api/quit")
async def quit_app() -> dict[str, Any]:
    _overlay.board_hide()
    _overlay.hide_cursor()
    _video_buf.stop()
    _audio.stop_all()
    _voice.stop()
    _hotkey.stop()

    async def _bye() -> None:
        await asyncio.sleep(0.08)
        os._exit(0)

    asyncio.create_task(_bye())
    return {"ok": True}


# ── Desktop Agent & Persistent Tasks Endpoints ─────────────────────────────

@app.get("/api/screenshot")
async def get_screenshot() -> dict[str, Any]:
    if not _agent.has_screen_access():
        return JSONResponse(
            status_code=403,
            content={"error": "Screen access is paused. Click Allow Screen to preview your desktop."},
        )
    all_screens = str(_config.screen_capture_mode or "primary").lower() == "all"
    jpg, size = await asyncio.to_thread(
        capture_screen_jpeg, min(960, _config.screenshot_max_width), 70, all_screens
    )
    return {
        "image": f"data:image/jpeg;base64,{base64.b64encode(jpg).decode('ascii')}",
        "width": size[0],
        "height": size[1],
    }


@app.post("/api/run")
async def run_goal(body: RunRequest) -> dict[str, Any]:
    goal = body.goal.strip()
    if not goal:
        raise HTTPException(status_code=400, detail="Goal cannot be empty.")
    try:
        tid = await _agent.start(goal, body.mode)
        return {"ok": True, "status": _agent.status, "task_id": tid}
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/api/steer")
async def steer_goal(body: SteerRequest) -> dict[str, Any]:
    text = body.instruction.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Instruction cannot be empty.")
    return await _agent.steer(text)


@app.post("/api/stop")
async def stop_agent() -> dict[str, Any]:
    await _agent.stop()
    return {"ok": True, "status": _agent.status}


@app.post("/api/pause")
async def pause_agent() -> dict[str, Any]:
    paused = _agent.toggle_pause()
    await _agent.emit({"type": "status", "status": _agent.status})
    return {"ok": True, "paused": paused, "status": _agent.status}


@app.post("/api/approve")
async def approve_action(body: ApprovalRequest) -> dict[str, Any]:
    _agent.resolve_approval(body.approved)
    return {"ok": True, "approved": body.approved}


@app.get("/api/skills")
async def list_skills():
    from .skills import SkillRegistry
    return SkillRegistry().list_skills()


@app.get("/api/tasks")
async def list_tasks(limit: int = 30) -> dict[str, Any]:
    return {"tasks": _tasks.list_tasks(limit=min(100, max(1, limit)))}


@app.get("/api/tasks/{task_id}")
async def get_task(task_id: str) -> dict[str, Any]:
    item = _tasks.get_task(task_id)
    if not item:
        raise HTTPException(status_code=404, detail="Task not found.")
    return item


@app.post("/api/tasks/{task_id}/resume")
async def resume_task(task_id: str) -> dict[str, Any]:
    item = _tasks.get_task(task_id)
    if not item:
        raise HTTPException(status_code=404, detail="Task not found.")
    try:
        tid = await _agent.start(item["goal"], item["mode"], resume_task_id=task_id)
        return {"ok": True, "status": _agent.status, "task_id": tid}
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.delete("/api/tasks/{task_id}")
async def delete_task(task_id: str) -> dict[str, Any]:
    ok = _tasks.delete_task(task_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Task not found.")
    return {"ok": True}


@app.post("/api/overlay/clear")
async def clear_overlay() -> dict[str, Any]:
    _overlay.clear_all()
    return {"ok": True}


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()

    async def send_event(event: dict[str, Any]) -> None:
        await ws.send_json(event)

    _agent.add_listener(send_event)
    try:
        await ws.send_json(
            {
                "type": "hello",
                "status": _agent.status,
                "config": _public_snapshot(),
                "screen": {"width": get_screen_size()[0], "height": get_screen_size()[1]},
                "tasks": _tasks.list_tasks(limit=20),
            }
        )
        while True:
            raw_msg = await ws.receive_text()
            if raw_msg == "ping":
                await ws.send_json({"type": "pong"})
                continue
            try:
                pkt = json.loads(raw_msg)
            except Exception:
                continue
            ptype = pkt.get("type")
            if ptype == "voice_stop":
                _voice.stop()
            elif ptype == "live_audio" and _live.is_active:
                await _live.send_audio_pcm(str(pkt.get("data") or ""), int(pkt.get("rate") or 16000))
            elif ptype == "live_text" and _live.is_active:
                await _live.send_text(str(pkt.get("text") or ""))
            elif ptype == "live_frame_tick" and _live.is_active:
                if _config.live_share_screen and _agent.has_screen_access():
                    frame = _video_buf.fresh(max_age=1.25)
                    if frame:
                        await _live.send_video_jpeg(frame.jpg)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        _agent.remove_listener(send_event)
