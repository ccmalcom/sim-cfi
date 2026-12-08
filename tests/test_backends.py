"""Backend message handling against fake connections (no network)."""
import asyncio
import base64
import json
from types import SimpleNamespace as NS

from sim_cfi import config
from sim_cfi.voice_gemini import GeminiVoice
from sim_cfi.voice_openai import OpenAIVoice


class FakePlayer:
    def __init__(self):
        self.audio = b""
        self.cleared = 0
        self.playing = False

    def play(self, b):
        self.audio += b

    def clear(self):
        self.cleared += 1


class FakeTools:
    def __init__(self):
        self.calls = []

    def call(self, name, args):
        self.calls.append((name, args if isinstance(args, dict) else json.loads(args or "{}")))
        return {"ok": True, "alt": 3000}


def test_openai_flow():
    cfg = config.load("x.toml")
    player, tools, tx = FakePlayer(), FakeTools(), []
    v = OpenAIVoice(cfg, tools, player, lambda w, t: tx.append((w, t)))
    sent = []

    class WS:
        def __init__(self, events):
            self.events = events

        async def send(self, m):
            sent.append(json.loads(m))

        def __aiter__(self):
            async def gen():
                for e in self.events:
                    yield json.dumps(e)
            return gen()

    v.ws = WS([
        {"type": "response.created"},
        {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02").decode()},
        {"type": "response.output_audio_transcript.done", "transcript": "Watch your altitude."},
        {"type": "response.done", "response": {"output": [
            {"type": "function_call", "name": "get_flight_state", "call_id": "c1", "arguments": "{}"}]}},
    ])

    async def go():
        await v.begin_turn()
        await v.send_audio(b"\x00\x00" * 10)
        await v.end_turn("alt 3000")
        await v.run()

    asyncio.run(go())
    types_sent = [m["type"] for m in sent]
    assert types_sent[:4] == ["input_audio_buffer.clear", "input_audio_buffer.append",
                              "conversation.item.create", "input_audio_buffer.commit"]
    assert player.audio == b"\x01\x02"
    assert tx == [("CFI", "Watch your altitude.")]
    assert tools.calls == [("get_flight_state", {})]
    out = [m for m in sent if m["type"] == "conversation.item.create" and m["item"]["type"] == "function_call_output"]
    assert out and out[0]["item"]["call_id"] == "c1"
    assert sent[-1]["type"] == "response.create"


def test_gemini_flow():
    cfg = config.load("x.toml")
    player, tools, tx = FakePlayer(), FakeTools(), []
    v = GeminiVoice(cfg, tools, player, lambda w, t: tx.append((w, t)))
    tool_responses = []

    def sc(**kw):
        base = dict(interrupted=None, model_turn=None, output_transcription=None,
                    input_transcription=None, turn_complete=None)
        base.update(kw)
        return NS(**base)

    def msg(**kw):
        base = dict(server_content=None, tool_call=None, go_away=None, session_resumption_update=None)
        base.update(kw)
        return NS(**base)

    batches = [[
        msg(session_resumption_update=NS(resumable=True, new_handle="h1")),
        msg(tool_call=NS(function_calls=[NS(id="f1", name="start_maneuver", args={"name": "steep_turn"})])),
        msg(server_content=sc(model_turn=NS(parts=[NS(inline_data=NS(data=b"\x05\x06"))]),
                              output_transcription=NS(text="Okay, steep turns. "))),
        msg(server_content=sc(output_transcription=NS(text="Entry at three thousand."),
                              input_transcription=NS(text="let's do steep turns"))),
        msg(server_content=sc(turn_complete=True)),
    ], []]  # second receive() yields nothing -> treated as closed

    class Session:
        def receive(self):
            batch = batches.pop(0) if batches else []

            async def gen():
                for m in batch:
                    yield m
            return gen()

        async def send_tool_response(self, function_responses):
            tool_responses.extend(function_responses)

    v.session = Session()
    asyncio.run(v._receive())
    assert v._handle == "h1"
    assert tools.calls == [("start_maneuver", {"name": "steep_turn"})]
    assert tool_responses[0].id == "f1" and tool_responses[0].response == {"ok": True, "alt": 3000}
    assert player.audio == b"\x05\x06"
    assert ("CFI", "Okay, steep turns. Entry at three thousand.") in tx
    assert ("You", "let's do steep turns") in tx
    assert v.busy is False
