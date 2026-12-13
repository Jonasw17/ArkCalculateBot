"""
breeding.py
-----------
Breeding and imprinting times for one creature under a set of server multipliers.

Formulas follow ARK Smart Breeding (Values.cs, Ark.cs):
- incubation / gestation  = base time / EggHatchSpeedMultiplier
- maturation              = base time / BabyMatureSpeedMultiplier
- mating cooldown         = base min..max x MatingIntervalMultiplier
- cuddle interval         = 8h x BabyCuddleIntervalMultiplier
- imprint per cuddle      = CuddleMult / (maturation / (8h x ImprintAmountMult) - 0.25), at most 100%
  (ASB marks this as "assumed to be the used formula"; !calibrate exists for when the game disagrees)
Stages: baby until 10% (needs hand-feeding), juvenile until 50%, adolescent until 100%.
"""

import math
from dataclasses import dataclass

CUDDLE_BASE = 8 * 3600
BABY_END = 0.10
JUVENILE_END = 0.50


@dataclass
class BreedingTimes:
    gestation: bool              # True: the mother is pregnant; False: she lays an egg
    incubation: float            # seconds until the baby is born
    maturation: float            # seconds from birth to adult
    cuddle_interval: float
    imprint_per_cuddle: float    # 0..1
    cuddles_needed: int          # cuddles for 100%
    cuddles_possible: int        # cuddles that fit before the baby is an adult
    mating_min: float
    mating_max: float
    egg_temp: tuple[float, float] | None

    @property
    def baby(self) -> float:
        return self.maturation * BABY_END

    @property
    def juvenile_end(self) -> float:
        return self.maturation * JUVENILE_END

    @property
    def cuddles_planned(self) -> int:
        return min(self.cuddles_needed, self.cuddles_possible)

    @property
    def max_imprint(self) -> float:
        return min(1.0, self.cuddles_possible * self.imprint_per_cuddle)


def imprint_per_cuddle(maturation: float, cuddle_mult: float, imprint_amount_mult: float) -> float:
    max_possible = maturation / (CUDDLE_BASE * imprint_amount_mult)
    denominator = max_possible - 0.25
    if denominator < cuddle_mult:
        return 1.0
    return min(1.0, cuddle_mult / denominator)


def cuddle_times(maturation: float, interval: float) -> int:
    """How many cuddle requests come before the baby is fully grown (request k at k x interval)."""
    if interval <= 0:
        return 0
    count = int(maturation // interval)
    if count * interval >= maturation:
        count -= 1
    return max(0, count)


def compute(breeding: dict, m: dict[str, float]) -> BreedingTimes:
    """breeding: the creature's "breeding" block from dinos.json; m: SettingsStore.effective()."""
    gestation = bool(breeding.get("gestationTime"))
    base_incubation = breeding.get("gestationTime") or breeding.get("incubationTime") or 0
    maturation = breeding["maturationTime"] / m["BabyMatureSpeedMultiplier"]
    interval = CUDDLE_BASE * m["BabyCuddleIntervalMultiplier"]
    gain = imprint_per_cuddle(maturation, m["BabyCuddleIntervalMultiplier"], m["BabyImprintAmountMultiplier"])
    temp = (breeding.get("eggTempMin"), breeding.get("eggTempMax"))
    return BreedingTimes(
        gestation=gestation,
        incubation=base_incubation / m["EggHatchSpeedMultiplier"],
        maturation=maturation,
        cuddle_interval=interval,
        imprint_per_cuddle=gain,
        cuddles_needed=math.ceil(1 / gain - 1e-9),
        cuddles_possible=cuddle_times(maturation, interval),
        mating_min=breeding.get("matingCooldownMin", 0) * m["MatingIntervalMultiplier"],
        mating_max=breeding.get("matingCooldownMax", 0) * m["MatingIntervalMultiplier"],
        egg_temp=temp if all(temp) and not gestation else None,
    )
