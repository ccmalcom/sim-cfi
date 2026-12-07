"""Reads HOTAS buttons through pygame (same approach as the AC8 bridge). MSFS keeps reading
the same devices, so only use buttons that are unbound in MSFS."""
from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")  # read while MSFS has focus
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

ACTIONS = ("ptt", "steep_turn", "slow_flight", "end_maneuver", "aerotow", "thermal", "pattern")


def _open_joysticks():
    import pygame

    pygame.init()
    pygame.joystick.init()
    return [pygame.joystick.Joystick(i) for i in range(pygame.joystick.get_count())]


def discover():
    """Print every button press with device name and index, like ac8_hotas_bridge.py --discover."""
    import pygame

    sticks = _open_joysticks()
    if not sticks:
        print("No joysticks found.")
        return
    for js in sticks:
        print(f"  [{js.get_instance_id()}] {js.get_name()}  ({js.get_numbuttons()} buttons)")
    print("\nPress buttons (Ctrl+C to quit). Pick ones that are UNBOUND in MSFS.\n")
    prev = {js.get_instance_id(): [0] * js.get_numbuttons() for js in sticks}
    try:
        while True:
            pygame.event.pump()
            for js in sticks:
                iid = js.get_instance_id()
                for b in range(js.get_numbuttons()):
                    v = js.get_button(b)
                    if v and not prev[iid][b]:
                        print(f"  device='{js.get_name()}'  button={b}")
                    prev[iid][b] = v
            time.sleep(0.01)
    except KeyboardInterrupt:
        pass


class Controls(threading.Thread):
    """Calls on_action(action, pressed: bool) on button edges."""

    def __init__(self, cfg: dict, on_action):
        super().__init__(daemon=True)
        self.cfg = cfg["controls"]
        self.on_action = on_action
        self.stop_evt = threading.Event()
        self.bindings: list[tuple[str, object, int]] = []

    def _bind(self, sticks):
        for action in ACTIONS:
            dev_sub = self.cfg.get(f"{action}_device") or self.cfg.get("device_name_contains", "")
            btn = int(self.cfg.get(f"{action}_button", -1))
            if btn < 0:
                continue
            match = [js for js in sticks if dev_sub.lower() in js.get_name().lower()]
            if not match:
                print(f"[controls] no device matching '{dev_sub}' for {action}")
                continue
            self.bindings.append((action, match[0], btn))
            print(f"[controls] {action}: {match[0].get_name()} button {btn}")

    def run(self):
        try:
            import pygame

            sticks = _open_joysticks()
        except Exception as e:
            print(f"[controls] pygame unavailable: {e}")
            return
        self._bind(sticks)
        if not self.bindings:
            print("[controls] no buttons bound; run `python -m sim_cfi discover` and fill in config.toml")
            return
        state = {(a, b): False for a, _, b in self.bindings}
        while not self.stop_evt.is_set():
            pygame.event.pump()
            for action, js, b in self.bindings:
                v = bool(js.get_button(b))
                if v != state[(action, b)]:
                    state[(action, b)] = v
                    self.on_action(action, v)
            time.sleep(0.01)

    def stop(self):
        self.stop_evt.set()
