"""A stand-in for behulusport.com: serves the saved answers, wants a login, and pushes Aviator messages."""
from __future__ import annotations

import base64
import hashlib
import json
import struct
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
PHONE, PASSWORD = "0900000000", "test-password"  # made up, for this fake site only


def sample(name: str) -> dict:
    return json.loads((SAMPLES / f"{name}.json").read_text(encoding="utf-8"))


def frame(payload: bytes, opcode: int = 1, fin: bool = True) -> bytes:
    """One WebSocket frame as a server sends it (not masked)."""
    n = len(payload)
    first = (0x80 if fin else 0) | opcode
    if n < 126:
        head = struct.pack("!BB", first, n)
    elif n < 1 << 16:
        head = struct.pack("!BBH", first, 126, n)
    else:
        head = struct.pack("!BBQ", first, 127, n)
    return head + payload


class FakeSite(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.base = f"http://127.0.0.1:{self.server_port}"
        self.logins = 0
        self.session = ""  # the one cookie value it accepts; empty until somebody logs in
        self.pushes: list[list[dict]] = []  # messages for each /tg/ws connection, in order; then it hangs up
        self.sockets = 0
        keno = sample("session/new-keno-state")
        keno["round"] = {"round_id": 6579, "status": "drawing", "seconds_left": None, "side_result": ["evens", "heads"],
                         "drawn": [79, 26, 39, 15, 40, 6, 19, 28, 80, 2, 31, 65, 34, 22, 4, 41, 49, 50, 8, 14]}
        self.answers = {
            "/tg/api/fast-keno/history": sample("session/fast-keno-history"),
            "/tg/api/keno/history": sample("session/keno-history"),
            "/tg/api/new-keno/history": sample("session/new-keno-history"),
            "/tg/api/new-keno/state": keno,
            "/tg/api/state": sample("session/head-tail-state"),
            "/tg/api/aviator/state": sample("session/aviator-state"),
        }
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.shutdown()
        self.server_close()

    def handle_error(self, request, client_address):  # clients hang up on purpose here
        pass


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: FakeSite

    def log_message(self, *args):
        pass

    def _answer(self, status: int, data, cookie: str = "") -> None:
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path != "/tg/api/web-login":
            return self._answer(404, {"error": "not_found"})
        if body != {"initData": "", "phone": PHONE, "password": PASSWORD}:
            return self._answer(401, {"error": "wrong phone or password"})
        self.server.logins += 1
        self.server.session = f"s{self.server.logins}"
        self._answer(200, {"ok": True}, cookie=f"session={self.server.session}; Path=/; HttpOnly")

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/tg/ws":
            return self._push()
        cookies = [c.strip() for c in self.headers.get("Cookie", "").split(";")]
        if not self.server.session or f"session={self.server.session}" not in cookies or "initData=" not in url.query:
            return self._answer(401, {"error": "unauthorized"})
        if url.path not in self.server.answers:
            return self._answer(404, {"error": "not_found"})
        self._answer(200, self.server.answers[url.path])

    def _push(self) -> None:
        key = self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", base64.b64encode(hashlib.sha1(key.encode()).digest()).decode())
        self.end_headers()
        self.close_connection = True
        turn, self.server.sockets = self.server.sockets, self.server.sockets + 1
        if turn < len(self.server.pushes):
            for message in self.server.pushes[turn]:
                self.wfile.write(frame(json.dumps(message).encode()))
            if turn < len(self.server.pushes) - 1:
                return  # hang up: the recorder must reconnect for the next batch
        self.rfile.read(1)  # keep the last connection open until the recorder leaves
