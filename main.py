"""
main.py
-------
ArkBot: ARK: Survival Ascended breeding times, imprint (cuddle) reminders and timers for Discord,
and the Bot Hub web page.  Run: python main.py

.env:
    DISCORD_TOKEN=...
    COMMAND_CHANNEL_ID=0          # only answer in this channel (0 = every channel; DMs always work)
    REMINDER_CHANNEL_ID=0         # every reminder is posted here (0 = where it was started / DM)
    HUB_URL=wss://.../bot         # optional: web chat through Bot Hub
    HUB_TOKEN=...
    HUB_DISCORD_ID=111
    RCON_HOST=1.2.3.4             # optional: the ARK server's RCON (players, save, in-game reminders)
    RCON_PORT=27020
    RCON_PASSWORD=...
    RCON_ADMIN_IDS=111,222        # Discord ids that may run !save, !broadcast, !wilddinowipe, !rcon
    RCON_REMINDERS=1              # also show reminders in the game chat
    PLAYER_EVENTS_CHANNEL_ID=0    # post "joined" / "left" here (0 = off)

Settings (settings.json) and running timers (timers.json) are saved in the working directory.
"""

import asyncio
import io
import logging
import os
import sys
import time

import discord
from dotenv import load_dotenv

from commands import Commands
from dino_data import DinoData
from hub_bridge import bind_hub
from rcon import RconClient, RconError, plain
from replies import PREFIX, Context, Reply
from settings_store import SettingsStore
from timefmt import stamp
from timers import TimerStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S", handlers=[logging.StreamHandler(sys.stdout)])
log = logging.getLogger("ArkBot")

load_dotenv()

CHECK_EVERY = 15          # seconds between reminder checks
LATE_AFTER = 5 * 60       # a reminder sent later than this says so (the bot was offline)
MAX_FILE_BYTES = 1024 * 1024


def _env_int(name: str) -> int | None:
    value = os.getenv(name, "").strip()
    return int(value) if value.isdigit() and int(value) else None


COMMAND_CHANNEL_ID = _env_int("COMMAND_CHANNEL_ID")
REMINDER_CHANNEL_ID = _env_int("REMINDER_CHANNEL_ID")
PLAYER_EVENTS_CHANNEL_ID = _env_int("PLAYER_EVENTS_CHANNEL_ID")
PLAYER_CHECK_EVERY = 60   # seconds between player list checks for joined / left
RCON_REMINDERS = os.getenv("RCON_REMINDERS", "1").strip().lower() not in ("0", "false", "no", "off")


def make_rcon() -> RconClient | None:
    host, password = os.getenv("RCON_HOST", "").strip(), os.getenv("RCON_PASSWORD", "").strip()
    if not (host and password):
        return None
    port = _env_int("RCON_PORT") or 27020
    log.info("RCON enabled: %s:%s", host, port)
    return RconClient(host, port, password)


rcon = make_rcon()
ADMIN_IDS = {part.strip() for part in os.getenv("RCON_ADMIN_IDS", "").split(",") if part.strip().isdigit()}

settings = SettingsStore("settings.json")
dinos = DinoData()
timers = TimerStore("timers.json")
commands = Commands(settings, dinos, timers, reminder_channel_id=REMINDER_CHANNEL_ID, rcon=rcon,
                    admin_ids=ADMIN_IDS)
hub = bind_hub(commands)


# ---------------- rendering ----------------

def make_view(buttons: list[tuple[str, str]]) -> discord.ui.View | None:
    """Buttons carry their command in custom_id ("cmd:!cuddled 3") and on_interaction runs it, so they
    keep working after the view times out or the bot restarts. The timeout only frees discord.py's memory."""
    if not buttons:
        return None
    view = discord.ui.View(timeout=600)
    for label, command in buttons[:25]:
        view.add_item(discord.ui.Button(label=label[:80], custom_id=f"cmd:{command}"[:100],
                                        style=discord.ButtonStyle.secondary))
    return view


def send_kwargs(reply: Reply) -> dict:
    kwargs = {}
    if reply.text:
        kwargs["content"] = reply.text[:2000]
    if reply.embed:
        kwargs["embed"] = discord.Embed.from_dict(reply.embed)
    view = make_view(reply.buttons)
    if view:
        kwargs["view"] = view
    if reply.files:
        kwargs["files"] = [discord.File(io.BytesIO(data), filename=name) for name, data in reply.files]
    return kwargs


def run_command(query: str, ctx: Context) -> list[Reply]:
    try:
        return commands.handle(query, ctx)
    except Exception:
        log.exception("Command failed: %s", query)
        return [Reply(text="Something went wrong with that command. The details are in the bot's log.")]


async def answer(query: str, ctx: Context) -> list[Reply]:
    """Server commands wait on the network, so they run in a thread and the bot keeps responding."""
    if commands.uses_server(query):
        return await asyncio.to_thread(run_command, query, ctx)
    return run_command(query, ctx)


# ---------------- client ----------------

