"""A small WebSocket client (RFC 6455) on the standard library: enough to read a JSON push feed."""
from __future__ import annotations

import base64
import hashlib
import os
import socket
import ssl
import struct
import urllib.parse

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WSClosed(Exception):
    """The connection ended: closed by the server, dropped, or refused at the handshake."""


class WebSocket:
    def __init__(self, sock):
        self.sock = sock
        self._buf = b""

    @classmethod
    def connect(cls, url: str, headers: dict | None = None, timeout: float = 15.0, read_timeout: float = 90.0) -> "WebSocket":
        parts = urllib.parse.urlsplit(url)
        secure = parts.scheme == "wss"
        host = parts.hostname or ""
        port = parts.port or (443 if secure else 80)
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        sock = socket.create_connection((host, port), timeout=timeout)
        try:
            if secure:
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            ws = cls(sock)
            ws._handshake(parts.netloc.rpartition("@")[2], target, headers or {})
            sock.settimeout(read_timeout)
            return ws
        except BaseException:
            sock.close()
            raise

    def _handshake(self, host: str, target: str, headers: dict) -> None:
        key = base64.b64encode(os.urandom(16)).decode()
        lines = [f"GET {target} HTTP/1.1", f"Host: {host}", "Upgrade: websocket", "Connection: Upgrade",
                 f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
        lines += [f"{name}: {value}" for name, value in headers.items()]
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        head = self._read_head()
        status = head.split("\r\n", 1)[0].split()
        if len(status) < 2 or status[1] != "101":
            raise WSClosed(f"handshake refused: {' '.join(status)}")
        fields = {}
        for line in head.split("\r\n")[1:]:
            name, _, value = line.partition(":")
            fields[name.strip().lower()] = value.strip()
        expected = base64.b64encode(hashlib.sha1((key + _GUID).encode()).digest()).decode()
        if fields.get("sec-websocket-accept") != expected:
            raise WSClosed("handshake: wrong Sec-WebSocket-Accept")

    def _read_head(self) -> str:
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise WSClosed("closed during the handshake")
            data += chunk
            if len(data) > 65536:
                raise WSClosed("handshake header too large")
        head, _, self._buf = data.partition(b"\r\n\r\n")
        return head.decode("latin-1")

    def _exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WSClosed("connection dropped")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send_frame(self, opcode: int, payload: bytes = b"") -> None:
        """Send one final frame. Client frames must be masked."""
        mask = os.urandom(4)
        n = len(payload)
        first = 0x80 | opcode
        if n < 126:
            head = struct.pack("!BB", first, 0x80 | n)
        elif n < 1 << 16:
            head = struct.pack("!BBH", first, 0x80 | 126, n)
        else:
            head = struct.pack("!BBQ", first, 0x80 | 127, n)
        self.sock.sendall(head + mask + _xor(payload, mask))

    def recv(self) -> str | bytes:
        """The next whole message: str for text, bytes for binary. Answers pings. Raises WSClosed on close."""
        parts: list[bytes] = []
        kind = None
        while True:
            b1, b2 = self._exact(2)
            fin, opcode = b1 & 0x80, b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._exact(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._exact(8))[0]
            mask = self._exact(4) if b2 & 0x80 else None
            payload = self._exact(n)
            if mask:
                payload = _xor(payload, mask)
            if opcode == 0x8:  # close
                try:
                    self.send_frame(0x8, payload[:2])
                except OSError:
                    pass
                raise WSClosed("closed by the server")
            if opcode == 0x9:  # ping
                self.send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode in (0x1, 0x2):
                parts, kind = [payload], opcode
            elif opcode == 0x0 and kind is not None:
                parts.append(payload)
            if fin and kind is not None:
                data = b"".join(parts)
                return data.decode("utf-8", "replace") if kind == 0x1 else data

    def interrupt(self) -> None:
        """Wake a recv() that is waiting in another thread: it raises instead of waiting on."""
        try:
            self.sock.shutdown(socket.SHUT_RDWR)  # enough on Linux and macOS
        except OSError:
            pass
        if os.name == "nt":  # Windows wakes a waiting reader only when the socket is closed
            try:
                self.sock.close()
            except OSError:
                pass

    def close(self) -> None:
        try:
            self.send_frame(0x8, struct.pack("!H", 1000))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def _xor(data: bytes, mask: bytes) -> bytes:
    return bytes(b ^ mask[i & 3] for i, b in enumerate(data))
