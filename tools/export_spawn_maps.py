"""
export_spawn_maps.py
--------------------
Download creature spawn data and map pictures from ark.wiki.gg (CC BY-NC-SA 4.0) into data/spawnmaps/.

For every map it uses the wiki's ARK: Survival Ascended spawn data (Data:Spawn Map/<map>/ASA) when there is
one, and falls back to the ARK: Survival Evolved data (Data:Spawn Map/<map>) otherwise; maps.json says
which. The data is mined from the game files by the wiki and is the same data the wiki's interactive
spawn maps draw. The background picture comes from the wiki's map page (Data:Maps/Creature Spawns/<map>).

It also downloads the wiki's resource maps (Data:Maps/Resources/<map>, the ASA page when there is one): where
the metal, crystal, oil, pearl ... nodes are, for !spawn metal island.

    python tools/export_spawn_maps.py                    # everything
    python tools/export_spawn_maps.py island ragnarok
    python tools/export_spawn_maps.py --resources        # only the resource maps (all maps, or the ones named)

Run it again after a big ARK update or a new map. Writes:
    data/spawnmaps/maps.json      key -> name, aliases, version (ASA/ASE), image, bounds, source pages
    data/spawnmaps/<key>.json     the spawn containers (see spawnmaps.py for the format)
    data/spawnmaps/<key>.jpg      the map picture
    data/spawnmaps/<key>.resources.json   resource name -> {"surface"|"rich"|"cave": [[lon, lat], ...]}
"""

import io
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

from PIL import Image

WIKI = "https://ark.wiki.gg"
UA = {"User-Agent": "ArkBot spawn map export (Discord bot)"}
OUT = Path(__file__).resolve().parent.parent / "data" / "spawnmaps"
IMAGE_WIDTH = 900

# key, the wiki's map name, extra names people type (the key and the name work too).
# Keys match data/roles.json where a map is in both.
MAPS = [
    ("island", "The Island", ["theisland", "ti"]),
    ("center", "The Center", ["thecenter"]),
    ("scorched", "Scorched Earth", ["desert", "scorchedearth", "se"]),
    ("aberration", "Aberration", ["ab", "abb", "aber"]),
    ("extinction", "Extinction", ["ex", "ext", "extinct"]),
    ("ragnarok", "Ragnarok", ["rag", "ragna"]),
    ("valguero", "Valguero", ["val", "valg"]),
    ("astraeos", "Astraeos", ["ast", "astra"]),
    ("lostcolony", "Lost Colony", ["colony", "lc"]),
    ("genesis1", "Genesis: Part 1", ["gen1", "genesis", "genesispart1", "g1"]),
    ("genesis1ocean", "Genesis: Part 1 Ocean", ["gen1ocean", "genesisocean"]),
    ("genesis2", "Genesis: Part 2", ["gen2", "genesispart2", "g2"]),
    ("crystalisles", "Crystal Isles", ["ci", "crystal"]),
    ("lostisland", "Lost Island", ["li"]),
    ("fjordur", "Fjordur", ["fj", "fjord"]),
    ("asgard", "Fjordur (Asgard)", ["fjordurasgard"]),
    ("jotunheim", "Fjordur (Jotunheim)", ["fjordurjotunheim"]),
    ("vanaheim", "Fjordur (Vanaheim)", ["fjordurvanaheim"]),
]


def get(url: str) -> bytes:
    request = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def api(**params) -> dict:
    params |= {"format": "json", "formatversion": "2"}
    return json.loads(get(f"{WIKI}/api.php?" + urllib.parse.urlencode(params)))


def existing(titles: list[str]) -> set[str]:
    pages = api(action="query", titles="|".join(titles))["query"]["pages"]
    return {page["title"] for page in pages if not page.get("missing")}


def raw(title: str):
    """A Data page as JSON, following a #REDIRECT (Lost Colony's /ASA page points to the main one)."""
    for _ in range(3):
        body = get(f"{WIKI}/index.php?" + urllib.parse.urlencode({"title": title, "action": "raw"})).decode("utf-8")
        match = re.match(r"\s*#REDIRECT\s*\[\[([^\]|]+)", body, re.IGNORECASE)
        if not match:
            return json.loads(body)
        title = match.group(1).strip()
    raise ValueError(f"too many redirects at {title}")


