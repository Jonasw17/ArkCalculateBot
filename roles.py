"""
roles.py
--------
"Which creature is good at X on map Y": !tank land ragnarok, !air damage ragnarok, !water fast damage.

data/roles.json is written by hand (it is not part of the ASB export):
  maps:      key -> {name, aliases, creatures: [names that spawn wild there (or are tamed from eggs)]}
  creatures: name -> {habitat: [land|air|water], tank: 1-5, damage: 1-5, speed: 1-5, note,
                      variant_of (Aberrant X: only listed on maps where the normal X doesn't spawn)}
Ratings are rough community consensus for PvE, meant as a shortlist, not a tier list.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent / "data" / "roles.json"

ROLES = ("tank", "damage", "speed")
ROLE_WORDS = {
    "tank": "tank", "tanks": "tank", "tanky": "tank", "tough": "tank", "health": "tank", "hp": "tank",
    "defense": "tank", "defence": "tank", "soak": "tank",
    "damage": "damage", "dmg": "damage", "dps": "damage", "attack": "damage", "strong": "damage",
    "fighter": "damage", "fight": "damage", "killer": "damage", "offense": "damage",
    "fast": "speed", "speed": "speed", "quick": "speed", "speedy": "speed", "travel": "speed",
    "fastest": "speed", "mobility": "speed",
}
HABITAT_WORDS = {
    "land": "land", "ground": "land", "walking": "land", "walker": "land",
    "air": "air", "fly": "air", "flying": "air", "flyer": "air", "flyers": "air", "flier": "air",
    "sky": "air", "bird": "air",
    "water": "water", "sea": "water", "ocean": "water", "aquatic": "water", "underwater": "water",
    "swim": "water", "swimming": "water",
}
AMPHIBIOUS_WORDS = {"amphibious", "amphibian"}
FILLER_WORDS = {"good", "best", "dino", "dinos", "creature", "creatures", "a", "the", "on", "for", "in", "map"}


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


@dataclass
class Query:
    roles: list[str] = field(default_factory=list)
    habitats: set[str] = field(default_factory=set)
    amphibious: bool = False
    map_key: str | None = None
    unknown: list[str] = field(default_factory=list)   # words that are no role, habitat or map


@dataclass
class Pick:
    name: str
    habitat: list[str]
    ratings: dict[str, int]
    note: str
    score: float


class RoleData:
    def __init__(self, path: Path | str = DATA_FILE):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.maps: dict[str, dict] = data["maps"]
        self.creatures: dict[str, dict] = data["creatures"]
        self._map_names: dict[str, str] = {}
        for key, info in self.maps.items():
            for alias in [key, info["name"], *info.get("aliases", [])]:
                self._map_names[_norm(alias)] = key

    def map_key(self, text: str) -> str | None:
        return self._map_names.get(_norm(text))

    def map_name(self, key: str) -> str:
        return self.maps[key]["name"]

    def parse(self, args: str) -> Query:
        """Words in any order. Map names may be two words ("the island", "lost colony")."""
        q = Query()
        words = args.lower().replace(",", " ").split()
        i = 0
        while i < len(words):
            word = words[i]
            two = self.map_key(word + words[i + 1]) if i + 1 < len(words) else None
            if two:
                q.map_key, i = two, i + 2
                continue
            if word in ROLE_WORDS:
                if ROLE_WORDS[word] not in q.roles:
                    q.roles.append(ROLE_WORDS[word])
            elif word in HABITAT_WORDS:
                q.habitats.add(HABITAT_WORDS[word])
            elif word in AMPHIBIOUS_WORDS:
                q.amphibious = True
            elif self.map_key(word):
                q.map_key = self.map_key(word)
            elif word not in FILLER_WORDS:
                q.unknown.append(word)
            i += 1
        return q

    def on_map(self, map_key: str) -> set[str]:
        return set(self.maps[map_key]["creatures"])

    def best(self, q: Query, limit: int = 8) -> list[Pick]:
        """Creatures matching the habitat(s) and map, ranked by the asked roles
        (all three when none were asked), ties broken by the other ratings."""
        allowed = self.on_map(q.map_key) if q.map_key else None
        roles = q.roles or list(ROLES)
        picks = []
        for name, info in self.creatures.items():
            habitat = info["habitat"]
            if allowed is not None and name not in allowed:
                continue
            base = info.get("variant_of")
            if base and (allowed is None or base in allowed):
                continue   # show the normal creature instead
            if q.habitats and not q.habitats & set(habitat):
                continue
            if q.amphibious and not {"land", "water"} <= set(habitat):
                continue
            ratings = {role: int(info[role]) for role in ROLES}
            # the first role asked weighs a little more: "!water fast damage" -> speed first
            score = sum(ratings[r] * (1.2 if i == 0 and len(roles) > 1 else 1.0) for i, r in enumerate(roles))
            score += sum(ratings.values()) * 0.01
            picks.append(Pick(name, habitat, ratings, info.get("note", ""), score))
        picks.sort(key=lambda p: (-p.score, p.name))
        return picks[:limit]
