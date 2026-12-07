"""Wires everything together for a flight session."""
from __future__ import annotations

import asyncio
import sys
import time
from collections import deque

from .instructor import ToolHost
from .local_voice import LocalVoice
from .logger import SessionLog
from .monitor import Event, Monitor
from .sim import Poller


HELP = """Console commands:  s = steep turns   f [kias] = slow flight   e = end maneuver
                   m <note> = mark for debrief   ? <question> = type a question to the CFI
                   q = quit (then run the debrief)"""

GLIDER_HELP = """Glider mode. Aerotow is watched automatically from hook-up to just after release.
Console commands:  t = aerotow (if it didn't start by itself)   c [kias] = thermalling
                   p = pattern (ends at touchdown)   e = end maneuver
                   m <note> = mark for debrief   ? <question> = type a question to the CFI
                   q = quit (then run the debrief)"""


class App:
    def __init__(self, cfg: dict, source, voice: bool = True):
        self.cfg = cfg
        self.voice_on = voice and cfg["voice"]["enabled"]
        self.silent = cfg["callouts"]["silent_mode"]
        self.glider = cfg["aircraft"].get("type") == "glider"
        self.help = GLIDER_HELP if self.glider else HELP
        self.log = SessionLog(cfg["debrief"]["sessions_dir"],
                              {"mode": "glider" if self.glider else "airplane",
                               "aircraft": cfg["aircraft"], "started": time.strftime("%Y-%m-%d %H:%M"),
                               "voice_backend": cfg["voice"]["backend"] if self.voice_on else None,
                               "silent_mode": self.silent})
        self.poller = Poller(source, cfg, on_sample=self.log.sample)
        self.monitor = Monitor(cfg)
        self.local = LocalVoice(cfg["callouts"]["voice_rate"])
        self.events: deque[Event] = deque(maxlen=500)
        self.pending_coach: deque[tuple[float, str]] = deque()
        self.last_coach = 0.0
        self.tools = ToolHost(self)
        self.backend = None
        self.player = None
        self.mic = None
        self.ptt_active = False
        self.ptt_release: asyncio.Event | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.quit = asyncio.Event()

    # ---------------------------------------------------------------- public API (tools + controls)
    def start_maneuver(self, name: str, from_tool: bool = True, **kw) -> list[Event]:
        s = self.poller.latest()
        if s is None:
            return []
        ev = self.monitor.start_maneuver(name, s, **kw)
        self._handle(ev, forward=not from_tool)
        return ev

    def end_maneuver(self, from_tool: bool = True) -> list[Event]:
        s = self.poller.latest()
        if s is None:
            return []
        ev = self.monitor.end_maneuver(s)
        self._handle(ev, forward=not from_tool)
        return ev

    def mark(self, note: str):
        s = self.poller.latest()
        t = s.t if s else 0.0
        self._handle([Event(t, "info", "mark", note, {})], forward=False)

    def recent_events(self, seconds: float) -> list[Event]:
        s = self.poller.latest()
        if not s:
            return []
        return [e for e in self.events if e.t >= s.t - seconds and e.kind != "info"]

    # ---------------------------------------------------------------- event handling
    def _handle(self, events: list[Event], forward: bool = True):
        for e in events:
            self.events.append(e)
            self.log.event(e)
            if e.kind == "callout" and not self.silent:
                self.local.say(e.text)
            elif e.kind == "coach":
                print(f"  [coach] {e.text}")
                if forward and self.voice_on and not self.silent:
                    self.pending_coach.append((time.monotonic(), e.text))
            elif e.kind == "info":
                print(f"  [info] {e.text}")

    def _on_transcript(self, who: str, text: str):
        s = self.poller.latest()
        print(f"  {who}: {text.strip()}")
        self.log.transcript(who, text, s.t if s else None)

    # ---------------------------------------------------------------- loops
    async def _monitor_loop(self):
        period = 1.0 / self.cfg["sim"]["poll_hz"]
        last_t = None
        warned = False
        while not self.quit.is_set():
            s = self.poller.latest()
            if s is not None and s.t != last_t:
                last_t = s.t
                self._handle(self.monitor.update(s))
            if self.poller.last_error and not warned:
                print(f"[sim] {self.poller.last_error}")
                warned = True
            await asyncio.sleep(period)

    async def _coach_loop(self):
        gap = self.cfg["voice"]["coaching_min_gap_s"]
        while not self.quit.is_set():
            await asyncio.sleep(0.5)
            now = time.monotonic()
            while self.pending_coach and now - self.pending_coach[0][0] > 30:
                self.pending_coach.popleft()  # stale, the moment has passed
            if (not self.pending_coach or self.ptt_active or self.backend is None
                    or self.backend.busy or self.player.playing or now - self.last_coach < gap):
                continue
            text = " ".join(t for _, t in self.pending_coach)
            self.pending_coach.clear()
            self.last_coach = now
            try:
                await self.backend.send_event(text)
            except Exception as e:
                print(f"[voice] could not send event: {e}")

    async def _ptt_turn(self):
        """Stream mic audio to the backend until PTT is released."""
        t0 = time.monotonic()
        self.mic.start()
        try:
            await self.backend.begin_turn()
            while True:
                get = asyncio.ensure_future(self.mic.queue.get())
                rel = asyncio.ensure_future(self.ptt_release.wait())
                done, _ = await asyncio.wait({get, rel}, return_when=asyncio.FIRST_COMPLETED)
                if get in done:
                    await self.backend.send_audio(get.result())
                else:
                    get.cancel()
                if rel in done:
                    break
                rel.cancel()
            self.mic.stop()
            await asyncio.sleep(0.12)  # let the last callback chunk land
            while not self.mic.queue.empty():
                await self.backend.send_audio(self.mic.queue.get_nowait())
            if time.monotonic() - t0 < self.cfg["voice"]["min_ptt_s"]:
                await self.backend.cancel_turn()
            else:
                s = self.poller.latest()
                await self.backend.end_turn(self._telemetry(s))
        except Exception as e:
            print(f"[voice] PTT turn failed: {e}")
        finally:
            self.mic.stop()
            self.ptt_active = False

    def _telemetry(self, s) -> str:
        if s is None:
            return "no sim data"
        m = self.monitor.maneuver_name
        return s.brief(glider=self.glider) + (f"; monitoring {m.replace('_', ' ')}" if m else "")

    # ---------------------------------------------------------------- input
    def on_action(self, action: str, pressed: bool):
        """Called from the controls thread."""
        self.loop.call_soon_threadsafe(self._action, action, pressed)

    def _action(self, action: str, pressed: bool):
        if action == "ptt":
            if not self.backend or not self.mic:
                return
            if pressed and not self.ptt_active:
                self.ptt_active = True
                self.ptt_release = asyncio.Event()
                asyncio.ensure_future(self._ptt_turn())
            elif not pressed and self.ptt_release:
                self.ptt_release.set()
        elif pressed and action in self.monitor.maneuvers:
            self.start_maneuver(action, from_tool=False)
        elif pressed and action == "end_maneuver":
            self.end_maneuver(from_tool=False)

    async def _console_loop(self):
        print(self.help)
        while not self.quit.is_set():
            line = (await asyncio.to_thread(sys.stdin.readline))
            if not line:
                await asyncio.sleep(0.5)
                continue
            line = line.strip()
            cmd, _, rest = line.partition(" ")
            if cmd == "q":
                self.quit.set()
            elif cmd == "s" and not self.glider:
                self.start_maneuver("steep_turn", from_tool=False)
            elif cmd == "f" and not self.glider:
                kw = {"target_kias": float(rest)} if rest else {}
                self.start_maneuver("slow_flight", from_tool=False, **kw)
            elif cmd == "t" and self.glider:
                self.start_maneuver("aerotow", from_tool=False)
            elif cmd == "c" and self.glider:
                kw = {"target_kias": float(rest)} if rest else {}
                self.start_maneuver("thermal", from_tool=False, **kw)
            elif cmd == "p" and self.glider:
                self.start_maneuver("pattern", from_tool=False)
            elif cmd == "e":
                self.end_maneuver(from_tool=False)
            elif cmd == "m" and rest:
                self.mark(rest)
            elif line.startswith("?") and self.backend:
                q = line[1:].strip()
                self.log.transcript("You (typed)", q)
                await self.backend.send_text(q, self._telemetry(self.poller.latest()))
            elif line:
                print(self.help)

    # ---------------------------------------------------------------- main
    async def run(self, duration: float | None = None):
        self.loop = asyncio.get_running_loop()
        self.poller.start()
        self.local.start()
        tasks = [asyncio.ensure_future(self._monitor_loop())]

        if self.voice_on:
            from .audio import Mic, Player

            self.player = Player(self.cfg["voice"]["output_device"])
            self.local.on_speak = self.player.clear  # an urgent callout cuts the CFI off
            if self.cfg["voice"]["backend"] == "openai":
                from .voice_openai import OpenAIVoice as Backend
            else:
                from .voice_gemini import GeminiVoice as Backend
            self.backend = Backend(self.cfg, self.tools, self.player, self._on_transcript)
            try:
                await self.backend.connect()
            except Exception as e:
                # A voice failure (bad key, bad model name, network) shouldn't cost the flight:
                # keep the monitor, callouts and logging running without the AI instructor.
                print(f"[voice] could not connect to {self.cfg['voice']['backend']}: {e}")
                print("[voice] continuing with local callouts only (same as --no-voice)")
                self.backend = None
                self.voice_on = False
                self.log.event(Event(0.0, "info", "voice_unavailable", str(e), {}))
            if self.backend:
                try:
                    self.mic = Mic(self.backend.input_rate, self.loop, self.cfg["voice"]["input_device"])
                except Exception as e:
                    # No mic (unplugged, or no default input device): Walt can still talk and take
                    # typed `?` questions, but push-to-talk is off.
                    self.mic = None
                    print(f"[voice] no microphone ({e}); push-to-talk disabled, typed `?` questions still work")
                    self.log.event(Event(0.0, "info", "mic_unavailable", str(e), {}))
                tasks += [asyncio.ensure_future(self.backend.run()), asyncio.ensure_future(self._coach_loop())]
                print(f"[voice] connected ({self.cfg['voice']['backend']}), {self.cfg['persona']['name']} is in the right seat")
                s = self.poller.latest()
                await self.backend.send_event(f"Session started. {self._telemetry(s)}")

        from .controls import Controls

        self.controls = Controls(self.cfg, self.on_action)
        self.controls.start()
        if duration is None:
            tasks.append(asyncio.ensure_future(self._console_loop()))

        try:
            if duration is not None:
                await asyncio.wait_for(self.quit.wait(), timeout=duration)
            else:
                await self.quit.wait()
        except asyncio.TimeoutError:
            pass
        finally:
            for t in tasks:
                t.cancel()
            await self.shutdown()
        return self.log.dir

    async def shutdown(self):
        s = self.poller.latest()
        if s is not None:
            self._handle(self.monitor.end_maneuver(s), forward=False)
        self.log.write_json("session_stats.json", self.monitor.session_stats())
        self.controls.stop()
        self.poller.stop()
        self.local.stop()
        if self.backend:
            try:
                await self.backend.close()
            except Exception:
                pass
        for dev in (self.mic, self.player):
            if dev:
                dev.close()
        self.log.close()