def background(map_page: dict) -> tuple[str, list]:
    """The first background picture of a DataMaps page and the [[lat, lon], [lat, lon]] area it covers.
    Some pages keep it in an included page (Fjordur's realms use a "preset")."""
    item = map_page.get("background") or (map_page.get("backgrounds") or [None])[0]
    if not item:
        for title in map_page.get("include", []):
            try:
                return background(raw(title))
            except ValueError:
                continue
    if isinstance(item, str):
        item = {"image": item}
    if not item or not item.get("image"):
        raise ValueError("no background picture")
    return item["image"], item.get("at") or [[0, 0], [100, 100]]


def image_url(file_name: str) -> str:
    pages = api(action="query", titles=f"File:{file_name}", prop="imageinfo", iiprop="url",
                iiurlwidth=IMAGE_WIDTH)["query"]["pages"]
    info = pages[0]["imageinfo"][0]
    return info.get("thumburl") or info["url"]


def shrink(picture: bytes) -> bytes:
    """Re-save as a smaller JPEG: the wiki's thumbnails are high quality and the repo carries them."""
    image = Image.open(io.BytesIO(picture)).convert("RGB")
    image.thumbnail((IMAGE_WIDTH, IMAGE_WIDTH))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=80, optimize=True, progressive=True)
    return out.getvalue()


def export(key: str, name: str, aliases: list[str]) -> dict:
    spawn_asa, spawn_ase = f"Data:Spawn Map/{name}/ASA", f"Data:Spawn Map/{name}"
    map_asa, map_plain, map_ase = (f"Data:Maps/Creature Spawns/{name}/ASA", f"Data:Maps/Creature Spawns/{name}",
                                   f"Data:Maps/Creature Spawns/{name}/ASE")
    found = existing([spawn_asa, spawn_ase, map_asa, map_plain, map_ase])
    version = "ASA" if spawn_asa in found else "ASE"
    spawn_page = spawn_asa if version == "ASA" else spawn_ase
    if spawn_page not in found:
        raise ValueError("no spawn data on the wiki")
    order = [map_asa, map_plain, map_ase] if version == "ASA" else [map_ase, map_plain, map_asa]
    map_title = next((t for t in order if t in found), None)
    if not map_title:
        raise ValueError("no map page on the wiki")

    containers = raw(spawn_page)
    file_name, bounds = background(raw(map_title))
    picture = shrink(get(image_url(file_name)))

    (OUT / f"{key}.json").write_text(json.dumps(containers, separators=(",", ":"), ensure_ascii=False),
                                     encoding="utf-8")
    (OUT / f"{key}.jpg").write_bytes(picture)
    creatures = {npc["n"] for c in containers for group in c["e"] for npc in group["s"]}
    print(f"  {name}: {version}, {len(containers)} spawn groups, {len(creatures)} creatures, "
          f"{file_name} ({len(picture) // 1024} KB)")
    return {"name": name, "aliases": aliases, "version": version, "image": f"{key}.jpg", "bounds": bounds,
            "spawn_page": spawn_page, "map_page": map_title, "picture": file_name}


# Wiki group ids that aren't resources, and nicer names for some that are
NOT_RESOURCES = re.compile(r"^(obelisk|marker-|.*-terminal$|.*teleporter$|cave-entrance$)")
RESOURCE_NAMES = {"Congealed Gas Rock": "Congealed Gas", "Honey Rock": "Honey", "Honey Cave": "Honey",
                  "Keratin Bones": "Keratin", "Mutagen Bulbs": "Mutagen", "Mushroom": "Mushrooms"}
_group_names: dict[str, str] = {}


def group_names() -> dict[str, str]:
    if not _group_names:
        groups = raw("Data:Maps/Standard group definitions").get("groups", {})
        _group_names.update({gid: g.get("name", gid).strip() for gid, g in groups.items()})
    return _group_names


