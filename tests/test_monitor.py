"""Offline tests: drive the monitor with the scripted FakeSource and synthetic states."""
import copy

from sim_cfi import config
from sim_cfi.monitor import Monitor
from sim_cfi.sim import FakeSource, FlightState


def run_fake(seconds=80, hz=5):
    cfg = config.load("nonexistent.toml")
    src = FakeSource(cfg)
    mon = Monitor(cfg)
    events = []
    started = False
    for i in range(int(seconds * hz)):
        s = src.read(i / hz)
        if not started and s.t >= 8:
            events += mon.start_maneuver("steep_turn", s)
            started = True
        events += mon.update(s)
    return events, mon


def test_steep_turn_scenario():
    events, mon = run_fake()
    callouts = [e for e in events if e.kind == "callout"]
    coach = [e for e in events if e.kind == "coach"]
    texts = [e.text for e in callouts]
    for e in events:
        print(f"{e.t:6.1f} {e.kind:8s} {e.source:13s} {e.text}")
    assert any("high" in t for t in texts), "altitude excursion (+150) should be called"
    assert any("shallow" in t for t in texts), "overbank to 52 should be called"
    assert any("right rudder" in t for t in texts), "ball right should call right rudder"
    done = [c for c in coach if c.source == "steep_turn" and "Completed" in c.text]
    assert done, "turn completion should produce a coach event"
    st = done[0].data
    assert st["direction"] == "left"
    assert st["altitude"]["max_dev"] > 100
    assert "Within ACS tolerances: no" in done[0].text


def test_no_repeat_spam():
    events, _ = run_fake()
    alt = [e for e in events if e.kind == "callout" and e.data.get("param") == "altitude"]
    assert len(alt) <= 3, f"too many altitude callouts: {len(alt)}"


def test_slow_flight_stall_and_landing():
    cfg = config.load("nonexistent.toml")
    mon = Monitor(cfg)
    base = FlightState(t=0, alt_ft=3000, agl_ft=2200, ias_kt=80, hdg_deg=90, on_ground=False)
    ev = mon.start_maneuver("slow_flight", base, target_kias=50)
    t = 0.0
    for i in range(200):
        t += 0.2
        s = copy.copy(base)
        s.t = t
        s.ias_kt = max(50, 80 - t * 3)
        if 20 < t < 21:
            s.stall_warn = True
        if 25 < t < 33:
            s.ias_kt = 46  # below target: ACS is -0
        ev += mon.update(s)
    ev += mon.end_maneuver(s)
    kinds = [(e.kind, e.text) for e in ev]
    for k in kinds:
        print(k)
    assert any("stall horn" in t for k, t in kinds if k == "callout")
    assert any("slow" in t for k, t in kinds if k == "callout")
    summary = [t for k, t in kinds if k == "coach" and "Slow flight finished" in t][0]
    assert "stall warnings 1" in summary and "Within ACS tolerances: no" in summary

    # landing detection
    air = FlightState(t=100, alt_ft=800, agl_ft=5, ias_kt=58, vs_fpm=-180, on_ground=False, flaps_idx=3)
    gnd = FlightState(t=100.2, alt_ft=795, agl_ft=0, ias_kt=55, on_ground=True, flaps_idx=3)
    mon.update(air)
    ev = mon.update(gnd)
    assert any(e.source == "landing" and "Touchdown at 58 kt" in e.text for e in ev)


def test_approach_fast_callout():
    cfg = config.load("nonexistent.toml")
    mon = Monitor(cfg)
    ev = []
    for i in range(30):
        s = FlightState(t=i * 0.2, alt_ft=1300, agl_ft=500, ias_kt=85, vs_fpm=-600, flaps_idx=2, on_ground=False)
        ev += mon.update(s)
    assert any(e.source == "approach" and "fast" in e.text for e in ev)
