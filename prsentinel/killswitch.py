"""Kill switch: three ways to stop a run, checked before every step.

1. HTTP POST /kill to the monitor server (KillSwitchServer).
2. A file named KILL in the repo root.
3. Ctrl-C / SIGINT.
"""

from __future__ import annotations

import json
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class KilledError(RuntimeError):
    """Raised when the operator stops a run."""


class KillSwitch:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._killed = threading.Event()
        self._reason = ""

    def arm_signal_handler(self) -> None:
        def _handler(signum, frame):
            self.kill("SIGINT (Ctrl-C)")

        try:
            signal.signal(signal.SIGINT, _handler)
        except ValueError:
            pass  # not on the main thread; file/HTTP paths still work

    def kill(self, reason: str) -> None:
        self._reason = reason
        self._killed.set()

    @property
    def reason(self) -> str:
        return self._reason

    def check(self) -> None:
        """Raise KilledError if any stop signal is present."""
        if self._killed.is_set():
            raise KilledError(f"killed by operator: {self._reason}")
        kill_file = self.root / "KILL"
        if kill_file.exists():
            raise KilledError("killed by operator: KILL file present")

    def check_file(self) -> bool:
        return (self.root / "KILL").exists() or self._killed.is_set()


class KillSwitchServer:
    """Tiny monitor server: GET /status, POST /kill. No dependencies."""

    def __init__(self, kill_switch: KillSwitch, status_fn, port: int = 8765) -> None:
        self.kill_switch = kill_switch
        self.status_fn = status_fn
        self.port = port

    def serve_forever(self) -> None:
        ks, status_fn = self.kill_switch, self.status_fn

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == "/status":
                    body = json.dumps(status_fn(), ensure_ascii=False).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def do_POST(self):
                if self.path == "/kill":
                    ks.kill("HTTP POST /kill")
                    body = json.dumps({"killed": True}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

        ThreadingHTTPServer(("127.0.0.1", self.port), Handler).serve_forever()
