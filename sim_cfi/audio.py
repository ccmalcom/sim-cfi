"""Microphone capture (push-to-talk) and streaming playback, both PCM16 mono."""
from __future__ import annotations

import asyncio
import threading


class Player:
    """Plays 24 kHz PCM16 as it streams in; clear() stops immediately (barge-in)."""

    RATE = 24000

    def __init__(self, device=None):
        import sounddevice as sd

        self.buf = bytearray()
        self.lock = threading.Lock()
        self.stream = sd.RawOutputStream(samplerate=self.RATE, channels=1, dtype="int16",
                                         device=device, callback=self._cb, blocksize=0)
        self.stream.start()

    def _cb(self, outdata, frames, time_info, status):
        need = frames * 2
        with self.lock:
            chunk = bytes(self.buf[:need])
            del self.buf[:need]
        outdata[:len(chunk)] = chunk
        if len(chunk) < need:
            outdata[len(chunk):] = b"\x00" * (need - len(chunk))

    def play(self, pcm: bytes):
        with self.lock:
            self.buf.extend(pcm)

    def clear(self):
        with self.lock:
            self.buf.clear()

    @property
    def playing(self) -> bool:
        with self.lock:
            return len(self.buf) > 0

    def close(self):
        self.stream.stop()
        self.stream.close()


class Mic:
    """Captures only while `capturing` is set; delivers ~100 ms chunks to an asyncio queue."""

    def __init__(self, rate: int, loop: asyncio.AbstractEventLoop, device=None):
        import sounddevice as sd

        self.rate = rate
        self.loop = loop
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.capturing = False
        self.stream = sd.RawInputStream(samplerate=rate, channels=1, dtype="int16", device=device,
                                        blocksize=rate // 10, callback=self._cb)
        self.stream.start()

    def _cb(self, indata, frames, time_info, status):
        if self.capturing:
            self.loop.call_soon_threadsafe(self.queue.put_nowait, bytes(indata))

    def start(self):
        while not self.queue.empty():
            self.queue.get_nowait()
        self.capturing = True

    def stop(self):
        self.capturing = False

    def close(self):
        self.stream.stop()
        self.stream.close()
