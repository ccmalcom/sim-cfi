"""Reading flight state from MSFS (SimConnect) or from a scripted fake for offline testing."""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, fields


@dataclass
class FlightState:
    t: float = 0.0              # seconds since session start
    alt_ft: float = 0.0         # indicated altitude
    agl_ft: float = 0.0
    ias_kt: float = 0.0
    gs_kt: float = 0.0
    vs_fpm: float = 0.0
    bank_deg: float = 0.0       # positive = right wing down (normalized below)
    pitch_deg: float = 0.0      # positive = nose up (normalized below)
    hdg_deg: float = 0.0        # magnetic
    rpm: float = 0.0
    flaps_idx: int = 0
    ball: float = 0.0           # -1..1, positive = ball right of center
    on_ground: bool = True
    stall_warn: bool = False
    lat: float = 0.0
    lon: float = 0.0
    spoilers_pct: float = 0.0   # glider airbrakes, 0 closed .. 100 full (glider mode only)
    tow_connected: bool = False  # tow rope attached (glider mode only)

    def as_dict(self) -> dict:
        return asdict(self)

    def brief(self, glider: bool = False) -> str:
        side = "right" if self.ball > 0 else "left"
        if glider:
            string = "left" if self.ball > 0 else "right"  # the yaw string deflects opposite the ball
            return (f"alt {self.alt_ft:.0f} ft MSL ({self.agl_ft:.0f} AGL), IAS {self.ias_kt:.0f} kt, "
                    f"VS {self.vs_fpm:+.0f} fpm, bank {self.bank_deg:+.0f}° (+=right), "
                    f"pitch {self.pitch_deg:+.1f}°, hdg {self.hdg_deg:03.0f}°, "
                    f"airbrakes {self.spoilers_pct:.0f}%, {'on tow' if self.tow_connected else 'free flight'}, "
                    f"ball {abs(self.ball):.2f} {side} (yaw string {string}), "
                    f"{'on ground' if self.on_ground else 'airborne'}"
                    f"{', STALL WARNING' if self.stall_warn else ''}")
        return (f"alt {self.alt_ft:.0f} ft MSL ({self.agl_ft:.0f} AGL), IAS {self.ias_kt:.0f} kt, "
                f"VS {self.vs_fpm:+.0f} fpm, bank {self.bank_deg:+.0f}° (+=right), "
                f"pitch {self.pitch_deg:+.1f}°, hdg {self.hdg_deg:03.0f}°, RPM {self.rpm:.0f}, "
                f"flaps notch {self.flaps_idx}, ball {abs(self.ball):.2f} {side}, "
                f"{'on ground' if self.on_ground else 'airborne'}"
                f"{', STALL WARNING' if self.stall_warn else ''}")


FIELDS = [f.name for f in fields(FlightState)]

# (field, SimVar name, unit). Units are requested explicitly so we never get radians by surprise.
SIMVARS = [
    ("alt_ft", "INDICATED ALTITUDE", "Feet"),
    ("agl_ft", "PLANE ALT ABOVE GROUND", "Feet"),
    ("ias_kt", "AIRSPEED INDICATED", "Knots"),
    ("gs_kt", "GROUND VELOCITY", "Knots"),
    ("vs_fpm", "VERTICAL SPEED", "Feet per minute"),
    ("bank_deg", "PLANE BANK DEGREES", "Degrees"),
    ("pitch_deg", "PLANE PITCH DEGREES", "Degrees"),
    ("hdg_deg", "PLANE HEADING DEGREES MAGNETIC", "Degrees"),
    ("rpm", "GENERAL ENG RPM:1", "Rpm"),
    ("flaps_idx", "FLAPS HANDLE INDEX", "Number"),
    ("ball", "TURN COORDINATOR BALL", "Position"),
    ("on_ground", "SIM ON GROUND", "Bool"),
    ("stall_warn", "STALL WARNING", "Bool"),
    ("lat", "PLANE LATITUDE", "Degrees"),
    ("lon", "PLANE LONGITUDE", "Degrees"),
]

# Only requested in glider mode, so the airplane setup reads exactly what it always has.
GLIDER_SIMVARS = [
    ("spoilers_pct", "SPOILERS HANDLE POSITION", "Percent"),
    ("tow_connected", "TOW CONNECTION", "Bool"),
]


