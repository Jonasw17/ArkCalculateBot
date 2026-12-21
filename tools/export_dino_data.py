"""
export_dino_data.py
-------------------
Build data/dinos.json from ARK Smart Breeding's data (MIT license,
https://github.com/cadon/ARKStatsExtractor).

ASB keeps the base species in values.json and the ARK: Survival Ascended species and
overrides in ASA-values.json. This script merges the two (ASA wins on the same blueprint),
picks one entry per creature name and keeps the breeding and taming numbers, the torpor stat,
the headshot multiplier (from boneDamageAdjusters) and the taming food data from tamingFoodData.json.

    python tools/export_dino_data.py                  # download the latest files
    python tools/export_dino_data.py --from <folder>  # use the three files from a folder

Run it again after a big ARK update; ASB usually updates its values within days.
"""

import argparse
import json
import sys
import urllib.request
from datetime import date
from pathlib import Path

ASB_RAW = "https://raw.githubusercontent.com/cadon/ARKStatsExtractor/master/ARKBreedingStats/json/"
FILES = {"values.json": "values/values.json", "ASA-values.json": "values/ASA-values.json",
         "tamingFoodData.json": "tamingFoodData.json"}
OUT = Path(__file__).resolve().parent.parent / "data" / "dinos.json"

BREEDING_KEYS = ("gestationTime", "incubationTime", "maturationTime",
                 "matingCooldownMin", "matingCooldownMax", "eggTempMin", "eggTempMax")
TAMING_KEYS = ("nonViolent", "violent", "tamingIneffectiveness", "affinityNeeded0", "affinityIncreasePL",
               "torporDepletionPS0", "foodConsumptionBase", "foodConsumptionMult", "babyFoodConsumptionMult",
               "wakeAffinityMult", "wakeFoodDeplMult")
TORPIDITY = 2   # index in fullStatsRaw; each stat is [base, increase per wild level, ...]


def headshot(entry: dict) -> float | None:
    """Damage (and torpor) multiplier for a head hit: the highest of the bones named like 'head'
    (c_head, Head, Cnt_Head_JNT_SKL, Head_Top_Jnt ...). None when the creature lists none."""
    heads = [v for bone, v in (entry.get("boneDamageAdjusters") or {}).items() if "head" in bone.lower()]
    return max(heads) if heads else None


def load(name: str, folder: Path | None) -> dict:
    if folder:
        return json.loads((folder / name).read_text(encoding="utf-8"))
    request = urllib.request.Request(ASB_RAW + FILES[name], headers={"User-Agent": "ArkBot data export"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def pick(entries: list[dict]) -> dict:
    """Several blueprints share a name (Aberration, Tek, mission variants...). Prefer the plain one."""
    def score(entry):
        return (bool(entry.get("variants")),            # no variants first
                not entry.get("breeding"),               # then the ones that can breed
                not entry.get("_asa"),                   # then ASA data over ASE data
                len(entry.get("blueprintPath", "")))     # then the shortest (most basic) blueprint
    return sorted(entries, key=score)[0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="folder", type=Path, help="folder with the three ASB json files")
    args = parser.parse_args()

    base, asa, food = (load(name, args.folder) for name in FILES)
    food = food["tamingFoodData"]
    by_blueprint = {s["blueprintPath"]: s for s in base["species"] if s.get("blueprintPath")}
    for species in asa["species"]:
        # ASA entries are overrides: they only list the fields that differ from values.json
        path = species.get("blueprintPath")
        if path:
            by_blueprint[path] = {**by_blueprint.get(path, {}), **species, "_asa": True}

    by_name: dict[str, list[dict]] = {}
    for species in by_blueprint.values():
        name = (species.get("name") or "").strip()
        if name and (species.get("breeding") or species.get("taming")):
            by_name.setdefault(name, []).append(species)

    dinos = {}
    for name in sorted(by_name, key=str.lower):
        entry = pick(by_name[name])
        out = {}
        if entry.get("breeding") and entry["breeding"].get("maturationTime"):
            out["breeding"] = {k: entry["breeding"][k] for k in BREEDING_KEYS if entry["breeding"].get(k)}
        if entry.get("taming"):
            out["taming"] = {k: entry["taming"][k] for k in TAMING_KEYS if k in entry["taming"]}
            foods = food.get(name) or {}
            if foods.get("eats"):
                out["taming"]["eats"] = foods["eats"]
                out["taming"]["specialFoodValues"] = foods.get("specialFoodValues") or {}
            stats = entry.get("fullStatsRaw") or []
            if len(stats) > TORPIDITY and stats[TORPIDITY]:
                out["torpor"] = stats[TORPIDITY][:2]
                if headshot(entry) is not None:
                    out["headshot"] = headshot(entry)
        if out:
            dinos[name] = out

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "source": {
            "name": "ARK Smart Breeding (cadon/ARKStatsExtractor), MIT license",
            "url": "https://github.com/cadon/ARKStatsExtractor",
            "values_version": base.get("version"),
            "asa_values_version": asa.get("version"),
            "exported": date.today().isoformat(),
        },
        "defaultFood": food.get("default", {}).get("specialFoodValues", {}),
        "dinos": dinos,
    }, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    breedable = sum(1 for d in dinos.values() if "breeding" in d)
    tameable = sum(1 for d in dinos.values() if "eats" in d.get("taming", {}))
    print(f"Wrote {len(dinos)} creatures ({breedable} breedable, {tameable} with taming food) to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
