# ArkCalculateBot

A Discord bot for **ARK: Survival Ascended** breeding and taming: hatch and grow times for your own
settings, imprint (cuddle) reminders that ping you when the baby needs you, taming food / time /
narcotics, mating cooldowns, plain timers, and "which creature is good at this on my map".
It also works on the Bot Hub web page.

Made for singleplayer and small unofficial servers. You tell the bot your multipliers (or upload your
ini files) and start timers with a button when an egg is laid or a baby is born. With RCON on, it also
shows who is online, posts reminders in the game chat and runs a few admin commands (see [RCON](#rcon)).

## Commands

| Command | What it does |
|---|---|
| `!breed rex` | Incubation, baby / adolescent / adult times, cuddle interval, imprint per cuddle, mating cooldown, with start buttons |
| `!breed rex egg Bob` | Egg laid (or mother pregnant) now: reminders for hatching, every cuddle, juvenile and fully grown |
| `!breed rex born Bob` | Same, starting from a baby born now |
| `!cuddled [#]` | You just cuddled: the next cuddle reminder moves to one interval from now. Also a button on each reminder |
| `!died [#]` | The baby died: stops all its reminders (newest baby if no number). Also a 💀 button on each baby reminder |
| `!mating rex [start]` | Female mating cooldown; `start` reminds you when it's over |
| `!tame rex 150` | Every food it eats: amount, time, taming effectiveness and narcotics, plus how many tranqs knock it out (body and head hits) |
| `!tame rex 150 mutton` | One food in detail: bonus levels, narcoberries / narcotics / bio toxins to keep it down, and a timer button |
| `!tank land ragnarok` | Best tanks that walk and spawn on Ragnarok, with 1–5 ratings and tame / breed buttons |
| `!air damage ragnarok` | Flyers with the most damage. Words go in any order |
| `!water fast damage` | Speed first, then damage (the first role weighs most). `amphibious` also works |
| `!spawn rex island` | Where it spawns, coloured on the map picture from very rare (red) to very common (green), plus the areas you meet it most. No map: your profile's map, or buttons to pick one |
| `!spawn metal ragnarok` | Where a resource is: every metal, crystal, oil, black pearl, gem, silk … node on the map (rich deposits and caves in their own colour) |
| `!spawn cementing paste island` | For things without nodes (cementing paste, chitin, pelt, wool, honey …): where the creatures it comes from spawn, one colour each, plus tips (beaver dams, Achatina, the Mortar and Pestle recipe). `!spawn wood` just gives tips |
| `!map ragnarok` | Shows the map and makes it the profile's default, so `!spawn rex`, `!tank land` and `!xp` are enough. `!map` shows it again, `!map off` clears it |
| `!xp ragnarok` | Fast ways to level up on that map (Swamp Cave, Deathworms, Titanosaur …) plus tips for every map |
| `!timer 2h30m Gen fuel` | A plain reminder (45m, 1d4h, 1:30 also work) |
| `!timers` / `!cancel 3` | What's running / stop one |
| `!settings` | Show the multipliers. **Attach Game.ini and GameUserSettings.ini** to import them |
| `!settings set mature 10` | Set one value (`hatch`, `mature`, `cuddle`, `imprint`, `mating`, `taming`, `fooddrain`, `wildfooddrain`, `torpordrain`, `babyfood`) |
| `!settings singleplayer on` | ARK's *Singleplayer Settings* option: applies its extra speed-ups |
| `!profile friend` | Switch or create a settings profile, e.g. `solo` and `friend` |
| `!calibrate rex 4h10m [hatch]` | Make the times match the game: give the grow (or hatch) time you saw |
| `!dinos spino` | Search creature names |
| `!players` | Who is online on the server (RCON; also `!online`, `!who`) |
| `!save` | Save the world now (admins) |
| `!broadcast Restart in 10m` | Message on everyone's screen in the game (admins) |
| `!wilddinowipe` | Kill all wild creatures so fresh ones spawn; asks first (admins) |
| `!rcon GetChat` | Any console command, with its output (admins) |

Creature names are forgiving: `rex`, `argy`, `theri`, `woolly rhino` and typos like `raptr` all work.

### Where your ini files are

Singleplayer / non-dedicated sessions:
`steamapps\common\ARK Survival Ascended\ShooterGame\Saved\Config\Windows\`

Dedicated servers: `ShooterGame\Saved\Config\WindowsServer\`.

The bot reads `EggHatchSpeedMultiplier`, `BabyMatureSpeedMultiplier`, `BabyCuddleIntervalMultiplier`,
`BabyImprintAmountMultiplier`, `MatingIntervalMultiplier`, `TamingSpeedMultiplier`,
`DinoCharacterFoodDrainMultiplier`, `WildDinoCharacterFoodDrainMultiplier`, `WildDinoTorporDrainMultiplier`,
`BabyFoodConsumptionSpeedMultiplier` and `bUseSingleplayerSettings`, and ignores everything else.

### Reminders

- With `REMINDER_CHANNEL_ID` set, every reminder is posted in that channel and mentions whoever
  started it. Pick a channel you and your friend both see, so whoever is online does the cuddle.
- Without it, reminders go where you started them: that channel, or your DMs when started in a DM.
  Started on the Bot Hub page, they are sent as a DM to `HUB_DISCORD_ID`.
- The hub can't push messages to the page, so reminders always arrive in Discord.
- With RCON set up, every reminder also shows in the game chat as `[ArkBot] ...` (turn off with `RCON_REMINDERS=0`).

Reminders are saved in `timers.json`, so they survive a restart. Anything that came due while the bot
was offline is sent when it starts again, marked as late.

## How the numbers are calculated

Creature data and formulas come from [ARK Smart Breeding](https://github.com/cadon/ARKStatsExtractor)
(MIT license, see `data/ASB-LICENSE.txt`):

- incubation and gestation = base time / `EggHatchSpeedMultiplier` (ARK has no `GestationSpeedMultiplier`)
- maturation = base time / `BabyMatureSpeedMultiplier`; baby until 10%, juvenile until 50%
- cuddle interval = 8h × `BabyCuddleIntervalMultiplier`
- imprint per cuddle = `CuddleMult / (maturation / (8h × ImprintAmountMult) − 0.25)`, at most 100%
- *Singleplayer Settings* multiplies hatch ×10, mature ×36.8, cuddle interval ×0.167, mating ×0.125, taming ×2.5

Taming (`taming.py`, from ASB's `Taming.cs`):

- affinity needed = base + per level × level; each food gives its affinity × `TamingSpeedMultiplier` × 4
  (ARK's built-in 4x), × the passive-tame bonus for creatures you feed while awake
- time = pieces × food value / (the creature's food drain × `DinoCharacterFoodDrainMultiplier` ×
  `WildDinoCharacterFoodDrainMultiplier`)
- taming effectiveness = 1 / (1 + ineffectiveness × pieces / affinity per piece); bonus levels = level × TE / 2.
  Damage while taming isn't counted
- narcotics = torpor it loses while eating (drain grows with level, × `WildDinoTorporDrainMultiplier`)
  minus the torpor it has, per item
- knockout = torpor / torpor per hit, with a 100% damage weapon. Head hits use the creature's head
  multiplier from ASB's `boneDamageAdjusters` (Pteranodon ×3, Rex ×1.5, Triceratops ×0.15). Other bones
  (jaw, neck) and weapon quality aren't counted

If the game shows different times (a mod, or a game update), use `!calibrate`.

Which creature is good at what (`!best`, `!tank`, `!air` …) comes from `data/roles.json`, written by hand:

- `maps`: per ASA map, the creatures that spawn wild there (or are tamed from stolen eggs), from the
  Creatures section of each map page on [ark.wiki.gg](https://ark.wiki.gg) (December 2026).
  Aberrant creatures use the normal creature's rating and only show up on maps where the normal one doesn't spawn
- `creatures`: tank / damage / speed from 1 to 5 plus a one-line note. These are rough PvE judgments meant as a
  shortlist. Edit them if you disagree. Creatures without a rating (Dodo, bugs, …) are skipped

Leveling tips (`!xp`) come from `data/leveling.json`, also written by hand: base XP numbers from the
[Leveling](https://ark.wiki.gg/wiki/Leveling) and [Experience](https://ark.wiki.gg/wiki/Experience) pages on
ark.wiki.gg (December 2026). Where the wiki has no route for a map, the tips name the high-XP creatures that spawn
there (from `roles.json`). Its map keys match `roles.json`.

Spawn maps (`!spawn`, `!map`) come from `data/spawnmaps/`, downloaded from [ark.wiki.gg](https://ark.wiki.gg)
(CC BY-NC-SA 4.0) by `tools/export_spawn_maps.py`: the spawn data behind the wiki's interactive spawn maps
(mined from the game files) and the wiki's map pictures. The ARK: Survival Ascended data is used where the wiki
has it: The Island, The Center, Scorched Earth, Aberration, Extinction, Ragnarok, Valguero, Astraeos, Lost Colony
and Genesis: Part 1 (December 2026). Genesis: Part 2, Crystal Isles, Lost Island and Fjordur only have
ARK: Survival Evolved data there, and `!spawn` says so. The colours and rarity formula are the wiki's.

Resource nodes come from the wiki's resource maps (`Data:Maps/Resources/<map>`, the same exporter writes
`<map>.resources.json`). Only The Island, Scorched Earth and Lost Colony have ASA resource maps; the others are
ARK: Survival Evolved positions (`!spawn` says so), and Astraeos and Genesis: Part 1 Ocean have none. In ASA
data a dot is a cluster of nodes. For items without nodes, `data/spawnmaps/sources.json` is written by hand from
the item pages on the wiki: other names (`cement`, `paste`), the creatures it comes from and tips.

On the Bot Hub page the picture isn't shown (the page only shows pictures from web links); the text is.

Update the creature data and spawn maps after big ARK updates (the wiki adds ASA spawn data over time):

```bash
python tools/export_dino_data.py
python tools/export_spawn_maps.py        # or only some maps: python tools/export_spawn_maps.py genesis2 lostisland
python tools/export_spawn_maps.py --resources   # only the resource maps
```

## Setup

1. Create a Discord application and bot, turn on the **Message Content** intent, and invite it with
   the permissions to read and send messages.
2. `cp .env.example .env` and fill in `DISCORD_TOKEN` (and the optional settings).
3. Run it:

   ```bash
   pip install -r requirements.txt
   python main.py
   ```

   Or with Docker, like the other bots: `./deploy.sh --force` (cron: see the top of `deploy.sh`).
   Settings and timers are saved in `state/`.

### Bot Hub

Add an `ark:<token>` entry to the hub's `BOT_TOKENS`, then set `HUB_URL`, `HUB_TOKEN` and
`HUB_DISCORD_ID` in this bot's `.env`. On the page you get clickable commands, autocomplete for
creature names and an attach button for the ini files.

### RCON

1. In the server's `GameUserSettings.ini`, under `[ServerSettings]`: `RCONEnabled=True` and `RCONPort=27020`
   (open that TCP port if the bot runs on another machine). Restart the server.
2. In the bot's `.env`: `RCON_HOST`, `RCON_PORT` and `RCON_PASSWORD` (the server's `ServerAdminPassword`).
3. `RCON_ADMIN_IDS`: the Discord user ids that may run `!save`, `!broadcast`, `!wilddinowipe` and `!rcon`
   (comma separated). `!players` works for everyone. On the Bot Hub page you are `HUB_DISCORD_ID`.
4. Optional: `PLAYER_EVENTS_CHANNEL_ID` gets "Bob joined / left the server" messages (checked every minute;
   nothing is posted while the server is down, so a restart doesn't look like everyone leaving).

The password stays in `.env` and is only sent to your server. RCON isn't encrypted, so on another machine
keep the port closed to everyone but the bot if you can.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```
