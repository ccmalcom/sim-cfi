"""Glider mode: profile loading, the glider monitors on the scripted FakeGliderSource, the glider
prompts and tools, and that the airplane setup is untouched."""
import json
from pathlib import Path

from sim_cfi import config, debrief, instructor
from sim_cfi.monitor import Monitor
from sim_cfi.sim import GLIDER_SIMVARS, SIMVARS, FakeGliderSource, FlightState


def glider_cfg():
    cfg = config.load("nonexistent.toml", glider=True)
    cfg["aircraft"]["release_agl_ft"] = 500  # the fake tow is short
    return cfg


def fly(cfg, until, commands=None, hz=5):
    """Run the fake glider flight through the monitor. commands: {t: (name, kw) or "end"}."""
    commands = dict(commands or {})
    src, mon, events = FakeGliderSource(cfg), Monitor(cfg), []
    for i in range(int(until * hz)):
        s = src.read(i / hz)
        for t in sorted(list(commands)):
            if s.t >= t:
                cmd = commands.pop(t)
                events += mon.end_maneuver(s) if cmd == "end" else mon.start_maneuver(cmd[0], s, **cmd[1])
        events += mon.update(s)
    for e in events:
        print(f"{e.t:6.1f} {e.kind:8s} {e.source:13s} {e.text}")
    return events, mon


def test_profiles():
    plane = config.load("nonexistent.toml")
    assert plane["aircraft"]["type"] == "airplane" and plane["aircraft"]["name"] == "Cessna 172S"
    assert plane["student"]["notes_file"] == "notes/student_notes.md"
    g = config.load("nonexistent.toml", glider=True)
    assert config.is_glider(g) and g["aircraft"]["name"] == "DG-1001E" and g["aircraft"]["home_field"] == "I99"
    assert g["student"]["notes_file"] == "notes/glider_notes.md"
    assert g["student"]["handbook_chapter"] == 1 and "Holtz" in g["student"]["handbook_author"]
    assert g["persona"]["name"] == "Walt" and "yaw string" in g["persona"]["habits"]


def test_config_file_glider_table(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[aircraft]\nname = "Cessna 172S"\n[voice]\nbackend = "openai"\n'
                 '[glider.student]\nhandbook_chapter = 4\n[glider.aircraft]\nhome_field = "KAID"\n')
    plane = config.load(p)
    assert plane["aircraft"]["type"] == "airplane" and "glider" not in plane
    g = config.load(p, glider=True)
    assert g["student"]["handbook_chapter"] == 4 and g["aircraft"]["home_field"] == "KAID"
    assert g["voice"]["backend"] == "openai"  # his own settings carry over
    p.write_text('[aircraft]\ntype = "glider"\n')
    assert config.is_glider(config.load(p))
    assert not config.is_glider(config.load(p, glider=False))


def test_aerotow_auto_start_release_and_clearing_turn():
    events, mon = fly(glider_cfg(), 90)
    texts = [e.text for e in events if e.kind == "callout"]
    assert any(e.source == "aerotow" and e.text.startswith("Started aerotow") for e in events)
    assert "high on tow, ease forward" in texts, "the climb above the tow should be called"
    assert "release height" in texts
    assert not any("turn away" in t or "other way" in t for t in texts), "a right clearing turn was flown"
    done = [e for e in events if e.kind == "coach" and e.source == "aerotow"]
    assert done and "Aerotow complete" in done[0].text, "aerotow should end itself after release"
    st = done[0].data
    assert st["release"]["agl"] >= 500 and st["clearing_turn"].startswith("right")
    assert mon.maneuver is None


def test_aerotow_no_clearing_turn_is_called():
    cfg = glider_cfg()
    cfg["aircraft"]["release_turn"] = "left"  # the script turns right, so this is the wrong way
    events, _ = fly(cfg, 90)
    assert any(e.text == "other way, turn left" for e in events)


def test_thermal_bank_speed_and_skid():
    events, _ = fly(glider_cfg(), 200, {90: ("thermal", {}), 195: "end"})
    texts = [e.text for e in events if e.kind == "callout"]
    assert any(t.startswith("steepen it") for t in texts), "the 20° stretch should be called"
    assert "skidding, ease off the left rudder" in texts
    assert not any(t.startswith("string") for t in texts), "no double coordination callouts while thermalling"
    done = [e for e in events if e.kind == "coach" and e.source == "thermal"]
    assert done and "Thermalling finished" in done[0].text
    st = done[0].data
    assert st["circles"] >= 2.5 and 25 <= st["bank_mean"] <= 36 and st["skid_pct"] > 0
    assert st["climb_fpm_mean"] == 180


