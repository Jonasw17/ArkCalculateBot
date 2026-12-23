"""
spawnmaps.py
------------
Where creatures spawn, drawn on the map: !spawn rex island. And the map pictures for !map.

data/spawnmaps/ is made by tools/export_spawn_maps.py from ark.wiki.gg (CC BY-NC-SA 4.0): the wiki's
ARK: Survival Ascended spawn data where it has it, ARK: Survival Evolved data otherwise (maps.json says
which per map). Each <key>.json is a list of spawn containers, the format of the wiki's Data:Spawn Map pages:

    {"n": container name,
     "e": [{"n": group name, "c": group weight, "s": [{"n": creature, "c": chance in the group}, ...]}, ...],
     "s": [{"f": how many spawn here, "u": 1 if they can't be tamed here (optional),
            "l": [[lon, lat] point or [lon1, lat1, lon2, lat2] area, ...]}, ...]}

Coordinates are the in-game lat/lon (0-100, lat counts down from the top). The colours and the
rarity formula are the ones the wiki's interactive spawn maps use (MediaWiki:Gadget-CreatureDataMaps.js).
"""

import io
import json
import math
import re
from dataclasses import dataclass
from difflib import get_close_matches
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

DATA_DIR = Path(__file__).resolve().parent / "data" / "spawnmaps"

# Very rare .. very common, as on the wiki
RARITY_COLOURS = ["#ff0000", "#ff6600", "#ffcc00", "#ffff00", "#b2ff00", "#00ff00"]
RARITY_NAMES = ["Very rare", "Rare", "Very uncommon", "Uncommon", "Common", "Very common"]
LEGEND_HEIGHT = 64


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _round(value: float) -> int:
    return math.floor(value + 0.5)    # JavaScript's Math.round, like the wiki


def _rgba(colour: str, alpha: int) -> tuple[int, int, int, int]:
    return int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16), alpha


# Map prefixes and filler in the game's spawn container names
NAME_NOISE = {"entries", "spawn", "spawner", "spawns", "ab", "ci", "se", "ext",
              "ex", "gen", "gen1", "gen2", "val", "valguero", "fjo", "fjordur", "ragnarok", "rag", "ast", "astraeos",
              "lc", "pgm", "tw", "g", "generic", "asa", "c", "isl"}


def area_name(container: str) -> str:
    """'DinoSpawnEntries_Ragnarok_Jungle' -> 'Jungle', 'DinoSpawnEntriesCaveTek_Medium_16' -> 'Cave Tek Medium'.
    These are the game's internal names, cleaned up; numbered copies get the same name."""
    cleaned = re.sub(r"(?i)dinospawnentries|spawnentries", " ", container).replace("_", " ")
    words = re.sub(r"(?<=[a-z])(?=[A-Z0-9])|(?<=[0-9])(?=[A-Za-z])", " ", cleaned).split()
    words = [w for w in words if w.lower() not in NAME_NOISE and not w.isdigit()]
    name = " ".join(words) or container
    return name[:1].upper() + name[1:]


@dataclass
class Area:
    where: list[float]      # [lon, lat] or [lon1, lat1, lon2, lat2]
    rarity: int             # 0 (very rare) .. 5 (very common)
    container: str
    tameable: bool


@dataclass
class Spawns:
    creature: str
    map_key: str
    areas: list[Area]
    chances: dict[str, float]   # container -> chance that one spawn there is this creature
    untameable: bool            # can't be tamed anywhere (Alphas, Titans...)


