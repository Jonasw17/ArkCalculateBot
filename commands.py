"""
commands.py
-----------
Every command, shared by Discord (main.py) and the Bot Hub page (hub_bridge.py).
Commands.handle(query, ctx) takes the text without the "!" and returns a list of Reply.
"""

import json
import logging
from pathlib import Path

import re

import roles as role_data
import taming
from rcon import RconClient, RconError, parse_players
from spawnmaps import SpawnMaps
from breeding import BreedingTimes, compute
from dino_data import DinoData
from replies import COLOR, PREFIX, WARN_COLOR, Context, Reply, text
from settings_store import KEYS, SINGLEPLAYER_BOOST, SettingsStore, parse_ini, resolve_key
from timefmt import fmt_duration, parse_duration, stamp
from timers import TimerStore, label

log = logging.getLogger("Commands")

P = PREFIX
LEVELING_FILE = Path(__file__).resolve().parent / "data" / "leveling.json"
EGG_WORDS = {"egg", "laid", "pregnant", "mated", "start"}
BORN_WORDS = {"born", "baby", "hatched"}
INI_HINT = ("Singleplayer ini files are in `steamapps\\common\\ARK Survival Ascended\\ShooterGame\\Saved\\"
            "Config\\Windows\\` (Game.ini and GameUserSettings.ini).")

# (group, name, usage, description): !help and the clickable commands on the hub page
COMMANDS = [
    ("Breeding", "breed", "<dino> [egg|born] [nickname]", "Breeding times; egg/born starts the reminders"),
    ("Breeding", "cuddled", "[#]", "You just cuddled: the next reminders move to match"),
    ("Breeding", "died", "[#]", "The baby died: stop its reminders"),
    ("Breeding", "mating", "<dino> [start]", "Female mating cooldown (start = remind me)"),
    ("Taming", "tame", "<dino> [level] [food]", "Food, time, effectiveness and narcotics (level 150 if left out)"),
    ("Find", "best", "<tank|damage|fast> [land|air|water] [map]",
     "Good creatures for a job, e.g. `!tank land ragnarok`, `!water fast damage`"),
    ("Find", "spawn", "<dino | resource> [map]",
     "Where it spawns or where to find it, on the map, e.g. `!spawn rex island`, `!spawn metal rag`, "
     "`!spawn cementing paste`"),
    ("Find", "map", "[name | off]", "Show a map; also the map `!spawn`, `!best` and `!xp` use when you don't type one"),
    ("Find", "xp", "[map]", "Fast ways to level up, e.g. `!xp ragnarok`"),
    ("Timers", "timer", "<2h30m> [text]", "A plain reminder"),
    ("Timers", "timers", "", "Everything that is running"),
    ("Timers", "cancel", "<#>", "Stop a breeding job or timer"),
    ("Server", "players", "", "Who is online on the server (RCON)"),
    ("Server", "save", "", "Save the world now (admins)"),
    ("Server", "broadcast", "<text>", "Message on everyone's screen in the game (admins)"),
    ("Server", "wilddinowipe", "", "Kill all wild creatures so they respawn (admins, asks first)"),
    ("Server", "rcon", "<command>", "Any console command, e.g. `!rcon GetChat` (admins)"),
    ("Settings", "settings", "[set <key> <value> | singleplayer on|off | reset]",
     "Show multipliers; attach Game.ini / GameUserSettings.ini to import them"),
    ("Settings", "profile", "[name | delete <name>]", "Switch or create a settings profile"),
    ("Settings", "calibrate", "<dino> <time> [hatch]", "Match the game: the full grow (or hatch) time you saw"),
    ("Info", "dinos", "<text>", "Search creature names"),
    ("Info", "help", "", "All commands"),
]


def _num(value: float) -> str:
    return f"{value:.4g}"


def _pct(value: float) -> str:
    return f"{value * 100:.1f}".rstrip("0").rstrip(".") + "%"


def _job_id(arg: str) -> int | None:
    arg = arg.strip().lstrip("#")
    return int(arg) if arg.isdigit() else None


ROLE_TITLES = {"tank": "Tank", "damage": "Damage", "speed": "Fast"}
ROLE_ICONS = {"tank": "🛡️", "damage": "⚔️", "speed": "💨"}


def _bar(rating: int) -> str:
    return "●" * rating + "○" * (5 - rating)


DEFAULT_LEVEL = 150
TABLE_ROWS = 8


def _split_level(args: str) -> tuple[str, int | None, str]:
    """'woolly rhino 120 mutton' -> ('woolly rhino', 120, 'mutton'); no number -> level None."""
    tokens = args.split()
    for i, token in enumerate(tokens):
        if i > 0 and token.isdigit():
            return " ".join(tokens[:i]), int(token), " ".join(tokens[i + 1:])
    return args.strip(), None, ""


def _split_stage(args: str, words: set[str]) -> tuple[str, str | None, str]:
    """'woolly rhino egg Bob' -> ('woolly rhino', 'egg', 'Bob')."""
    tokens = args.split()
    for i, token in enumerate(tokens):
        if i > 0 and token.lower() in words:
            return " ".join(tokens[:i]), token.lower(), " ".join(tokens[i + 1:])[:32]
    return args.strip(), None, ""


# command -> method; these talk to the game server over RCON
SERVER_COMMANDS = {
    "players": "cmd_players", "online": "cmd_players", "who": "cmd_players",
    "save": "cmd_save", "saveworld": "cmd_save",
    "broadcast": "cmd_broadcast",
    "wilddinowipe": "cmd_wipe", "dinowipe": "cmd_wipe", "destroywilddinos": "cmd_wipe",
    "rcon": "cmd_rcon",
}
NO_OUTPUT = "server received, but no response"


