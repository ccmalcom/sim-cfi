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


# ---------------------------------------------------------------- glider maneuvers

def string_phrase(ball: float) -> str:
    """Coordination callout in glider words. The yaw string deflects opposite the ball, and the
    fix is the same rudder either way: step on the ball, push away from the tail of the string."""
    return "string left, right rudder" if ball > 0 else "string right, left rudder"


def _turn_coord(s: FlightState) -> float:
    """Ball relative to the turn: + = outside (skid), - = inside (slip). 0 when wings level."""
    if abs(s.bank_deg) < 10:
        return 0.0
    turn_sign = 1.0 if s.bank_deg > 0 else -1.0
    return -s.ball * turn_sign


def _coord_phrase(s: FlightState, d: float) -> str:
    turn = "right" if s.bank_deg > 0 else "left"
    if d > 0:
        return f"skidding, ease off the {turn} rudder"
    return f"slipping, more {turn} rudder"


class _Spread:
    """Running mean and standard deviation."""

    def __init__(self):
        self.n, self.sum, self.sq = 0, 0.0, 0.0

    def add(self, x: float):
        self.n += 1
        self.sum += x
        self.sq += x * x

    @property
    def mean(self) -> float:
        return self.sum / self.n if self.n else 0.0

    @property
    def sd(self) -> float:
        if self.n < 2:
            return 0.0
        return max(0.0, self.sq / self.n - self.mean ** 2) ** 0.5


