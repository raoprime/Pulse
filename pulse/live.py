"""Real-time Gemini Live API WebSocket bridge for Pulse (two-way voice + screen + barge-in)."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from typing import Any, Awaitable, Callable

import websockets

LIVE_WS_BASE = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)

LIVE_SYSTEM_PROMPT = """You are Pulse, a calm, concise, fast Windows desktop voice assistant inspired by OpenAI Skydive.
Match the user's language (Hindi, Hinglish, or English) naturally. Keep spoken answers short and crisp (1–2 sentences unless asked for detail).
CRITICAL RULES:
1. When the user asks you to do something on their computer (open or close apps/windows, click, type, search, guide with circles/arrows), call `run_desktop_task` immediately.
2. `run_desktop_task` runs in the background — NEVER claim the action is already finished ("बंद कर दिया", "खोल दिया", "done") when starting it! Stay silent while it starts and WAIT for a `[TASK RESULT]` update before confirming success or reporting failure.
Ordinary conversation, quoted commands and complaints are never instructions to control the desktop. Wait for a direct request. Every message stays an unsent draft, even if asked to send. For typing or drafting, preserve the user's exact intent in the tool call. Never add a send instruction, read the message aloud, or repeat the request. Draft feedback appears on screen only. Never read back dictated text.
3. If the user says it did not work or asks to retry ("बंद नहीं हुआ", "फिर कोशिश करो", "try again"), ALWAYS call `run_desktop_task` again with a clear instruction — never just promise to retry without calling the tool."""

EventCb = Callable[[dict[str, Any]], Awaitable[None]]
ToolCb = Callable[[str, str], Awaitable[str]]


VALID_LIVE_VOICES = {"Kore", "Aoede", "Puck", "Charon", "Zephyr"}


def voice_command(text: str) -> str:
    """Classify the user's words independently of a proposed tool call."""
    text = text.casefold().strip()
    text = re.sub(r"\b(?:do not|don['’]?t|never) send\b|(?:भेजना मत|मत भेजना|send mat karo|mat bhejna)", "", text).strip()
    if not text or re.search(r"\b(don['’]?t|never|stop|cancel|mat|nahi|do not|why)\b|मत\b|नहीं|क्यों|कर देता|कर रहा|कर दिया|करने को", text):
        return ""
    if re.search(r"^(?:(?:hey |ok |okay )?pulse[, ]+)?(?:please |can you |could you )?"
                 r"(?:type|write|draft|compose|paste|send|message|reply|likho|bhejo)\s+\S|"
                 r"(?:type|write|paste|send|message|टाइप|टाईप|पेस्ट|मैसेज)\s*(?:karo|kar do|kardo|करो|कर दो|कर देना|कीजिए)|"
                 r"(?:^|\s)(?:लिखो|लिख दो|लिख देना|भेजो|भेज दो|likho|likh do|bhejo)(?:\s|$)|"
                 r"(?:\bin|\bon)\s+(?:chatgpt|codex|claude|whatsapp)[, ]+type\s+\S", text):
        return "draft"
    if re.search(r"^(?:pulse[, ]+)?(?:please |can you |could you )?(?:search|find|look up)\s+|(?:सर्च|search)\s*(?:करो|कर दो|karo)", text):
        return "search"
    if re.search(r"^(?:pulse[, ]+)?(?:please |can you |could you )?(open|close|scroll|click|switch|launch|focus|move|show|pause|play|minimize|maximize|go to|press)\b|"
                 r"(?:खोलो|खोल दो|बंद करो|kholo|khol do|band karo|(?:क्लिक|स्क्रॉल|click|scroll)\s*(?:करो|karo))", text):
        return "navigate"
    return ""