class Commands:
    def __init__(self, settings: SettingsStore, dinos: DinoData, timers: TimerStore,
                 reminder_channel_id: int | None = None, roles: role_data.RoleData | None = None,
                 spawn: SpawnMaps | None = None, rcon: RconClient | None = None,
                 admin_ids: set[str] | None = None):
        self.settings = settings
        self.dinos = dinos
        self.timers = timers
        self.roles = roles or role_data.RoleData()
        self.spawn = spawn or SpawnMaps()
        self.rcon = rcon                        # None: RCON isn't set up (.env RCON_HOST / RCON_PASSWORD)
        self.admin_ids = admin_ids or set()     # Discord ids allowed to run the admin server commands
        self.leveling: dict = json.loads(LEVELING_FILE.read_text(encoding="utf-8"))
        self.reminder_channel_id = reminder_channel_id   # REMINDER_CHANNEL_ID: every reminder goes here

    # ---------------- routing ----------------

    def handle(self, query: str, ctx: Context) -> list[Reply]:
        parts = query.strip().split(None, 1)
        if not parts:
            return [text(f"Type a command, e.g. `{P}breed rex`. `{P}help` lists them all.")]
        cmd, args = parts[0].lower(), (parts[1].strip() if len(parts) > 1 else "")
        handler = {
            "help": self.cmd_help, "commands": self.cmd_help,
            "breed": self.cmd_breed, "baby": self.cmd_breed,
            "cuddled": self.cmd_cuddled, "cuddle": self.cmd_cuddled, "imprinted": self.cmd_cuddled,
            "mating": self.cmd_mating, "mate": self.cmd_mating,
            "tame": self.cmd_tame, "taming": self.cmd_tame,
            "timer": self.cmd_timer, "timers": self.cmd_timers, "babies": self.cmd_timers,
            "cancel": self.cmd_cancel, "stop": self.cmd_cancel,
            "died": self.cmd_died, "dead": self.cmd_died, "rip": self.cmd_died,
            "settings": self.cmd_settings, "profile": self.cmd_profile, "profiles": self.cmd_profile,
            "calibrate": self.cmd_calibrate,
            "dinos": self.cmd_dinos, "dino": self.cmd_dinos,
            "best": self.cmd_best, "find": self.cmd_best, "recommend": self.cmd_best,
            "map": self.cmd_map, "maps": self.cmd_map,
            "spawn": self.cmd_spawn, "spawns": self.cmd_spawn, "where": self.cmd_spawn,
            **{name: getattr(self, method) for name, method in SERVER_COMMANDS.items()},
            "xp": self.cmd_xp, "exp": self.cmd_xp, "level": self.cmd_xp, "levels": self.cmd_xp,
            "leveling": self.cmd_xp, "levelup": self.cmd_xp,
        }.get(cmd)
        if handler is None and (cmd in role_data.ROLE_WORDS or cmd in role_data.HABITAT_WORDS
                                or cmd in role_data.AMPHIBIOUS_WORDS):
            return self.cmd_best(f"{cmd} {args}", ctx)   # "!tank land ragnarok", "!air damage", "!water fast"
        if handler is None:
            return [text(f"Unknown command `{P}{cmd}`. `{P}help` lists them all.")]
        return handler(args, ctx)

    @staticmethod
    def uses_server(query: str) -> bool:
        """True for commands that talk to the game server: callers run those off the event loop."""
        parts = query.strip().lstrip(P).split(None, 1)
        return bool(parts) and parts[0].lower() in SERVER_COMMANDS

    def suggest(self, query: str) -> list[str]:
        """Autocomplete for the hub page: command names, then creature names."""
        body = query.lstrip().lstrip(P)
        if " " not in body:
            return [f"{P}{name} " for _, name, _, _ in COMMANDS if name.startswith(body.lower())][:15]
        cmd, rest = body.split(" ", 1)
        cmd = cmd.lower()
        if cmd in ("map", "xp") or cmd in role_data.ROLE_WORDS or cmd in role_data.HABITAT_WORDS or cmd == "best":
            last = rest.split(" ")[-1].lower()
            head = rest[:len(rest) - len(last)]
            if len(last) < 1:
                return []
            keys = self.spawn.maps if cmd == "map" else self.roles.maps
            return [f"{P}{cmd} {head}{key}" for key in keys if key.startswith(last)][:15]
        if cmd in ("spawn", "spawns", "where") and len(rest.strip()) >= 2:
            query, key = self.spawn.split_query(rest)
            if key:
                return []
            name, hits = self.spawn.find(query)
            return [f"{P}spawn {n}" for n in ([name] if name else hits)][:15]
        if cmd not in ("breed", "mating", "calibrate", "tame") or len(rest.strip()) < 2:
            return []
        need = "taming" if cmd == "tame" else "breeding"
        return [f"{P}{cmd} {name}" for name in self.dinos.search(rest, need=need, limit=15)]

    def _notify(self, ctx: Context) -> dict:
        """Where a new job's reminders go: the reminder channel, else where it was started
        (a Discord channel, or a DM when started in a DM or on the hub page)."""
        channel = self.reminder_channel_id or (ctx.channel_id if ctx.source == "discord" else None)
        return {"channel_id": channel, "user_id": ctx.user_id}

    def _where(self, ctx: Context) -> str:
        channel = self._notify(ctx)["channel_id"]
        if not channel:
            return "your Discord DMs"
        if ctx.source == "discord" and channel == ctx.channel_id:
            return "this channel"
        return f"<#{channel}>" if ctx.source == "discord" else "the Discord reminder channel"

    def _find(self, query: str, command: str, need: str = "breeding") -> tuple[str | None, list[Reply]]:
        if not query:
            return None, [text(f"Which creature? e.g. `{P}{command} rex`")]
        name, suggestions = self.dinos.find(query, need=need)
        if name:
            return name, []
        if not suggestions:
            what = "I have taming data for" if need == "taming" else "can breed"
            return None, [text(f"I don't know a creature called `{query}` that {what}. "
                               f"Try `{P}dinos {query[:4]}`.")]
        return None, [text("Did you mean one of these?",
                           *[(s, f"{P}{command} {s}") for s in suggestions[:5]])]

    def _times(self, name: str) -> BreedingTimes:
        return compute(self.dinos.get(name)["breeding"], self.settings.effective())

    def _profile_line(self) -> str:
        sp = " · singleplayer settings on" if self.settings.profile.get("singleplayer") else ""
        cal = " · calibrated" if self.settings.profile.get("calibration") else ""
        map_key = self.settings.profile.get("map")
        on_map = f" · map {self._map_name(map_key)}" if self._map_name(map_key) else ""
        return f"Profile `{self.settings.active}`{on_map}{sp}{cal}"

    # ---------------- help ----------------

    def cmd_help(self, args: str, ctx: Context) -> list[Reply]:
        groups: dict[str, list[str]] = {}
        for group, name, usage, desc in COMMANDS:
            groups.setdefault(group, []).append(f"`{P}{name}{' ' + usage if usage else ''}`: {desc}")
        lines = [f"**ArkBot**: ARK: Survival Ascended breeding, taming and creature-picking helper. {self._profile_line()}."]
        for group, items in groups.items():
            lines.append(f"\n**{group}**\n" + "\n".join(items))
        lines.append(f"\nStart with `{P}settings` (attach your ini files), then `{P}breed rex`, `{P}tame rex 150` or `{P}tank land ragnarok`.")
        return [text("\n".join(lines))]

    # ---------------- breeding ----------------

    def cmd_breed(self, args: str, ctx: Context) -> list[Reply]:
        query, stage, nickname = _split_stage(args, EGG_WORDS | BORN_WORDS)
        name, error = self._find(query, "breed")
        if not name:
            return error
        times = self._times(name)
        if stage is None:
            return [self._breed_info(name, times)]
        job = self.timers.add_breed(ctx.user_id, self._notify(ctx), name, times,
                                    from_egg=stage in EGG_WORDS, nickname=nickname)
        return [self._breed_started(job, times, ctx)]

    def _breed_info(self, name: str, t: BreedingTimes) -> Reply:
        warnings = []
        if t.cuddles_possible == 0:
            warnings.append("⚠️ It grows up before the first cuddle, so no imprinting. "
                            f"Lower the cuddle interval: `{P}settings set cuddle <lower>`.")
        elif t.max_imprint < 1:
            warnings.append(f"⚠️ Cuddles come too slowly for 100%: max imprint is **{_pct(t.max_imprint)}**.")
        incubation = fmt_duration(t.incubation)
        if t.egg_temp:
            incubation += f"\nat {_num(t.egg_temp[0])}–{_num(t.egg_temp[1])} °C"
        fields = [
            ("🤰 Gestation" if t.gestation else "🥚 Incubation", incubation),
            ("🍼 Baby (hand-feed)", fmt_duration(t.baby)),
            ("🦖 Adolescent at", fmt_duration(t.juvenile_end)),
            ("🎉 Fully grown", fmt_duration(t.maturation)),
            ("🤗 Cuddle every", fmt_duration(t.cuddle_interval)),
            ("💯 Imprint", f"{_pct(t.imprint_per_cuddle)} per cuddle\n"
                           f"{t.cuddles_planned} cuddle{'s' * (t.cuddles_planned != 1)} → {_pct(t.max_imprint)}"),
            ("💞 Mating cooldown", f"{fmt_duration(t.mating_min)} – {fmt_duration(t.mating_max)}"),
        ]
        embed = {
            "title": f"{name}: breeding",
            "color": WARN_COLOR if warnings else COLOR,
            "description": "\n".join([self._profile_line(), *warnings]),
            "fields": [{"name": n, "value": v, "inline": True} for n, v in fields],
            "footer": {"text": "Times from birth. Press a button when it happens to get reminders."},
        }
        start = ("🤰 Pregnant: start", f"{P}breed {name} pregnant") if t.gestation \
            else ("🥚 Egg laid: start", f"{P}breed {name} egg")
        return Reply(embed=embed, buttons=[start, ("🍼 Baby born: start", f"{P}breed {name} born"),
                                           ("💞 Mating cooldown", f"{P}mating {name} start")])

    def _breed_started(self, job: dict, t: BreedingTimes, ctx: Context) -> Reply:
        lines = [f"Started **#{job['id']} {label(job)}**. Reminders go to {self._where(ctx)}."]
        upcoming = self.timers.upcoming(job)
        cuddles = [e for e in upcoming if e.cuddle]
        for event in upcoming:
            if event.key == "hatch":
                lines.append(f"🐣 {'Born' if t.gestation else 'Hatches'} {stamp(event.at)}")
                if t.egg_temp:
                    lines.append(f"  keep the egg at {_num(t.egg_temp[0])}–{_num(t.egg_temp[1])} °C or it won't hatch")
            elif cuddles and event is cuddles[0]:
                lines.append(f"🤗 Cuddle {event.cuddle} of {job['cuddles_planned']} {stamp(event.at)}"
                             + (f", then every {fmt_duration(job['interval'])}" if len(cuddles) > 1 else ""))
            elif event.key == "juvenile":
                lines.append(f"🦖 Juvenile (stop hand-feeding) {stamp(event.at)}")
            elif event.key == "adult":
                lines.append(f"🎉 Fully grown {stamp(event.at)}")
        if not cuddles:
            lines.append("No cuddles: it grows up before the first cuddle request.")
        return text("\n".join(lines), ("✅ Cuddled", f"{P}cuddled {job['id']}"),
                    ("💀 Baby died", f"{P}died {job['id']}"))

    def cmd_died(self, args: str, ctx: Context) -> list[Reply]:
        """The baby died: stop all its reminders. No number = the newest baby."""
        job_id = _job_id(args) if args else None
        if job_id is None:
            if args:
                return [text(f"Use the job number from `{P}timers`, e.g. `{P}died 3`.")]
            latest = self.timers.latest_breed()
            if not latest:
                return [text("No babies are running, so there's nothing to stop.")]
            job_id = latest["id"]
        job = self.timers.cancel(job_id)
        if not job:
            return [text(f"There is no baby #{job_id}. `{P}timers` lists them.")]
        if job["kind"] != "breed":
            return [text(f"Stopped #{job_id} ({label(job) if job['kind'] != 'timer' else job['label']}).")]
        return [text(f"💀 Sorry about **{label(job)}**. Its cuddle and growth reminders are stopped.")]

    def cmd_cuddled(self, args: str, ctx: Context) -> list[Reply]:
        job_id = _job_id(args) if args else None
        if job_id is None:
            if args:
                return [text(f"Use the job number from `{P}timers`, e.g. `{P}cuddled 3`.")]
            latest = self.timers.latest_breed()
            if not latest:
                return [text(f"No babies are running. Start one with `{P}breed <dino> born`.")]
            job_id = latest["id"]
        status, job = self.timers.cuddled(job_id)
        if status == "missing":
            return [text(f"There is no baby #{job_id}. `{P}timers` lists them.")]
        next_cuddle = next((e for e in self.timers.upcoming(job) if e.cuddle), None)
        when = f" Next cuddle {stamp(next_cuddle.at)}." if next_cuddle else ""
        if status == "too_soon":
            return [text(f"I already counted a cuddle for **{label(job)}** {stamp(job['anchor'])}.{when}")]
        if status == "done" or not next_cuddle:
            return [text(f"🎉 That was the last cuddle for **{label(job)}**. "
                         f"It still pings you when it's a juvenile and fully grown.")]
        return [text(f"✅ Cuddle {job['cuddles_done']} of {job['cuddles_planned']} for **{label(job)}**.{when}")]

    def cmd_mating(self, args: str, ctx: Context) -> list[Reply]:
        query, stage, nickname = _split_stage(args, {"start", "now", "mated"})
        name, error = self._find(query, "mating")
        if not name:
            return error
        t = self._times(name)
        if stage is None:
            return [text(f"💞 A female **{name}** can mate again after "
                         f"**{fmt_duration(t.mating_min)} – {fmt_duration(t.mating_max)}** ({self._profile_line()}).",
                         ("🔔 Remind me", f"{P}mating {name} start"))]
        job = self.timers.add_mating(ctx.user_id, self._notify(ctx), name, t, nickname=nickname)
        return [text(f"Started **#{job['id']}**: I'll ping {self._where(ctx)} when {label(job)} can mate again, "
                     f"between {stamp(job['ready_min'])} and {stamp(job['ready_max'])}.",
                     ("❌ Cancel", f"{P}cancel {job['id']}"))]

    # ---------------- timers ----------------

    def cmd_timer(self, args: str, ctx: Context) -> list[Reply]:
        tokens = args.split(None, 1)
        if tokens and tokens[0].lower() == "add":
            tokens = tokens[1].split(None, 1) if len(tokens) > 1 else []
        seconds = parse_duration(tokens[0]) if tokens else None
        if not seconds:
            return [text(f"Usage: `{P}timer 2h30m Generator fuel` (also 45m, 1d4h, 1:30)")]
        what = tokens[1].strip()[:100] if len(tokens) > 1 else "Timer"
        job = self.timers.add_timer(ctx.user_id, self._notify(ctx), seconds, what)
        return [text(f"⏰ **#{job['id']}** {what}: {stamp(job['at'])} (in {self._where(ctx)})",
                     ("❌ Cancel", f"{P}cancel {job['id']}"))]

    def cmd_timers(self, args: str, ctx: Context) -> list[Reply]:
        jobs = self.timers.listed()
        if not jobs:
            return [text(f"Nothing running. `{P}breed <dino>` or `{P}timer 2h <text>` starts something.")]
        lines = []
        for job in jobs:
            upcoming = self.timers.upcoming(job)
            nxt = upcoming[0] if upcoming else None
            when = f"{stamp(nxt.at)}" if nxt else "now"
            if job["kind"] == "breed":
                left = job["cuddles_planned"] - job["cuddles_done"]
                lines.append(f"`#{job['id']}` 🦖 **{label(job)}**: next {self._event_name(nxt)} {when}"
                             f" · {left} cuddle{'s' * (left != 1)} left · adult {stamp(job['born_at'] + job['maturation'])}")
            elif job["kind"] == "mating":
                lines.append(f"`#{job['id']}` 💞 **{label(job)}** can mate {when}")
            else:
                lines.append(f"`#{job['id']}` ⏰ {job['label']} {when}")
        return [text("\n".join(lines[:25]))]

    @staticmethod
    def _event_name(event) -> str:
        if event is None:
            return "-"
        if event.cuddle:
            return f"cuddle #{event.cuddle}"
        return {"hatch": "birth", "juvenile": "juvenile", "adult": "adult"}.get(event.key, event.key)

    def cmd_cancel(self, args: str, ctx: Context) -> list[Reply]:
        job_id = _job_id(args)
        if job_id is None:
            return [text(f"Usage: `{P}cancel 3` (numbers are in `{P}timers`)")]
        job = self.timers.cancel(job_id)
        if not job:
            return [text(f"Nothing running with number #{job_id}.")]
        return [text(f"Cancelled #{job_id} ({label(job) if job['kind'] != 'timer' else job['label']}).")]

    # ---------------- server (RCON) ----------------

    def _server(self, ctx: Context, admin: bool = False) -> list[Reply] | None:
        """None when the command may go ahead, otherwise the reply that says why not."""
        if not self.rcon:
            return [text("RCON isn't set up: put `RCON_HOST`, `RCON_PORT` and `RCON_PASSWORD` in the bot's `.env` "
                         "and restart it.")]
        if admin and ctx.user_id not in self.admin_ids:
            return [text("Only the server admins can do that (`RCON_ADMIN_IDS` in the bot's `.env`).")]
        return None

    def _run(self, command: str) -> tuple[str | None, list[Reply]]:
        try:
            return self.rcon.command(command), []
        except RconError as error:
            return None, [text(f"⚠️ Couldn't do that: {error}.")]

    def cmd_players(self, args: str, ctx: Context) -> list[Reply]:
        if blocked := self._server(ctx):
            return blocked
        output, error = self._run("ListPlayers")
        if error:
            return error
        players = parse_players(output)
        if not players:
            return [text("🌙 Nobody is online on the server.")]
        names = "\n".join(f"• {p.name}" for p in players)
        return [Reply(embed={"title": f"🟢 {len(players)} online", "description": names[:4096], "color": COLOR})]

    def cmd_save(self, args: str, ctx: Context) -> list[Reply]:
        if blocked := self._server(ctx, admin=True):
            return blocked
        _, error = self._run("SaveWorld")
        return error or [text("💾 World saved.")]

    def cmd_broadcast(self, args: str, ctx: Context) -> list[Reply]:
        if blocked := self._server(ctx, admin=True):
            return blocked
        message = " ".join(args.split())[:300]
        if not message:
            return [text(f"Usage: `{P}broadcast Server restart in 10 minutes`")]
        _, error = self._run(f"Broadcast {message}")
        return error or [text(f"📢 Sent to everyone in the game: {message}")]

    def cmd_wipe(self, args: str, ctx: Context) -> list[Reply]:
        if blocked := self._server(ctx, admin=True):
            return blocked
        if args.strip().lower() != "confirm":
            return [text("⚠️ This kills **every wild creature** on the map (tames are safe); new ones spawn "
                         "over the next minutes. Sure?", ("☠️ Yes, wipe wild dinos", f"{P}wilddinowipe confirm"))]
        _, error = self._run("DestroyWildDinos")
        return error or [text("☠️ Wild creatures wiped. New ones are spawning.")]

    def cmd_rcon(self, args: str, ctx: Context) -> list[Reply]:
        if blocked := self._server(ctx, admin=True):
            return blocked
        command = args.strip()
        if not command:
            return [text(f"Usage: `{P}rcon <console command>`, e.g. `{P}rcon GetChat` or `{P}rcon ListPlayers`")]
        output, error = self._run(command)
        if error:
            return error
        if not output or output.lower().startswith(NO_OUTPUT):
            return [text(f"✅ `{command[:100]}` done (no output).")]
        return [text(f"```\n{output[:1900]}\n```")]

    # ---------------- settings ----------------

    def cmd_settings(self, args: str, ctx: Context) -> list[Reply]:
        if ctx.files:
            return [self._import(ctx.files)]
        parts = args.split()
        sub = parts[0].lower() if parts else ""
        if sub == "set":
            if len(parts) != 3:
                return [text(f"Usage: `{P}settings set mature 10`. Keys: " + ", ".join(
                    f"`{aliases[0]}`" for aliases, _ in KEYS.values()))]
            key = resolve_key(parts[1])
            try:
                value = float(parts[2].replace(",", "."))
            except ValueError:
                value = 0
            if not key or value <= 0:
                return [text(f"`{parts[1]} {parts[2]}` doesn't work: use a key like `mature` and a number above 0.")]
            self.settings.set_value(key, value)
            return [text(f"`{key}` = **{_num(value)}** in profile `{self.settings.active}`.")]
        if sub in ("singleplayer", "sp"):
            if len(parts) < 2 or parts[1].lower() not in ("on", "off", "true", "false"):
                return [text(f"Usage: `{P}settings singleplayer on` or `off`")]
            on = parts[1].lower() in ("on", "true")
            self.settings.set_singleplayer(on)
            return [text(f"Singleplayer settings **{'on' if on else 'off'}** for `{self.settings.active}`."
                         + (" Calibrations were cleared." if on else ""))]
        if sub == "reset":
            self.settings.reset()
            return [text(f"Profile `{self.settings.active}` is back to 1x everything.")]
        if sub:
            return [text(f"Unknown option `{sub}`. Use `set`, `singleplayer` or `reset`, "
                         "or attach your ini files to import them.")]
        return [self._settings_embed()]

    def _settings_embed(self) -> Reply:
        profile = self.settings.profile
        effective = self.settings.effective()
        lines = []
        for key, (aliases, desc) in KEYS.items():
            base = float(profile["multipliers"].get(key, 1.0))
            extra = []
            if profile.get("singleplayer") and key in SINGLEPLAYER_BOOST:
                extra.append(f"×{_num(SINGLEPLAYER_BOOST[key])} SP")
            if key in profile.get("calibration", {}):
                extra.append(f"×{_num(profile['calibration'][key])} calibrated")
            shown = f"**{_num(base)}**" + (f" {' '.join(extra)} = **{_num(effective[key])}**" if extra else "")
            lines.append(f"`{aliases[0]}` {desc}: {shown}")
        others = [n for n in self.settings.profiles if n != self.settings.active]
        return Reply(embed={
            "title": f"Settings: profile {self.settings.active}",
            "color": COLOR,
            "description": "\n".join(lines),
            "fields": [{"name": "Singleplayer settings", "value": "on" if profile.get("singleplayer") else "off",
                        "inline": True},
                       {"name": "Other profiles", "value": ", ".join(others) or "none", "inline": True}],
            "footer": {"text": f"Attach Game.ini / GameUserSettings.ini to {P}settings to import. "
                               + INI_HINT.replace("`", "")},
        })

    def _import(self, files: list[tuple[str, bytes]]) -> Reply:
        found: dict[str, float] = {}
        singleplayer = None
        notes: list[str] = []
        for name, data in files:
            content = data.decode("utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") \
                else data.decode("utf-8-sig", errors="replace")
            values, sp, file_notes = parse_ini(content)
            if not values and sp is None:
                notes.append(f"`{name}`: none of the multipliers I use.")
            found.update(values)
            singleplayer = sp if sp is not None else singleplayer
            notes.extend(file_notes)
        if not found and singleplayer is None:
            return text("Nothing to import. " + " ".join(notes) + "\n" + INI_HINT)
        self.settings.import_values(found, singleplayer)
        lines = [f"Imported into profile `{self.settings.active}`:"]
        lines += [f"`{key}` = **{_num(value)}**" for key, value in found.items()]
        if singleplayer is not None:
            lines.append(f"Singleplayer settings: **{'on' if singleplayer else 'off'}**")
        missing = [k for k in KEYS if k not in self.settings.profile["multipliers"]]
        if missing:
            lines.append("Not set (1x): " + ", ".join(f"`{k}`" for k in missing))
        lines += [f"ℹ️ {n}" for n in dict.fromkeys(notes)]
        if singleplayer is None and not self.settings.profile.get("singleplayer"):
            lines.append(f"Playing singleplayer with *Singleplayer Settings* ticked? `{P}settings singleplayer on`")
        return text("\n".join(lines))

    def cmd_profile(self, args: str, ctx: Context) -> list[Reply]:
        parts = args.split()
        if not parts:
            names = [f"**{n}** (active)" if n == self.settings.active else n for n in self.settings.profiles]
            return [text("Profiles: " + ", ".join(names) + f"\n`{P}profile <name>` switches or creates one.",
                         *[(n, f"{P}profile {n}") for n in self.settings.profiles if n != self.settings.active][:5])]
        if parts[0].lower() == "delete" and len(parts) == 2:
            if self.settings.delete(parts[1]):
                return [text(f"Deleted profile `{parts[1].lower()}`.")]
            return [text("Can't delete that one: it doesn't exist or it's the active profile.")]
        created = self.settings.use(parts[0])
        if created:
            return [text(f"Created and switched to profile `{self.settings.active}` (1x everything). "
                         f"Attach your ini files to `{P}settings` to fill it.")]
        return [text(f"Switched to profile `{self.settings.active}`.")]

    def cmd_calibrate(self, args: str, ctx: Context) -> list[Reply]:
        tokens = args.split()
        mode = "mature"
        if tokens and tokens[-1].lower() in ("hatch", "egg", "gestation", "mature", "grow"):
            mode = "hatch" if tokens.pop().lower() in ("hatch", "egg", "gestation") else "mature"
        seconds = parse_duration(tokens.pop()) if len(tokens) >= 2 else None
        if not seconds:
            return [text(f"Usage: `{P}calibrate rex 4h10m` (the full grow time you saw in game), "
                         f"or `{P}calibrate rex 25m hatch` for the egg.")]
        name, error = self._find(" ".join(tokens), "calibrate")
        if not name:
            return error
        key = "EggHatchSpeedMultiplier" if mode == "hatch" else "BabyMatureSpeedMultiplier"
        t = self._times(name)
        calculated = t.incubation if mode == "hatch" else t.maturation
        if not calculated:
            return [text(f"{name} has no {'incubation' if mode == 'hatch' else 'maturation'} time to calibrate.")]
        old = float(self.settings.profile["calibration"].get(key, 1.0))
        factor = old * calculated / seconds
        self.settings.set_calibration(key, factor)
        what = "hatch time" if mode == "hatch" else "grow time"
        return [text(f"Calibrated `{key}` ×{_num(factor)} for profile `{self.settings.active}`: "
                     f"{name} {what} {fmt_duration(calculated)} → **{fmt_duration(seconds)}**. "
                     f"All creatures use this now.")]

    # ---------------- info ----------------

    def cmd_dinos(self, args: str, ctx: Context) -> list[Reply]:
        if len(args.strip()) < 2:
            return [text(f"Usage: `{P}dinos rex` (at least 2 letters)")]
        names = self.dinos.search(args, need="breeding")
        if not names:
            return [text(f"No breedable creature matches `{args}`.")]
        return [text(", ".join(names), *[(n, f"{P}breed {n}") for n in names[:5]])]

    # ---------------- find: good creatures for a job ----------------

    def _map_list(self) -> str:
        return ", ".join(f"`{key}`" for key in self.roles.maps)

    def _all_maps(self) -> str:
        return ", ".join(f"`{key}`" for key in self.spawn.maps)

    def _map_key(self, text: str) -> str | None:
        return self.spawn.map_key(text) or self.roles.map_key(text)

    def _map_name(self, key: str | None) -> str | None:
        if key in self.spawn.maps:
            return self.spawn.map_name(key)
        return self.roles.map_name(key) if key in self.roles.maps else None

    def _map_picture(self, key: str, intro: str) -> Reply:
        if key not in self.spawn.maps:
            return text(intro)
        file_name = f"map-{key}.jpg"
        version = "" if self.spawn.is_asa(key) else " (the wiki only has the ARK: Survival Evolved map)"
        return Reply(embed={"title": f"🗺️ {self.spawn.map_name(key)}{version}", "description": intro,
                            "color": COLOR, "image": {"url": f"attachment://{file_name}"},
                            "footer": {"text": f"Map: ark.wiki.gg · {P}spawn <dino> to see where something lives"}},
                     files=[(file_name, self.spawn.map_picture(key))])

    def cmd_map(self, args: str, ctx: Context) -> list[Reply]:
        arg = args.strip()
        current = self.settings.profile.get("map")
        if not arg:
            if not self._map_name(current):
                return [text(f"No map set for profile `{self.settings.active}` (all maps).\n"
                             f"Show and set one with `{P}map ragnarok`, clear it with `{P}map off`. "
                             f"Maps: {self._all_maps()}")]
            return [self._map_picture(current, f"Map for profile `{self.settings.active}`: "
                                               f"**{self._map_name(current)}**. Change it with `{P}map <name>`, "
                                               f"clear it with `{P}map off`.")]
        if arg.lower() in ("off", "none", "clear", "all"):
            self.settings.set_map(None)
            return [text(f"Map cleared: `{P}best` now looks at every map unless you name one.")]
        key = self._map_key(arg)
        if not key:
            return [text(f"Unknown map `{arg}`. Maps: {self._all_maps()}")]
        self.settings.set_map(key)
        if key in self.roles.maps:
            extra = f"`{P}spawn rex` and `{P}tank land` now use it."
        else:
            extra = f"`{P}spawn rex` now uses it (`{P}best` and `{P}xp` have no picks for this map, so they show all maps)."
        return [self._map_picture(key, f"Map set to **{self._map_name(key)}** for profile "
                                       f"`{self.settings.active}`. {extra}")]

    def cmd_spawn(self, args: str, ctx: Context) -> list[Reply]:
        query, key = self.spawn.split_query(args)
        if not query:
            return [text(f"Which creature or resource? e.g. `{P}spawn rex island`, `{P}spawn metal ragnarok`. "
                         f"Maps: {self._all_maps()}")]
        name, suggestions = self.spawn.find(query)
        on_map = f" {key}" if key else ""
        if not name:
            if suggestions:
                return [text("Did you mean one of these?",
                             *[(s, f"{P}spawn {s}{on_map}") for s in suggestions[:5]])]
            return [text(f"Nothing called `{query}` spawns or is marked on the maps I know ({self._all_maps()}).")]
        if not self.spawn.is_creature(name):
            return self._spawn_resource(name, key)
        maps = self.spawn.maps_with(name)
        key = self._spawn_map(key, maps)
        names = ", ".join(self.spawn.map_name(k) for k in maps)
        choose = [(self.spawn.map_name(k)[:60], f"{P}spawn {name} {k}") for k in maps]
        if key is None:
            return [text(f"Which map? **{name}** spawns on: {names}.", *choose)]
        if key not in maps:
            return [text(f"**{name}** doesn't spawn in the wild on {self.spawn.map_name(key)}. "
                         f"It does on: {names}.", *choose)]

        spawns = self.spawn.spawns(key, name)
        lines = []
        top = self.spawn.top_areas(spawns)
        if top:
            lines.append("**Where you meet it most** (the game's names for the spawn areas):")
            lines += [f"• {area}: {chance * 100:.3g}% of what spawns there" for area, chance in top]
        if spawns.untameable:
            lines.append("\n⚠️ Wild ones can't be tamed.")
        elif any(not a.tameable for a in spawns.areas):
            lines.append("\n⚠️ Some of these spots spawn ones that can't be tamed.")
        if not self.spawn.is_asa(key):
            lines.append(f"\n⚠️ The wiki has no ARK: Survival Ascended spawn data for {self.spawn.map_name(key)} yet, "
                         f"so this is the ARK: Survival Evolved map and spawns. ASA can differ.")
        others = [k for k in maps if k != key]
        if others:
            lines.append("\nAlso on: " + ", ".join(self.spawn.map_name(k) for k in others))
        file_name = re.sub(r"[^a-z0-9]+", "-", f"spawn {name} {key}".lower()).strip("-") + ".jpg"
        embed = {"title": f"Where {name} spawns · {self.spawn.map_name(key)}"[:256],
                 "url": "https://ark.wiki.gg/wiki/" + name.replace(" ", "_"),
                 "description": "\n".join(lines)[:4096], "color": COLOR,
                 "image": {"url": f"attachment://{file_name}"},
                 "footer": {"text": "Red = very rare … green = very common, as on the wiki. "
                                    "Spawn data and map: ark.wiki.gg (CC BY-NC-SA)"}}
        buttons = [(f"🗺️ {self.spawn.map_name(k)}"[:60], f"{P}spawn {name} {k}") for k in others[:4]]
        return [Reply(embed=embed, files=[(file_name, self.spawn.render(spawns))], buttons=buttons)]

    def _spawn_map(self, key: str | None, maps: list[str]) -> str | None:
        """The map !spawn shows when none was typed: the profile's map, or the only one it is on."""
        if key is None:
            profile = self.settings.profile.get("map")
            if profile in maps:
                key = profile
            elif len(maps) == 1:
                key = maps[0]
            elif profile in self.spawn.maps:
                key = profile      # tell them it isn't there, and where it is
        return key

    def _spawn_resource(self, name: str, key: str | None) -> list[Reply]:
        """!spawn metal ragnarok: the nodes on the map. For an item without nodes there (cementing paste),
        the creatures it comes from, one colour each. Tips from data/spawnmaps/sources.json under it."""
        tips = [f"• {tip}" for tip in self.spawn.items.get(name, {}).get("tips", [])]
        wiki = "https://ark.wiki.gg/wiki/Special:Search/" + name.replace(" ", "_")
        maps = self.spawn.maps_for(name)
        if not maps:            # wood, stone, hide ...: everywhere, nothing to draw
            return [Reply(embed={"title": f"Where to get {name}", "url": wiki, "color": COLOR,
                                 "description": "\n".join(tips) or "It isn't on the wiki's resource maps.",
                                 "footer": {"text": "Tips: ark.wiki.gg (CC BY-NC-SA)"}})]
        key = self._spawn_map(key, maps)
        names = ", ".join(self.spawn.map_name(k) for k in maps)
        choose = [(self.spawn.map_name(k)[:60], f"{P}spawn {name} {k}") for k in maps]
        if key is None:
            return [text(f"Which map? **{name}** is on: {names}.", *choose)]
        if key not in maps:
            why = (f"The wiki has no resource map for {self.spawn.map_name(key)}"
                   if not self.spawn.has_resource_map(key) else
                   f"**{name}** isn't marked on {self.spawn.map_name(key)}")
            return [text("\n".join([f"{why}. It is on: {names}.", *tips])[:2000], *choose[:10])]

        nodes = self.spawn.nodes(key, name)
        creatures = self.spawn.item_creatures(name, key)
        lines = []
        if nodes:
            counts = [f"**{nodes.count()}** spots marked"]
            if nodes.count("rich"):
                counts.append(f"{nodes.count('rich')} rich deposits")
            if nodes.count("cave"):
                counts.append(f"{nodes.count('cave')} in caves")
            lines.append(", ".join(counts) + ".")
            if not self.spawn.resources_asa(key):
                lines.append(f"⚠️ The wiki only has an ARK: Survival Evolved resource map for "
                             f"{self.spawn.map_name(key)}. ASA can differ.")
            if creatures:
                lines.append("Also from: " + ", ".join(creatures))
            picture = self.spawn.render_nodes(nodes)
            footer = "Cyan = node, orange = rich deposit, pink = in a cave. Resource map: ark.wiki.gg (CC BY-NC-SA)"
        else:
            shown = creatures[:6]
            where = (f"No {name} nodes on {self.spawn.map_name(key)}" if name in self.spawn.all_resources()
                     else f"{name} has no nodes")
            lines.append(f"{where}: the map shows where the creatures it comes from spawn ({', '.join(shown)}).")
            if not self.spawn.is_asa(key):
                lines.append(f"⚠️ This is the ARK: Survival Evolved spawn data for {self.spawn.map_name(key)}.")
            picture = self.spawn.render_layers(key, name, [self.spawn.spawns(key, c) for c in shown])
            footer = "One colour per creature, see under the map. Spawn data: ark.wiki.gg (CC BY-NC-SA)"
        if tips:
            lines += ["", *tips]
        others = [k for k in maps if k != key]
        if others:
            lines.append("\nAlso on: " + ", ".join(self.spawn.map_name(k) for k in others))
        file_name = re.sub(r"[^a-z0-9]+", "-", f"find {name} {key}".lower()).strip("-") + ".jpg"
        embed = {"title": f"Where to find {name} · {self.spawn.map_name(key)}"[:256], "url": wiki,
                 "description": "\n".join(lines)[:4096], "color": COLOR,
                 "image": {"url": f"attachment://{file_name}"}, "footer": {"text": footer}}
        buttons = [(f"🦖 {c}"[:60], f"{P}spawn {c} {key}") for c in creatures[:3]]
        buttons += [(f"🗺️ {self.spawn.map_name(k)}"[:60], f"{P}spawn {name} {k}") for k in others[:3]]
        return [Reply(embed=embed, files=[(file_name, picture)], buttons=buttons)]

    def cmd_xp(self, args: str, ctx: Context) -> list[Reply]:
        arg = args.strip()
        key = self.roles.map_key(arg) if arg else self.settings.profile.get("map")
        if arg and not key:
            return [text(f"Unknown map `{arg}`. Maps: {self._map_list()}")]
        tips = self.leveling["maps"].get(key) if key in self.roles.maps else None
        lines = []
        if tips:
            lines += [f"**On {self.roles.map_name(key)}**", *(f"• {tip}" for tip in tips), ""]
        lines += ["**On every map**", *(f"• {tip}" for tip in self.leveling["general"])]
        footer = "XP is before your server's XP multiplier. From ark.wiki.gg (Leveling, Experience pages)."
        if not tips:
            lines += ["", f"Add a map for its best spots: `{P}xp ragnarok`. Maps: {self._map_list()}"]
        elif not arg:
            footer += f" Map from your profile ({P}map to change)."
        title = f"Leveling up · {self.roles.map_name(key)}" if tips else "Leveling up"
        return [Reply(embed={"title": title, "description": "\n".join(lines)[:4096], "color": COLOR,
                             "footer": {"text": footer}})]

    def cmd_best(self, args: str, ctx: Context) -> list[Reply]:
        q = self.roles.parse(args)
        if q.unknown:
            return [text(f"I don't know `{' '.join(q.unknown)}`. Use roles (tank, damage, fast), "
                         f"where it lives (land, air, water, amphibious) and a map: {self._map_list()}.\n"
                         f"e.g. `{P}tank land ragnarok`, `{P}air damage`, `{P}water fast damage island`")]
        if not q.roles and not q.habitats and not q.amphibious:
            return [text(f"What should it be good at? e.g. `{P}tank land ragnarok`, `{P}air damage`, "
                         f"`{P}water fast damage`. Roles: tank, damage, fast.")]
        typed_map = q.map_key is not None
        if not typed_map and self.settings.profile.get("map") in self.roles.maps:
            q.map_key = self.settings.profile["map"]
        picks = self.roles.best(q)
        roles = q.roles or list(role_data.ROLES)
        where = " / ".join(sorted(q.habitats)) if q.habitats else ""
        if q.amphibious:
            where = (where + " amphibious").strip()
        title = " + ".join(ROLE_TITLES[r] for r in roles) + (f" · {where}" if where else "")
        map_text = self.roles.map_name(q.map_key) if q.map_key else "any map"
        if not picks:
            return [text(f"No {where or 'matching'} creature on {map_text} is rated for that. "
                         f"Try without the map, or another habitat.")]
        lines = []
        for i, pick in enumerate(picks, 1):
            bars = "  ".join(f"{ROLE_ICONS[r]}{_bar(pick.ratings[r])}" for r in role_data.ROLES)
            tag = " · amphibious" if {"land", "water"} <= set(pick.habitat) else ""
            lines.append(f"**{i}. {pick.name}**{tag}\n{bars}\n{pick.note}")
        footer = "Ratings 1–5 for PvE, a shortlist rather than a tier list. 🛡️ tank ⚔️ damage 💨 speed."
        if not q.map_key:
            footer += f" Add a map (e.g. ragnarok) or set one with {P}map."
        elif not typed_map:
            footer += f" Map from your profile ({P}map to change)."
        embed = {"title": f"{title} · {map_text}"[:256], "description": "\n\n".join(lines)[:4096],
                 "color": COLOR, "footer": {"text": footer}}
        buttons = []
        for pick in picks[:4]:
            if pick.name not in self.dinos.dinos:
                continue
            if self.dinos.has(pick.name, "taming"):
                buttons.append((f"🍖 {pick.name}", f"{P}tame {pick.name}"))
            elif self.dinos.has(pick.name, "breeding"):
                buttons.append((f"🥚 {pick.name}", f"{P}breed {pick.name}"))
        return [Reply(embed=embed, buttons=buttons)]

    # ---------------- taming ----------------

    def cmd_tame(self, args: str, ctx: Context) -> list[Reply]:
        query, level, food_query = _split_level(args)
        if level is None:
            # "!tame woolly rhino mutton": no level, so find where the creature ends and the food starts
            words = query.split()
            splits = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
            found = [(head, tail, self.dinos.find(head, need="taming")[0]) for head, tail in splits]
            found = [(head, tail, name) for head, tail, name in found if name]
            eats = [(head, tail) for head, tail, name in found
                    if taming.find_food(tail, taming.foods_for(self.dinos.get(name)["taming"],
                                                               self.dinos.default_food))]
            if eats:
                query, food_query = eats[0]
            elif found and not self.dinos.is_exact(query):
                query, food_query = found[-1][:2]   # longest creature name; the rest is a food it doesn't eat
        name, error = self._find(query, "tame", need="taming")
        level = level or DEFAULT_LEVEL
        if not 1 <= level <= 1000:
            return [text("The level must be between 1 and 1000.")]
        # a creature we know but without food data: new ASA creatures, egg-only tames, bosses
        known, others = self.dinos.find(query) if query else (None, [])
        if known and known != name and self._without_food(known) and (not name or self.dinos.is_exact(query)):
            return [self._tame_no_food(known, level)]
        if not name:
            others = [n for n in others if "taming" in self.dinos.get(n)]
            if others and not self.dinos.find(query, need="taming")[1]:
                return [text("Did you mean one of these?", *[(n, f"{P}tame {n}") for n in others[:5]])]
            return error
        dino = self.dinos.get(name)
        foods = taming.foods_for(dino["taming"], self.dinos.default_food)
        if food_query:
            food = taming.find_food(food_query, foods)
            if not food:
                return [text(f"A {name} doesn't eat `{food_query}`. It eats: "
                             + ", ".join(f.label for f in foods[:15]))]
            foods = [food]
        info = taming.compute(name, dino, self.dinos.default_food, level, self.settings.effective(), foods)
        if food_query:
            return [self._tame_detail(name, info, info.results[0])]
        return [self._tame_overview(name, info, args_level=level)]

    def _without_food(self, name: str) -> bool:
        t = self.dinos.get(name).get("taming")
        return t is not None and not t.get("eats")

    def _tame_no_food(self, name: str, level: int) -> Reply:
        info = taming.compute(name, self.dinos.get(name), self.dinos.default_food, level,
                              self.settings.effective(), foods=[])
        wiki = "https://ark.wiki.gg/wiki/" + name.replace(" ", "_")
        if info.passive or info.violent:
            lines = [self._profile_line(), *self._tame_method(info),
                     f"🍖 No food numbers for it yet: ARK Smart Breeding and the wiki's taming calculator don't "
                     f"list its food values, so I can't work out how much it eats or how long it takes. "
                     f"See the [wiki page]({wiki}) for what it eats."]
        else:
            lines = [f"❓ It isn't tamed by knocking it out or by feeding it: some creatures are raised from an "
                     f"egg or tamed another way, and some can't be tamed. See the [wiki page]({wiki})."]
        return Reply(embed={
            "title": f"{name} level {level}: taming" if info.violent else f"{name}: taming",
            "color": COLOR,
            "description": "\n".join(lines),
        })

    def _tame_method(self, info: "taming.TamingInfo") -> list[str]:
        if info.passive:
            return ["🤲 Passive tame: feed it while it's awake, don't knock it out."]
        if not info.violent:
            return ["❓ Special tame (not by knocking out or hand-feeding): check the wiki for how."]
        lines = [f"💤 Knock it out, then feed it. It stays down **{fmt_duration(info.wakes_up_after)}** "
                 f"without narcotics."]
        knockout = info.knockout()
        if not knockout:
            return lines
        if info.headshot > 1:
            ko = " · ".join(f"{body} / {head} {w.lower()}" for w, body, head in knockout)
            lines.append(f"🎯 Knock out, body / head hits (head ×{info.headshot:g}): {ko}")
        else:
            ko = " · ".join(f"{body} {w.lower()}" for w, body, _ in knockout)
            lines.append(f"🎯 Knock out (body hits): {ko}")
            if info.headshot < 1:
                lines.append(f"🛡️ Aim for the body: its head only takes ×{info.headshot:g}.")
        return lines

    def _tame_overview(self, name: str, info: "taming.TamingInfo", args_level: int) -> Reply:
        results = sorted(info.results, key=lambda r: (-round(r.effectiveness, 3), r.seconds))[:TABLE_ROWS]
        narcotics = not info.passive and info.violent
        rows = [f"{'Food':<24} {'Pcs':>4} {'Time':>8} {'TE':>4}" + (f" {'Narc':>4}" if narcotics else "")]
        for r in results:
            label = r.food.short_label if len(r.food.short_label) <= 24 else r.food.short_label[:23] + "…"
            row = f"{label:<24} {r.pieces:>4} {fmt_duration(r.seconds):>8} {r.effectiveness * 100:>3.0f}%"
            if narcotics:
                row += f" {r.torpor_items.get('Narcotics', 0):>4}"
            rows.append(row)
        description = [self._profile_line(), *self._tame_method(info), "```", *rows, "```"]
        if not results:
            description.append("No food data for this creature.")
        embed = {
            "title": f"{name} level {info.level}: taming",
            "color": COLOR,
            "description": "\n".join(description)[:4000],
            "footer": {"text": f"TE = taming effectiveness: +bonus levels. Narc = narcotics to keep it down. "
                               f"{P}tame {name} {args_level} <food> for details."},
        }
        buttons = [(r.food.names[0][:60], f"{P}tame {name} {info.level} {r.food.names[0]}") for r in results[:4]]
        return Reply(embed=embed, buttons=buttons)

    def _tame_detail(self, name: str, info: "taming.TamingInfo", r: "taming.FoodResult") -> Reply:
        fields = [
            ("🍖 Food", f"{r.pieces} × {r.food.label}"),
            ("⏱️ Time", fmt_duration(r.seconds)),
            ("📈 Effectiveness", f"{_pct(r.effectiveness)}\nlevel {info.level} → **{info.level + r.bonus_levels}**"),
        ]
        if r.torpor_items:
            if any(r.torpor_items.values()):
                fields.append(("💊 To keep it down", "\n".join(f"{n} {item.lower()}" for item, n in r.torpor_items.items())
                               + "\n(any one of these)"))
            else:
                fields.append(("💊 To keep it down", "nothing: it eats faster than it wakes up"))
        if r.food.unconfirmed:
            fields.append(("⚠️ Note", "The values for this food are not confirmed yet."))
        embed = {
            "title": f"{name} level {info.level}: {r.food.label}",
            "color": COLOR,
            "description": "\n".join([self._profile_line(), *self._tame_method(info)]),
            "fields": [{"name": n, "value": v, "inline": True} for n, v in fields],
            "footer": {"text": "Times assume it is hungry and eats as soon as it can."},
        }
        timer = (f"⏰ Timer {fmt_duration(r.seconds)}", f"{P}timer {r.seconds}s {name} lvl {info.level} tamed")
        return Reply(embed=embed, buttons=[timer, ("📋 All foods", f"{P}tame {name} {info.level}")])
