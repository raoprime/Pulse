import asyncio
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image, ImageDraw
from pulse.agent import PulseAgent
from pulse.config import PulseConfig
from pulse.desktop import compute_image_diff, execute_desktop_action
from pulse.providers import parse_dsl_line
from pulse.safety import evaluate_action
from pulse.skills import SkillRegistry
from pulse.vision_ui import visual_boxes


def frame(draw=lambda d: None):
    img = Image.new("RGB", (800, 500), "white")
    draw(ImageDraw.Draw(img))
    data = io.BytesIO()
    img.save(data, "JPEG", quality=80)
    return data.getvalue()


class Checks(unittest.TestCase):
    def test_stream(self):
        import time
        from pulse.capture_stream import ScreenVideoBuffer
        with patch("pulse.capture_stream.mss") as fake:
            sct = fake.mss.return_value.__enter__.return_value
            sct.monitors = [{}, {}]
            sct.grab.return_value = Mock(width=80,height=50,rgb=bytes(80*50*3))
            buf = ScreenVideoBuffer(fps=10)
            buf.start()
            try:
                deadline = time.monotonic()+1
                while buf.frames_captured < 2 and time.monotonic()<deadline:
                    time.sleep(.01)
                self.assertGreaterEqual(buf.frames_captured,2)
                self.assertIsNotNone(buf.fresh())
                self.assertIsNone(buf.fresh(time.monotonic()+1))
            finally:
                buf.stop()
                buf._thread.join(1)
            self.assertIsNone(buf.fresh())

    def test_click_guard(self):
        from pulse.vision_ui import target_matches
        with (patch("pulse.desktop.move_mouse_smooth"),
              patch("pulse.desktop.get_cursor_pos",return_value=(400,250)),
              patch("pulse.desktop._mouse_event") as mouse,
              patch("PIL.ImageGrab.grab") as grab):
            grab.return_value = Image.new("RGB",(176,44),"white")
            guard = lambda x,y: target_matches(frame(),(800,500),x,y)
            self.assertTrue(guard(400,250))
            grab.return_value = Image.new("RGB",(176,44),"black")
            summary,_ = execute_desktop_action({"type":"click_element","id":1},
                element_lookup={1:(400,250,"")},click_guard=guard)
            self.assertTrue(summary.startswith("FAILED"))
            mouse.assert_not_called()

    def test_name_changed(self):
        from pulse.vision_ui import target_matches
        with patch("pulse.vision_ui.auto") as auto:
            control = auto.ControlFromPoint.return_value
            control.GetParentControl.return_value = None
            control.ControlTypeName = "ButtonControl"
            control.IsOffscreen = False
            control.IsEnabled = True
            control.BoundingRectangle = Mock(left=10,right=500,top=10,bottom=400)
            target = Mock(control_type="ButtonControl")
            target.name = "Sam"
            control.Name = "Sam"
            self.assertTrue(target_matches(frame(),(800,500),400,250,target))
            control.Name = "Samir"
            self.assertFalse(target_matches(frame(),(800,500),400,250,target))

    def test_focus_before_paste(self):
        with (patch("pulse.desktop.get_active_window_title", return_value="ChatGPT"),
              patch("pulse.vision_ui.auto") as auto, patch("pulse.desktop.click_at",return_value=True),
              patch("pulse.desktop.type_unicode_text") as paste):
            field = auto.GetFocusedControl.return_value
            field.IsPassword = field.IsOffscreen = False
            field.IsEnabled = field.HasKeyboardFocus = True
            field.ControlTypeName = "EditControl"
            point = auto.ControlFromPoint.return_value
            point.IsPassword = False
            point.GetParentControl.return_value = None
            def run():
                return execute_desktop_action({"type":"type_element","id":1,"text":"test"},
                    element_lookup={1:(400,250,"edit")})[0]
            auto.ControlsAreSame.return_value = False
            self.assertTrue(run().startswith("FAILED"))
            auto.ControlsAreSame.return_value = True
            field.IsPassword = True
            self.assertTrue(run().startswith("FAILED"))
            execute_desktop_action({"type":"type","text":"test"}, typing_guard=lambda:False)
            paste.assert_not_called()
            field.IsPassword = False
            run()
            self.assertEqual(paste.call_args.args[0], "test")

    def test_wrong_editor(self):
        with (patch("pulse.desktop.get_active_window_title") as title,
              patch("pulse.desktop.notepad_state",return_value=None),
              patch("pulse.desktop.type_unicode_text") as type_text,
              patch("pulse.desktop.click_at") as click):
            for title.return_value in ("Pulse", "Other app", "Fake - Notepad"):
                for kind in ("type", "type_element"):
                    result,_ = execute_desktop_action(dict(type=kind,text="test",id=1),
                        require_notepad=True,element_lookup={1:(4,4,"")})
                    self.assertTrue(result.startswith("FAILED"))
            type_text.assert_not_called()
            click.assert_not_called()

    def test_editor_ready(self):
        from pulse.desktop import wait_notepad
        with patch("pulse.desktop.notepad_state",side_effect=[None,None,("editor",)]):
            self.assertTrue(wait_notepad(None))
        with patch("pulse.desktop.notepad_state",return_value=None):
            self.assertFalse(wait_notepad(None,0))

    def test_notepad_outcome(self):
        from pulse.desktop import write_notepad
        before = (1,2,(3,),"one ","old","!")
        after = (1,2,(3,),"one new","","!")
        with (patch("pulse.desktop.user32") as win, patch("pulse.desktop.notepad_state") as state):
            win.GetAsyncKeyState.return_value = 0
            win.SendInput.return_value = 6
            state.side_effect = [before,before,None]
            self.assertTrue(write_notepad("new",None,None).startswith("FAILED"))
            win.SendInput.assert_not_called()
            state.side_effect = [before,before,before,after]
            self.assertEqual(write_notepad("new",None,None),"Verified text in Notepad")
            state.side_effect = [before,before,before,None]
            self.assertIn("unverified",write_notepad("new",None,None))
            self.assertEqual(win.SendInput.call_count,2)

    def test_fast_input(self):
        from pulse.desktop import type_unicode_text
        with patch("pulse.desktop.user32") as win, patch("pulse.desktop.time.sleep") as sleep:
            value = "Hello \u0928\u092e\u0938\u094d\u0924\u0947 \U0001f642"
            win.SendInput.return_value = len(value.encode("utf-16-le"))
            type_unicode_text(value)
            win.SendInput.assert_called_once()
            sleep.assert_not_called()
            with self.assertRaises(RuntimeError):
                type_unicode_text("stop", guard=lambda: False)
            win.SendInput.assert_called_once()

    def test_instance(self):
        import run, uuid
        name = str(uuid.uuid4())
        self.assertTrue(run._claim_instance(name))
        self.assertFalse(run._claim_instance(name))

    def test_idle_capture(self):
        import time
        from pulse.capture_stream import ScreenVideoBuffer
        with patch("pulse.capture_stream.mss") as fake:
            sct = fake.mss.return_value.__enter__.return_value
            sct.monitors = [{}]
            sct.grab.return_value = Mock(width=80,height=50,bgra=bytes(80*50*4))
            mode = "idle"
            buf = ScreenVideoBuffer(activity=lambda: mode)
            buf.start()
            try:
                time.sleep(.25)
                sct.grab.assert_not_called()
                mode = "active"
                time.sleep(1.45)
                self.assertEqual(buf.frames_captured, 2)
                first, second = buf.burst()
                self.assertGreaterEqual(second.ts-first.ts,.99)
            finally:
                buf.stop()
                buf._thread.join(2)

    def test_silent_audio(self):
        import numpy as np
        from pulse.audio_io import NativeAudioEngine
        with patch("pulse.audio_io.sd") as sd:
            engine = NativeAudioEngine()
            engine.start_speaker()
            cb = sd.OutputStream.call_args.kwargs["callback"]
            out = np.ones((1024,1), dtype=np.int16)
            engine._spk_queue.put(np.ones(1024, dtype=np.int16))
            cb(out,1024,None,None)
            self.assertTrue(engine._reference.size)
            for _ in range(14):
                cb(out,1024,None,None)
            self.assertFalse(engine._reference.size)
            self.assertFalse(out.any())
            engine.stop_speaker()

    def test_render(self):
        from pulse.floating import render_notch_rgba
        from pulse.win_text import render_text_rgba
        self.assertTrue(render_text_rgba("नमस्ते Pulse").getbbox())
        for mode in ("live", "idle", "work"):
            self.assertEqual(render_notch_rgba(548, 128, mode=mode).size, (548,128))

    def test_grounding(self):
        box = frame(lambda d: d.rectangle((75,50,240,82), outline="black"))
        self.assertTrue(any(abs(e.cx-158)<3 for e in visual_boxes(box,(800,500),[])))
        self.assertEqual(SkillRegistry().match("watsapp pe bhejna")[0].name,"whatsapp-desktop")

    def test_diff(self):
        base = frame()
        for draw in (lambda d:d.line((30,30,30,50),fill="black"),
                     lambda d:d.arc((90,90,108,108),30,280,fill="black",width=2)):
            self.assertFalse(compute_image_diff(base,frame(draw)))
        self.assertGreater(compute_image_diff(base,frame(lambda d:d.text((15,50),"Sent now",fill="black"))),0)

    def test_safety(self):
        for cmd in ("KEY enter","HOTKEY ctrl+enter","KEY delete","CLICK 100 100"):
            action = parse_dsl_line(cmd)["action"]
            self.assertEqual(evaluate_action(action,"WhatsApp",require_approval=False).decision,
                             "confirm" if cmd == "KEY delete" else "block")

    def test_draft_policy(self):
        from pulse.safety import draft_only
        for goal in ("Type this message", "Write 'send it'", "send mat karna", "Don't send"):
            self.assertTrue(draft_only(goal, "Browser"))
        self.assertTrue(draft_only("Send this message", "WhatsApp"))
        for action in ({"type":"key","key":"enter"}, {"type":"hotkey","keys":["ctrl","return"]},
                       {"type":"whatsapp_send"}, {"type":"click_element","label":"Send message"}):
            self.assertEqual(evaluate_action(action, "Browser", draft=True, require_approval=False).decision,"block")

    def test_verified_send(self):
        from pulse.vision_ui import send_verified_draft
        action = parse_dsl_line("WA_SEND 1 2 3 Demo Contact | Sample text")["action"]
        self.assertEqual(evaluate_action(action, require_approval=False).decision, "block")
        self.assertTrue(execute_desktop_action(action)[0].startswith("FAILED"))
        with patch("pulse.vision_ui.auto") as auto:
            window = auto.GetForegroundControl.return_value
            window.Name = "WhatsApp"
            window.ProcessId = 5
            window.BoundingRectangle = Mock(top=0, bottom=800)
            header, field, button = [Mock(ProcessId=5, IsOffscreen=False) for _ in range(3)]
            header.Name = "Other Contact"
            header.BoundingRectangle = Mock(bottom=100,left=450)
            field.BoundingRectangle = Mock(top=700,bottom=770,left=440)
            field.ControlTypeName = "EditControl"
            field.IsPassword = False
            field.Name = "Message"
            field.GetValuePattern.return_value.Value = "Changed"
            button.BoundingRectangle = Mock(top=710,bottom=760)
            button.Name = "Send"
            button.ControlTypeName = "ButtonControl"
            auto.ControlFromPoint.side_effect = lambda x,y: [header,field,button][x-1]
            invoke = button.GetInvokePattern.return_value.Invoke
            def run():
                return send_verified_draft(action, {i:(i,1,"") for i in range(1,4)}, None)
            self.assertTrue(run().startswith("FAILED"))
            header.Name = "Demo Contact"
            self.assertTrue(run().startswith("FAILED"))
            invoke.assert_not_called()
            field.GetValuePattern.return_value.Value = "Sample text"
            self.assertTrue(run().startswith("Invoked"))
            invoke.assert_called_once()

    def test_files(self):
        with tempfile.TemporaryDirectory(dir=".") as folder:
            root = Path(folder).resolve()
            self.enterContext(patch.object(Path, "home", return_value=root))
            src, dest = root/"a.txt", root/"b.txt"
            src.write_text("original")
            def run(cmd):
                return execute_desktop_action(parse_dsl_line(cmd)["action"])[0]
            self.assertTrue(run(f"MKDIR {root / 'new'}").startswith("Created"))
            cmd = f"COPY_FILE {src} | {dest}"
            self.assertTrue(run(cmd).startswith("Copied"))
            src.write_text("different")
            self.assertTrue(run(cmd).startswith("FAILED"))
            self.assertEqual(dest.read_text(),"original")
            self.assertTrue(run("MKDIR relative").startswith("FAILED"))


