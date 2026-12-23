"""
replies.py
----------
What commands get (Context) and give back (Reply), with no Discord or hub code in them,
so main.py (Discord) and hub_bridge.py (Bot Hub web page) can render the same answers
and the commands can be tested without either.
"""

from dataclasses import dataclass, field

PREFIX = "!"
COLOR = 0x3BA55D      # embed color (ARK green)
WARN_COLOR = 0xE67E22


@dataclass
class Reply:
    text: str | None = None
    embed: dict | None = None                                   # a Discord embed dict
    buttons: list[tuple[str, str]] = field(default_factory=list)  # (label, command to run on click)
    files: list[tuple[str, bytes]] = field(default_factory=list)  # (file name, contents): pictures the embed
                                                                  # shows as attachment://<file name>


@dataclass
class Context:
    user_id: str                       # Discord user id (the hub acts as HUB_DISCORD_ID)
    user_name: str = "you"
    channel_id: int | None = None      # where to post reminders; None = DM the user
    source: str = "discord"            # "discord" or "hub"
    files: list[tuple[str, bytes]] = field(default_factory=list)  # (file name, contents)


def text(content: str, *buttons: tuple[str, str]) -> Reply:
    return Reply(text=content, buttons=list(buttons))