class ArkBot(discord.Client):
    async def setup_hook(self):
        self.loop.create_task(self.reminder_loop())
        if rcon and PLAYER_EVENTS_CHANNEL_ID:
            self.loop.create_task(self.player_loop())
        if hub:
            self.loop.create_task(hub.client.run())

    async def on_ready(self):
        log.info("Logged in as %s (%s). %d creatures, %d running jobs.",
                 self.user, self.user.id, len(dinos.dinos), len(timers.jobs))
        if hub:
            await hub.refresh_info(self.user.display_name, str(self.user.display_avatar.url))

    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.content.startswith(PREFIX):
            return
        is_dm = isinstance(message.channel, discord.DMChannel)
        if COMMAND_CHANNEL_ID and not is_dm and message.channel.id != COMMAND_CHANNEL_ID:
            return
        files = []
        for attachment in message.attachments[:5]:
            if attachment.size <= MAX_FILE_BYTES:
                files.append((attachment.filename, await attachment.read()))
        ctx = Context(user_id=str(message.author.id), user_name=message.author.display_name,
                      channel_id=None if is_dm else message.channel.id, source="discord", files=files)
        for reply in await answer(message.content[len(PREFIX):], ctx):
            await message.channel.send(**send_kwargs(reply))

    async def on_interaction(self, interaction: discord.Interaction):
        custom_id = (interaction.data or {}).get("custom_id", "")
        if interaction.type != discord.InteractionType.component or not custom_id.startswith("cmd:"):
            return
        is_dm = interaction.guild is None
        ctx = Context(user_id=str(interaction.user.id), user_name=interaction.user.display_name,
                      channel_id=None if is_dm else interaction.channel_id, source="discord")
        # Acknowledge on the clicked message itself (a "deferred update"), then post the result as a
        # follow-up. Answering a click with a new message instead leaves the clicked message's buttons
        # disabled in the Discord client until the chat is reopened.
        await interaction.response.defer()
        replies = await answer(custom_id[4:].lstrip(PREFIX), ctx)
        for reply in replies:
            await interaction.followup.send(**send_kwargs(reply))

    # ---------------- reminders ----------------

    async def reminder_loop(self):
        await self.wait_until_ready()
        while not self.is_closed():
            try:
                for job, event in timers.due():
                    await self.send_reminder(job, event)
            except Exception:
                log.exception("Reminder check failed")
            await asyncio.sleep(CHECK_EVERY)

    async def send_reminder(self, job: dict, event):
        content = event.text
        if time.time() - event.at > LATE_AFTER:
            content += f" (late: it was due {stamp(event.at)} while the bot was offline)"
        buttons = [("✅ Cuddled", f"{PREFIX}cuddled {job['id']}")] if event.cuddle else []
        if job.get("kind") == "breed" and event.key != "adult":
            buttons.append(("💀 Baby died", f"{PREFIX}died {job['id']}"))
        reply = Reply(text=content, buttons=buttons)
        notify = job.get("notify") or {}
        user_id = str(notify.get("user_id") or "")
        # REMINDER_CHANNEL_ID wins, also for jobs started before it was set
        channel_id = REMINDER_CHANNEL_ID or notify.get("channel_id")
        try:
            if channel_id:
                channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
                if user_id.isdigit():
                    reply.text = f"<@{user_id}> {content}"
                await channel.send(**send_kwargs(reply),
                                   allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))
            elif user_id.isdigit():
                user = self.get_user(int(user_id)) or await self.fetch_user(int(user_id))
                await user.send(**send_kwargs(reply))
            else:
                log.warning("Reminder #%s has nowhere to go (set REMINDER_CHANNEL_ID or HUB_DISCORD_ID): %s",
                            job["id"], content)
        except discord.HTTPException as e:
            log.error("Could not send reminder #%s: %s", job["id"], e)
        if rcon and RCON_REMINDERS:
            try:
                await asyncio.to_thread(rcon.command, f"ServerChat [ArkBot] {plain(content)}"[:400])
            except RconError:
                pass   # the server is down or restarting; Discord still got it

    # ---------------- players joining / leaving ----------------

    async def player_loop(self):
        """Every minute: compare the player list and post who joined or left. When the server can't be
        reached nothing is posted, so a restart doesn't look like everyone leaving."""
        await self.wait_until_ready()
        online: dict[str, str] | None = None     # id -> name; None until the first successful check
        while not self.is_closed():
            try:
                now = {p.id: p.name for p in await asyncio.to_thread(rcon.players)}
                if online is not None:
                    lines = [f"🟢 **{name}** joined the server" for pid, name in now.items() if pid not in online]
                    lines += [f"🔴 **{name}** left the server" for pid, name in online.items() if pid not in now]
                    if lines:
                        channel = (self.get_channel(PLAYER_EVENTS_CHANNEL_ID)
                                   or await self.fetch_channel(PLAYER_EVENTS_CHANNEL_ID))
                        await channel.send("\n".join(lines)[:2000])
                online = now
            except RconError:
                pass
            except Exception:
                log.exception("Player check failed")
            await asyncio.sleep(PLAYER_CHECK_EVERY)


def main():
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        sys.exit("Set DISCORD_TOKEN in .env (copy .env.example)")
    intents = discord.Intents.default()
    intents.message_content = True
    ArkBot(intents=intents).run(token, log_handler=None)


if __name__ == "__main__":
    main()
