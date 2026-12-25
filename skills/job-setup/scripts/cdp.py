#!/usr/bin/env python3
"""Small synchronous Chrome DevTools client (stdlib only) for the job-agent Chrome on 127.0.0.1:9333.

Error messages never include the params or expression that was sent.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import time
import urllib.request
from urllib.parse import quote, urlparse

PORT = 9333
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
TEXT, CLOSE, PING, PONG, CONT = 0x1, 0x8, 0x9, 0xA, 0x0


class CDPError(Exception):
    pass


def _http(path: str, port: int, method: str = "GET") -> bytes:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
    req = urllib.request.Request(f"http://127.0.0.1:{int(port)}{path}", method=method)
    try:
        with opener.open(req, timeout=15) as res:
            return res.read()
    except OSError as exc:
        raise CDPError(f"cannot reach Chrome on port {port}: {type(exc).__name__}") from None


def pages(port: int = PORT) -> list[dict]:
    return json.loads(_http("/json/list", port))


def new_page(url: str, port: int = PORT) -> dict:
    return json.loads(_http("/json/new?" + quote(url, safe=""), port, "PUT"))


def close_page(target_id: str, port: int = PORT) -> None:
    _http("/json/close/" + quote(target_id, safe=""), port)


def encode_frame(opcode: int, payload: bytes, mask: bool = True, fin: bool = True) -> bytes:
    head = bytearray([(0x80 if fin else 0) | opcode])
    bit, n = (0x80 if mask else 0), len(payload)
    if n < 126:
        head.append(bit | n)
    elif n < 65536:
        head += bytes([bit | 126]) + struct.pack(">H", n)
    else:
        head += bytes([bit | 127]) + struct.pack(">Q", n)
    if not mask:
        return bytes(head) + payload
    key = os.urandom(4)
    return bytes(head) + key + bytes(b ^ key[i % 4] for i, b in enumerate(payload))


def read_frame(read) -> tuple[bool, int, bytes]:
    """`read(n)` returns exactly n bytes. Gives (fin, opcode, unmasked payload)."""
    b0, b1 = read(2)
    n = b1 & 0x7F
    if n == 126:
        n = struct.unpack(">H", read(2))[0]
    elif n == 127:
        n = struct.unpack(">Q", read(8))[0]
    key = read(4) if b1 & 0x80 else None
    data = read(n)
    if key:
        data = bytes(b ^ key[i % 4] for i, b in enumerate(data))
    return bool(b0 & 0x80), b0 & 0x0F, data


class Page:
    def __init__(self, ws_url: str):
        u = urlparse(ws_url)
        if u.scheme != "ws" or u.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise CDPError("only ws:// on localhost is allowed")
        self._id = 0
        self._buf = b""
        self._deadline = time.monotonic() + 15
        try:
            self._sock = socket.create_connection((u.hostname, u.port or 80), timeout=15)
            key = base64.b64encode(os.urandom(16)).decode()
            # No Origin header: Chrome may refuse one.
            self._sock.sendall((f"GET {u.path or '/'} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\n"
                                f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                                "Sec-WebSocket-Version: 13\r\n\r\n").encode())
            while b"\r\n\r\n" not in self._buf:
                self._fill()
        except OSError as exc:
            raise CDPError(f"websocket connect failed: {type(exc).__name__}") from None
        head, self._buf = self._buf.split(b"\r\n\r\n", 1)
        accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest())
        if b" 101 " not in head.split(b"\r\n")[0] or accept not in head:
            self._sock.close()
            raise CDPError("websocket handshake refused")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self) -> None:
        try:
            self._sock.sendall(encode_frame(CLOSE, b""))
        except OSError:
            pass
        self._sock.close()

    def _fill(self) -> None:
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise socket.timeout()
        self._sock.settimeout(left)
        chunk = self._sock.recv(65536)
        if not chunk:
            raise ConnectionError("closed")
        self._buf += chunk

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            self._fill()
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _message(self) -> bytes:
        parts = []
        while True:
            fin, opcode, data = read_frame(self._read)
            if opcode == PING:
                self._sock.sendall(encode_frame(PONG, data))
            elif opcode == CLOSE:
                raise ConnectionError("closed")
            elif opcode != PONG:
                parts.append(data)
                if fin:
                    return b"".join(parts)

    def send(self, method: str, params: dict | None = None, timeout: float = 15) -> dict:
        self._id += 1
        self._deadline = time.monotonic() + timeout
        msg = json.dumps({"id": self._id, "method": method, "params": params or {}}).encode()
        try:
            self._sock.settimeout(timeout)
            self._sock.sendall(encode_frame(TEXT, msg))
            while True:
                reply = json.loads(self._message())
                if reply.get("id") == self._id:  # anything else is an event or a late reply
                    break
        except socket.timeout:
            self._sock.close()  # may be mid-frame: the stream is unusable
            raise CDPError(f"{method} timed out") from None
        except (OSError, ValueError) as exc:
            self._sock.close()
            raise CDPError(f"{method} failed: {type(exc).__name__}") from None
        if "error" in reply:
            raise CDPError(f"{method}: {reply['error'].get('message', 'error')}")
        return reply.get("result", {})

    def evaluate(self, expression: str, await_promise: bool = True):
        res = self.send("Runtime.evaluate", {"expression": expression, "returnByValue": True,
                                             "awaitPromise": await_promise})
        if "exceptionDetails" in res:
            details = res["exceptionDetails"]
            text = details.get("exception", {}).get("description") or details.get("text", "")
            raise CDPError(f"page exception: {text}")
        return res.get("result", {}).get("value")
