"""Per-session files: flight.csv (every sample), events.jsonl, transcript.txt, meta.json."""
from __future__ import annotations

import csv
import json
import threading
import time
from dataclasses import asdict
from pathlib import Path

from .monitor import Event
from .sim import FIELDS, FlightState


class SessionLog:
    def __init__(self, sessions_dir: str, meta: dict):
        self.dir = Path(sessions_dir) / time.strftime("%Y%m%d-%H%M%S")
        self.dir.mkdir(parents=True, exist_ok=True)
        self._csv_f = (self.dir / "flight.csv").open("w", newline="")
        self._csv = csv.DictWriter(self._csv_f, fieldnames=FIELDS)
        self._csv.writeheader()
        self._events_f = (self.dir / "events.jsonl").open("a")
        self._tx_f = (self.dir / "transcript.txt").open("a", encoding="utf-8")
        self._lock = threading.Lock()
        (self.dir / "meta.json").write_text(json.dumps(meta, indent=2))
        self._n = 0

    def sample(self, s: FlightState):
        with self._lock:
            row = s.as_dict()
            row = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in row.items()}
            self._csv.writerow(row)
            self._n += 1
            if self._n % 25 == 0:
                self._csv_f.flush()

    def event(self, e: Event):
        with self._lock:
            self._events_f.write(json.dumps(asdict(e)) + "\n")
            self._events_f.flush()

    def transcript(self, who: str, text: str, t: float | None = None):
        stamp = f"[{t:7.1f}] " if t is not None else ""
        with self._lock:
            self._tx_f.write(f"{stamp}{who}: {text.strip()}\n")
            self._tx_f.flush()

    def write_json(self, name: str, data: dict):
        (self.dir / name).write_text(json.dumps(data, indent=2))

    def close(self):
        with self._lock:
            for f in (self._csv_f, self._events_f, self._tx_f):
                try:
                    f.close()
                except Exception:
                    pass