class Aerotow:
    """Watches the tow from hook-up to a few seconds after release.

    MSFS doesn't hand the tow plane's position to this app, so height behind the tow plane is
    estimated: the tow plane climbs steadily, so the glider climbing faster or slower than its own
    recent average means it's moving up or down relative to the tow plane. Lateral position and
    boxing the wake need the tow plane's position and come later."""

    name = "aerotow"
    handles_coordination = False

    def __init__(self, s: FlightState, cfg: dict):
        tol, cb, ac = cfg["tolerances"], cfg["callouts"], cfg["aircraft"]
        self.cfg = cfg
        self.release_agl = ac["release_agl_ft"]
        self.release_tol = tol["release_agl_tol"]
        self.release_turn = ac.get("release_turn", "right")
        self.ball_thr = tol["ball_threshold"]
        vt = tol["tow_vertical_tol_ft"]
        self.vert = DeviationTracker("tow_height", vt, vt,
                                     lambda d: "high on tow, ease forward" if d > 0 else "low on tow, ease back", cb)
        self.t0 = s.t
        self.prev_t: float | None = None
        self.ema_vs: float | None = None
        self.drift = 0.0
        self.airborne_since: float | None = None
        self.tow_time = 0.0
        self.ball_out = 0.0
        self.max_bank = 0.0
        self.release_called = False
        self.release: dict | None = None
        self.turned = 0.0
        self.prev_hdg = s.hdg_deg
        self.turn_called = False
        self.done = False
        self.seen_tow = s.tow_connected

    def update(self, s: FlightState) -> list[Event]:
        ev: list[Event] = []
        dt = 0.0 if self.prev_t is None else s.t - self.prev_t
        self.prev_t = s.t
        if s.tow_connected:
            self.seen_tow = True
        if self.release is None:
            if self.seen_tow and not s.tow_connected:
                self.release = {"t": s.t, "agl": round(s.agl_ft), "ias": round(s.ias_kt)}
                self.prev_hdg, self.turned = s.hdg_deg, 0.0
                diff = s.agl_ft - self.release_agl
                ev.append(Event(s.t, "info", self.name,
                                f"Released at {s.agl_ft:.0f} ft AGL ({diff:+.0f} ft from planned), {s.ias_kt:.0f} kt.",
                                dict(self.release)))
                return ev
            self._on_tow(s, dt, ev)
            return ev
        # after release: the clearing turn
        self.turned += wrap180(s.hdg_deg - self.prev_hdg)
        self.prev_hdg = s.hdg_deg
        since = s.t - self.release["t"]
        want = 1.0 if self.release_turn == "right" else -1.0
        if not self.turn_called:
            if self.turned * want < -20:
                self.turn_called = True
                ev.append(Event(s.t, "callout", self.name, f"other way, turn {self.release_turn}",
                                {"param": "release_turn"}))
            elif since > 8 and abs(self.turned) < 15:
                self.turn_called = True
                ev.append(Event(s.t, "callout", self.name, f"clear {self.release_turn} and turn away from the tow plane",
                                {"param": "release_turn"}))
        if since >= 15:
            self.done = True
        return ev

    def _on_tow(self, s: FlightState, dt: float, ev: list[Event]):
        if s.on_ground:
            return
        if self.airborne_since is None:
            self.airborne_since = s.t
        self.tow_time += dt
        if abs(s.ball) > self.ball_thr:
            self.ball_out += dt
        self.max_bank = max(self.max_bank, abs(s.bank_deg))
        if not self.release_called and s.agl_ft >= self.release_agl:
            self.release_called = True
            ev.append(Event(s.t, "callout", self.name, "release height", {"param": "release", "agl": round(s.agl_ft)}))
        # Ignore the first few seconds after liftoff while the tow plane sets up its climb.
        if s.t - self.airborne_since < 8:
            self.ema_vs = s.vs_fpm
            return
        if self.ema_vs is None:
            self.ema_vs = s.vs_fpm
        self.ema_vs += (s.vs_fpm - self.ema_vs) * min(1.0, dt / 20.0)
        self.drift += (s.vs_fpm - self.ema_vs) / 60.0 * dt
        self.drift -= self.drift * min(1.0, dt / 30.0)  # forget slowly so the estimate can't wander off
        if (msg := self.vert.update(s.t, self.drift)):
            ev.append(Event(s.t, "callout", self.name, msg, {"param": "tow_height", "est_ft": round(self.drift)}))

    def _stats(self) -> dict:
        pct = 100 * self.ball_out / self.tow_time if self.tow_time else 0.0
        turn = None
        if self.release is not None:
            want = 1.0 if self.release_turn == "right" else -1.0
            if self.turned * want >= 15:
                turn = f"{self.release_turn}, {abs(self.turned):.0f}°"
            elif self.turned * want <= -15:
                turn = f"wrong way, {abs(self.turned):.0f}°"
            else:
                turn = "none"
        return {"tow_s": round(self.tow_time), "release": self.release, "planned_release_agl": self.release_agl,
                "est_height_vs_tow": self.vert.stats(), "string_out_pct": round(pct, 1),
                "max_bank": round(self.max_bank), "clearing_turn": turn}

    def finish(self, s: FlightState) -> list[Event]:
        st = self._stats()
        h = st["est_height_vs_tow"]
        pos = (f"Estimated height against the tow plane (from your climb versus the average climb): "
               f"max {h['max_dev']:+.0f} ft, {h['callouts']} callout(s) past ±{self.vert.tol_hi:.0f} ft.")
        coord = f"Yaw string out {st['string_out_pct']:.0f}% of the tow, max bank {st['max_bank']}°."
        if self.release:
            r = self.release
            ok = abs(r["agl"] - self.release_agl) <= self.release_tol
            text = (f"Aerotow complete: {st['tow_s']} s on tow, released at {r['agl']} ft AGL at {r['ias']} kt "
                    f"(planned {self.release_agl} ±{self.release_tol}: {'on target' if ok else 'off target'}). "
                    f"{pos} {coord} Clearing turn after release: {st['clearing_turn']}.")
        else:
            text = (f"Aerotow monitoring ended without a release detected, {st['tow_s']} s on tow, now "
                    f"{s.agl_ft:.0f} ft AGL. {pos} {coord}")
        return [Event(s.t, "coach", self.name, text, st)]


