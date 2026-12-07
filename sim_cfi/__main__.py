"""python -m sim_cfi <command>

  probe      print live SimVars to verify the connection, units and sign conventions
  discover   print HOTAS button presses so you can fill in config.toml
  fly        run a session (add --fake to test without MSFS, --no-voice for callouts only)
  debrief    debrief the latest (or a given) session with Claude Code

Add --glider before the command for glider mode, e.g. `python -m sim_cfi --glider fly`.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from . import config as config_mod


def cmd_probe(cfg, args):
    from .sim import SimConnectSource

    src = SimConnectSource(cfg)
    glider = config_mod.is_glider(cfg)
    print("Connected. Ctrl+C to stop. Checks: bank should be + in a RIGHT bank, pitch + nose UP,")
    print("ball + when the ball is RIGHT of center (e.g. left rudder in level flight).\n")
    t0 = time.monotonic()
    try:
        while True:
            s = src.read(time.monotonic() - t0)
            print("\r" + s.brief(glider=glider) + "   ", end="", flush=True)
            raw = src.raw()
            if raw.get("_errors"):
                print("\n", raw["_errors"])
            time.sleep(0.5)
    except KeyboardInterrupt:
        print()
    finally:
        src.close()


def cmd_fly(cfg, args):
    from .app import App
    from .sim import FakeGliderSource, FakeSource, SimConnectSource

    if args.silent:
        cfg["callouts"]["silent_mode"] = True
    if args.fake:
        fake = FakeGliderSource if config_mod.is_glider(cfg) else FakeSource
        source = fake(cfg, speedup=args.speedup)
    else:
        source = SimConnectSource(cfg)
    app = App(cfg, source, voice=not args.no_voice)
    session = asyncio.run(app.run(duration=args.duration))
    print(f"\nSession saved to {session}")
    if args.debrief or (args.duration is None and input("Run the debrief now? [Y/n] ").strip().lower() != "n"):
        from . import debrief

        debrief.run(Path(session), cfg)
    else:
        print(f"Debrief later with: python -m sim_cfi debrief {session}")


def cmd_debrief(cfg, args):
    from . import debrief

    root = Path(cfg["debrief"]["sessions_dir"])
    session = Path(args.session) if args.session else max(root.iterdir(), key=lambda p: p.name)
    # Debrief a session in the mode it was flown, so glider notes stay with glider notes.
    meta_p = session / "meta.json"
    mode = json.loads(meta_p.read_text()).get("mode") if meta_p.exists() else None
    if mode and mode != ("glider" if config_mod.is_glider(cfg) else "airplane"):
        cfg = config_mod.load(args.config, glider=(mode == "glider"))
    debrief.run(session, cfg)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="sim_cfi", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--glider", action="store_true", help="glider mode (DG-1001E, aerotow, thermals, glider notes)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe")
    sub.add_parser("discover")
    f = sub.add_parser("fly")
    f.add_argument("--fake", action="store_true", help="scripted flight, no MSFS needed")
    f.add_argument("--speedup", type=float, default=1.0, help="fake flight time multiplier")
    f.add_argument("--no-voice", action="store_true", help="local callouts only, no AI instructor")
    f.add_argument("--silent", action="store_true", help="no in-flight callouts; log and debrief only")
    f.add_argument("--duration", type=float, default=None, help="stop after N seconds (testing)")
    f.add_argument("--debrief", action="store_true", help="run the debrief automatically at the end")
    d = sub.add_parser("debrief")
    d.add_argument("session", nargs="?")
    args = ap.parse_args(argv)
    cfg = config_mod.load(args.config, glider=True if args.glider else None)

    if args.cmd == "probe":
        cmd_probe(cfg, args)
    elif args.cmd == "discover":
        from .controls import discover

        discover()
    elif args.cmd == "fly":
        cmd_fly(cfg, args)
    elif args.cmd == "debrief":
        cmd_debrief(cfg, args)


if __name__ == "__main__":
    sys.exit(main())