def point(marker) -> list[float]:
    """A DataMaps marker -> [lon, lat]. Markers are {"lat", "lon"}, {"x", "y"} (x = lon) or [lat, lon]."""
    if isinstance(marker, dict):
        lat, lon = (marker["lat"], marker["lon"]) if "lat" in marker else (marker["y"], marker["x"])
    else:
        lat, lon = marker[0], marker[1]
    return [round(float(lon), 2), round(float(lat), 2)]


def export_resources(key: str, name: str) -> dict:
    """The wiki's resource map for one map -> <key>.resources.json. Group keys look like "metal",
    "metal-rich cave", "silk tier-3" or "obsidian rot4": the first word is the resource, "cave" means
    inside a cave, "-rich" a rich deposit, and tier/rot (Scorched's richness, Gen 2's icon turn) are dropped."""
    asa, plain = f"Data:Maps/Resources/{name}/ASA", f"Data:Maps/Resources/{name}"
    found = existing([asa, plain])
    title = asa if asa in found else plain
    if title not in found:
        raise ValueError("no resource map on the wiki")
    page = raw(title)
    names = group_names() | {gid: g["name"].strip() for gid, g in page.get("groups", {}).items() if g.get("name")}
    resources: dict[str, dict[str, list]] = {}
    for group_key, markers in page.get("markers", {}).items():
        gid, *flags = group_key.split()
        if NOT_RESOURCES.match(gid):
            continue
        label = names.get(gid) or gid.replace("-", " ").title()
        kind = "cave" if "cave" in flags or gid.endswith("-cave") else "surface"
        match = re.match(r"(.+?) \(Rich Deposit\)$", label)
        if match:
            label, kind = match.group(1), ("cave" if kind == "cave" else "rich")
        label = RESOURCE_NAMES.get(label, label)
        resources.setdefault(label, {}).setdefault(kind, []).extend(point(m) for m in markers)
    if not resources:
        raise ValueError("resource map has no markers")
    (OUT / f"{key}.resources.json").write_text(
        json.dumps(dict(sorted(resources.items())), separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    version = "ASA" if title == asa else "ASE"
    total = sum(len(v) for kinds in resources.values() for v in kinds.values())
    print(f"  {name}: resources {version}, {len(resources)} kinds, {total} spots")
    return {"resources_version": version, "resources_page": title}


def main(only: list[str], resources_only: bool = False):
    OUT.mkdir(parents=True, exist_ok=True)
    index_file = OUT / "maps.json"
    old_index = json.loads(index_file.read_text(encoding="utf-8")) if index_file.exists() else {}
    old = old_index.get("maps", {})
    maps = {}
    for key, name, aliases in MAPS:
        if only and key not in only:
            if key in old:
                maps[key] = old[key]
            continue
        try:
            maps[key] = old[key] if resources_only else export(key, name, aliases)
        except Exception as error:      # one broken wiki page shouldn't stop the rest
            print(f"  {name}: skipped ({error})")
            if key not in old:
                continue
            maps[key] = old[key]
        for field in ("resources_version", "resources_page"):
            maps[key].pop(field, None)
        try:
            maps[key] |= export_resources(key, name)
        except Exception as error:
            print(f"  {name}: no resources ({error})")
            (OUT / f"{key}.resources.json").unlink(missing_ok=True)
        time.sleep(0.5)                 # be gentle with the wiki
    shared = {"GeneralUntamability": dict.fromkeys(old_index.get("untameable", []))} if resources_only \
        else raw("Data:Spawn Map/Shared")
    index = {"source": f"{WIKI} (Data:Spawn Map, Data:Maps/Creature Spawns, Data:Maps/Resources), CC BY-NC-SA 4.0",
             "exported": old_index.get("exported", date.today().isoformat()) if resources_only
             else date.today().isoformat(),
             "resources_exported": date.today().isoformat(),
             "untameable": sorted(shared.get("GeneralUntamability", {})),
             "maps": maps}
    index_file.write_text(json.dumps(index, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {len(maps)} maps to {OUT}")


if __name__ == "__main__":
    args = [arg.lower() for arg in sys.argv[1:]]
    main([a for a in args if not a.startswith("--")], resources_only="--resources" in args)