class Thermal:
    """Circling in lift: bank angle, airspeed and coordination."""

    name = "thermal"
    handles_coordination = True

    def __init__(self, s: FlightState, cfg: dict, target_kias: float | None = None):
        tol, cb, ac = cfg["tolerances"], cfg["callouts"], cfg["aircraft"]
        self.target = float(target_kias or ac["thermal_kias"])
        self.bmin, self.bmax = tol["thermal_bank_min"], tol["thermal_bank_max"]
        eps = 0.001
        self.bank = DeviationTracker("bank", eps, eps,
                                     lambda d: "too steep, shallow it a little" if d > 0
                                     else f"steepen it, {self.bmin} degrees or more", cb)
        self.ias = DeviationTracker("airspeed", tol["thermal_ias_plus"], tol["thermal_ias_minus"],
                                    lambda d: (f"{max(1, round(abs(d)))} slow, nose down a touch" if d < 0
                                               else f"{round(d)} fast, ease back"), cb)
        thr = tol["ball_threshold"]
        self.coord = DeviationTracker("coordination", thr, thr, lambda d: "coordination", dict(cb, dwell_s=tol["ball_dwell_s"]))
        self.t0, self.start_agl = s.t, s.agl_ft
        self.prev_t: float | None = None
        self.prev_hdg = s.hdg_deg
        self.turned = 0.0
        self.circling = False
        self.level_since: float | None = None
        self.circle_time = 0.0
        self.in_band = 0.0
        self.skid_time = 0.0
        self.slip_time = 0.0
        self.banks, self.speeds, self.climbs = _Spread(), _Spread(), _Spread()
        self.stall_warnings = 0
        self.prev_stall = False

    def update(self, s: FlightState) -> list[Event]:
        ev: list[Event] = []
        dt = 0.0 if self.prev_t is None else s.t - self.prev_t
        self.prev_t = s.t
        self.turned += wrap180(s.hdg_deg - self.prev_hdg)
        self.prev_hdg = s.hdg_deg
        absbank = abs(s.bank_deg)

        if absbank < 10:
            if self.level_since is None:
                self.level_since = s.t
            if self.circling and s.t - self.level_since > 4:
                self.circling = False
                ev.append(Event(s.t, "info", self.name, "Stopped circling.", {"turned": round(self.turned)}))
        else:
            self.level_since = None
            if not self.circling and absbank >= 15:
                self.circling = True

        if self.circling:
            self.circle_time += dt
            self.banks.add(absbank)
            self.speeds.add(s.ias_kt)
            self.climbs.add(s.vs_fpm)
            if self.bmin <= absbank <= self.bmax:
                self.in_band += dt
            dev = absbank - self.bmax if absbank > self.bmax else (absbank - self.bmin if absbank < self.bmin else 0.0)
            if (msg := self.bank.update(s.t, dev)):
                ev.append(Event(s.t, "callout", self.name, msg, {"param": "bank", "bank": round(absbank)}))
            if (msg := self.ias.update(s.t, s.ias_kt - self.target)):
                ev.append(Event(s.t, "callout", self.name, msg, {"param": "airspeed", "ias": round(s.ias_kt)}))
            c = _turn_coord(s)
            if c > self.coord.tol_hi:
                self.skid_time += dt
            elif c < -self.coord.tol_lo:
                self.slip_time += dt
            if self.coord.update(s.t, c):
                ev.append(Event(s.t, "callout", self.name, _coord_phrase(s, c), {"param": "coordination", "ball": round(s.ball, 2)}))
        else:  # not circling: let the trackers re-arm
            for tr in (self.bank, self.ias, self.coord):
                tr.update(s.t, 0.0)

        if s.stall_warn and not self.prev_stall:
            self.stall_warnings += 1
            ev.append(Event(s.t, "callout", self.name, "stall warning, nose down", {"param": "stall"}))
        self.prev_stall = s.stall_warn
        return ev

    def finish(self, s: FlightState) -> list[Event]:
        ct = self.circle_time or 1.0
        circles = abs(self.turned) / 360.0
        st = {"duration_s": round(s.t - self.t0), "circling_s": round(self.circle_time),
              "circles": round(circles, 1), "target_kias": self.target,
              "bank_mean": round(self.banks.mean, 1), "bank_sd": round(self.banks.sd, 1),
              "bank_in_band_pct": round(100 * self.in_band / ct), "bank_band": [self.bmin, self.bmax],
              "ias_mean": round(self.speeds.mean, 1), "airspeed": self.ias.stats(),
              "climb_fpm_mean": round(self.climbs.mean), "height_change_ft": round(s.agl_ft - self.start_agl),
              "skid_pct": round(100 * self.skid_time / ct), "slip_pct": round(100 * self.slip_time / ct),
              "stall_warnings": self.stall_warnings}
        text = (f"Thermalling finished: {st['circles']} circles in {st['circling_s']} s, height change "
                f"{st['height_change_ft']:+d} ft (average {st['climb_fpm_mean']:+d} fpm while circling). Bank averaged "
                f"{st['bank_mean']:.0f}° (spread ±{st['bank_sd']:.0f}°), inside {self.bmin}-{self.bmax}° for "
                f"{st['bank_in_band_pct']}% of the circling. Airspeed averaged {st['ias_mean']:.0f} kt against "
                f"{self.target:.0f}. Skidding {st['skid_pct']}% and slipping {st['slip_pct']}% of the time.")
        return [Event(s.t, "coach", self.name, text, st)]


