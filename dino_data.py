"""
dino_data.py
------------
Creature data from data/dinos.json (made by tools/export_dino_data.py from ARK Smart Breeding)
and forgiving name lookup: "rex", "argy", "woolly rhino", "theriz" all find the right creature.
"""

import difflib
import json
import re
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent / "data" / "dinos.json"

# Nicknames players use -> name in the data. Checked by tests/test_dino_data.py.
ALIASES = {
    "trex": "Rex", "t-rex": "Rex",
    "argy": "Argentavis", "argent": "Argentavis",
    "anky": "Ankylosaurus", "ankylo": "Ankylosaurus",
    "quetz": "Quetzal",
    "giga": "Giganotosaurus",
    "theri": "Therizinosaur", "theriz": "Therizinosaur", "therizino": "Therizinosaur",
    "trike": "Triceratops",
    "stego": "Stegosaurus",
    "para": "Parasaur",
    "bronto": "Brontosaurus",
    "ptera": "Pteranodon", "pt": "Pteranodon",
    "doed": "Doedicurus", "doedi": "Doedicurus",
    "rhino": "Woolly Rhino",
    "carno": "Carnotaurus",
    "yuty": "Yutyrannus",
    "allo": "Allosaurus",
    "bary": "Baryonyx",
    "sabre": "Sabertooth", "saber": "Sabertooth",
    "bear": "Dire Bear",
    "wolf": "Direwolf",
    "thyla": "Thylacoleo",
    "pachy": "Pachyrhinosaurus",
    "iggy": "Iguanodon",
    "galli": "Gallimimus",
    "kapro": "Kaprosuchus",
    "mosa": "Mosasaurus",
    "basilo": "Basilosaurus",
    "megalo": "Megalodon",
    "daeo": "Daeodon",
    "snowowl": "Snow Owl", "owl": "Snow Owl",
    "mana": "Managarmr",
    "velo": "Velonasaur",
    "carcha": "Carcharodontosaurus",
    "deino": "Deinonychus",
    "fasola": "Fasolasuchus",
    "dreadnought": "Dreadnoughtus",
}


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


class DinoData:
    def __init__(self, path: Path | str = DATA_FILE):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.source: dict = data.get("source", {})
        self.default_food: dict = data.get("defaultFood", {})
        self.dinos: dict[str, dict] = data["dinos"]
        self._by_norm = {_norm(name): name for name in self.dinos}
        self._aliases = {_norm(k): v for k, v in ALIASES.items() if v in self.dinos}

    def get(self, name: str) -> dict:
        return self.dinos[name]

    def is_exact(self, query: str) -> bool:
        """True when the query is a creature's full name or a nickname, not a guess."""
        key = _norm(query)
        return key in self._by_norm or key in self._aliases

    def has(self, name: str, need: str | None) -> bool:
        """need: None, "breeding", or "taming" (only creatures with taming food data count)."""
        dino = self.dinos[name]
        if need == "taming":
            return bool(dino.get("taming", {}).get("eats"))
        return need is None or need in dino

    def find(self, query: str, need: str | None = None) -> tuple[str | None, list[str]]:
        """Best match for what someone typed. Returns (name, []) or (None, suggestions).
        need="breeding" or "taming" only considers creatures that have that data."""
        names = [n for n in self.dinos if self.has(n, need)]
        allowed = set(names)
        key = _norm(query)
        if not key:
            return None, []
        exact = self._by_norm.get(key) or self._aliases.get(key)
        if exact in allowed:
            return exact, []
        starts = sorted((n for n in names if _norm(n).startswith(key)), key=len)
        if len(starts) == 1 or (starts and len(_norm(starts[0])) - len(key) <= 2):
            return starts[0], []
        contains = sorted((n for n in names if key in _norm(n)), key=len)
        candidates = starts or contains
        if len(candidates) == 1:
            return candidates[0], []
        if candidates:
            return None, candidates[:8]
        # typos: take the best match when it is clearly better than the next one
        scored = sorted(((difflib.SequenceMatcher(None, key, _norm(n)).ratio(), n) for n in names), reverse=True)
        close = [(score, n) for score, n in scored[:5] if score >= 0.7]
        gap = close[0][0] - close[1][0] if len(close) > 1 else 1.0
        if close and (gap >= 0.1 or (close[0][0] >= 0.85 and gap >= 0.05)):
            return close[0][1], []
        return None, [n for _, n in close]

    def search(self, query: str, need: str | None = None, limit: int = 30) -> list[str]:
        """Names containing the query: whole-name starts first, then word starts, then the rest."""
        key = _norm(query)
        words = query.lower().split()

        def rank(name: str):
            norm = _norm(name)
            if norm.startswith(key):
                return 0, len(name)
            if words and any(w.startswith(words[0]) for w in name.lower().split()):
                return 1, len(name)
            return 2, len(name)

        found = [n for n in self.dinos if self.has(n, need) and key in _norm(n)]
        return sorted(found, key=lambda n: (*rank(n), n.lower()))[:limit]
