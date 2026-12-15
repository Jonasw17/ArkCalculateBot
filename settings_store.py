"""
settings_store.py
-----------------
Server multipliers in named profiles (e.g. "solo" and "friend"), saved to settings.json.

The effective multiplier the calculations use is
    value from the ini/command  x  singleplayer boost (when on)  x  calibration factor

- Singleplayer boost: ARK's "Singleplayer Settings" option speeds things up on top of the ini
  values. The factors come from ARK Smart Breeding's serverMultipliers.json ("singleplayer").
- Calibration: !calibrate compares a time you saw in game with the calculated one and stores
  the difference, for when the boost or a mod changes the numbers anyway.
"""

import json
import logging
import os
import re
from pathlib import Path

log = logging.getLogger("Settings")

# canonical ini key: (short names for !settings set, what it does)
KEYS: dict[str, tuple[tuple[str, ...], str]] = {
    "EggHatchSpeedMultiplier": (("hatch", "egg", "gestation"), "Egg hatching and gestation speed"),
    "BabyMatureSpeedMultiplier": (("mature", "maturation", "grow"), "Baby growing speed"),
    "BabyCuddleIntervalMultiplier": (("cuddle", "cuddleinterval"), "Time between cuddles (lower = more often)"),
    "BabyImprintAmountMultiplier": (("imprint", "imprintamount"), "Imprint gained per cuddle"),
    "MatingIntervalMultiplier": (("mating", "matinginterval"), "Female mating cooldown (lower = shorter)"),
    "TamingSpeedMultiplier": (("taming", "tame"), "Taming speed"),
    "DinoCharacterFoodDrainMultiplier": (("fooddrain", "dinofood"), "How fast creatures get hungry"),
    "WildDinoCharacterFoodDrainMultiplier": (("wildfooddrain", "wildfood"), "How fast wild creatures get hungry"),
    "WildDinoTorporDrainMultiplier": (("torpordrain", "torpor"), "How fast wild creatures wake up"),
    "BabyFoodConsumptionSpeedMultiplier": (("babyfood",), "How fast babies eat"),
}

# ARK Smart Breeding, json/serverMultipliers.json -> "singleplayer"
SINGLEPLAYER_BOOST = {
    "TamingSpeedMultiplier": 2.5,
    "MatingIntervalMultiplier": 0.125,
    "EggHatchSpeedMultiplier": 10,
    "BabyMatureSpeedMultiplier": 36.799,
    "BabyCuddleIntervalMultiplier": 0.167,
}

# Keys people put in their ini that ARK does not read, with what to use instead.
NOT_ARK_KEYS = {
    "gestationspeedmultiplier": "ARK has no GestationSpeedMultiplier: gestation uses EggHatchSpeedMultiplier.",
}

_LOOKUP = {k.lower(): k for k in KEYS} | {alias: k for k, (aliases, _) in KEYS.items() for alias in aliases}


def resolve_key(name: str) -> str | None:
    """'mature', 'BabyMatureSpeedMultiplier' or 'babymaturespeedmultiplier' -> the ini key."""
    return _LOOKUP.get(name.strip().lower())


def parse_ini(content: str) -> tuple[dict[str, float], bool | None, list[str]]:
    """Read the multipliers this bot uses from Game.ini / GameUserSettings.ini text.
    Returns (values, singleplayer flag or None if absent, notes for the user)."""
    values: dict[str, float] = {}
    singleplayer = None
    notes: list[str] = []
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line[0] in ";#[" or "=" not in line:
            continue
        name, _, value = (part.strip() for part in line.partition("="))
        lower = name.lower()
        if lower == "busesingleplayersettings":
            singleplayer = value.lower() in ("true", "1")
        elif lower in NOT_ARK_KEYS:
            notes.append(NOT_ARK_KEYS[lower])
        elif lower in {k.lower() for k in KEYS}:
            key = _LOOKUP[lower]
            try:
                number = float(value)
            except ValueError:
                notes.append(f"`{name}={value}` is not a number: skipped.")
                continue
            if number <= 0:
                notes.append(f"`{name}={value}`: ARK treats 0 or less as 1, so did I.")
                number = 1.0
            values[key] = number
    return values, singleplayer, notes


def _new_profile() -> dict:
    return {"multipliers": {}, "singleplayer": False, "calibration": {}}


class SettingsStore:
    def __init__(self, path: Path | str = "settings.json"):
        self.path = Path(path)
        self.profiles: dict[str, dict] = {}
        self.active = "default"
        self._load()

    # ---------------- persistence ----------------

    def _load(self):
        try:
            if self.path.exists():
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.profiles = data.get("profiles") or {}
                self.active = data.get("active") or "default"
        except (OSError, ValueError) as e:
            log.error("Could not read %s (starting with defaults): %s", self.path, e)
        if self.active not in self.profiles:
            self.profiles[self.active] = _new_profile()

    def _save(self):
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps({"active": self.active, "profiles": self.profiles}, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    # ---------------- profiles ----------------

    @property
    def profile(self) -> dict:
        return self.profiles[self.active]

    def use(self, name: str) -> bool:
        """Switch to a profile, creating it when new. Returns True when it was created."""
        name = clean_profile_name(name)
        created = name not in self.profiles
        if created:
            self.profiles[name] = _new_profile()
        self.active = name
        self._save()
        return created

    def delete(self, name: str) -> bool:
        name = clean_profile_name(name)
        if name not in self.profiles or name == self.active:
            return False
        del self.profiles[name]
        self._save()
        return True

    # ---------------- values ----------------

    def set_value(self, key: str, value: float):
        self.profile["multipliers"][key] = value
        self.profile["calibration"].pop(key, None)   # a new real value makes an old calibration wrong
        self._save()

    def import_values(self, values: dict[str, float], singleplayer: bool | None):
        self.profile["multipliers"].update(values)
        for key in values:
            self.profile["calibration"].pop(key, None)
        if singleplayer is not None:
            self.profile["singleplayer"] = singleplayer
        self._save()

    def set_singleplayer(self, on: bool):
        if self.profile.get("singleplayer") != on:
            self.profile["calibration"] = {}   # calibrations were measured with the other setting
        self.profile["singleplayer"] = on
        self._save()

    def set_calibration(self, key: str, factor: float):
        self.profile["calibration"][key] = factor
        self._save()

    def set_map(self, map_key: str | None):
        """The map !tank / !best use when none is typed (None clears it)."""
        if map_key:
            self.profile["map"] = map_key
        else:
            self.profile.pop("map", None)
        self._save()

    def reset(self):
        map_key = self.profile.get("map")   # reset is about multipliers; keep the map
        self.profiles[self.active] = _new_profile()
        if map_key:
            self.profiles[self.active]["map"] = map_key
        self._save()

    def effective(self) -> dict[str, float]:
        """The multipliers to calculate with, for every key in KEYS."""
        profile = self.profile
        result = {}
        for key in KEYS:
            value = float(profile["multipliers"].get(key, 1.0))
            if profile.get("singleplayer"):
                value *= SINGLEPLAYER_BOOST.get(key, 1.0)
            value *= float(profile["calibration"].get(key, 1.0))
            result[key] = value
        return result


def clean_profile_name(name: str) -> str:
    return re.sub(r"[^\w-]", "", name.strip().lower())[:24] or "default"
