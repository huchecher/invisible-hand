"""Zero-dependency stdlib Chrome DevTools Protocol (CDP) client over HTTP + RFC 6455 WebSocket."""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import urllib.request
from typing import Any
from urllib.parse import urlparse


class CdpSession:
    """Minimal synchronous RFC 6455 WebSocket client for local 127.0.0.1 CDP endpoints."""

    def __init__(self, ws_url: str, timeout: float = 8.0):
        parsed = urlparse(ws_url)
        if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError(f"CDP 仅允许连接本机回环地址，拒绝：{ws_url}")
        self.host = parsed.hostname
        self.port = parsed.port or 9222
        self.path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._next_id = 1
        self.events: list[dict[str, Any]] = []

    def __enter__(self) -> CdpSession:
        self.connect()
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def connect(self) -> None:
        sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {self.path} HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                sock.close()
                raise ConnectionError("CDP WebSocket 握手被关闭")
            buf += chunk
        header = buf.split(b"\r\n\r\n", 1)[0].decode("latin1", errors="replace")
        if "101" not in header.splitlines()[0]:
            sock.close()
            raise ConnectionError(f"CDP WebSocket 握手失败: {header.splitlines()[0]}")
        self._sock = sock

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._send_frame(0x8, b"")
            except Exception:
                pass
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        msg_id = self._next_id
        self._next_id += 1
        payload = json.dumps({"id": msg_id, "method": method, "params": params or {}}).encode("utf-8")
        self._send_frame(0x1, payload)
        while True:
            opcode, data = self._recv_frame()
            if opcode == 0x8:
                raise ConnectionError("CDP WebSocket 已断开")
            if opcode == 0x9:  # ping -> pong
                self._send_frame(0xA, data)
                continue
            if opcode != 0x1:
                continue
            msg = json.loads(data.decode("utf-8", errors="replace"))
            if msg.get("id") == msg_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} 错误: {msg['error']}")
                return msg.get("result", {})
            if "method" in msg:
                self.events.append(msg)

    def drain_events(self, wait_s: float = 0.08) -> list[dict[str, Any]]:
        """Non-blocking / short-timeout read of pending CDP notification frames."""
        if self._sock is None:
            return []
        prev_timeout = self._sock.gettimeout()
        drained: list[dict[str, Any]] = []
        try:
            self._sock.settimeout(max(0.01, wait_s))
            while True:
                opcode, data = self._recv_frame()
                if opcode == 0x8:
                    break
                if opcode == 0x9:
                    self._send_frame(0xA, data)
                    continue
                if opcode == 0x1:
                    msg = json.loads(data.decode("utf-8", errors="replace"))
                    if "method" in msg:
                        self.events.append(msg)
                        drained.append(msg)
        except (socket.timeout, TimeoutError, BlockingIOError):
            pass
        except Exception:
            pass
        finally:
            try:
                self._sock.settimeout(prev_timeout)
            except Exception:
                pass
        return drained

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        assert self._sock is not None
        mask = os.urandom(4)
        header = bytearray([0x80 | (opcode & 0x0F)])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", n))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_exact(self, n: int) -> bytes:
        assert self._sock is not None
        out = bytearray()
        while len(out) < n:
            chunk = self._sock.recv(n - len(out))
            if not chunk:
                raise ConnectionError("CDP 读取帧中断")
            out.extend(chunk)
        return bytes(out)

    def _recv_frame(self) -> tuple[int, bytes]:
        b1, b2 = self._recv_exact(2)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            (length,) = struct.unpack("!H", self._recv_exact(2))
        elif length == 127:
            (length,) = struct.unpack("!Q", self._recv_exact(8))
        mask = self._recv_exact(4) if masked else b""
        data = self._recv_exact(length)
        if masked:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        return opcode, data


_LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def list_cdp_targets(port: int = 9222, timeout: float = 0.12) -> list[dict[str, Any]]:
    url = f"http://127.0.0.1:{port}/json/list"
    try:
        with _LOOPBACK_OPENER.open(url, timeout=timeout) as resp:
            items = json.loads(resp.read().decode("utf-8"))
            return [t for t in items if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
    except Exception:
        return []