class SpawnMaps:
    def __init__(self, folder: Path | str = DATA_DIR):
        self.folder = Path(folder)
        index = json.loads((self.folder / "maps.json").read_text(encoding="utf-8"))
        self.maps: dict[str, dict] = index["maps"]
        self.source: str = index["source"]
        self.untameable: set[str] = set(index.get("untameable", []))
        self._map_names: dict[str, str] = {}
        for key, info in self.maps.items():
            for alias in (key, info["name"], *info.get("aliases", [])):
                self._map_names[_norm(alias)] = key
        self._containers: dict[str, list] = {}
        self._creatures: dict[str, set[str]] = {}

    # ---------------- names ----------------

    def map_key(self, text: str) -> str | None:
        return self._map_names.get(_norm(text)) if text else None

    def map_name(self, key: str) -> str:
        return self.maps[key]["name"]

    def is_asa(self, key: str) -> bool:
        return self.maps[key]["version"] == "ASA"

    def containers(self, key: str) -> list:
        if key not in self._containers:
            path = self.folder / f"{key}.json"
            self._containers[key] = json.loads(path.read_text(encoding="utf-8"))
        return self._containers[key]

    def creatures(self, key: str) -> set[str]:
        if key not in self._creatures:
            self._creatures[key] = {npc["n"].strip() for c in self.containers(key)
                                    for group in c["e"] for npc in group["s"]}
        return self._creatures[key]

    def all_creatures(self) -> set[str]:
        return set().union(*(self.creatures(key) for key in self.maps))

    def maps_with(self, creature: str) -> list[str]:
        return [key for key in self.maps if creature in self.creatures(key)]

    def find_creature(self, query: str) -> tuple[str | None, list[str]]:
        """(exact name, []) or (None, suggestions). 'trex' and 't-rex' find Rex too."""
        names = sorted(self.all_creatures())
        by_norm = {_norm(n): n for n in names}
        q = _norm(query)
        if not q:
            return None, []
        if q in by_norm:
            return by_norm[q], []
        if q.startswith("t") and q[1:] in by_norm and q[1:] == "rex":
            return by_norm["rex"], []
        starts = [n for n in names if _norm(n).startswith(q)]
        contains = [n for n in names if q in _norm(n) and n not in starts]
        if len(starts) == 1:
            return starts[0], []
        hits = sorted(starts, key=len) + sorted(contains, key=len)
        if len(hits) == 1:
            return hits[0], []
        if hits:
            return None, hits[:8]
        close = get_close_matches(q, list(by_norm), n=5, cutoff=0.7)
        return None, [by_norm[c] for c in close]

    def split_query(self, args: str) -> tuple[str, str | None]:
        """'woolly rhino the island' -> ('woolly rhino', 'island'): the longest map name at the end."""
        tokens = args.split()
        for i in range(1, len(tokens)):
            key = self.map_key(" ".join(tokens[i:]))
            if key:
                return " ".join(tokens[:i]), key
        return args.strip(), None

    # ---------------- spawns ----------------

    def spawns(self, key: str, creature: str) -> Spawns:
        """The wiki's rarity: chance per spawn in the container x how many spawn there, spread over the area."""
        areas, chances = [], {}
        for container in self.containers(key):
            chance = sum(group["c"] * npc["c"] for group in container["e"]
                         for npc in group["s"] if npc["n"].strip() == creature)
            if chance <= 0:
                continue
            chances[container["n"]] = chance
            for spawner in container["s"]:
                amount = chance * spawner["f"]
                for where in spawner["l"]:
                    if len(where) == 2:
                        rarity = _round(1.5 * math.log(1 + 2 * amount))
                    else:
                        size = max((where[2] - where[0]) * (where[3] - where[1]), 1e-6)
                        rarity = _round(1.5 * math.log(1 + 50 * amount / size))
                    areas.append(Area(where, max(0, min(5, rarity)), container["n"], not spawner.get("u")))
        return Spawns(creature, key, areas, chances, creature in self.untameable)

    def top_areas(self, spawns: Spawns, limit: int = 5) -> list[tuple[str, float]]:
        """Named spawn areas where you meet it most, best first: (area name, chance one spawn there is it).
        Numbered copies (Cave Tek Easy 11, 12 ...) count as one area, weighted by how many spawn there."""
        weight: dict[str, float] = {}
        chance: dict[str, float] = {}
        spawners = {c["n"]: sum(s["f"] * len(s["l"]) for s in c["s"]) for c in self.containers(spawns.map_key)}
        for container, p in spawns.chances.items():
            name = area_name(container)
            weight[name] = weight.get(name, 0) + p * spawners.get(container, 0)
            chance[name] = max(chance.get(name, 0), p)
        return [(name, chance[name]) for name in sorted(weight, key=lambda n: -weight[n])][:limit]

    # ---------------- pictures ----------------

    def map_picture(self, key: str) -> bytes:
        return (self.folder / self.maps[key]["image"]).read_bytes()

    def render(self, spawns: Spawns) -> bytes:
        """The map with every spawn area coloured by rarity, and a legend underneath. JPEG bytes."""
        info = self.maps[spawns.map_key]
        base = Image.open(self.folder / info["image"]).convert("RGBA")
        width, height = base.size
        (lat1, lon1), (lat2, lon2) = info["bounds"]

        def xy(lon: float, lat: float) -> tuple[float, float]:
            return (lon - lon1) / (lon2 - lon1) * width, (lat - lat1) / (lat2 - lat1) * height

        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        radius = max(5, width // 120)
        # areas first, points on top; rare under common so the hot spots stay visible
        for area in sorted(spawns.areas, key=lambda a: (len(a.where) == 2, a.rarity)):
            colour = RARITY_COLOURS[area.rarity]
            if len(area.where) == 4:
                (x1, y1), (x2, y2) = xy(area.where[0], area.where[1]), xy(area.where[2], area.where[3])
                box = [min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)]
                draw.rectangle(box, fill=_rgba(colour, 150), outline=_rgba(colour, 230), width=2)
            else:
                x, y = xy(*area.where)
                draw.ellipse([x - radius, y - radius, x + radius, y + radius],
                             fill=_rgba(colour, 170), outline=(0, 0, 0, 220), width=1)
        picture = Image.alpha_composite(base, overlay).convert("RGB")

        out = Image.new("RGB", (width, height + LEGEND_HEIGHT), (32, 34, 37))
        out.paste(picture, (0, 0))
        self._legend(ImageDraw.Draw(out), width, height, spawns)
        buffer = io.BytesIO()
        out.save(buffer, "JPEG", quality=88)
        return buffer.getvalue()

    def _legend(self, draw: ImageDraw.ImageDraw, width: int, top: int, spawns: Spawns):
        title_font, font = _font(20), _font(14)
        version = "" if self.is_asa(spawns.map_key) else "  (ASE data)"
        draw.text((10, top + 6), f"{spawns.creature} · {self.map_name(spawns.map_key)}{version}",
                  font=title_font, fill=(255, 255, 255))
        x, y = 10, top + 38
        for colour, name in zip(RARITY_COLOURS, RARITY_NAMES):
            draw.rectangle([x, y, x + 14, y + 14], fill=colour)
            draw.text((x + 19, y - 1), name, font=font, fill=(220, 220, 220))
            x += 19 + int(draw.textlength(name, font=font)) + 16
        credit = "ark.wiki.gg"
        draw.text((width - 10 - draw.textlength(credit, font=font), top + 10), credit, font=font,
                  fill=(150, 150, 150))


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("DejaVuSans.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)
