"""OpenAI Realtime API backend (WebSocket, push-to-talk, function calling). Paid per token."""
from __future__ import annotations

import base64
import json
import os

from .instructor import system_prompt, tools_for


class OpenAIVoice:
    input_rate = 24000

    def __init__(self, cfg: dict, tools, player, on_transcript):
        self.cfg = cfg
        self.tools = tools
        self.player = player
        self.on_transcript = on_transcript
        self.ws = None
        self.busy = False
        self._tx = ""

    async def connect(self):
        from websockets.asyncio.client import connect

        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            raise RuntimeError("OPENAI_API_KEY is not set")
        model = self.cfg["voice"]["openai_model"]
        self.ws = await connect(f"wss://api.openai.com/v1/realtime?model={model}",
                                additional_headers={"Authorization": f"Bearer {key}"},
                                max_size=None)
        await self._send({
            "type": "session.update",
            "session": {
                "type": "realtime",
                "model": model,
                "output_modalities": ["audio"],
                "instructions": system_prompt(self.cfg),
                "audio": {
                    "input": {"format": {"type": "audio/pcm", "rate": 24000}, "turn_detection": None},
                    "output": {"format": {"type": "audio/pcm", "rate": 24000},
                               "voice": self.cfg["voice"]["openai_voice"]},
                },
                "tools": [{"type": "function", **t} for t in tools_for(self.cfg)],
                "tool_choice": "auto",
            },
        })

    async def _send(self, ev: dict):
        await self.ws.send(json.dumps(ev))

    # --- turns ------------------------------------------------------------------
    async def begin_turn(self):
        self.player.clear()
        if self.busy:
            await self._send({"type": "response.cancel"})
        await self._send({"type": "input_audio_buffer.clear"})

    async def send_audio(self, chunk: bytes):
        await self._send({"type": "input_audio_buffer.append", "audio": base64.b64encode(chunk).decode()})

    async def end_turn(self, telemetry: str):
        # Telemetry goes in just before the student's audio item, so no tool round trip is needed.
        await self._text_item(f"[telemetry] {telemetry}")
        await self._send({"type": "input_audio_buffer.commit"})
        await self._send({"type": "response.create"})

    async def cancel_turn(self):
        await self._send({"type": "input_audio_buffer.clear"})

    async def send_event(self, text: str):
        await self._text_item(f"[event] {text}")
        await self._send({"type": "response.create"})

    async def send_text(self, text: str, telemetry: str):
        await self._text_item(f"[telemetry] {telemetry}")
        await self._text_item(text)
        await self._send({"type": "response.create"})

    async def _text_item(self, text: str):
        await self._send({"type": "conversation.item.create",
                          "item": {"type": "message", "role": "user",
                                   "content": [{"type": "input_text", "text": text}]}})

    # --- receive loop -----------------------------------------------------------
    async def run(self):
        async for raw in self.ws:
            ev = json.loads(raw)
            t = ev.get("type", "")
            if t == "response.created":
                self.busy = True
            elif t == "response.output_audio.delta":
                self.player.play(base64.b64decode(ev["delta"]))
            elif t == "response.output_audio_transcript.done":
                self.on_transcript("CFI", ev.get("transcript", ""))
            elif t == "conversation.item.input_audio_transcription.completed":
                self.on_transcript("You", ev.get("transcript", ""))
            elif t == "response.done":
                self.busy = False
                calls = [o for o in ev.get("response", {}).get("output", []) if o.get("type") == "function_call"]
                for c in calls:
                    result = self.tools.call(c["name"], c.get("arguments"))
                    await self._send({"type": "conversation.item.create",
                                      "item": {"type": "function_call_output", "call_id": c["call_id"],
                                               "output": json.dumps(result)}})
                if calls:
                    await self._send({"type": "response.create"})
            elif t == "error":
                err = ev.get("error", {})
                # Cancelling when nothing is active is harmless; don't spam it.
                if err.get("code") != "response_cancel_not_active":
                    print(f"[openai error] {err.get('message')}")

    async def close(self):
        if self.ws:
            await self.ws.close()
