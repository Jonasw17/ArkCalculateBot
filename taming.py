"""
taming.py
---------
Taming food, time, effectiveness and narcotics for one creature at one level.

Formulas follow ARK Smart Breeding (Taming.cs):
- affinity needed      = affinityNeeded0 + affinityIncreasePL x level
- affinity per food    = food affinity x quantity x TamingSpeedMultiplier x 4 (ARK's built-in 4x since 2016/2017)
                         (x wakeAffinityMult for passive / non-violent tames)
- time                 = pieces x food value / (foodConsumptionBase x foodConsumptionMult
                                                x DinoFoodDrain x WildDinoFoodDrain)
                         (food value x wakeFoodDeplMult for passive tames; the Mantis eats every 3 minutes)
- effectiveness        = 1 / (1 + tamingIneffectiveness x pieces / affinity per food); bonus levels = level x TE / 2
- torpor               = base x (1 + increase per level x (level - 1)); drain per second grows with level
- narcotics            = torpor drained while it eats, minus the torpor it has, per item
                         (narcoberry 7.5 over 3s, ascerbic mushroom 25 over 3s, narcotic 40 over 8s, bio toxin 80 over 16s)
- knockout             = torpor / torpor per hit; a head hit does torpor x the creature's head bone multiplier
"""

import math
import re
from dataclasses import dataclass, field

BUILT_IN_TAMING_MULTIPLIER = 4
# (name, torpor, seconds it takes to apply)
TORPOR_ITEMS = (("Narcoberries", 7.5, 3), ("Ascerbic Mushrooms", 25, 3), ("Narcotics", 40, 8), ("Bio Toxins", 80, 16))
# (weapon, torpor per body hit) from ASB's knockout info, for a 100% damage weapon
KNOCKOUT = (("Tranq arrows (bow)", 90), ("Tranq arrows (crossbow)", 157.5),
            ("Tranq darts", 221), ("Shocking tranq darts", 442))
SHORT_WORDS = (("Exceptional", "Exc"), ("Extraordinary", "Extra"), ("Augmented", "Aug."), ("Superior", "Sup"),
               ("Regular", "Reg"), ("Sweet Vegetable Cake", "Veggie Cake"), ("Cooked", "Ckd"), (" / ", "/"))


@dataclass
class Food:
    names: list[str]          # foods with exactly the same values are grouped
    food_value: float
    affinity: float
    quantity: int = 1
    unconfirmed: bool = False

    @property
    def label(self) -> str:
        return group_label(self.names) + ("?" if self.unconfirmed else "")

    @property
    def short_label(self) -> str:
        """For the narrow table: 'Exc/Extra Aug. Kibble'."""
        label = self.label
        for long, short in SHORT_WORDS:
            label = label.replace(long, short)
        return label


@dataclass
class FoodResult:
    food: Food
    pieces: int
    seconds: int
    effectiveness: float      # 0..1
    bonus_levels: int
    torpor_items: dict[str, int] = field(default_factory=dict)


@dataclass
class TamingInfo:
    level: int
    affinity_needed: float
    violent: bool             # must be knocked out
    passive: bool             # fed while awake (non-violent)
    total_torpor: float
    torpor_drain: float       # per second
    results: list[FoodResult]
    headshot: float = 1.0     # torpor multiplier for a head hit (ASB boneDamageAdjusters); 1 when unknown

    @property
    def wakes_up_after(self) -> float:
        """Seconds a knocked-out creature stays down without narcotics."""
        return self.total_torpor / self.torpor_drain if self.torpor_drain else 0

    def knockout(self) -> list[tuple[str, int, int | None]]:
        """(weapon, body hits, head hits); head hits is None when the head takes no extra torpor."""
        if not self.violent or not self.total_torpor:
            return []
        return [(weapon, math.ceil(self.total_torpor / torpor),
                 math.ceil(self.total_torpor / (torpor * self.headshot)) if self.headshot > 1 else None)
                for weapon, torpor in KNOCKOUT]


def group_label(names: list[str]) -> str:
    """['Exceptional Kibble', 'Extraordinary Kibble'] -> 'Exceptional/Extraordinary Kibble'."""
    if len(names) == 1:
        return names[0]
    firsts, rests = zip(*((n.split(" ", 1) + [""])[:2] for n in names))
    if len(set(rests)) == 1 and rests[0]:
        if len(names) > 3:
            return f"{rests[0]} (any of {len(names)})"
        return "/".join(firsts) + " " + rests[0]
    return " / ".join(names)