class Pattern:
    """From pattern entry to touchdown: airspeed, low turns, coordination in the base-to-final
    turn, and how the airbrakes were used on final."""

    name = "pattern"
    handles_coordination = True

    def __init__(self, s: FlightState, cfg: dict):
        tol, cb, ac = cfg["tolerances"], cfg["callouts"], cfg["aircraft"]
        self.target = float(ac["pattern_kias"])
        self.low_agl = tol["pattern_low_agl"]
        self.max_bank = tol["pattern_max_bank"]
        self.ias = DeviationTracker("airspeed", tol["pattern_ias_plus"], tol["pattern_ias_minus"],
                                    lambda d: (f"{max(1, round(abs(d)))} slow, nose down, speed is your friend" if d < 0
                                               else f"{round(d)} fast"), cb)
        self.bank = DeviationTracker("bank", 0.001, 1e9, lambda d: "shallow the bank, you're low", cb)
        thr = tol["ball_threshold"]
        self.coord = DeviationTracker("coordination", thr, thr, lambda d: "coordination", dict(cb, dwell_s=1.0))
        self.t0 = s.t
        self.prev_t: float | None = None
        self.low_turn_max_bank = 0.0
        self.low_turn_skid = 0.0
        self.final_time = 0.0
        self.final_speeds = _Spread()
        self.brakes_open = 0.0
        self.brakes = _Spread()
        self.brake_moves = 0
        self.last_brake: float | None = None
        self.last_brake_dir = 0
        self.stall_warnings = 0
        self.prev_stall = False
        self.last = s

    def update(self, s: FlightState) -> list[Event]:
        ev: list[Event] = []
        dt = 0.0 if self.prev_t is None else s.t - self.prev_t
        self.prev_t = s.t
        self.last = s
        if (msg := self.ias.update(s.t, s.ias_kt - self.target)):
            ev.append(Event(s.t, "callout", self.name, msg, {"param": "airspeed", "ias": round(s.ias_kt)}))
        low = s.agl_ft < self.low_agl
        if low and abs(s.bank_deg) >= 10:
            self.low_turn_max_bank = max(self.low_turn_max_bank, abs(s.bank_deg))
        bank_dev = abs(s.bank_deg) - self.max_bank if low else -1.0
        if (msg := self.bank.update(s.t, bank_dev)):
            ev.append(Event(s.t, "callout", self.name, msg, {"param": "bank", "bank": round(s.bank_deg)}))
        c = _turn_coord(s) if low else 0.0
        if c > self.coord.tol_hi:
            self.low_turn_skid += dt
        if self.coord.update(s.t, c):
            ev.append(Event(s.t, "callout", self.name, _coord_phrase(s, c), {"param": "coordination", "ball": round(s.ball, 2)}))

        on_final = s.agl_ft < 500 and abs(s.bank_deg) < 10 and s.vs_fpm < 0
        if on_final:
            self.final_time += dt
            self.final_speeds.add(s.ias_kt)
            self.brakes.add(s.spoilers_pct)
            if s.spoilers_pct > 5:
                self.brakes_open += dt
            if self.last_brake is not None:
                step = s.spoilers_pct - self.last_brake
                if abs(step) >= 10:
                    d = 1 if step > 0 else -1
                    if d != self.last_brake_dir:
                        self.brake_moves += 1
                        self.last_brake_dir = d
            self.last_brake = s.spoilers_pct

        if s.stall_warn and not self.prev_stall:
            self.stall_warnings += 1
            ev.append(Event(s.t, "callout", self.name, "stall warning, nose down", {"param": "stall"}))
        self.prev_stall = s.stall_warn
        return ev

    def finish(self, s: FlightState) -> list[Event]:
        ft = self.final_time or 1.0
        st = {"duration_s": round(s.t - self.t0), "target_kias": self.target, "airspeed": self.ias.stats(),
              "final_s": round(self.final_time), "final_ias_mean": round(self.final_speeds.mean, 1),
              "low_turn_max_bank": round(self.low_turn_max_bank), "low_turn_skid_s": round(self.low_turn_skid, 1),
              "airbrakes_open_pct_of_final": round(100 * self.brakes_open / ft),
              "airbrakes_mean_pct": round(self.brakes.mean), "airbrake_adjustments": self.brake_moves,
              "stall_warnings": self.stall_warnings}
        if self.final_time and self.brakes_open == 0:
            brakes = "No airbrakes on final, so the glidepath was all judgment and pitch; was it high or low?"
        elif self.final_time:
            brakes = (f"Airbrakes open {st['airbrakes_open_pct_of_final']}% of final, averaging "
                      f"{st['airbrakes_mean_pct']}%, with {self.brake_moves} adjustment(s).")
        else:
            brakes = "No straight-in final segment was seen."
        text = (f"Pattern finished: airspeed target {self.target:.0f} kt, {st['final_ias_mean']:.0f} kt average "
                f"on final, max airspeed deviation {self.ias.max_dev:+.0f} kt. Steepest turn below "
                f"{self.low_agl} ft AGL {st['low_turn_max_bank']}° (limit {self.max_bank}°), skidding in low "
                f"turns for {st['low_turn_skid_s']:.0f} s. {brakes}")
        return [Event(s.t, "coach", self.name, text, st)]


