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

    def as_dict(self) -> dict:
        return asdict(self)

    def brief(self) -> str:
        side = "right" if self.ball > 0 else "left"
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


class SimConnectSource:
    """Reads SimVars through Python-SimConnect (pip install SimConnect). Windows only."""

    def __init__(self, cfg: dict):
        from SimConnect import SimConnect  # imported lazily so tests run anywhere
        from SimConnect.RequestList import Request

        self.cfg = cfg
        self.sm = SimConnect()
        # _time is the library's cache window in ms; keep it below our poll period.
        period_ms = int(1000 / cfg["sim"]["poll_hz"] * 0.8)
        self.reqs = {
            field: Request((name.encode(), unit.encode()), self.sm, _time=period_ms)
            for field, name, unit in SIMVARS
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
