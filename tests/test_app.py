"""End-to-end with the fake sim: maneuver via the tool API, logging, coach forwarding, debrief prompt."""
import asyncio
import json
import os
from pathlib import Path

from sim_cfi import config, debrief
from sim_cfi.app import App
from sim_cfi.sim import FakeSource


class FakeBackend:
    busy = False

    def __init__(self):
        self.events = []

    async def send_event(self, text):
        self.events.append(text)

    async def close(self):
        pass


class FakePlayer:
    playing = False

    def clear(self):
        pass

    def close(self):
        pass


def test_session_end_to_end(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = config.load("none.toml")
    cfg["voice"]["coaching_min_gap_s"] = 0
    app = App(cfg, FakeSource(cfg, speedup=4.0), voice=False)
    backend = FakeBackend()

    async def scenario():
        task = asyncio.ensure_future(app.run(duration=17))
        await asyncio.sleep(1.5)  # fake t = 6 s, before the turn starts at 10
        # pretend voice is on so coach events get forwarded
        app.voice_on, app.backend, app.player = True, backend, FakePlayer()
        coach = asyncio.ensure_future(app._coach_loop())
        res = app.tools.call("start_maneuver", {"name": "steep_turn"})
        assert res["ok"]
        st = app.tools.call("get_flight_state", {})
        assert st["active_maneuver"] == "steep_turn" and "summary" in st
        await asyncio.sleep(12)
        hist = app.tools.call("get_recent_history", {"seconds": 30})
        assert hist["bank_deg"]["min"] <= -40
        app.tools.call("mark_for_debrief", {"note": "student forgot carb heat"})
        session = await task
        coach.cancel()
        return session

    session = Path(asyncio.run(scenario()))
    files = {p.name for p in session.iterdir()}
    assert {"flight.csv", "events.jsonl", "meta.json", "session_stats.json", "transcript.txt"} <= files
    events = [json.loads(l) for l in (session / "events.jsonl").read_text().splitlines()]
    assert any(e["kind"] == "coach" and "Completed left steep turn" in e["text"] for e in events)
    assert any(e["source"] == "mark" for e in events)
    assert any("Completed left steep turn" in t for t in backend.events), backend.events

    prompt = debrief.build_prompt(session, cfg)
    assert "Walt" in prompt and "Completed left steep turn" in prompt and "## Notes for next lesson" in prompt

    # notes extraction
    fake = "## Summary\nok\n## Notes for next lesson\n- Gains altitude in left steep turns\n- Good rollouts\n"
    debrief._append_notes(fake, cfg, session.name)
    notes = Path(cfg["student"]["notes_file"]).read_text()
    assert "Gains altitude in left steep turns" in notes
