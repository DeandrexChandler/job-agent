import base64
import hashlib
import io
import json
import socket
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "job-setup" / "scripts"))

import cdp  # noqa: E402


class Frames(unittest.TestCase):
    def test_round_trip_all_length_forms(self):
        for n in (0, 125, 126, 65535, 65536):
            for mask in (True, False):
                data = b"x" * n
                stream = io.BytesIO(cdp.encode_frame(cdp.TEXT, data, mask=mask))
                self.assertEqual(cdp.read_frame(stream.read), (True, cdp.TEXT, data))


class FakeServer(threading.Thread):
    """One connection: handshake, then an event, a ping and a fragmented reply per request."""

    def __init__(self):
        super().__init__(daemon=True)
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.url = f"ws://127.0.0.1:{self.listener.getsockname()[1]}/devtools/page/1"
        self.request, self.pongs, self.masked = b"", [], []

    def run(self):
        conn, _ = self.listener.accept()
        with conn, conn.makefile("rb") as rf:
            while not self.request.endswith(b"\r\n\r\n"):
                self.request += rf.readline()
            key = self.request.split(b"Sec-WebSocket-Key: ")[1].split(b"\r\n")[0]
            accept = base64.b64encode(hashlib.sha1(key + cdp.GUID.encode()).digest())
            conn.sendall(b"HTTP/1.1 101 Switching\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
            while True:
                head = rf.peek(2)
                if not head:
                    return
                self.masked.append(bool(head[1] & 0x80))
                _, opcode, data = cdp.read_frame(rf.read)
                if opcode == cdp.CLOSE:
                    return
                if opcode == cdp.PONG:
                    self.pongs.append(data)
                    continue
                msg = json.loads(data)
                if msg["method"] == "Silent":
                    continue
                if msg["method"] == "Bad":
                    reply = {"id": msg["id"], "error": {"message": "nope"}}
                elif msg["params"].get("expression") == "throw":
                    reply = {"id": msg["id"], "result": {"exceptionDetails": {"text": "Uncaught"}}}
                else:
                    reply = {"id": msg["id"], "result": {"result": {"value": "y" * 70000}}}
                raw = json.dumps(reply).encode()
                conn.sendall(cdp.encode_frame(cdp.TEXT, b'{"method":"Some.event"}', mask=False)
                             + cdp.encode_frame(cdp.TEXT, raw[:10], mask=False, fin=False)
                             + cdp.encode_frame(cdp.PING, b"hi", mask=False)
                             + cdp.encode_frame(cdp.CONT, raw[10:], mask=False))


class RoundTrip(unittest.TestCase):
    def test_send_and_evaluate(self):
        server = FakeServer()
        server.start()
        with cdp.Page(server.url) as page:
            self.assertEqual(page.evaluate("1"), "y" * 70000)
            with self.assertRaisesRegex(cdp.CDPError, "nope"):
                page.send("Bad")
            with self.assertRaisesRegex(cdp.CDPError, "page exception"):
                page.evaluate("throw")
            with self.assertRaisesRegex(cdp.CDPError, "timed out"):
                page.send("Silent", timeout=0.2)
        server.join(5)
        server.listener.close()
        self.assertNotIn(b"Origin", server.request)
        self.assertTrue(all(server.masked))
        self.assertIn(b"hi", server.pongs)

    def test_localhost_only(self):
        with self.assertRaises(cdp.CDPError):
            cdp.Page("ws://example.com/devtools/page/1")


if __name__ == "__main__":
    unittest.main()