def test_pattern_airbrakes_and_touchdown():
    events, _ = fly(glider_cfg(), 305, {201: ("pattern", {})})
    texts = [e.text for e in events if e.kind == "callout"]
    assert any("slow, nose down" in t for t in texts), "slow on final should be called"
    land = [e for e in events if e.source == "landing"]
    assert land and "airbrakes 50%" in land[0].text and "flaps" not in land[0].text
    done = [e for e in events if e.kind == "coach" and e.source == "pattern"]
    assert done, "touchdown should end the pattern with a summary"
    st = done[0].data
    assert st["airbrakes_open_pct_of_final"] > 50 and st["low_turn_max_bank"] == 25
    assert "Airbrakes open" in done[0].text


def test_yaw_string_callout_outside_maneuvers():
    cfg = glider_cfg()
    mon = Monitor(cfg)
    ev = []
    for i in range(30):
        ev += mon.update(FlightState(t=i * 0.2, alt_ft=3000, agl_ft=2000, ias_kt=50, on_ground=False, ball=0.6))
    assert any(e.text == "string left, right rudder" for e in ev)


def test_airplane_maneuvers_not_offered_in_glider_mode():
    mon = Monitor(glider_cfg())
    s = FlightState(t=1, alt_ft=3000, agl_ft=2000, ias_kt=50, on_ground=False)
    ev = mon.start_maneuver("steep_turn", s)
    assert mon.maneuver is None and "isn't available in glider mode" in ev[0].text
    mon = Monitor(config.load("nonexistent.toml"))
    mon.start_maneuver("thermal", s)
    assert mon.maneuver is None


def test_glider_prompt_and_tools(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = glider_cfg()
    Path("notes").mkdir()
    Path("notes/glider_notes.md").write_text("- Climbs above the tow plane on takeoff\n")
    Path("notes/student_notes.md").write_text("- 172 note that must not leak\n")
    p = instructor.system_prompt(cfg)
    assert "CFI-G" in p and "DG-1001E" in p and "Holtz" in p and "chapter 1" in p
    assert "Climbs above the tow plane" in p and "172 note" not in p
    assert "Stick and Rudder" not in p
    tools = {t["name"]: t for t in instructor.tools_for(cfg)}
    assert tools["start_maneuver"]["parameters"]["properties"]["name"]["enum"] == ["aerotow", "thermal", "pattern"]
    plane = config.load("nonexistent.toml")
    assert instructor.tools_for(plane) is instructor.TOOLS
    assert instructor.TOOLS[2]["parameters"]["properties"]["name"]["enum"] == ["steep_turn", "slow_flight"]
    assert "Stick and Rudder" in instructor.system_prompt(plane) and "172 note" in instructor.system_prompt(plane)


def test_glider_debrief_prompt_and_separate_notes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = glider_cfg()
    session = tmp_path / "sessions" / "20261207-120000"
    session.mkdir(parents=True)
    (session / "flight.csv").write_text("t,alt_ft,ias_kt,on_ground\n0,870,0,True\n10,1000,55,False\n")
    (session / "meta.json").write_text(json.dumps({"mode": "glider"}))
    (session / "events.jsonl").write_text(json.dumps(
        {"t": 70, "kind": "coach", "source": "aerotow", "text": "Aerotow complete: released at 2010 ft AGL", "data": {}}) + "\n")
    prompt = debrief.build_prompt(session, cfg)
    assert "CFI-G" in prompt and "## Aerotow" in prompt and "## Thermalling" in prompt
    assert "Aerotow complete" in prompt and debrief.NOTES_HEADER in prompt and "Stick and Rudder" not in prompt
    debrief._append_notes(f"## Summary\nok\n{debrief.NOTES_HEADER}\n- Good release\n", cfg, session.name)
    assert "Good release" in Path("notes/glider_notes.md").read_text()
    assert not Path("notes/student_notes.md").exists()


def test_glider_simvars_only_in_glider_mode():
    names = {n for _, n, _ in SIMVARS}
    assert "SPOILERS HANDLE POSITION" not in names and "TOW CONNECTION" not in names
    assert {n for _, n, _ in GLIDER_SIMVARS} == {"SPOILERS HANDLE POSITION", "TOW CONNECTION"}
