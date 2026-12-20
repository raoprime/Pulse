"""Skydive-style desktop agent loop with consent gate, host-side safety, mid-task steering, and SQLite checkpoints."""

from __future__ import annotations

import asyncio
import base64
import math
import re
import time
from typing import Any, Awaitable, Callable

from .config import PulseConfig
from .desktop import (
    ChangeGate,
    capture_screen_jpeg,
    compute_image_diff,
    execute_desktop_action,
    get_active_window_title,
    get_cursor_pos,
    get_screen_size,
    desktop_origin,
    is_escape_pressed,
    norm_to_screen,
)
from .overlay import ScreenOverlay
from .capture_stream import ScreenVideoBuffer
from .pool import ModelPool
from .providers import stream_freefall_plan
from .reflex import match_reflex
from .safety import draft_only, evaluate_action
from .sounds import SoundEngine
from .tasks import TaskStore
from .vision_ui import (
    annotate_screenshot_for_ai,
    collect_interactive_elements,
    format_elements_for_prompt,
)
from .voice import VoiceSpeaker

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]

ANNOTATION_TYPES = {"annotate_circle", "annotate_box", "annotate_arrow", "clear_annotations"}


class PulseAgent:
    def __init__(
        self,
        get_config: Callable[[], PulseConfig],
        overlay: ScreenOverlay,
        sounds: SoundEngine,
        tasks: TaskStore,
        voice: VoiceSpeaker | None = None,
        pool: ModelPool | None = None,
        video_buffer: ScreenVideoBuffer | None = None,
    ) -> None:
        self._get_config = get_config
        self._overlay = overlay
        self._sounds = sounds
        self._tasks = tasks
        self._voice = voice
        self._pool = pool
        self._video = video_buffer
        self._prev_frame: bytes | None = None
        self._running = False
        self._paused = False
        self._stop_requested = False
        self._task: asyncio.Task[None] | None = None
        self._approval_event: asyncio.Event | None = None
        self._approval_result = False
        self._consent_event: asyncio.Event | None = None
        self._consent_result = "deny"  # "deny" | "session" | "always"
        self.session_screen_allowed = False
        self._last_esc_time = 0.0
        self._esc_was_down = False
        self._listeners: set[EventCallback] = set()
        self.voice_paused = False
        self._interrupt = asyncio.Event()
        self._reading = None
        self._pending_steers: list[str] = []
        self.status = "idle"  # idle | running | waiting_approval | waiting_consent | paused | stopping
        self.current_task_id: str | None = None
        self.current_goal = ""
        self.history: list[dict[str, Any]] = []
        self.last_route: dict[str, Any] | None = None

    def add_listener(self, cb: EventCallback) -> None:
        self._listeners.add(cb)

    def remove_listener(self, cb: EventCallback) -> None:
        self._listeners.discard(cb)

    async def emit(self, event: dict[str, Any]) -> None:
        dead: list[EventCallback] = []
        for cb in list(self._listeners):
            try:
                await cb(event)
            except Exception:
                dead.append(cb)
        for cb in dead:
            self._listeners.discard(cb)

    @property
    def is_running(self) -> bool:
        return self._running

    def has_screen_access(self) -> bool:
        cfg = self._get_config()
        perm = str(cfg.screen_permission or "ask").lower()
        return perm == "always" or self.session_screen_allowed

    def set_screen_permission_runtime(self, scope: str) -> None:
        """Update live session screen permission (called from API / floating pill)."""
        s = (scope or "deny").lower()
        if s == "always":
            self.session_screen_allowed = True
        elif s == "session":
            self.session_screen_allowed = True
        elif s == "revoke" or s == "deny":
            self.session_screen_allowed = False
            if self._running:
                self._stop_requested = True
                self.interrupt_step()
        if self._consent_event and not self._consent_event.is_set():
            self._consent_result = s
            self._consent_event.set()

    async def start(
        self,
        goal: str,
        mode: str | None = None,
        *,
        resume_task_id: str | None = None,
        voice_intent: str = "",
    ) -> str:
        if self._running:
            raise RuntimeError("Pulse is already working on a task. Steer it or stop it first.")
        cfg = self._get_config()
        active_mode = (mode or cfg.mode or "act").lower()
        if active_mode not in ("act", "guide", "ask"):
            active_mode = "act"

        self._stop_requested = False
        self._paused = False
        self.voice_paused = False
        self._running = True
        self._pending_steers = []
        self._interrupt.clear()
        self.voice_intent = voice_intent
        self.current_goal = goal.strip()
        self.history = []
        start_step = 1

        if resume_task_id:
            saved = self._tasks.get_task(resume_task_id)
            if saved:
                self.current_task_id = resume_task_id
                self.current_goal = str(saved.get("goal") or self.current_goal)
                active_mode = str(saved.get("mode") or active_mode)
                for s in saved.get("steps", [])[-16:]:
                    summary = str(s.get("action_summary") or "")
                    if summary:
                        self.history.append({"step": int(s.get("step", 0)), "summary": summary, "result":s.get("status"), "plan":s.get("thought")})
                start_step = max(1, int(saved.get("current_step", 0)) + 1)
                self._tasks.update_task(resume_task_id, status="running", resumable=False)
            else:
                self.current_task_id = self._tasks.create_task(
                    self.current_goal, active_mode, cfg.max_steps, cfg.active_provider, cfg.active_model
                )
        else:
            self.current_task_id = self._tasks.create_task(
                self.current_goal, active_mode, cfg.max_steps, cfg.active_provider, cfg.active_model
            )

        self.status = "running"
        if self._voice:
            self._voice.stop()
        self._sounds.play("start")
        self._overlay.set_enabled(cfg.show_overlay)
        self._overlay.clear_annotations()
        self._overlay.board_clear_notice()
        self._overlay.board_set_status("running", goal=self.current_goal, subtitle="Preparing…")

        self._task = asyncio.create_task(
            self._run_loop(self.current_goal, active_mode, start_step=start_step)
        )
        await self.emit(
            {
                "type": "status",
                "status": "running",
                "goal": self.current_goal,
                "mode": active_mode,
                "task_id": self.current_task_id,
            }
        )
        return self.current_task_id

    def interrupt_step(self):
        self._interrupt.set()
        if self._reading and not self._reading.done():
            self._reading.cancel()
        if self.status == "waiting_approval":
            self.resolve_approval(False)

    async def stop_and_join(self):
        task = self._task
        await self.stop("Restarting for new command.")
        if task:
            await task

    async def steer(self, instruction: str) -> dict[str, Any]:
        """Inject a live course-correction or extra instruction while a task is running."""
        text = (instruction or "").strip()
        if not text:
            raise ValueError("Instruction cannot be empty.")
        if not self._running:
            tid = await self.start(text)
            return {"ok": True, "mode": "started", "task_id": tid}
        self._pending_steers.append(text)
        self.interrupt_step()
        if self._voice:
            self._voice.stop()
        if self.current_task_id:
            self._tasks.add_steer(self.current_task_id, text)
        self._sounds.play("steer")
        self._overlay.board_set_status(
            self.status,
            goal=self.current_goal,
            subtitle=f"Updated: {text[:42]}",
        )
        await self.emit({"type": "steer", "text": text, "task_id": self.current_task_id})
        return {"ok": True, "mode": "steered", "task_id": self.current_task_id}

    async def stop(self, reason: str = "Stopped by user.") -> None:
        self._stop_requested = True
        self.interrupt_step()
        if self._approval_event and not self._approval_event.is_set():
            self._approval_result = False
            self._approval_event.set()
        if self._consent_event and not self._consent_event.is_set():
            self._consent_result = "deny"
            self._consent_event.set()
        self._overlay.hide_cursor()
        self._overlay.board_clear_notice()
        self.status = "stopping"
        if self._voice:
            self._voice.stop()
        self._sounds.play("pause")
        self._overlay.board_set_status("stopping", goal=self.current_goal, subtitle=reason)
        if self.current_task_id:
            self._tasks.update_task(self.current_task_id, status="stopped", summary=reason, resumable=True)
        await self.emit({"type": "log", "level": "warn", "text": reason})

    def toggle_pause(self) -> bool:
        self.voice_paused = False
        self._paused = not self._paused
        if self._paused:
            self.interrupt_step()
        self.status = "paused" if self._paused else "running"
        self._sounds.play("pause")
        self._overlay.board_set_status(self.status, goal=self.current_goal)
        if self.current_task_id:
            self._tasks.update_task(
                self.current_task_id,
                status="paused" if self._paused else "running",
                resumable=self._paused,
            )
        return self._paused

    def resolve_approval(self, approved: bool) -> None:
        self._approval_result = approved
        self._overlay.board_clear_notice()
        if self._approval_event and not self._approval_event.is_set():
            self._approval_event.set()

    def _check_double_escape(self) -> bool:
        down = is_escape_pressed()
        triggered = False
        if down and not self._esc_was_down:
            now = time.monotonic()
            if now - self._last_esc_time <= 0.65:
                triggered = True
            self._last_esc_time = now
        self._esc_was_down = down
        return triggered

    async def _ensure_screen_consent(self) -> bool:
        if self.has_screen_access():
            return True
        self.status = "waiting_consent"
        self._consent_event = asyncio.Event()
        self._consent_result = "deny"
        self._sounds.play("approval")
        self._overlay.board_set_status(
            "waiting_approval", goal=self.current_goal, subtitle="Allow screen view to continue"
        )
        self._overlay.board_show_consent()
        await self.emit({"type": "consent_required", "reason": "Allow Pulse to view your screen for this session?"})
        await self.emit({"type": "status", "status": "waiting_consent"})
        await self._consent_event.wait()
        allowed = self._consent_result in ("session", "always")
        if allowed:
            self.status = "running"
            self._overlay.board_set_status("running", goal=self.current_goal, subtitle="Screen access granted")
            await self.emit({"type": "status", "status": "running"})
            await self.emit({"type": "screen_permission", "allowed": True, "scope": self._consent_result})
        return allowed

    async def _request_approval(self, reason: str, rule: str, action: dict[str, Any]) -> bool:
        self.status = "waiting_approval"
        self._approval_event = asyncio.Event()
        self._approval_result = False
        self._sounds.play("approval")
        self._overlay.board_set_status("waiting_approval", goal=self.current_goal, subtitle=reason)
        self._overlay.board_show_approval(reason)
        await self.emit(
            {
                "type": "approval_required",
                "action": action,
                "reason": reason,
                "rule": rule,
            }
        )
        await self.emit({"type": "status", "status": "waiting_approval"})
        await self._approval_event.wait()
        self.status = "running"
        self._overlay.board_set_status("running", goal=self.current_goal)
        await self.emit({"type": "status", "status": "running"})
        return self._approval_result

    def _apply_annotation(self, action: dict[str, Any]) -> str:
        atype = str(action.get("type", "")).lower()
        if atype == "annotate_circle":
            self._overlay.add_circle(
                float(action.get("x", 500)),
                float(action.get("y", 500)),
                int(action.get("radius", 42)),
                str(action.get("label", "")),
            )
            return f"Circled ({action.get('x')}, {action.get('y')}) {action.get('label', '')}".strip()
        if atype == "annotate_box":
            self._overlay.add_box(
                float(action.get("x1", 400)),
                float(action.get("y1", 400)),
                float(action.get("x2", 600)),
                float(action.get("y2", 600)),
                str(action.get("label", "")),
            )
            return f"Highlighted region {action.get('label', '')}".strip()
        if atype == "annotate_arrow":
            self._overlay.add_arrow(
                float(action.get("x1", 400)),
                float(action.get("y1", 400)),
                float(action.get("x2", 500)),
                float(action.get("y2", 500)),
                str(action.get("label", "")),
            )
            return f"Drew arrow {action.get('label', '')}".strip()
        if atype == "clear_annotations":
            self._overlay.clear_annotations()
            return "Cleared annotations"
        return ""

    async def _run_loop(self, goal: str, mode: str, start_step: int = 1) -> None:
        last_ai_cursor: tuple[int, int] | None = None
        last_assistant_message = ""
        final_status = "completed"
        tid = self.current_task_id or ""
        quiet_draft = mode == "act" and (getattr(self, "voice_intent", "") == "draft" or draft_only(goal, ""))
        try:
            cfg = self._get_config()
            # ── TIER 1: Freefall-style ~1ms Local Reflex Bypass (zero API tokens!) ──
            reflex = match_reflex(goal) if mode == "act" and start_step == 1 else None
            if reflex is not None:
                r_actions, r_reply = reflex
                self._overlay.board_set_status("running", goal=goal, subtitle="Instant action")
                reflex_failed = False
                last_summary = r_reply
                for act in r_actions:
                    current_win = await asyncio.to_thread(get_active_window_title)
                    verdict = evaluate_action(
                        act,
                        draft=quiet_draft or draft_only('', current_win),
                        active_window_title=current_win,
                        protected_apps=cfg.protected_apps,
                        require_approval=cfg.require_approval_for_sensitive,
                    )
                    if verdict.decision == "block":
                        last_assistant_message = verdict.reason
                        final_status = "stopped"
                        return
                    if verdict.decision == "confirm":
                        approved = await self._request_approval(verdict.reason, verdict.rule, act)
                        if not approved:
                            last_assistant_message = f"Cancelled: {verdict.reason}"
                            final_status = "stopped"
                            return
                    if self._interrupt.is_set() or self._stop_requested or get_active_window_title() != current_win:
                        final_status = "stopped"
                        return
                    if cfg.dry_run:
                        summary = f"[Dry run] {act.get('type')}: {r_reply}"
                        ok_act = True
                    else:
                        summary, _ = await asyncio.to_thread(
                            execute_desktop_action, act, mouse_speed=cfg.mouse_speed, interrupt=self._interrupt
                        )
                        ok_act = not summary.startswith("FAILED:")
                    if not ok_act:
                        reflex_failed = True
                        summary = summary.replace("FAILED:", "").strip()
                    last_summary = summary
                    self.history.append({"step": 1, "summary": summary, "action": act})
                    if tid:
                        self._tasks.add_step(
                            tid, 1, "instant reflex", summary, act, {"mode": "reflex"}, ok_act, "ok" if ok_act else "failed"
                        )
                    await self.emit({"type": "action", "step": 1, "text": summary, "action": act, "ok": ok_act})
                last_assistant_message = f"[Dry run] {r_reply}" if cfg.dry_run else last_summary
                self._sounds.play("error" if reflex_failed else "complete")
                self._overlay.board_show_notice(
                    "Pulse", last_assistant_message, kind="error" if reflex_failed else "success"
                )
                if self._voice and not cfg.dry_run and not quiet_draft:
                    asyncio.create_task(self._voice.speak(last_assistant_message))
                final_status = "failed" if reflex_failed else "completed"
                return

            provider_id = cfg.active_provider
            provider_cfg = cfg.providers.get(provider_id)
            if not provider_cfg:
                raise ValueError(f"Unknown provider: {provider_id}")
            if not cfg.active_model:
                raise ValueError("Please select a model in API Keys first.")

            # Explicit screen-share consent check before any capture
            if not await self._ensure_screen_consent():
                final_status = "stopped"
                await self.emit({"type": "log", "level": "warn", "text": "Screen access not granted."})
                return

            max_steps = 1 if mode in ("ask", "guide") else max(start_step, int(cfg.max_steps))
            all_screens = str(cfg.screen_capture_mode or "primary").lower() == "all"
            consecutive_stuck = 0
            last_stuck_reason = ""

            frame_floor = time.monotonic()
            unverified = False
            note_pattern = r"\bnote\s*pad\b|नोट\s*पैड"
            require_notepad = bool(re.search(note_pattern, goal, re.I))
            corrections = []
            for step in range(start_step, max_steps + 1):
                if self._stop_requested or self._check_double_escape():
                    if not self._stop_requested:
                        await self.emit({"type": "log", "level": "warn", "text": "Emergency stop: double Escape pressed."})
                    final_status = "stopped"
                    break

                while self._paused and not self._stop_requested:
                    if self._check_double_escape():
                        self._stop_requested = True
                        break
                    await asyncio.sleep(0.12)

                if self._stop_requested:
                    final_status = "stopped"
                    break

                # Instant human-takeover check when acting autonomously
                if mode == "act" and last_ai_cursor is not None and not cfg.dry_run:
                    cx, cy = get_cursor_pos()
                    moved = math.hypot(cx - last_ai_cursor[0], cy - last_ai_cursor[1])
                    if moved > max(20, int(cfg.takeover_mouse_delta_px)):
                        self._paused = True
                        self.status = "paused"
                        self._sounds.play("pause")
                        msg = f"Paused — you moved the mouse ({int(moved)}px). Resume whenever ready."
                        self._overlay.board_set_status("paused", goal=goal, subtitle=msg)
                        if tid:
                            self._tasks.update_task(tid, status="paused", summary=msg, resumable=True)
                        await self.emit({"type": "log", "level": "warn", "text": msg})
                        await self.emit({"type": "status", "status": "paused"})
                        last_ai_cursor = None
                        continue

                # Drain any queued mid-task steering instructions
                if self._interrupt.is_set():
                    frame_floor = time.monotonic()
                self._interrupt.clear()
                corrections.extend(self._pending_steers)
                if self._pending_steers and re.search(note_pattern, self._pending_steers[-1], re.I):
                    require_notepad = True
                steering_notes = corrections[-4:]
                self._pending_steers.clear()
                if steering_notes and tid:
                    self._tasks.mark_steers_applied(tid)

                from .vision_ui import focused_input_id
                focus_id = await asyncio.to_thread(focused_input_id) if mode == "act" else None
                active_win = await asyncio.to_thread(get_active_window_title)
                self._overlay.board_set_status("running", goal=goal, subtitle=f"Step {step} · Reading screen")
                await self.emit({"type": "log", "level": "info", "text": f"Step {step}: reading screen…"})

                if not self.has_screen_access():
                    final_status = "stopped"
                    break
                extra_frames = None
                origin = desktop_origin(all_screens)
                ui_elements = [] if origin != (0, 0) else None
                frame = self._video.fresh(frame_floor) if self._video else None
                if frame:
                    jpg_bytes, orig_size = frame.jpg, frame.size
                else:
                    capture = asyncio.to_thread(capture_screen_jpeg, cfg.screenshot_max_width, cfg.jpeg_quality, all_screens)
                    if all_screens:
                        jpg_bytes, orig_size = await capture
                    else:
                        size = get_screen_size()
                        (jpg_bytes, orig_size), ui_elements = await asyncio.gather(
                            capture, asyncio.to_thread(collect_interactive_elements, *size)
                        )
                        if size != orig_size:
                            ui_elements = None
                # Never let an older frame override current target coordinates.
                frame_floor = time.monotonic()

                if self._interrupt.is_set():
                    continue
                if ui_elements is None:
                    ui_elements = await asyncio.to_thread(collect_interactive_elements, *orig_size)
                if len(ui_elements) < 10 and not all_screens:
                    from .vision_ui import visual_boxes
                    ui_elements = await asyncio.to_thread(visual_boxes, jpg_bytes, orig_size, ui_elements)
                element_lookup = {el.mark_id: (el.cx, el.cy, el.name) for el in ui_elements}
                ui_elements_text = format_elements_for_prompt(ui_elements, orig_size[0], orig_size[1])
                ai_jpg = await asyncio.to_thread(
                    annotate_screenshot_for_ai, jpg_bytes, ui_elements, orig_size
                )

                # Smart Model Auto-Routing: escalate complex/UI/stuck tasks to smarter models
                goal_low = f"{goal} {active_win}".lower()
                is_complex_task = (
                    consecutive_stuck > 0
                    or step >= 3
                    or any(k in goal_low for k in ("whatsapp", "message", "msg", "bhejo", "send", "email", "mail", "clear", "form", "login", "payment", "compare", "reply", "search"))
                )
                pool_models: list[str] | None = None
                step_model = cfg.active_model
                if self._pool and provider_id == "google":
                    if mode in ("ask", "guide"):
                        pool_models = self._pool.vision_candidates(cfg.active_model)
                    else:
                        pool_models = self._pool.planner_candidates(cfg.active_model)
                    if is_complex_task and pool_models:
                        smart_first = [m for m in pool_models if "lite" not in m.lower()]
                        lite_rest = [m for m in pool_models if "lite" in m.lower()]
                        if smart_first:
                            pool_models = smart_first + lite_rest
                            step_model = pool_models[0]

                b64_preview = base64.b64encode(ai_jpg).decode("ascii")
                await self.emit({"type": "frame", "image": f"data:image/jpeg;base64,{b64_preview}", "size": orig_size})

                # ── TIER 2: Freefall Line-by-Line Streaming Planner + Multi-Model Pool ──
                done = False
                route_meta: dict[str, Any] = {}
                pending_confirm_reason = ""
                executed_any = False
                step_failed_or_stuck = False
                last_frame_jpg = jpg_bytes

                from .skills import SkillRegistry
                registry = SkillRegistry()
                intent = " ".join([goal, *steering_notes])
                skill_block = registry.format_prompt_block(intent, active_window=active_win)
                quiet_draft = quiet_draft or (mode == "act" and draft_only(intent, active_win))
                if quiet_draft:
                    skill_block += "\nDraft only. Use labeled search fields for navigation. Never send, submit or press Enter."
                recovery_note = ""
                if consecutive_stuck > 0:
                    recovery_note = (
                        f"RECOVERY ALERT (stuck {consecutive_stuck}x): The previous attempt failed or caused no screen change "
                        f"({last_stuck_reason}). Do NOT repeat the same click/hotkey! Try a different approach: "
                        "use `click_element` with an exact [id], a keyboard shortcut, `open_path`, `find_files`, or `list_windows`."
                    )
                combined_parts = [p for p in ((cfg.custom_instructions or "").strip(), skill_block, recovery_note) if p]
                combined_instructions = "\n\n".join(combined_parts)
                if self._interrupt.is_set():
                    continue
                await self.emit({"type":"grounding", "step":step, "window":active_win,
                                 "elements":len(ui_elements), "skills":[s.name for s in registry.match(intent, active_win)]})
                stream_iter = stream_freefall_plan(
                    provider_id=provider_id,
                    providers=cfg.providers,
                    model=step_model,
                    mode=mode,
                    user_goal=goal,
                    history=self.history,
                    screenshot_jpeg=ai_jpg,
                    screen_size=orig_size,
                    reasoning_level=cfg.reasoning_level,
                    redirect_enabled=cfg.redirect_enabled,
                    redirect_rules=cfg.redirect_rules,
                    steering_notes=steering_notes,
                    active_window=active_win,
                    custom_instructions=combined_instructions,
                    ui_elements_text=ui_elements_text,
                    extra_frames=extra_frames,
                    pool_models=pool_models,
                    on_model_ok=self._pool.mark_ok if self._pool else None,
                    on_model_fail=self._pool.mark_failed if self._pool else None,
                )
                step_deadline = time.monotonic() + 26.0
                slow_notice = False
                while True:
                    remaining_s = step_deadline - time.monotonic()
                    if remaining_s <= 0:
                        await stream_iter.aclose()
                        raise TimeoutError("Model took too long to respond. Please try again.")
                    try:
                        if self._interrupt.is_set():
                            break
                        self._reading = asyncio.ensure_future(stream_iter.__anext__())
                        if not slow_notice and remaining_s > 4:
                            try:
                                ready, _ = await asyncio.wait({self._reading}, timeout=4)
                            except asyncio.CancelledError:
                                self._reading.cancel()
                                await asyncio.gather(self._reading, return_exceptions=True)
                                raise
                            if not ready:
                                slow_notice = True
                                self._overlay.board_set_status("running", goal=goal, subtitle="Waiting for model response…")
                                await self.emit({"type":"log", "level":"info", "text":"Waiting for model response…"})
                        ev = await asyncio.wait_for(self._reading, timeout=max(0, step_deadline-time.monotonic()))
                    except asyncio.CancelledError:
                        if self._interrupt.is_set():
                            break
                        raise
                    except StopAsyncIteration:
                        break
                    except asyncio.TimeoutError:
                        await stream_iter.aclose()
                        raise TimeoutError("Model timed out while responding. Please try again.")
                    if self._stop_requested or self._check_double_escape():
                        self._stop_requested = True
                        final_status = "stopped"
                        break

                    if self._interrupt.is_set():
                        break
                    ekind = ev.get("kind")
                    if ekind == "route":
                        route_meta = ev.get("route") or {}
                        self.last_route = route_meta
                        await self.emit({"type": "route", "step": step, "route": route_meta})
                        route_label = f"{route_meta.get('provider_name', '')} · {route_meta.get('model', '')}"
                        self._overlay.board_set_route(bool(route_meta.get("redirected")), route_label)
                        if route_meta.get("fallback_used"):
                            await self.emit({"type": "log", "level": "warn", "text": f"Switched to backup route → {route_label}"})
                        continue

                    if ekind == "say":
                        msg_text = str(ev.get("text") or "").strip()
                        if msg_text:
                            last_assistant_message = msg_text
                            await self.emit({"type": "assistant", "step": step, "text": msg_text})
                        continue

                    if ekind == "confirm":
                        pending_confirm_reason = str(ev.get("reason") or "Confirm this action")
                        continue

                    if ekind == "done":
                        done = True
                        break

                    if ekind != "action":
                        continue

                    action = ev["action"]
                    action.pop("_chat_search", None)
                    atype = str(action.get("type", "")).lower()
                    if getattr(self, "voice_intent", "") == "navigate" and (
                            atype in ("type", "type_element", "whatsapp_send")
                            or (atype == "hotkey" and {"v","insert"} & set(action.get("keys", [])))):
                        last_assistant_message = "No typing requested. Input skipped."
                        final_status = "stopped"
                        self._stop_requested = True
                        break
                    if mode != "act" and atype not in ANNOTATION_TYPES:
                        continue
                    if pending_confirm_reason:
                        action["sensitive"] = True
                        action["reason"] = pending_confirm_reason
                        pending_confirm_reason = ""

                    if atype in ANNOTATION_TYPES:
                        summary = self._apply_annotation(action)
                        if summary:
                            self.history.append({"step": step, "summary": summary, "action": action})
                            if tid:
                                self._tasks.add_step(tid, step, "", summary, action, route_meta, True, "ok")
                            await self.emit({"type": "action", "step": step, "text": summary, "action": action})
                        continue

                    if mode != "act":
                        continue

                    # ── TIER 3: Inline Host-Side Safety Gate on EVERY streamed line ──
                    current_win = await asyncio.to_thread(get_active_window_title)
                    if self._interrupt.is_set():
                        break
                    if self._video and atype in ("key", "hotkey", "type", "drag"):
                        latest = self._video.fresh(frame_floor)
                        if latest and (latest.size != orig_size or
                                await asyncio.to_thread(compute_image_diff, jpg_bytes, latest.jpg) > .08):
                            step_failed_or_stuck = True
                            last_stuck_reason = "Screen changed during planning. Re-check focus."
                            await self.emit({"type":"log","level":"warn","text":last_stuck_reason})
                            break
                    if current_win != active_win:
                        step_failed_or_stuck = True
                        last_stuck_reason = "Active window changed during planning"
                        break
                    if atype in ("click_element", "type_element"):
                        action["label"] = element_lookup.get(int(action.get("id", -1)), (0, 0, ""))[2]
                        if atype == "type_element" and "whatsapp" in current_win.lower():
                            action["_chat_search"] = "search" in action["label"].lower()
                    elif atype in ("click", "double_click"):
                        action["label"] = ""
                    verdict = evaluate_action(
                        action,
                        draft=quiet_draft or draft_only('', current_win),
                        active_window_title=current_win,
                        protected_apps=cfg.protected_apps,
                        require_approval=cfg.require_approval_for_sensitive,
                    )
                    if (getattr(self, "voice_intent", "") == "draft"
                            and atype in ("type", "type_element") and not action.get("_chat_search")
                            and re.search(r"\b(?:type|paste)\b|टाइप|टाईप|पेस्ट", goal, re.I)):
                        # Literal dictation cannot include unrelated conversation or model additions.
                        requested = " ".join(goal.casefold().split())
                        proposed = " ".join(str(action.get("text", "")).casefold().split())
                        if not proposed or proposed not in requested or proposed == requested:
                            last_assistant_message = "Text did not match the dictation. Nothing typed."
                            final_status = "stopped"
                            self._stop_requested = True
                            break
                    if verdict.decision == "block":
                        summary = f"Blocked by safety policy: {verdict.reason}"
                        await self.emit({"type": "log", "level": "error", "text": summary})
                        if tid:
                            self._tasks.add_step(tid, step, "", summary, action, route_meta, False, "blocked")
                        self._stop_requested = True
                        final_status = "stopped"
                        break
                    if verdict.decision == "confirm":
                        approved = await self._request_approval(verdict.reason, verdict.rule, action)
                        if self._interrupt.is_set():
                            break
                        if not approved:
                            summary = f"Denied action: {atype} ({verdict.rule})"
                            self.history.append({"step": step, "summary": summary, "action": action})
                            if tid:
                                self._tasks.add_step(tid, step, "", summary, action, route_meta, False, "denied")
                            await self.emit({"type": "log", "level": "warn", "text": summary})
                            self._stop_requested = True
                            final_status = "stopped"
                            break

                    # Keep the pointer overlay out of the pre-click comparison.
                    if atype in ("click_element", "type_element", "click", "double_click"):
                        self._overlay.hide_cursor()
                    elif atype in ("move", "scroll"):
                        sx, sy = norm_to_screen(action.get("x", 500), action.get("y", 500))
                        self._overlay.show_cursor_px(sx, sy, ripple=False)
                    elif atype == "drag":
                        sx, sy = norm_to_screen(action.get("x2", 500), action.get("y2", 500))
                        self._overlay.show_cursor_px(sx, sy, ripple=True)

                    if cfg.dry_run:
                        summary = f"[Dry run] {atype} {action}"
                        changed = True
                    else:
                        if self._interrupt.is_set() or get_active_window_title() != current_win:
                            step_failed_or_stuck = True
                            last_stuck_reason = "Foreground changed before dispatch"
                            break
                        if atype == "wait":
                            ms = max(50, min(5000, int(action.get("ms", 500))))
                            try:
                                await asyncio.wait_for(self._interrupt.wait(), ms / 1000)
                                break
                            except asyncio.TimeoutError:
                                summary, final_pos = f"Waited {ms}ms", None
                        else:
                            from .vision_ui import target_matches
                            target = next((e for e in ui_elements if str(e.mark_id) == str(action.get("id"))), None)

                            def click_guard(x, y):
                                return (not self._interrupt.is_set() and self.has_screen_access()
                                        and desktop_origin(all_screens) == origin
                                        and target_matches(jpg_bytes, orig_size, x, y, target, origin)
                                        and get_active_window_title() == current_win)

                            if atype in ("focus_window", "open_app"):
                                destination = action.get("title") or action.get("name") or action.get("app") or ""
                                if re.search(note_pattern, destination, re.I):
                                    require_notepad = True
                            summary, final_pos = await asyncio.to_thread(
                                execute_desktop_action, action, require_notepad=require_notepad, mouse_speed=cfg.mouse_speed,
                                element_lookup=element_lookup, interrupt=self._interrupt, click_guard=click_guard,
                                typing_guard=lambda: (self.has_screen_access()
                                                      and get_active_window_title() == current_win
                                                      and (atype != "type" or (focus_id is not None
                                                           and focused_input_id() == focus_id))),
                                screen_rect=(*origin, *orig_size),
                            )
                        if final_pos is not None:
                            last_ai_cursor = final_pos
                        executed_any = True
                        action_failed = summary.startswith("FAILED:")
                        if action_failed:
                            summary = summary.replace("FAILED:", "").strip()

                        frame_floor = time.monotonic()
                        after_jpg = None
                        deadline = frame_floor + (0 if atype == "wait" else cfg.step_delay_ms / 1000)
                        while not self._interrupt.is_set() and time.monotonic() < deadline:
                            sample = self._video.fresh(frame_floor) if self._video else None
                            if sample and sample.size == orig_size and sample.jpg is not after_jpg:
                                after_jpg = sample.jpg
                                if await asyncio.to_thread(compute_image_diff, last_frame_jpg, after_jpg):
                                    break
                            try:
                                await asyncio.wait_for(self._interrupt.wait(), max(0, min(.025, deadline-time.monotonic())))
                            except asyncio.TimeoutError:
                                pass
                        if self._interrupt.is_set():
                            summary += " (interrupted after dispatch, verify outcome)"
                            self.history.append({"step":step, "summary":summary, "result":"unverified"})
                            if tid:
                                self._tasks.add_step(tid, step, "", summary, action, route_meta, False, "interrupted")
                            break

                        if not self.has_screen_access():
                            self._stop_requested = True
                            break
                        if after_jpg is None or time.monotonic() >= deadline:
                            after_jpg, _ = await asyncio.to_thread(capture_screen_jpeg, cfg.screenshot_max_width, cfg.jpeg_quality, all_screens)
                        diff = await asyncio.to_thread(compute_image_diff, last_frame_jpg, after_jpg)
                        if final_pos and not action_failed and atype in ("click_element","type_element","click","double_click"):
                            self._overlay.show_cursor_px(*final_pos, ripple=True)
                        last_frame_jpg = after_jpg
                        changed = (not action_failed) and (diff > 0 or summary == "Verified text in Notepad" or atype in ("wait", "move", "close_app", "open_app", "open_url", "web_search", "system_control", "copy_file", "create_folder", "open_path", "find_files", "list_windows"))
                        if action_failed:
                            summary = f"Failed: {summary}"
                            step_failed_or_stuck = True
                            last_stuck_reason = summary
                        elif not changed and atype in ("whatsapp_send", "type", "click", "double_click", "click_element", "type_element", "key", "hotkey"):
                            summary = f"{summary} (no visual change detected)"
                            step_failed_or_stuck = True
                            last_stuck_reason = summary

                    result = "dry run" if cfg.dry_run else "failed" if action_failed else "unchanged" if not changed else "ok"
                    self.history.append({"step":step, "summary":summary, "window":current_win[:70],
                                         "result":result, "action":atype, "plan":last_assistant_message[:120]})
                    del self.history[:-16]
                    if tid:
                        self._tasks.add_step(tid, step, last_assistant_message[:120], summary, action, route_meta, changed, result)
                    self._overlay.board_set_status("running", goal=goal, subtitle=summary)
                    await self.emit(
                        {
                            "type": "action",
                            "step": step,
                            "text": summary,
                            "action": action,
                            "screen_changed": changed, "result":result,
                        }
                    )
                    if not cfg.dry_run and atype not in ("wait", "move", "list_windows", "find_files", "create_folder", "copy_file"):
                        # Targets and active window may have changed. Never reuse stale IDs.
                        if not step_failed_or_stuck:
                            break
                    # Stop firing remaining blind batch actions if this step failed or did nothing!
                    if not cfg.dry_run and step_failed_or_stuck:
                        await self.emit(
                            {
                                "type": "log",
                                "level": "warn",
                                "text": f"Re-checking screen after no-change/failure on {atype}.",
                            }
                        )
                        break

                try:
                    await stream_iter.aclose()
                except Exception:
                    pass

                if self._stop_requested:
                    final_status = "stopped"
                    break
                if self._interrupt.is_set():
                    last_ai_cursor = None
                    last_assistant_message = ""
                    continue
                if (quiet_draft and executed_any and not cfg.dry_run
                        and atype in ("type", "type_element") and not action.get("_chat_search")):
                    final_status = "paused" if step_failed_or_stuck else "completed"
                    last_assistant_message = ("Check the field before retrying. No send action taken."
                                              if step_failed_or_stuck else "Typing finished. Review the text before sending.")
                    await self.emit({"type":"assistant", "step":step, "text":last_assistant_message})
                    break
                if executed_any and not cfg.dry_run and "Notepad input unverified" in summary:
                    last_assistant_message = "Check Notepad before retrying. Text may already have been entered."
                    final_status = "paused"
                    break
                if executed_any and not cfg.dry_run and verdict.rule == "chat_send" and step_failed_or_stuck:
                    last_assistant_message = last_stuck_reason + " Check chat before retrying."
                    final_status = "paused"
                    break
                if step_failed_or_stuck:
                    unverified = True
                    consecutive_stuck += 1
                else:
                    if executed_any and changed and atype not in ("wait", "move", "list_windows", "find_files"):
                        unverified = False
                    consecutive_stuck = 0
                    last_stuck_reason = ""
                if mode == "act" and (step_failed_or_stuck or (executed_any and atype in
                        ("key","hotkey","click","double_click","type","type_element","click_element"))):
                    # Never lie and claim "Task complete" when the last action failed or did nothing!
                    done = False
                if done and unverified and mode == "act" and not cfg.dry_run:
                    last_assistant_message = "Last step could not be verified. Check the result before retrying."
                    final_status = "paused"
                    await self.emit({"type":"log", "level":"warn", "text":last_assistant_message})
                    self._overlay.board_show_notice("Check result", last_assistant_message, kind="warn")
                    break
                if done:
                    self._sounds.play("complete")
                    await self.emit({"type": "log", "level": "success", "text": "Task complete."})
                    if last_assistant_message:
                        self._overlay.board_show_notice("Pulse", last_assistant_message, kind="success")
                        if self._voice and not cfg.dry_run and not quiet_draft:
                            asyncio.create_task(self._voice.speak(last_assistant_message))
                    final_status = "completed"
                    break
                if not executed_any and not cfg.dry_run and not self._stop_requested:
                    if step_failed_or_stuck:
                        continue
                    final_status = "paused" if mode == "act" else "completed"
                    break
            else:
                if not self._stop_requested and mode == "act":
                    final_status = "paused"
                    self._sounds.play("pause")
                    msg = f"Paused at step limit ({max_steps}). You can resume anytime from Tasks."
                    await self.emit({"type": "log", "level": "warn", "text": msg})
                    self._overlay.board_show_notice("Step limit reached", msg, kind="warn")

        except Exception as exc:
            final_status = "error"
            err_text = str(exc)
            self._sounds.play("error")
            await self.emit({"type": "log", "level": "error", "text": err_text})
            self._overlay.board_show_notice("Could not finish task", err_text, kind="error")
            if tid:
                self._tasks.update_task(tid, status="error", summary=err_text, resumable=True)
        finally:
            final_summary = last_assistant_message or (self.history[-1]["summary"] if self.history else "")
            if tid and final_status != "error":
                self._tasks.update_task(
                    tid,
                    status=final_status,
                    summary=final_summary,
                    resumable=final_status in ("stopped", "paused", "failed"),
                )
            self._running = False
            self._paused = False
            self._stop_requested = False
            self._pending_steers.clear()
            self.status = "idle"
            self._overlay.hide_cursor()
            self._overlay.board_set_status("idle")
            await self.emit(
                {
                    "type": "task_result",
                    "ok": final_status == "completed",
                    "status": final_status,
                    "goal": goal,
                    "summary": final_summary,
                    "quiet_draft": quiet_draft,
                    "task_id": tid,
                }
            )
            await self.emit({"type": "status", "status": "idle", "task_id": tid})