def foods_for(taming: dict, default_food: dict) -> list[Food]:
    """Every food the creature eats with its values, in ASB's order, identical values grouped."""
    special = taming.get("specialFoodValues") or {}
    groups: dict[tuple, Food] = {}
    for name in dict.fromkeys(list(taming.get("eats") or []) + list(special)):
        value = special.get(name) or default_food.get(name)
        if not value or value.get("a", 0) <= 0 or value.get("f", 0) <= 0:
            continue
        key = (value["f"], value["a"], value.get("q", 1))
        if key in groups:
            groups[key].names.append(name)
        else:
            groups[key] = Food([name], value["f"], value["a"], value.get("q", 1) or 1, bool(value.get("u")))
    foods = list(groups.values())
    # ASB also lists a generic "Kibble" next to the kibble tiers; show the tiers instead when they exist
    tiers = [f for f in foods if any(n.endswith(" Kibble") and "Augmented" not in n for n in f.names)]
    for food in foods:
        if "Kibble" in food.names and any(t.affinity >= food.affinity for t in tiers):
            food.names.remove("Kibble")
    return [f for f in foods if f.names]


def torpor_drain(ps0: float, level: int, multiplier: float) -> float:
    if ps0 <= 0:
        return 0.0
    return (ps0 + math.pow(level - 1, 0.800403041) / (22.39671632 / ps0)) * multiplier


def tame_with(name: str, taming: dict, torpor: list | None, level: int, food: Food,
              m: dict[str, float]) -> FoodResult:
    passive = bool(taming.get("nonViolent"))
    affinity_needed = taming["affinityNeeded0"] + taming["affinityIncreasePL"] * level
    affinity = food.affinity * food.quantity * m["TamingSpeedMultiplier"] * BUILT_IN_TAMING_MULTIPLIER
    food_value = food.food_value
    if passive:
        affinity *= taming.get("wakeAffinityMult") or 1
        food_value *= taming.get("wakeFoodDeplMult") or 1
    pieces = math.ceil(affinity_needed / affinity)
    if name == "Mantis":
        seconds = pieces * 180
    else:
        rate = (taming["foodConsumptionBase"] * taming["foodConsumptionMult"]
                * m["DinoCharacterFoodDrainMultiplier"] * m["WildDinoCharacterFoodDrainMultiplier"])
        seconds = math.ceil(pieces * food_value / rate)
    effectiveness = max(0.0, 1 / (1 + taming["tamingIneffectiveness"] * pieces / affinity))

    items = {}
    if not passive and torpor:
        drain = torpor_drain(taming.get("torporDepletionPS0", 0), level, m["WildDinoTorporDrainMultiplier"])
        needed = max(0.0, drain * seconds - total_torpor(torpor, level))
        items = {item: math.ceil(needed / (amount + secs * drain)) for item, amount, secs in TORPOR_ITEMS}
    return FoodResult(food, pieces, seconds, effectiveness, math.floor(level * effectiveness / 2), items)


def total_torpor(torpor: list, level: int) -> float:
    base, per_level = (list(torpor) + [0, 0])[:2]
    return base * (1 + per_level * (level - 1))


def compute(name: str, dino: dict, default_food: dict, level: int, m: dict[str, float],
            foods: list[Food] | None = None) -> TamingInfo:
    """dino: the creature's entry in dinos.json; m: SettingsStore.effective()."""
    taming = dino["taming"]
    torpor = dino.get("torpor")
    passive = bool(taming.get("nonViolent"))
    foods = foods if foods is not None else foods_for(taming, default_food)
    drain = 0.0 if passive else torpor_drain(taming.get("torporDepletionPS0", 0), level,
                                             m["WildDinoTorporDrainMultiplier"])
    return TamingInfo(
        level=level,
        affinity_needed=taming["affinityNeeded0"] + taming["affinityIncreasePL"] * level,
        violent=bool(taming.get("violent")),
        passive=passive,
        total_torpor=total_torpor(torpor, level) if torpor and not passive else 0.0,
        torpor_drain=drain,
        results=[tame_with(name, taming, torpor, level, food, m) for food in foods],
        headshot=dino.get("headshot") or 1.0,
    )


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def find_food(query: str, foods: list[Food]) -> Food | None:
    """'mutton', 'prime', 'kibble', 'exceptional kibble', 'mejo' -> the best matching food."""
    key = _norm(query)
    if not key:
        return None
    by_name = [(n, f) for f in foods for n in f.names]
    for name, food in by_name:
        if _norm(name) == key:
            return food
    matches = sorted(((len(n), f) for n, f in by_name if key in _norm(n)), key=lambda x: x[0])
    return matches[0][1] if matches else None