class GeminiLiveSession:
    """Manages one live bidirectional voice/video session over WebSockets."""

    def __init__(self, emit: EventCb, on_desktop_task: ToolCb) -> None:
        self._emit = emit
        self._input_words = ""
        self._silent_draft = False
        self._on_desktop_task = on_desktop_task
        self._ws: Any = None
        self._recv_task: asyncio.Task[None] | None = None
        self._active = False
        self._audio_sender: asyncio.Task | None = None
        self.model = "gemini-4-live"
        self.voice_name = ""

    @property
    def is_active(self) -> bool:
        return self._active and self._ws is not None

    async def start(
        self,
        api_key: str,
        model: str = "gemini-4-live",
        voice_name: str = "",
        custom_instructions: str = "",
    ) -> dict[str, Any]:
        if self._active:
            await self.stop()
        key = (api_key or "").strip()
        if not key:
            raise ValueError("Missing Google API key for Live Voice.")

        self._input_words = ""
        self._silent_draft = False
        self.model = model or "gemini-4-live"
        raw_voice = (voice_name or "").strip()
        self.voice_name = raw_voice if raw_voice in VALID_LIVE_VOICES else "Kore"
        url = f"{LIVE_WS_BASE}?key={key}"

        self._ws = await websockets.connect(url, open_timeout=12, max_size=8 * 1024 * 1024)

        gen_cfg: dict[str, Any] = {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": self.voice_name}}
            },
        }

        sys_text = LIVE_SYSTEM_PROMPT
        if custom_instructions and custom_instructions.strip():
            sys_text = f"{LIVE_SYSTEM_PROMPT}\n\nUser preferences:\n{custom_instructions.strip()}"

        setup_msg: dict[str, Any] = {
            "setup": {
                "model": f"models/{self.model}",
                "generationConfig": gen_cfg,
                "systemInstruction": {"parts": [{"text": sys_text}]},
                "inputAudioTranscription": {},
                "outputAudioTranscription": {},
                "tools": [
                    {
                        "functionDeclarations": [
                            {
                                "name": "run_desktop_task",
                                "description": "Execute a task or visual guide on the user's Windows desktop.",
                                "behavior": "NON_BLOCKING",
                                "parameters": {
                                    "type": "OBJECT",
                                    "properties": {
                                        "goal": {"type": "STRING", "description": "Clear instruction for Pulse."},
                                        "mode": {
                                            "type": "STRING",
                                            "enum": ["act", "guide", "ask"],
                                            "description": "act to operate PC, guide to highlight on screen, ask to explain.",
                                        },
                                    },
                                    "required": ["goal"],
                                },
                            }
                        ]
                    }
                ],
            }
        }
        try:
            await self._ws.send(json.dumps(setup_msg))
            raw_ack = await asyncio.wait_for(self._ws.recv(), timeout=12)
            ack = json.loads(raw_ack)
            if not isinstance(ack, dict) or "error" in ack or "setupComplete" not in ack:
                raise RuntimeError("Live setup rejected. Check the voice model and API access.")
        except (Exception, asyncio.CancelledError):
            await self.stop()
            raise
        self._active = True
        self._recv_task = asyncio.create_task(self._receive_loop())
        await self._emit({"type": "live_status", "active": True, "model": self.model})
        return {"ok": True, "active": True, "model": self.model, "ack": bool(raw_ack)}

    def native_mic_callback(self):
        """Serialize mic packets and stop on severe lag instead of sending stale commands."""
        loop = asyncio.get_running_loop()
        pending = asyncio.Queue(maxsize=16)
        socket = self._ws
        overflow = False

        async def send():
            try:
                while self.is_active and self._ws is socket:
                    recorded, data = await pending.get()
                    remaining = recorded + 1.0 - time.monotonic()
                    if overflow or remaining <= 0:
                        raise TimeoutError
                    await asyncio.wait_for(self.send_audio_pcm(data, 16000), remaining)
            except Exception:
                if self.is_active and self._ws is socket:
                    await self.stop()
                    await self._emit({"type":"live_error","error":"Voice connection stalled. Please reconnect."})

        self._audio_sender = worker = loop.create_task(send())

        def enqueue(recorded, data):
            nonlocal overflow
            if worker.done() or self._audio_sender is not worker or not self.is_active:
                return
            if pending.full():
                # Force a visible disconnect rather than dropping a word silently.
                overflow = True
                return
            pending.put_nowait((recorded, data))

        def callback(data):
            loop.call_soon_threadsafe(enqueue, time.monotonic(), data)
        return callback

    def _stop_sender(self):
        worker, self._audio_sender = self._audio_sender, None
        if worker and worker is not asyncio.current_task():
            worker.cancel()

    async def stop(self) -> None:
        self._stop_sender()
        self._active = False
        task = self._recv_task
        self._recv_task = None
        if task and not task.done():
            task.cancel()
        ws = self._ws
        self._ws = None
        if ws is not None:
            try:
                await asyncio.wait_for(ws.close(), timeout=0.35)
            except Exception:
                pass
        await self._emit({"type": "live_status", "active": False, "model": self.model})

    async def send_audio_pcm(self, pcm_b64: str, rate: int = 16000) -> None:
        if not self.is_active:
            return
        await self._ws.send(
            json.dumps(
                {
                    "realtimeInput": {
                        "audio": {
                            "data": pcm_b64,
                            "mimeType": f"audio/pcm;rate={int(rate)}",
                        }
                    }
                }
            )
        )

    async def send_video_jpeg(self, jpeg_bytes: bytes) -> None:
        if not self.is_active:
            return
        await self._ws.send(
            json.dumps(
                {
                    "realtimeInput": {
                        "video": {
                            "data": base64.b64encode(jpeg_bytes).decode("ascii"),
                            "mimeType": "image/jpeg",
                        }
                    }
                }
            )
        )

    async def send_text(self, text: str) -> None:
        if not self.is_active or not text.strip():
            return
        if not text.startswith("[TASK RESULT]"):
            self._input_words = text.strip()
            self._silent_draft = voice_command(text) == "draft"
        await self._ws.send(json.dumps({"realtimeInput": {"text": text.strip()}}))

    async def _receive_loop(self) -> None:
        try:
            async for raw in self._ws:
                if not self._active:
                    break
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", errors="ignore")
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue

                sc = msg.get("serverContent") or {}
                interrupted = sc.get("interrupted") is True
                if interrupted:
                    self._input_words = ""
                    await self._emit({"type": "live_interrupted"})
                chunk = (sc.get("inputTranscription") or {}).get("text", "")
                if chunk:
                    if not self._input_words:
                        self._silent_draft = False
                    self._input_words += chunk
                    if voice_command(self._input_words) == "draft":
                        self._silent_draft = True
                mt = {} if interrupted else sc.get("modelTurn") or {}
                for part in ([] if self._silent_draft else mt.get("parts") or []):
                    inline = part.get("inlineData") or {}
                    if inline.get("data") and "audio" in str(inline.get("mimeType", "audio")):
                        await self._emit(
                            {
                                "type": "live_audio",
                                "data": inline["data"],
                                "mimeType": inline.get("mimeType", "audio/pcm;rate=24000"),
                            }
                        )
                    elif part.get("text"):
                        await self._emit({"type": "live_text", "text": part["text"]})

                in_tr = sc.get("inputTranscription") or {}
                if in_tr.get("text"):
                    await self._emit({"type": "live_transcript_in", "text": in_tr["text"]})

                out_tr = {} if interrupted else sc.get("outputTranscription") or {}
                if not self._silent_draft and out_tr.get("text"):
                    await self._emit({"type": "live_transcript_out", "text": out_tr["text"]})

                if sc.get("turnComplete") is True:
                    await self._emit({"type": "live_turn_complete"})

                # Handle non-blocking desktop tool calls
                tc = {} if interrupted else msg.get("toolCall") or {}
                fcs = tc.get("functionCalls") or []
                if fcs:
                    responses = []
                    for fc in fcs:
                        name = fc.get("name", "")
                        args = fc.get("args") or {}
                        call_id = fc.get("id", "")
                        if name == "run_desktop_task":
                            words, self._input_words = self._input_words.strip(), ""
                            if voice_command(words):
                                result_text = await self._on_desktop_task(words, str(args.get("mode") or "act"))
                            else:
                                result_text = "No direct user command. Take no action. Never repeat the conversation."
                        else:
                            result_text = f"Unsupported tool: {name}"
                        responses.append(
                            {
                                "id": call_id,
                                "name": name,
                                "response": {"result": result_text},
                            }
                        )
                    if responses and self._ws:
                        await self._ws.send(json.dumps({"toolResponse": {"functionResponses": responses}}))
                if sc.get("turnComplete") is True:
                    self._input_words = ""
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            await self._emit({"type": "live_error", "error": str(exc)})
        finally:
            if self._active:
                self._stop_sender()
                self._active = False
                await self._emit({"type": "live_status", "active": False, "model": self.model})
