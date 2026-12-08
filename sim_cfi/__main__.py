"""python -m sim_cfi <command>

  probe      print live SimVars to verify the connection, units and sign conventions
  discover   print HOTAS button presses so you can fill in config.toml
  fly        run a session (add --fake to test without MSFS, --no-voice for callouts only)
  debrief    debrief the latest (or a given) session with Claude Code
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

from . import config as config_mod


def cmd_probe(cfg, args):
    from .sim import SimConnectSource

    src = SimConnectSource(cfg)
    print("Connected. Ctrl+C to stop. Checks: bank should be + in a RIGHT bank, pitch + nose UP,")
    print("ball + when the ball is RIGHT of center (e.g. left rudder in level flight).\n")
    t0 = time.monotonic()
    try:
        while True:
            s = src.read(time.monotonic() - t0)
            print("\r" + s.brief() + "   ", end="", flush=True)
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
    from .sim import FakeSource, SimConnectSource

    if args.silent:
        cfg["callouts"]["silent_mode"] = True
    source = FakeSource(cfg, speedup=args.speedup) if args.fake else SimConnectSource(cfg)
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
    debrief.run(session, cfg)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="sim_cfi", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.toml")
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
    cfg = config_mod.load(args.config)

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
