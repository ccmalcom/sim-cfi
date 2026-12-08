"""Deterministic flight monitoring: ACS tolerance checks, coordination, approach speed,
landing detection. No LLM in this loop. It produces two kinds of events:

  callout - short, urgent, spoken immediately by the local voice ("120 high")
  coach   - a moment worth real feedback (rollout, touchdown); handed to the AI instructor
  info    - logged only
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .sim import FlightState


@dataclass
class Event:
    t: float
    kind: str               # "callout" | "coach" | "info"
    source: str             # "steep_turn", "coordination", ...
    text: str
    data: dict = field(default_factory=dict)


def wrap180(x: float) -> float:
    return (x + 180.0) % 360.0 - 180.0


def r10(x: float) -> int:
    """Round to tens for speech, minimum 10."""
    return max(10, int(round(abs(x) / 10.0)) * 10)


class DeviationTracker:
    """Fires a callout once a parameter has been outside tolerance for `dwell` seconds,
    repeats no faster than `repeat`, and re-arms once back well inside tolerance.
    Also accumulates stats for the debrief."""

    def __init__(self, name: str, tol_hi: float, tol_lo: float, phrase: Callable[[float], str], cb: dict):
        self.name = name
        self.tol_hi, self.tol_lo = tol_hi, tol_lo
        self.phrase = phrase
        self.dwell, self.repeat, self.rearm = cb["dwell_s"], cb["repeat_s"], cb["rearm_fraction"]
        self.out_since: float | None = None
        self.last_called: float | None = None
        self.last_t: float | None = None
        self.max_dev = 0.0           # signed deviation with the largest magnitude
        self.time_out = 0.0
        self.callouts = 0

    def _outside(self, dev: float) -> bool:
        return dev > self.tol_hi or dev < -self.tol_lo

    def update(self, t: float, dev: float) -> str | None:
        dt = 0.0 if self.last_t is None else t - self.last_t
        self.last_t = t
        if abs(dev) > abs(self.max_dev):
            self.max_dev = dev
        if self._outside(dev):
            self.time_out += dt
            if self.out_since is None:
                self.out_since = t
            due = self.last_called is None or t - self.last_called >= self.repeat
            if t - self.out_since >= self.dwell and due:
                self.last_called = t
                self.callouts += 1
                return self.phrase(dev)
            return None
        inside_rearm = dev <= self.tol_hi * self.rearm and dev >= -self.tol_lo * self.rearm
        self.out_since = None
        if inside_rearm:
            self.last_called = None
        return None

    def stats(self) -> dict:
        return {"max_dev": round(self.max_dev, 1), "time_out_s": round(self.time_out, 1),
                "callouts": self.callouts}


# ---------------------------------------------------------------- maneuvers

class SteepTurn:
    name = "steep_turn"

    def __init__(self, s: FlightState, cfg: dict):
        tol, cb = cfg["tolerances"], cfg["callouts"]
        self.cfg = cfg
        self.entry_alt, self.entry_ias, self.entry_hdg = s.alt_ft, s.ias_kt, s.hdg_deg
        self.target_bank = tol["steep_turn_bank"]
        self.bank_tol = tol["steep_turn_bank_tol"]
        self.rollout_tol = tol["steep_turn_rollout_hdg_tol"]
        self.alt = DeviationTracker("altitude", tol["steep_turn_alt_tol"], tol["steep_turn_alt_tol"],
                                    lambda d: f"{r10(d)} {'high' if d > 0 else 'low'}", cb)
        self.ias = DeviationTracker("airspeed", tol["steep_turn_ias_tol"], tol["steep_turn_ias_tol"],
                                    lambda d: f"{r10(d)} {'fast' if d > 0 else 'slow'}", cb)
        self.bank = DeviationTracker("bank", tol["steep_turn_bank_tol"], tol["steep_turn_bank_tol"],
                                     lambda d: "too steep, shallow it" if d > 0 else "steepen it up, forty-five", cb)
        self.prev_hdg = s.hdg_deg
        self.turned = 0.0
        self.established = False
        self.turns_done = 0
        self.alt_samples: list[float] = []

    def _reset_turn(self, s: FlightState):
        tol, cb = self.cfg["tolerances"], self.cfg["callouts"]
        self.turned = 0.0
        self.established = False
        self.alt_samples = []
        self.alt = DeviationTracker("altitude", self.alt.tol_hi, self.alt.tol_lo, self.alt.phrase, cb)
        self.ias = DeviationTracker("airspeed", self.ias.tol_hi, self.ias.tol_lo, self.ias.phrase, cb)
        self.bank = DeviationTracker("bank", self.bank.tol_hi, self.bank.tol_lo, self.bank.phrase, cb)

    def update(self, s: FlightState) -> list[Event]:
        ev: list[Event] = []
        self.turned += wrap180(s.hdg_deg - self.prev_hdg)
        self.prev_hdg = s.hdg_deg
        absbank = abs(s.bank_deg)
        if absbank >= self.target_bank - self.bank_tol:
            self.established = True

        # altitude and airspeed apply for the whole maneuver
        self.alt_samples.append(s.alt_ft - self.entry_alt)
        for tracker, dev in ((self.alt, s.alt_ft - self.entry_alt), (self.ias, s.ias_kt - self.entry_ias)):
            if (msg := tracker.update(s.t, dev)):
                ev.append(Event(s.t, "callout", self.name, msg, {"param": tracker.name, "dev": round(dev)}))
        # bank only once established and away from roll-in / roll-out
        if self.established and 20 < abs(self.turned) < 330:
            dev = absbank - self.target_bank
            if (msg := self.bank.update(s.t, dev)):
                ev.append(Event(s.t, "callout", self.name, msg, {"param": "bank", "dev": round(dev)}))

        if self.established and absbank < 10:
            direction = "right" if self.turned > 0 else "left"
            if abs(self.turned) >= 300:
                hdg_err = wrap180(s.hdg_deg - self.entry_hdg)
                self.turns_done += 1
                stats = self._turn_stats(direction, hdg_err)
                ev.append(Event(s.t, "coach", self.name, self._summary(stats), stats))
            else:
                stats = self._turn_stats(direction, None)
                ev.append(Event(s.t, "coach", self.name,
                                f"Rolled out of the {direction} steep turn after only {abs(self.turned):.0f}°.", stats))
            self._reset_turn(s)
        return ev

    def _turn_stats(self, direction: str, hdg_err: float | None) -> dict:
        return {
            "direction": direction,
            "degrees_turned": round(abs(self.turned)),
            "rollout_heading_error": None if hdg_err is None else round(hdg_err),
            "altitude": self.alt.stats(), "airspeed": self.ias.stats(), "bank": self.bank.stats(),
            "alt_dev_range": [round(min(self.alt_samples or [0])), round(max(self.alt_samples or [0]))],
            "entry": {"alt": round(self.entry_alt), "ias": round(self.entry_ias), "hdg": round(self.entry_hdg)},
        }

    def _summary(self, st: dict) -> str:
        a, i, b = st["altitude"], st["airspeed"], st["bank"]
        tol = self.cfg["tolerances"]
        passed = (abs(a["max_dev"]) <= tol["steep_turn_alt_tol"]
                  and abs(i["max_dev"]) <= tol["steep_turn_ias_tol"]
                  and abs(b["max_dev"]) <= tol["steep_turn_bank_tol"]
                  and abs(st["rollout_heading_error"]) <= self.rollout_tol)
        return (f"Completed {st['direction']} steep turn. Altitude range {st['alt_dev_range'][0]:+d} to "
                f"{st['alt_dev_range'][1]:+d} ft (tol ±{tol['steep_turn_alt_tol']}), max airspeed deviation "
                f"{i['max_dev']:+.0f} kt, max bank deviation {b['max_dev']:+.0f}°, rollout heading error "
                f"{st['rollout_heading_error']:+d}°. Within ACS tolerances: {'yes' if passed else 'no'}.")

    def finish(self, s: FlightState) -> list[Event]:
        return [Event(s.t, "info", self.name, f"Steep turns ended after {self.turns_done} complete turn(s).",
                      {"turns_done": self.turns_done})]


class SlowFlight:
    name = "slow_flight"

    def __init__(self, s: FlightState, cfg: dict, target_kias: float | None = None):
        tol, cb = cfg["tolerances"], cfg["callouts"]
        self.target = float(target_kias or cfg["aircraft"]["slow_flight_kias"])
        self.entry_alt = s.alt_ft
        self.hdg_ref = s.hdg_deg
        self.hdg_tol = tol["slow_flight_hdg_tol"]
        self.alt = DeviationTracker("altitude", tol["slow_flight_alt_tol"], tol["slow_flight_alt_tol"],
                                    lambda d: f"{r10(d)} {'high' if d > 0 else 'low'}", cb)
        self.ias = DeviationTracker("airspeed", tol["slow_flight_ias_plus"], tol["slow_flight_ias_minus"],
                                    lambda d: (f"{max(1, round(abs(d)))} slow, watch the angle of attack" if d < 0
                                               else f"{round(d)} fast"), cb)
        self.hdg = DeviationTracker("heading", self.hdg_tol, self.hdg_tol,
                                    lambda d: f"heading, {r10(d)} {'right' if d > 0 else 'left'} of target", cb)
        self.established = False
        self.level_since: float | None = s.t
        self.turning = False
        self.stall_warnings = 0
        self.prev_stall = False
        self.t0 = s.t

    def update(self, s: FlightState) -> list[Event]:
        ev: list[Event] = []
        if not self.established and s.ias_kt <= self.target + self.ias.tol_hi:
            self.established = True
            ev.append(Event(s.t, "info", self.name, f"Established in slow flight at {s.ias_kt:.0f} kt.", {}))

        if (msg := self.alt.update(s.t, s.alt_ft - self.entry_alt)):
            ev.append(Event(s.t, "callout", self.name, msg, {"param": "altitude"}))
        if self.established and (msg := self.ias.update(s.t, s.ias_kt - self.target)):
            ev.append(Event(s.t, "callout", self.name, msg, {"param": "airspeed"}))

        # Heading is only held when wings level; a deliberate turn re-references it.
        if abs(s.bank_deg) > 5:
            self.turning = True
            self.level_since = None
        else:
            if self.level_since is None:
                self.level_since = s.t
            if self.turning and s.t - self.level_since > 2:
                self.hdg_ref, self.turning = s.hdg_deg, False
            if not self.turning and s.t - self.level_since > 3:
                if (msg := self.hdg.update(s.t, wrap180(s.hdg_deg - self.hdg_ref))):
                    ev.append(Event(s.t, "callout", self.name, msg, {"param": "heading"}))

        if s.stall_warn and not self.prev_stall:
            self.stall_warnings += 1
            ev.append(Event(s.t, "callout", self.name, "stall horn, relax the back pressure", {"param": "stall"}))
            ev.append(Event(s.t, "coach", self.name,
                            f"Stall warning activated during slow flight at {s.ias_kt:.0f} kt, "
                            f"{s.bank_deg:+.0f}° bank. Under the ACS that's unsatisfactory.", {"ias": s.ias_kt}))
        self.prev_stall = s.stall_warn
        return ev

    def finish(self, s: FlightState) -> list[Event]:
        stats = {"target_kias": self.target, "duration_s": round(s.t - self.t0),
                 "altitude": self.alt.stats(), "airspeed": self.ias.stats(), "heading": self.hdg.stats(),
                 "stall_warnings": self.stall_warnings}
        tol = (abs(self.alt.max_dev) <= self.alt.tol_hi and self.ias.time_out < 3 and self.stall_warnings == 0)
        text = (f"Slow flight finished after {stats['duration_s']} s at target {self.target:.0f} kt. "
                f"Max altitude deviation {self.alt.max_dev:+.0f} ft, airspeed out of tolerance for "
                f"{self.ias.time_out:.0f} s (max {self.ias.max_dev:+.0f} kt), max heading deviation "
                f"{self.hdg.max_dev:+.0f}°, stall warnings {self.stall_warnings}. "
                f"Within ACS tolerances: {'yes' if tol else 'no'}.")
        return [Event(s.t, "coach", self.name, text, stats)]


MANEUVERS = {"steep_turn": SteepTurn, "slow_flight": SlowFlight}


# ---------------------------------------------------------------- always-on monitor

class Monitor:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        tol, cb = cfg["tolerances"], cfg["callouts"]
        self.maneuver = None
        ball_cb = dict(cb, dwell_s=tol["ball_dwell_s"])
        self.ball = DeviationTracker("ball", tol["ball_threshold"], tol["ball_threshold"],
                                     lambda d: f"ball {'right, right' if d > 0 else 'left, left'} rudder", ball_cb)
        vref = cfg["aircraft"]["vref_kias"]
        self.vref = vref
        self.approach = DeviationTracker("approach_speed", tol["approach_fast_margin"], tol["approach_slow_margin"],
                                         lambda d: (f"{r10(d)} fast" if d > 0 else f"{max(1, round(abs(d)))} slow, nose down"), cb)
        self.prev: FlightState | None = None
        self.airborne_time = 0.0
        self.ball_out_time = 0.0

    # maneuver control ---------------------------------------------------
    def start_maneuver(self, name: str, s: FlightState, **kw) -> list[Event]:
        ev = self.end_maneuver(s)
        cls = MANEUVERS[name]
        self.maneuver = cls(s, self.cfg, **kw) if kw else cls(s, self.cfg)
        ref = f"entry altitude {s.alt_ft:.0f}, airspeed {s.ias_kt:.0f}, heading {s.hdg_deg:03.0f}"
        ev.append(Event(s.t, "info", name, f"Started {name.replace('_', ' ')}: {ref}.", {"kw": kw}))
        return ev

    def end_maneuver(self, s: FlightState) -> list[Event]:
        if not self.maneuver:
            return []
        ev = self.maneuver.finish(s)
        self.maneuver = None
        return ev

    @property
    def maneuver_name(self) -> str | None:
        return self.maneuver.name if self.maneuver else None

    # main update -----------------------------------------------------------
    def update(self, s: FlightState) -> list[Event]:
        ev: list[Event] = []
        p = self.prev
        dt = 0.0 if p is None else s.t - p.t

        if p is not None and p.on_ground and not s.on_ground:
            ev.append(Event(s.t, "info", "phase", f"Airborne at {s.ias_kt:.0f} kt.", {"ias": s.ias_kt}))
        if p is not None and not p.on_ground and s.on_ground:
            data = {"vs_fpm": round(p.vs_fpm), "ias": round(p.ias_kt), "bank": round(p.bank_deg, 1),
                    "pitch": round(p.pitch_deg, 1), "ball": round(p.ball, 2), "flaps": p.flaps_idx}
            ev.append(Event(s.t, "coach", "landing",
                            f"Touchdown at {p.ias_kt:.0f} kt, {p.vs_fpm:+.0f} fpm, pitch {p.pitch_deg:+.1f}°, "
                            f"bank {p.bank_deg:+.1f}°, ball {p.ball:+.2f}, flaps notch {p.flaps_idx} "
                            f"(vref {self.vref}).", data))
            ev += self.end_maneuver(s)

        if not s.on_ground and s.agl_ft > 20:
            self.airborne_time += dt
            if abs(s.ball) > self.ball.tol_hi:
                self.ball_out_time += dt
            if (msg := self.ball.update(s.t, s.ball)):
                ev.append(Event(s.t, "callout", "coordination", msg, {"ball": round(s.ball, 2)}))
            on_final = s.flaps_idx >= 1 and s.agl_ft < 800 and s.vs_fpm < -200 and not self.maneuver
            if on_final and (msg := self.approach.update(s.t, s.ias_kt - self.vref)):
                ev.append(Event(s.t, "callout", "approach", msg, {"ias": round(s.ias_kt)}))

        if self.maneuver and not s.on_ground:
            ev += self.maneuver.update(s)

        self.prev = s
        return ev

    def session_stats(self) -> dict:
        pct = 100 * self.ball_out_time / self.airborne_time if self.airborne_time else 0.0
        return {"airborne_s": round(self.airborne_time), "ball_out_pct": round(pct, 1),
                "coordination_callouts": self.ball.callouts, "approach_speed": self.approach.stats()}
