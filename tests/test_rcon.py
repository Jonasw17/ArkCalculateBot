import socket
import struct
import threading

import pytest

from commands import Commands
from dino_data import DinoData
from rcon import RconClient, RconError, parse_players, plain
from replies import Context
from settings_store import SettingsStore
from timers import TimerStore

PLAYERS = "0. Bob, 0002a1b2c3d4e5f6\n1. Alice Smith, 0002ffffeeee1111\n"


class FakeArk:
    """A tiny RCON server: password 'secret', answers ListPlayers, echoes the rest like ARK does."""

    def __init__(self):
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen()
        self.port = self.server.getsockname()[1]
        self.commands = []
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self.handle, args=(conn,), daemon=True).start()

    @staticmethod
    def send(conn, packet_id, kind, body):
        data = struct.pack("<ii", packet_id, kind) + body.encode() + b"\x00\x00"
        conn.sendall(struct.pack("<i", len(data)) + data)

    def handle(self, conn):
        with conn:
            while True:
                head = conn.recv(4)
                if len(head) < 4:
                    return
                (size,) = struct.unpack("<i", head)
                data = b""
                while len(data) < size:
                    data += conn.recv(size - len(data))
                packet_id, kind = struct.unpack("<ii", data[:8])
                body = data[8:-2].decode()
                if kind == 3:
                    self.send(conn, packet_id, 0, "")                  # empty RESPONSE first, like some servers
                    self.send(conn, packet_id if body == "secret" else -1, 2, "")
                    if body != "secret":
                        return
                else:
                    self.commands.append(body)
                    answer = PLAYERS if body == "ListPlayers" else "Server received, But no response!! "
                    self.send(conn, packet_id, 0, answer)

    def close(self):
        self.server.close()


@pytest.fixture
def ark():
    server = FakeArk()
    yield server
    server.close()


def test_client_talks_rcon(ark):
    client = RconClient("127.0.0.1", ark.port, "secret", timeout=2)
    assert [p.name for p in client.players()] == ["Bob", "Alice Smith"]
    client.command("SaveWorld")
    client.close()                       # a dropped connection is made again
    client.command("Broadcast hi")
    assert ark.commands == ["ListPlayers", "SaveWorld", "Broadcast hi"]


def test_wrong_password_and_no_server(ark):
    with pytest.raises(RconError, match="password"):
        RconClient("127.0.0.1", ark.port, "nope", timeout=2).command("ListPlayers")
    port = ark.port
    ark.close()
    with pytest.raises(RconError, match="can't reach"):
        RconClient("127.0.0.1", port, "secret", timeout=1).command("ListPlayers")


def test_parse_and_plain():
    assert parse_players("No Players Connected") == []
    assert parse_players(PLAYERS)[1].id == "0002ffffeeee1111"
    text = plain("<@111> 🤗 Rex \"Bob\": cuddle #2 of 9 is due **now** (late: it was due <t:1000:R>)", now=1300)
    assert text == 'Rex "Bob": cuddle #2 of 9 is due now (late: it was due 5m ago)'


# ---------------- commands ----------------

class FakeClient:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def command(self, command):
        if self.fail:
            raise RconError("can't reach the server's RCON at x:1 (is the server up and RCON on?)")
        self.sent.append(command)
        return PLAYERS if command == "ListPlayers" else "Server received, But no response!!"


ADMIN = Context(user_id="111", channel_id=5)
GUEST = Context(user_id="222", channel_id=5)


def make_bot(tmp_path, client):
    return Commands(SettingsStore(tmp_path / "s.json"), DinoData(), TimerStore(tmp_path / "t.json"),
                    rcon=client, admin_ids={"111"})


def test_players_for_everyone(tmp_path):
    reply = make_bot(tmp_path, FakeClient()).handle("players", GUEST)[0]
    assert reply.embed["title"] == "🟢 2 online" and "Alice Smith" in reply.embed["description"]


def test_admin_commands(tmp_path):
    client = FakeClient()
    bot = make_bot(tmp_path, client)
    assert "Only the server admins" in bot.handle("save", GUEST)[0].text
    assert "saved" in bot.handle("save", ADMIN)[0].text
    assert "Sent to everyone" in bot.handle("broadcast  Restart in 10m", ADMIN)[0].text
    ask = bot.handle("wilddinowipe", ADMIN)[0]
    assert "Sure?" in ask.text and ask.buttons[0][1] == "!wilddinowipe confirm"
    bot.handle("wilddinowipe confirm", ADMIN)
    assert "no output" in bot.handle("rcon SetTimeOfDay 08:00", ADMIN)[0].text
    assert client.sent == ["SaveWorld", "Broadcast Restart in 10m", "DestroyWildDinos", "SetTimeOfDay 08:00"]


def test_server_down_and_not_set_up(tmp_path):
    assert "Couldn't do that" in make_bot(tmp_path, FakeClient(fail=True)).handle("online", ADMIN)[0].text
    assert "RCON isn't set up" in make_bot(tmp_path, None).handle("players", ADMIN)[0].text


def test_uses_server():
    assert Commands.uses_server("players") and Commands.uses_server("!rcon ListPlayers")
    assert not Commands.uses_server("breed rex") and not Commands.uses_server("")
