"""
hub_bridge.py
-------------
Answer messages from the Bot Hub web page with the same commands as Discord.

The hub can't push messages to the page, so reminders always go to Discord: to REMINDER_CHANNEL_ID
when set, otherwise as a DM to HUB_DISCORD_ID. Attach ini files on the page to import settings.

.env:
    HUB_URL=wss://bots.example.com/bot   # the hub address with /bot at the end
    HUB_TOKEN=...                        # this bot's token from the hub's BOT_TOKENS
    HUB_DISCORD_ID=123                   # your Discord user id: the page acts as you
"""

import asyncio
import logging
import os

from commands import COMMANDS, Commands
from hub_client import HubClient, buttons, embed, text
from replies import COLOR, PREFIX, Context, Reply

log = logging.getLogger("Hub")

MAX_FILE_BYTES = 1024 * 1024   # ini files are a few KB


class HubBridge:
    def __init__(self, commands: Commands, url: str, token: str, discord_id: str):
        self.commands = commands
        self.discord_id = discord_id
        self.client = HubClient(url, token, self.bot_info(), self.on_message, self.on_suggest)

    def bot_info(self, name: str = "ArkBot", avatar: str = "") -> dict:
        return {
            "name": name,
            "description": "ARK: Survival Ascended breeding, imprint reminders, taming, creature picks per map and timers",
            "avatar": avatar,
            "color": COLOR,
            "prefix": PREFIX,
            "placeholder": f"e.g. {PREFIX}breed rex",
            "commands": [{"name": n, "usage": u, "description": d, "group": g} for g, n, u, d in COMMANDS],
        }

    async def refresh_info(self, name: str, avatar: str):
        """Call after logging in to Discord, so the hub shows the bot's real name and avatar."""
        await self.client.update_info(self.bot_info(name, avatar))

    async def on_message(self, message: str, user: dict, attachments) -> list:
        query = message.strip()
        if query.startswith(PREFIX):
            query = query[len(PREFIX):].strip()
        files = []
        for attachment in attachments:
            if attachment.size > MAX_FILE_BYTES:
                return [text(f"`{attachment.name}` is too big for an ini file.")]
            files.append((attachment.name, await attachment.read()))
        if files and not query:
            query = "settings"
        ctx = Context(user_id=self.discord_id or "hub", user_name="Web", source="hub", files=files)
        if self.commands.uses_server(query):   # waits on the game server: keep the hub connection responsive
            replies = await asyncio.to_thread(self.commands.handle, query, ctx)
        else:
            replies = self.commands.handle(query, ctx)
        return [part for reply in replies for part in to_hub(reply)]

    async def on_suggest(self, message: str) -> list:
        return self.commands.suggest(message)


def to_hub(reply: Reply) -> list:
    parts = []
    if reply.text:
        parts.append(text(reply.text))
    if reply.embed:
        card = reply.embed
        if reply.files:   # the page only shows pictures from web links, not ones the bot sends along
            card = {k: v for k, v in card.items() if k != "image"}
        parts.append(embed(card))
    if reply.files:
        link = f" or on [the wiki]({reply.embed['url']})" if reply.embed and reply.embed.get("url") else ""
        parts.append(text(f"🖼️ The picture only shows in Discord{link}."))
    if reply.buttons:
        parts.append(buttons(reply.buttons))
    return parts


def bind_hub(commands: Commands) -> HubBridge | None:
    """Make the hub connection when HUB_URL and HUB_TOKEN are set. Run bridge.client.run() to connect."""
    url = os.getenv("HUB_URL", "").strip()
    token = os.getenv("HUB_TOKEN", "").strip()
    if not (url and token):
        return None
    discord_id = os.getenv("HUB_DISCORD_ID", "").strip()
    if discord_id and not discord_id.isdigit():
        log.warning("HUB_DISCORD_ID is not a number - ignoring it")
        discord_id = ""
    if not discord_id and not commands.reminder_channel_id:
        log.warning("Set REMINDER_CHANNEL_ID or HUB_DISCORD_ID: reminders started on the hub page have nowhere to go")
    log.info("Bot Hub enabled: connecting to %s", url)
    return HubBridge(commands, url, token, discord_id)