class SimConnectSource:
    """Reads SimVars through Python-SimConnect (pip install SimConnect). Windows only."""

    def __init__(self, cfg: dict):
        from SimConnect import SimConnect  # imported lazily so tests run anywhere
        from SimConnect.RequestList import Request

        self.cfg = cfg
        self.sm = SimConnect()
        # _time is the library's cache window in ms; keep it below our poll period.
        period_ms = int(1000 / cfg["sim"]["poll_hz"] * 0.8)
        simvars = SIMVARS + (GLIDER_SIMVARS if cfg["aircraft"].get("type") == "glider" else [])
        self.reqs = {
            field: Request((name.encode(), unit.encode()), self.sm, _time=period_ms)
            for field, name, unit in simvars
        }

    def raw(self) -> dict:
        out = {}
        for field, req in self.reqs.items():
            try:
                out[field] = req.value
            except Exception as e:  # one bad SimVar shouldn't kill the loop
                out[field] = None
                out.setdefault("_errors", []).append(f"{field}: {e}")
        return out

    def read(self, t: float) -> FlightState:
        r = self.raw()
        # SimConnect sometimes returns None for a SimVar (no reply inside the cache window).
        # Carry the last good value forward; falling back to the dataclass defaults would turn
        # one dropped sample into on_ground=True / IAS 0, i.e. a phantom touchdown in cruise.
        last = getattr(self, "_last_raw", None)
        if last is None:
            last = self._last_raw = {}
        s = FlightState(t=t)
        for field in FIELDS:
            if field == "t":
                continue
            v = r.get(field)
            if v is None:
                v = last.get(field)
            else:
                last[field] = v
            if v is None:
                continue
            setattr(s, field, type(getattr(s, field))(v))
        # MSFS sign conventions: bank is positive for LEFT wing down, pitch positive for NOSE DOWN.
        # Normalize to the intuitive convention. `probe` lets you confirm on your install.
        if self.cfg["sim"]["invert_bank"]:
            s.bank_deg = -s.bank_deg
        if self.cfg["sim"]["invert_pitch"]:
            s.pitch_deg = -s.pitch_deg
        s.hdg_deg %= 360
        full = self.cfg["sim"]["ball_full_scale"] or 127.0
        b = max(-1.0, min(1.0, s.ball / full))
        s.ball = b if self.cfg["sim"]["ball_right_positive"] else -b
        return s

    def close(self):
        try:
            self.sm.exit()
        except Exception:
            pass


class FakeSource:
    """Scripted flight for offline testing: cruise, a left steep turn with an altitude
    excursion, a sloppy rollout, then some uncoordinated flight."""

    def __init__(self, cfg: dict, speedup: float = 1.0):
        self.cfg = cfg
        self.speedup = speedup

    def read(self, t: float) -> FlightState:
        t *= self.speedup
        s = FlightState(t=t, alt_ft=3000, agl_ft=2200, ias_kt=95, gs_kt=95, rpm=2300,
                        hdg_deg=360.0, on_ground=False, lat=39.83, lon=-86.29)
        if 10 <= t < 50:   # 360° left steep turn over ~36 s (10 deg/s), entry/exit 2 s each
            phase = t - 10
            if phase < 2:
                bank = -22.5 * phase
            elif phase < 38:
                bank = -45
            else:
                bank = -45 + 22.5 * (phase - 38)
            # heading change: integrate ~10°/s while established
            turned = min(360 + 15, max(0.0, (phase - 1) * 10.4))  # overshoots rollout by ~15°
            s.bank_deg = bank
            s.hdg_deg = (360 - turned) % 360
            # climbs 150 ft in the middle of the turn, then recovers
            s.alt_ft = 3000 + 150 * math.sin(math.pi * min(1, max(0, (phase - 8) / 20)))
            s.ias_kt = 90
            if 18 < phase < 26:
                s.bank_deg = -52  # overbanking
        if 60 <= t < 70:
            s.ball = 0.6  # ball right, needs right rudder
        return s

    def close(self):
        pass


