"""
rcon.py
-------
Talk to the ARK server over RCON (the Source RCON protocol ARK uses), with only the standard library.

    client = RconClient("1.2.3.4", 27020, "password")
    client.command("ListPlayers")      # -> "0. Bob, 0002a1b2c3...\n" or "No Players Connected"

The connection is kept open and made again when it drops. Calls block (a few seconds at most when the
server is down), so async code runs them with asyncio.to_thread. A lock keeps calls from different
threads apart.

Turn RCON on in the server's GameUserSettings.ini ([ServerSettings] RCONEnabled=True, RCONPort=27020)
and use the ServerAdminPassword as the password.
"""

import logging
import re
import socket
import struct
import threading
import time
from dataclasses import dataclass

log = logging.getLogger("RCON")

AUTH, AUTH_RESPONSE, EXEC, RESPONSE = 3, 2, 2, 0
MAX_PACKET = 4096 + 14


class RconError(Exception):
    """The server can't be reached, or the password is wrong. The message is meant for people."""


@dataclass
class Player:
    name: str
    id: str          # EOS / Steam id, as ListPlayers shows it


def parse_players(output: str) -> list[Player]:
    """ListPlayers: '0. Bob, 0002a1b2c3d4...' per line, or 'No Players Connected'."""
    players = []
    for line in output.splitlines():
        match = re.match(r"\s*\d+\.\s*(.*?),\s*(\S+)\s*$", line)
        if match:
            players.append(Player(match.group(1).strip() or "(no name)", match.group(2)))
    return players


class RconClient:
    def __init__(self, host: str, port: int, password: str, timeout: float = 5.0):
        self.host, self.port, self.password, self.timeout = host, port, password, timeout
        self._sock: socket.socket | None = None
        self._lock = threading.Lock()
        self._next_id = 0
        self._failed_at = 0.0

    def __repr__(self):
        return f"RconClient({self.host}:{self.port})"

    # ---------------- protocol ----------------

    def _id(self) -> int:
        self._next_id = self._next_id % 2_000_000_000 + 1
        return self._next_id

    def _send(self, packet_id: int, kind: int, body: str):
        data = struct.pack("<ii", packet_id, kind) + body.encode("utf-8") + b"\x00\x00"
        self._sock.sendall(struct.pack("<i", len(data)) + data)

    def _read_exact(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            chunk = self._sock.recv(size - len(data))
            if not chunk:
                raise ConnectionError("the server closed the connection")
            data += chunk
        return data

    def _receive(self) -> tuple[int, int, str]:
        (size,) = struct.unpack("<i", self._read_exact(4))
        if not 10 <= size <= 1024 * 1024:
            raise ConnectionError(f"bad packet size {size}")
        data = self._read_exact(size)
        packet_id, kind = struct.unpack("<ii", data[:8])
        return packet_id, kind, data[8:-2].decode("utf-8", errors="replace")

    def _connect(self):
        self.close()
        sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        sock.settimeout(self.timeout)
        self._sock = sock
        auth_id = self._id()
        self._send(auth_id, AUTH, self.password)
        while True:   # some servers send an empty RESPONSE before the AUTH_RESPONSE
            packet_id, kind, _ = self._receive()
            if kind == AUTH_RESPONSE:
                if packet_id == -1:
                    self.close()
                    raise RconError("the server refused the RCON password (it's the ServerAdminPassword)")
                return

    def _exec(self, command: str) -> str:
        request_id = self._id()
        self._send(request_id, EXEC, command)
        while True:
            packet_id, kind, body = self._receive()
            if packet_id == request_id and kind == RESPONSE:
                return body

    # ---------------- use ----------------

    def command(self, command: str) -> str:
        """Run one console command and return what the server answered (often 'Server received, But no
        response!!' for commands without output). Raises RconError when it can't."""
        with self._lock:
            for attempt in (1, 2):    # a kept-open connection may have died: make it again once
                try:
                    if self._sock is None:
                        self._connect()
                    answer = self._exec(command)
                    self._failed_at = 0.0
                    return answer.strip()
                except RconError:
                    raise
                except (OSError, ConnectionError, struct.error) as error:
                    self.close()
                    if attempt == 2:
                        if not self._failed_at:
                            log.warning("RCON %s:%s failed: %s", self.host, self.port, error)
                        self._failed_at = time.time()
                        raise RconError(f"can't reach the server's RCON at {self.host}:{self.port} "
                                        f"(is the server up and RCON on?)") from error
        raise RconError("unreachable")

    def players(self) -> list[Player]:
        return parse_players(self.command("ListPlayers"))

    def close(self):
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None


# ---------------- game chat ----------------

def plain(content: str, now: float | None = None) -> str:
    """Discord text -> something the game chat shows well: <t:...:R> becomes 'in 5m' / '5m ago',
    mentions, **bold** and emoji go."""
    from timefmt import fmt_duration
    now = time.time() if now is None else now

    def when(match):
        delta = int(match.group(1)) - now
        return f"in {fmt_duration(delta)}" if delta >= 0 else f"{fmt_duration(-delta)} ago"

    content = re.sub(r"<t:(\d+)(?::\w)?>", when, content)
    content = re.sub(r"<@!?\d+>|<#\d+>", "", content)
    content = content.replace("**", "").replace("`", "")
    content = "".join(ch for ch in content if ord(ch) < 0x2000 or ch in "–—…")   # no emoji
    return re.sub(r"\s+", " ", content).strip()
