"""Instant local callouts through Windows SAPI (pyttsx3). Runs in its own thread because
pyttsx3's engine must live on one thread. Stale callouts are dropped rather than queued up."""
from __future__ import annotations

import queue
import threading
import time


class LocalVoice(threading.Thread):
    MAX_AGE_S = 2.0

    def __init__(self, rate: int = 190, enabled: bool = True):
        super().__init__(daemon=True)
        self.q: queue.Queue[tuple[float, str] | None] = queue.Queue()
        self.rate = rate
        self.enabled = enabled
        self.on_speak = None  # callback, e.g. to stop the AI instructor's playback first

    def say(self, text: str):
        if self.enabled:
            self.q.put((time.monotonic(), text))
        else:
            print(f"  (callout) {text}")

    def run(self):
        try:
            try:  # SAPI is COM; initialize COM on this thread before creating the engine
                import comtypes
                comtypes.CoInitialize()
            except Exception:
                pass
            import pyttsx3
            engine = pyttsx3.init()
            engine.setProperty("rate", self.rate)
        except Exception as e:  # no audio stack (tests, CI): fall back to printing
            print(f"[local voice unavailable: {e}; callouts will print]")
            engine = None
        while True:
            item = self.q.get()
            if item is None:
                break
            ts, text = item
            if time.monotonic() - ts > self.MAX_AGE_S:
                continue
            print(f"  >> {text}")
            if engine:
                if self.on_speak:
                    self.on_speak()
                engine.say(text)
                engine.runAndWait()

    def stop(self):
        self.q.put(None)
