from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest


class MockLangfuseServer:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.fail_times = 0
        self.status_on_fail = 500
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw.decode() or "{}")
                except json.JSONDecodeError:
                    body = {"raw": raw.decode(errors="replace")}
                with outer._lock:
                    outer.requests.append(
                        {
                            "path": self.path,
                            "authorization": self.headers.get("Authorization"),
                            "body": body,
                        }
                    )
                    should_fail = outer.fail_times > 0
                    if should_fail:
                        outer.fail_times -= 1
                        status = outer.status_on_fail
                    else:
                        status = 207
                payload = json.dumps({"successes": [], "errors": []}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format: str, *args: object) -> None:
                return None

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def langfuse_server() -> Iterator[MockLangfuseServer]:
    server = MockLangfuseServer()
    server.start()
    try:
        yield server
    finally:
        server.stop()