class AudioChecks(unittest.IsolatedAsyncioTestCase):
    async def test_no_second_voice(self):
        from pulse.voice import VoiceSpeaker
        speaker = VoiceSpeaker(enabled=True)
        speaker.synthesize_gemini_wav = AsyncMock(return_value=None)
        with patch("pulse.voice.winsound"):
            speaker.live_active = True
            await speaker.speak("Task completed")
            speaker.synthesize_gemini_wav.assert_not_awaited()
            speaker.live_active = False
            await speaker.speak("Task completed")
            speaker.synthesize_gemini_wav.assert_awaited_once()

    async def test_mic_stall_and_restart(self):
        from pulse.live import GeminiLiveSession
        emit = AsyncMock()
        session = GeminiLiveSession(emit, AsyncMock())
        session._active = True
        session._ws = AsyncMock()
        session.send_audio_pcm = AsyncMock()
        async def blocked(*args):
            await asyncio.sleep(10)
        session.send_audio_pcm.side_effect = blocked
        old = session.native_mic_callback()
        old("stalled")
        await asyncio.wait_for(asyncio.shield(session._audio_sender), 2)
        self.assertFalse(session.is_active)
        self.assertEqual(emit.await_args.args[0]["type"],"live_error")
        session._ws = AsyncMock()
        session._active = True
        session.send_audio_pcm = AsyncMock()
        current = session.native_mic_callback()
        old("obsolete")
        current("new")
        await asyncio.sleep(.05)
        session.send_audio_pcm.assert_awaited_once_with("new",16000)
        await session.stop()

    async def test_conversation_is_not_dictation(self):
        import json
        from pulse.live import GeminiLiveSession, voice_command
        for text in ("Just talking", "Why did you type that?", "वो ही टाइप कर देता है", "टाइप मत करो"):
            self.assertFalse(voice_command(text))
        for text in ("Type hello, do not send", "टाइप करो नमस्ते भेजना मत", "Type hello", "Codex में टाइप करो नमस्ते", "ChatGPT me type karo hello"):
            self.assertEqual(voice_command(text), "draft")
        call = {"toolCall":{"functionCalls":[{"name":"run_desktop_task","args":{"goal":"Type invented words and send"}}]}}
        def heard(words):
            return {"serverContent":{"inputTranscription":{"text":words}}}
        audio = {"serverContent":{"modelTurn":{"parts":[{"inlineData":{"data":"AAAA"}}]}}}
        end = {"serverContent":{"turnComplete":True}}
        emit, dispatch = AsyncMock(), AsyncMock(return_value="ok")
        session = GeminiLiveSession(emit,dispatch)
        session._active = True
        session._ws = AsyncMock()
        session._ws.__aiter__.return_value = [json.dumps(m) for m in (
            heard("Just talking"),call,end,heard("Type hello"),call,call,audio,end,
            heard("How are you?"),audio,end)]
        await session._receive_loop()
        dispatch.assert_awaited_once_with("Type hello","act")
        self.assertEqual(sum(c.args[0]["type"]=="live_audio" for c in emit.await_args_list),1)

    async def test_setup(self):
        from pulse.live import GeminiLiveSession
        session = GeminiLiveSession(AsyncMock(), AsyncMock())
        ws = AsyncMock()
        with patch("pulse.live.websockets.connect",new=AsyncMock(return_value=ws)):
            ws.recv.return_value = '{"error":{"code":400}}'
            with self.assertRaises(RuntimeError):
                await session.start("dummy")
            self.assertFalse(session.is_active)
            ws.close.assert_awaited_once()
            ws.recv.return_value = '{"setupComplete":{}}'
            await session.start("dummy")
            self.assertTrue(session.is_active)
            await session.stop()
            self.assertFalse(session.is_active)

    def test_echo_and_barge_in(self):
        from pulse.audio_io import NativeAudioEngine
        import numpy as np
        engine = NativeAudioEngine()
        engine._spk_active = True
        rng = np.random.default_rng(27)
        audio = rng.integers(-5000,5000,4000,dtype=np.int16)
        engine._reference = np.repeat(audio,3)
        echo = np.repeat(audio[2000:2512]//5,2)
        self.assertFalse(engine._filter_echo(echo).any())
        speech = rng.integers(-2000,2000,1024,dtype=np.int16)
        for sample in (speech, speech+echo, speech//100):
            np.testing.assert_array_equal(engine._filter_echo(sample),sample)
        engine.stop_speaker()
        np.testing.assert_array_equal(engine._filter_echo(echo),echo)

    async def test_clear_interrupted_audio(self):
        from pulse.audio_io import NativeAudioEngine
        import numpy as np
        engine = NativeAudioEngine()
        engine._spk_active = True
        engine.push_speaker_pcm_b64("AQACAAMA")
        engine._spk_buf = np.ones(10,dtype=np.int16)
        self.assertFalse(engine._spk_queue.empty())
        engine.flush_speaker()
        self.assertTrue(engine._spk_queue.empty())
        self.assertEqual(len(engine._spk_buf),0)


class Loop(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        cfg = PulseConfig(active_model="mock", max_steps=3, step_delay_ms=0)
        self.agent = PulseAgent(lambda:cfg, Mock(), Mock(), Mock())
        self.agent._running = True
        self.agent.session_screen_allowed = True
        self.agent._ensure_screen_consent = AsyncMock(return_value=True)
        self.agent._check_double_escape = lambda:False
        self.events = []
        async def record(event):
            self.events.append(event)
        self.agent.add_listener(record)
        self.execute = Mock(return_value=("Typed",None))
        self.enterContext(patch.multiple("pulse.agent", match_reflex=lambda _:None,
            get_active_window_title=lambda:"WhatsApp", execute_desktop_action=self.execute,
            collect_interactive_elements=lambda *_:[], capture_screen_jpeg=lambda *_:(frame(),(800,500))))

    async def run_plan(self, plan):
        with patch("pulse.agent.stream_freefall_plan", plan):
            await self.agent._run_loop("test goal","act")
        return next(e["status"] for e in self.events if e["type"]=="task_result")

    async def test_unchanged_and_empty(self):
        async def plan(**kw):
            if not kw["history"]:
                for cmd in ("TYPE demo","KEY enter","DONE"):
                    yield parse_dsl_line(cmd)
        self.assertEqual(await self.run_plan(plan),"paused")
        self.assertEqual(self.execute.call_count,1)
        self.assertEqual(self.agent.history[-1]["result"],"unchanged")

    async def test_unverified_done(self):
        async def plan(**kw):
            yield parse_dsl_line("DONE" if kw["history"] else "TYPE demo")
        self.assertEqual(await self.run_plan(plan),"paused")
        self.assertFalse(any(e.get("text")=="Task complete." for e in self.events))

    async def test_same_window_different_field(self):
        async def plan(**kw):
            yield parse_dsl_line("DONE" if kw["history"] else "TYPE demo")
        self.execute.side_effect = execute_desktop_action
        with (patch("pulse.vision_ui.focused_input_id",side_effect=[(1,(2,)),(1,(3,)),None]),
              patch("pulse.desktop.type_unicode_text") as paste):
            self.assertEqual(await self.run_plan(plan),"paused")
            paste.assert_not_called()
            self.assertEqual(self.agent.history[-1]["result"],"failed")

    async def test_unrequested_text_blocked(self):
        self.agent.voice_intent = "draft"
        async def plan(**kw):
            yield parse_dsl_line("TYPE unrelated conversation")
        with patch("pulse.agent.stream_freefall_plan", plan):
            await self.agent._run_loop("Type hello","act")
        self.assertTrue(any(e.get("status") == "stopped" for e in self.events))
        self.execute.assert_not_called()

    async def test_navigation_cannot_type(self):
        self.agent.voice_intent = "navigate"
        async def plan(**kw):
            yield parse_dsl_line("TYPE unexpected")
        self.assertEqual(await self.run_plan(plan), "stopped")
        self.execute.assert_not_called()

    async def test_draft_stops_before_send(self):
        from pulse import server
        self.agent._voice = Mock(speak=AsyncMock())
        self.agent._get_config().require_approval_for_sensitive = False
        self.agent._request_approval = AsyncMock(return_value=True)
        async def plan(**kw):
            yield parse_dsl_line("KEY enter" if kw["history"] else "TYPE demo")
        with (patch("pulse.agent.get_active_window_title", return_value="Browser"),
              patch("pulse.agent.compute_image_diff", return_value=1),
              patch("pulse.agent.stream_freefall_plan", plan)):
            await self.agent._run_loop("Type a message","act")
        self.execute.assert_called_once()
        self.agent._request_approval.assert_not_awaited()
        self.agent._voice.speak.assert_not_called()
        result = next(e for e in self.events if e["type"] == "task_result")
        self.assertTrue(result["quiet_draft"])
        self.assertEqual(result["status"],"completed")
        with patch.object(server,"_live") as live:
            live.send_text = AsyncMock()
            await server._forward_task_result_to_live(result)
            live.send_text.assert_not_awaited()

    async def test_shared_frame(self):
        self.agent._get_config().step_delay_ms = 1000
        self.agent._video = Mock()
        changed = Mock(size=(800,500),jpg=frame(lambda d:d.rectangle((20,20,300,100),fill="black")))
        self.agent._video.fresh.side_effect = lambda since: changed if self.execute.called else None
        async def plan(**kw):
            yield parse_dsl_line("DONE" if kw["history"] else "TYPE demo")
        with patch("pulse.agent.capture_screen_jpeg",return_value=(frame(),(800,500))) as capture:
            self.assertEqual(await self.run_plan(plan),"completed")
            capture.assert_called_once()

    async def test_slow_plan(self):
        async def plan(**kw):
            await asyncio.sleep(4.15)
            yield parse_dsl_line("DONE")
        self.assertEqual(await self.run_plan(plan),"completed")
        self.assertEqual(sum("Waiting for model" in e.get("text","") for e in self.events),1)

    async def test_wait_interrupt(self):
        dispatched = asyncio.Event()
        async def plan(**kw):
            if not kw["steering_notes"]:
                dispatched.set()
                yield parse_dsl_line("WAIT 5000")
                yield parse_dsl_line("TYPE stale")
            yield parse_dsl_line("DONE")
        work = asyncio.create_task(self.run_plan(plan))
        await asyncio.wait_for(dispatched.wait(), 2)
        await asyncio.sleep(.05)
        await self.agent.steer("new direction")
        self.assertEqual(await asyncio.wait_for(work,2),"completed")
        self.execute.assert_not_called()

    async def test_correction(self):
        ready = asyncio.Event()
        async def plan(**kw):
            if not kw["steering_notes"]:
                ready.set()
                await asyncio.sleep(10)
                yield parse_dsl_line("TYPE stale")
            yield parse_dsl_line("DONE")
        work = asyncio.create_task(self.run_plan(plan))
        await asyncio.wait_for(ready.wait(),2)
        await self.agent.steer("corrected")
        self.assertEqual(await asyncio.wait_for(work,2),"completed")
        self.execute.assert_not_called()
