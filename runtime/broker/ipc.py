"""Shared AF_UNIX JSON-line IPC helpers with SO_PEERCRED UID verification."""

from __future__ import annotations

import json
import os
import socket
import struct
from typing import Callable


def peer_uid(conn: socket.socket) -> int:
    """Return the kernel-verified peer UID on a Linux AF_UNIX stream socket."""
    _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    return uid


def read_json_line(stream, max_size: int) -> dict:
    """Read and parse a single bounded newline-terminated JSON object."""
    raw = stream.readline(max_size + 1)
    if len(raw) > max_size or not raw.endswith(b"\n"):
        raise ValueError("invalid message size or framing")
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError("expected a message object")
    return result


def encode_json_line(payload: dict) -> bytes:
    """Encode a dict as compact newline-terminated UTF-8 JSON (NaN forbidden)."""
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8") + b"\n"


def call_unix_socket(
    address: str | os.PathLike,
    payload: dict,
    *,
    max_reply: int = 131072,
    timeout: float = 15.0,
    validate_status: bool = False,
) -> dict:
    """Send one JSON-line request to a local AF_UNIX socket and return the JSON object reply."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(timeout)
        conn.connect(str(address))
        conn.sendall(encode_json_line(payload))
        with conn.makefile("rb") as reader:
            result = read_json_line(reader, max_reply)
    if validate_status and result.get("status") not in ("ok", "error"):
        raise ValueError("invalid service reply")
    return result


def serve_unix_json(
    handler: Callable[[socket.socket], None],
    *,
    expected_uid: int,
    sd_listen_fds: bool = True,
) -> None:
    """Accept connections on systemd-passed AF_UNIX socket fd 3 and enforce peer UID."""
    if sd_listen_fds:
        if int(os.environ.get("LISTEN_PID", "0")) != os.getpid() or os.environ.get("LISTEN_FDS") != "1":
            raise RuntimeError("service requires its system socket")
    with socket.socket(fileno=3) as server:
        while True:
            conn, _ = server.accept()
            with conn:
                if peer_uid(conn) == expected_uid:
                    handler(conn)