MANEUVERS_BY_TYPE = {
    "airplane": MANEUVERS,
    "glider": {"aerotow": Aerotow, "thermal": Thermal, "pattern": Pattern},
}


# ---------------------------------------------------------------- always-on monitor

class Monitor:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        tol, cb = cfg["tolerances"], cfg["callouts"]
        self.glider = cfg["aircraft"].get("type") == "glider"
        self.maneuvers = MANEUVERS_BY_TYPE["glider" if self.glider else "airplane"]
        self.maneuver = None
        ball_cb = dict(cb, dwell_s=tol["ball_dwell_s"])
        ball_phrase = string_phrase if self.glider else (
            lambda d: f"ball {'right, right' if d > 0 else 'left, left'} rudder")
        self.ball = DeviationTracker("ball", tol["ball_threshold"], tol["ball_threshold"], ball_phrase, ball_cb)
        if self.glider:
            vref = cfg["aircraft"]["pattern_kias"]
            fast, slow = tol["pattern_ias_plus"], tol["pattern_ias_minus"]
        else:
            vref = cfg["aircraft"]["vref_kias"]
            fast, slow = tol["approach_fast_margin"], tol["approach_slow_margin"]
        self.vref = vref
        self.approach = DeviationTracker("approach_speed", fast, slow,
                                         lambda d: (f"{r10(d)} fast" if d > 0 else f"{max(1, round(abs(d)))} slow, nose down"), cb)
        self.prev: FlightState | None = None
        self.airborne_time = 0.0
        self.ball_out_time = 0.0

    # maneuver control ---------------------------------------------------
    def start_maneuver(self, name: str, s: FlightState, **kw) -> list[Event]:
        if name not in self.maneuvers:
            kind = "glider" if self.glider else "airplane"
            return [Event(s.t, "info", name, f"{name.replace('_', ' ')} isn't available in {kind} mode "
                          f"(available: {', '.join(self.maneuvers)}).", {})]
        ev = self.end_maneuver(s)
        cls = self.maneuvers[name]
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
            if self.glider:
                data = {"vs_fpm": round(p.vs_fpm), "ias": round(p.ias_kt), "bank": round(p.bank_deg, 1),
                        "pitch": round(p.pitch_deg, 1), "ball": round(p.ball, 2), "airbrakes_pct": round(p.spoilers_pct)}
                ev.append(Event(s.t, "coach", "landing",
                                f"Touchdown at {p.ias_kt:.0f} kt, {p.vs_fpm:+.0f} fpm, pitch {p.pitch_deg:+.1f}°, "
                                f"bank {p.bank_deg:+.1f}°, ball {p.ball:+.2f}, airbrakes {p.spoilers_pct:.0f}% "
                                f"(pattern speed {self.vref}).", data))
            else:
                data = {"vs_fpm": round(p.vs_fpm), "ias": round(p.ias_kt), "bank": round(p.bank_deg, 1),
                        "pitch": round(p.pitch_deg, 1), "ball": round(p.ball, 2), "flaps": p.flaps_idx}
                ev.append(Event(s.t, "coach", "landing",
                                f"Touchdown at {p.ias_kt:.0f} kt, {p.vs_fpm:+.0f} fpm, pitch {p.pitch_deg:+.1f}°, "
                                f"bank {p.bank_deg:+.1f}°, ball {p.ball:+.2f}, flaps notch {p.flaps_idx} "
                                f"(vref {self.vref}).", data))
            ev += self.end_maneuver(s)

        # Glider: watch the tow automatically from hook-up.
        if (self.glider and s.tow_connected and self.maneuver is None
                and (p is None or not p.tow_connected)):
            ev += self.start_maneuver("aerotow", s)

        if not s.on_ground and s.agl_ft > 20:
            self.airborne_time += dt
            if abs(s.ball) > self.ball.tol_hi:
                self.ball_out_time += dt
            own_coord = self.maneuver is not None and getattr(self.maneuver, "handles_coordination", False)
            if not own_coord and (msg := self.ball.update(s.t, s.ball)):
                ev.append(Event(s.t, "callout", "coordination", msg, {"ball": round(s.ball, 2)}))
            if self.glider:
                on_final = (s.agl_ft < 500 and s.vs_fpm < -150 and abs(s.bank_deg) < 10
                            and not s.tow_connected and not self.maneuver)
            else:
                on_final = s.flaps_idx >= 1 and s.agl_ft < 800 and s.vs_fpm < -200 and not self.maneuver
            if on_final and (msg := self.approach.update(s.t, s.ias_kt - self.vref)):
                ev.append(Event(s.t, "callout", "approach", msg, {"ias": round(s.ias_kt)}))

        if self.maneuver and not s.on_ground:
            ev += self.maneuver.update(s)
            if getattr(self.maneuver, "done", False):
                ev += self.end_maneuver(s)

        self.prev = s
        return ev

    def session_stats(self) -> dict:
        pct = 100 * self.ball_out_time / self.airborne_time if self.airborne_time else 0.0
        return {"mode": "glider" if self.glider else "airplane",
                "airborne_s": round(self.airborne_time), "ball_out_pct": round(pct, 1),
                "coordination_callouts": self.ball.callouts, "approach_speed": self.approach.stats()}
