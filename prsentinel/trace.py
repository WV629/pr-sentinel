"""JSONL audit trail: one file per run, appended as each step happens."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path


class TraceWriter:
    def __init__(self, runs_dir: Path, run_id: str | None = None) -> None:
        self.run_id = (
            run_id or f"{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"
        )
        self.path = Path(runs_dir) / f"{self.run_id}.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._events = 0

    def event(self, step: str, event: str, **detail) -> dict:
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "run_id": self.run_id,
            "step": step,
            "event": event,
            **detail,
        }
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._events += 1
        return record

    @property
    def events(self) -> int:
        return self._events

    def read_all(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [
            json.loads(line)
            for line in self.path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
