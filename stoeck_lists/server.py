"""The HTTPS endpoint's backend (Caddy terminates TLS): a small standard library HTTP server.

POST / (also /alexa and /alexa/, with or without the prefix stripped by the proxy): an Alexa request, verified
(verify.py), answered by the skill. GET /healthz: "ok". Anything else: 404. Bodies above MAX_BODY: 413.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config
from .verify import VerificationError

log = logging.getLogger("stoeck_lists.server")

MAX_BODY = 64 * 1024
PATHS = ("/", "/alexa", "/alexa/")


class App:
    """The verifier and the skill; reloads lists.json and vocabulary.json when they change on disk."""

    def __init__(self, settings, verifier, skill):
        self.settings = settings
        self.verifier = verifier
        self.skill = skill
        self._stamps = self._mtimes()
        self._lock = threading.RLock()  # one request at a time: the family does not queue up

    def _mtimes(self):
        out = []
        for path in (self.settings.lists_file, self.settings.vocabulary_file):
            try:
                out.append(os.stat(path).st_mtime_ns)
            except OSError:
                out.append(None)
        return out

    def reload_if_changed(self) -> None:
        with self._lock:
            stamps = self._mtimes()
            if stamps == self._stamps:
                return
            self._stamps = stamps
            try:
                self.skill.set_lists(config.load_lists(self.settings.lists_file))
                self.skill.set_vocabulary(config.load_vocabulary(self.settings.vocabulary_file))
                log.info("reloaded lists and vocabulary")
            except config.ConfigError as e:
                log.error("reload failed: %s", e)

    def handle(self, headers, body: bytes) -> tuple[int, dict | None]:
        try:
            envelope = self.verifier.verify(headers, body)
        except VerificationError as e:
            log.warning("rejected request: %s", e)
            return 400, None
        with self._lock:
            self.reload_if_changed()
            return 200, self.skill.handle(envelope)


class Handler(BaseHTTPRequestHandler):
    server_version = "stoeck-lists"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 15
    app: App = None  # set by make_server

    def version_string(self):
        return self.server_version  # no Python version

    def _send(self, status: int, body: bytes, kind: str = "text/plain; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        if self.path == "/healthz":
            self._send(200, b"ok\n")
        else:
            self._send(404, b"not found\n")

    do_HEAD = do_GET

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path not in PATHS:
            self._send(404, b"not found\n")
            return
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            self._send(411, b"length required\n")
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self.close_connection = True
            self._send(411, b"length required\n")
            return
        if length < 0 or length > MAX_BODY:
            self.close_connection = True
            self._send(413, b"too large\n")
            return
        body = self.rfile.read(length)
        if len(body) != length:
            self.close_connection = True
            return
        try:
            status, answer = self.app.handle(self.headers, body)
        except Exception:  # noqa: BLE001
            log.exception("request failed")
            status, answer = 500, None
        if answer is None:
            self._send(status, {400: b"bad request\n"}.get(status, b"error\n"))
        else:
            self._send(status, json.dumps(answer, ensure_ascii=False).encode(), "application/json;charset=UTF-8")

    def log_message(self, fmt, *args):  # no headers, no bodies: only the request line and status
        log.info("%s %s", self.address_string(), fmt % args)


def make_server(app: App, host: str, port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": app})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def parse_listen(value: str) -> tuple[str, int]:
    host, _, port = value.rpartition(":")
    return host.strip("[]") or "127.0.0.1", int(port)
