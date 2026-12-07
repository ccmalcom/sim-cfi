"""Gemini Live API backend (google-genai SDK, manual activity detection = push-to-talk).
gemini-3.1-flash-live-preview is free of charge on the Gemini API free tier (rate limited)."""
from __future__ import annotations

import asyncio
import os

from .instructor import system_prompt, tools_for


class GeminiVoice:
    input_rate = 16000

    def __init__(self, cfg: dict, tools, player, on_transcript):
        self.cfg = cfg
        self.tools = tools
        self.player = player
        self.on_transcript = on_transcript
        self.session = None
        self._cm = None
        self.busy = False
        self._out_tx: list[str] = []
        self._in_tx: list[str] = []
        self._handle: str | None = None
        self._client = None

    async def connect(self):
        from google import genai

        key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set")
        self._client = genai.Client(api_key=key)
        await self._open()

    async def _open(self):
        # Live connections are time-limited (minutes), so sessions run with a sliding context
        # window and resumption handles; run() reconnects transparently on GoAway or a drop.
        config = {
            "response_modalities": ["AUDIO"],
            "system_instruction": system_prompt(self.cfg),
            "speech_config": {"voice_config": {"prebuilt_voice_config":
                                               {"voice_name": self.cfg["voice"]["gemini_voice"]}}},
            "realtime_input_config": {"automatic_activity_detection": {"disabled": True}},
            "output_audio_transcription": {},
            "input_audio_transcription": {},
            "tools": [{"function_declarations": tools_for(self.cfg)}],
            "context_window_compression": {"sliding_window": {}},
            "session_resumption": {"handle": self._handle},
        }
        self._cm = self._client.aio.live.connect(model=self.cfg["voice"]["gemini_model"], config=config)
        self.session = await self._cm.__aenter__()

    async def _reconnect(self):
        try:
            await self._cm.__aexit__(None, None, None)
        except Exception:
            pass
        self.busy = False
        await self._open()
        print("[voice] reconnected" + (" (resumed)" if self._handle else " (fresh session)"))

    # --- turns ------------------------------------------------------------------
    async def begin_turn(self):
        from google.genai import types

        self.player.clear()  # activity_start also interrupts generation server-side
        await self.session.send_realtime_input(activity_start=types.ActivityStart())

    async def send_audio(self, chunk: bytes):
        from google.genai import types

        await self.session.send_realtime_input(audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000"))

    async def end_turn(self, telemetry: str):
        from google.genai import types

        # Gemini gets state through the get_flight_state tool (the prompt tells it to use it);
        # injecting text mid-turn isn't supported the same way on every Live model.
        await self.session.send_realtime_input(activity_end=types.ActivityEnd())

    async def cancel_turn(self):
        from google.genai import types

        await self.session.send_realtime_input(activity_end=types.ActivityEnd())

    async def send_event(self, text: str):
        await self.session.send_realtime_input(text=f"[event] {text}")

    async def send_text(self, text: str, telemetry: str):
        await self.session.send_realtime_input(text=f"[telemetry] {telemetry}\n{text}")

    # --- receive loop -----------------------------------------------------------
    async def run(self):

        while True:
            try:
                await self._receive()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[voice] connection dropped ({e}); reconnecting")
            await asyncio.sleep(0.5)
            await self._reconnect()

    async def _receive(self):
        from google.genai import types

        while True:  # session.receive() ends after each turn; keep listening
            got_any = False
            async for msg in self.session.receive():
                got_any = True
                if msg.session_resumption_update and msg.session_resumption_update.resumable \
                        and msg.session_resumption_update.new_handle:
                    self._handle = msg.session_resumption_update.new_handle
                if msg.go_away:
                    return  # server is about to close this connection; caller reconnects
                sc = msg.server_content
                if sc:
                    if sc.interrupted:
                        self.player.clear()
                    if sc.model_turn:
                        self.busy = True
                        for part in sc.model_turn.parts or []:
                            if part.inline_data and part.inline_data.data:
                                self.player.play(part.inline_data.data)
                    if sc.output_transcription and sc.output_transcription.text:
                        self._out_tx.append(sc.output_transcription.text)
                    if sc.input_transcription and sc.input_transcription.text:
                        self._in_tx.append(sc.input_transcription.text)
                    if sc.turn_complete:
                        self.busy = False
                        if self._in_tx:
                            self.on_transcript("You", "".join(self._in_tx))
                            self._in_tx.clear()
                        if self._out_tx:
                            self.on_transcript("CFI", "".join(self._out_tx))
                            self._out_tx.clear()
                if msg.tool_call:
                    responses = []
                    for fc in msg.tool_call.function_calls:
                        result = self.tools.call(fc.name, dict(fc.args or {}))
                        responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
                    await self.session.send_tool_response(function_responses=responses)
            if not got_any:
                return  # connection closed without an error; caller reconnects

    async def close(self):
        if self._cm:
            await self._cm.__aexit__(None, None, None)