class FakeGliderSource:
    """Scripted glider flight for offline testing: aerotow with a climb above the tow, release
    at about 520 ft AGL (a short tow keeps the script short) with a right clearing turn, a thermal
    with a shallow and a skidding stretch, then a pattern with airbrakes on final and a touchdown."""

    def __init__(self, cfg: dict, speedup: float = 1.0):
        self.cfg = cfg
        self.speedup = speedup

    def read(self, t: float) -> FlightState:
        t *= self.speedup
        field = 870.0  # roughly I99's elevation
        s = FlightState(t=t, hdg_deg=270.0, lat=40.23, lon=-85.64)
        if t < 5:  # on the ground, hooked up
            s.alt_ft, s.agl_ft, s.on_ground, s.tow_connected = field, 0, True, True
            return s
        if t < 70:  # on tow, climbing 500 fpm at 65 kt (2.5 s of ground roll first)
            climb = max(0.0, t - 7.5) * 500 / 60
            s.alt_ft, s.agl_ft = field + climb, climb
            s.on_ground = t < 7.5
            s.ias_kt, s.vs_fpm, s.tow_connected = 65, 500 if t >= 7.5 else 0, True
            if 25 <= t < 33:  # climbs above the tow: +800 fpm for 8 s, about 105 ft high
                s.vs_fpm = 1300
                s.alt_ft += (t - 25) * 800 / 60
                s.agl_ft += (t - 25) * 800 / 60
            elif 33 <= t < 41:  # works back down into position
                s.vs_fpm = -300
                s.alt_ft += (41 - t) * 800 / 60
                s.agl_ft += (41 - t) * 800 / 60
            return s
        release_agl = (70 - 7.5) * 500 / 60  # ~520 ft scripted; tests set release_agl_ft to match
        s.on_ground = False
        if t < 80:  # released, clearing turn to the right
            phase = t - 70
            s.agl_ft = release_agl - phase * 4
            s.ias_kt, s.vs_fpm = 52, -200
            s.bank_deg = min(30, phase * 15)
            s.hdg_deg = (270 + max(0.0, phase - 1) * 9) % 360
        elif t < 200:  # thermalling left: 36 s circles
            phase = t - 80
            s.agl_ft = release_agl - 40 + phase * 3  # ~180 fpm climb
            s.ias_kt, s.vs_fpm = 50, 180
            s.bank_deg = -35
            s.hdg_deg = (360 - phase * 10) % 360
            if 40 <= phase < 55:
                s.bank_deg = -20   # too shallow
            if 80 <= phase < 90:
                s.ball = 0.6       # ball right, outside of a left turn: skidding
        elif t < 300:  # pattern: downwind, base, final with airbrakes, flare
            phase = t - 200
            s.agl_ft = max(0.0, 900 - phase * 9.2)
            s.ias_kt, s.vs_fpm = 56, -550
            s.hdg_deg = 90.0
            if 40 <= phase < 52:   # base to final, left turn
                s.bank_deg = -25
                s.hdg_deg = (90 - (phase - 40) * 7.5) % 360
            elif phase >= 52:
                s.hdg_deg = 0.0
                s.spoilers_pct = 50
                if 70 <= phase < 78:
                    s.ias_kt = 48    # slow on final
            if s.agl_ft <= 0:
                s.on_ground, s.vs_fpm, s.ias_kt = True, 0, 40
        else:
            s.agl_ft, s.on_ground, s.ias_kt, s.hdg_deg = 0, True, 0, 0.0
        s.alt_ft = field + s.agl_ft
        return s

    def close(self):
        pass


class Poller(threading.Thread):
    """Polls the source in the background, keeps a rolling history and hands every sample
    to the session logger."""

    def __init__(self, source, cfg: dict, on_sample=None):
        super().__init__(daemon=True)
        self.source = source
        self.period = 1.0 / cfg["sim"]["poll_hz"]
        self.history: deque[FlightState] = deque(maxlen=int(cfg["sim"]["history_s"] * cfg["sim"]["poll_hz"]))
        self.on_sample = on_sample
        self.lock = threading.Lock()
        self.stop_evt = threading.Event()
        self.t0 = time.monotonic()
        self.last_error: str | None = None

    def run(self):
        while not self.stop_evt.is_set():
            start = time.monotonic()
            try:
                s = self.source.read(start - self.t0)
                with self.lock:
                    self.history.append(s)
                if self.on_sample:
                    self.on_sample(s)
                self.last_error = None
            except Exception as e:
                self.last_error = str(e)
            self.stop_evt.wait(max(0.0, self.period - (time.monotonic() - start)))

    def latest(self) -> FlightState | None:
        with self.lock:
            return self.history[-1] if self.history else None

    def recent(self, seconds: float) -> list[FlightState]:
        with self.lock:
            if not self.history:
                return []
            cutoff = self.history[-1].t - seconds
            return [s for s in self.history if s.t >= cutoff]

    def stop(self):
        self.stop_evt.set()
        self.source.close()
