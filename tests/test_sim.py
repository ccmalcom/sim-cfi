"""SimConnectSource must not invent a touchdown when a SimVar read comes back empty."""
from sim_cfi import config as config_mod
from sim_cfi.monitor import Monitor
from sim_cfi.sim import SimConnectSource


class _StubSource(SimConnectSource):
    """SimConnectSource with the SimConnect connection replaced by scripted raw readings."""

    def __init__(self, cfg, readings):
        self.cfg = cfg
        self._readings = iter(readings)

    def raw(self):
        return next(self._readings)


CRUISE = {"alt_ft": 2500.0, "agl_ft": 1700.0, "ias_kt": 100.0, "gs_kt": 100.0, "vs_fpm": 0.0,
          "bank_deg": 0.0, "pitch_deg": 0.0, "hdg_deg": 180.0, "rpm": 2300.0, "flaps_idx": 0,
          "ball": 0.0, "on_ground": 0, "stall_warn": 0, "lat": 39.8, "lon": -86.2}


def test_dropped_simvars_carry_forward():
    cfg = config_mod.load("does-not-exist.toml")
    dropped = dict(CRUISE, on_ground=None, ias_kt=None, agl_ft=None)
    src = _StubSource(cfg, [CRUISE, dropped, CRUISE])
    monitor = Monitor(cfg)
    events = []
    for i in range(3):
        s = src.read(float(i))
        assert not s.on_ground
        assert s.ias_kt == 100.0
        events += monitor.update(s)
    assert not [e for e in events if e.source in ("landing", "phase")]
