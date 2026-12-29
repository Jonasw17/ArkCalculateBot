import io

import pytest
from PIL import Image

from commands import Commands
from dino_data import DinoData
from replies import Context
from settings_store import SettingsStore
from spawnmaps import SpawnMaps, area_name
from timers import TimerStore

CTX = Context(user_id="111", channel_id=5)


@pytest.fixture(scope="module")
def maps():
    return SpawnMaps()


@pytest.fixture
def bot(tmp_path, maps):
    return Commands(SettingsStore(tmp_path / "s.json"), DinoData(), TimerStore(tmp_path / "t.json"), spawn=maps)


def test_every_map_has_data_and_a_picture(maps):
    assert {"island", "ragnarok", "lostcolony", "astraeos"} <= set(maps.maps)
    for key, info in maps.maps.items():
        assert info["version"] in ("ASA", "ASE")
        assert maps.creatures(key), key
        assert maps.map_picture(key)[:2] == b"\xff\xd8", key       # a JPEG
    assert maps.is_asa("island") and not maps.is_asa("lostisland")


def test_names(maps):
    assert maps.find_creature("t-rex") == ("Rex", [])
    assert maps.find_creature("woolly")[0] == "Woolly Rhino"
    assert maps.split_query("woolly rhino the island") == ("woolly rhino", "island")
    assert maps.split_query("rex gen 1") == ("rex", "genesis1")
    assert area_name("DinoSpawnEntries_Ragnarok_Jungle") == "Jungle"
    assert area_name("DinoSpawnEntriesCaveTek_Medium_16") == "Cave Tek Medium"


def test_water_creature_spawns_off_the_coast(maps):
    """Ichthyosaurus lives in the sea: its spawn areas hug the map edges, never the middle."""
    spawns = maps.spawns("island", "Ichthyosaurus")
    assert spawns.areas
    centres = [((a.where[0] + a.where[2]) / 2, (a.where[1] + a.where[3]) / 2) for a in spawns.areas if len(a.where) == 4]
    assert not any(35 < x < 65 and 35 < y < 65 for x, y in centres)


def test_render(maps):
    picture = Image.open(io.BytesIO(maps.render(maps.spawns("island", "Rex"))))
    assert picture.format == "JPEG" and picture.height > picture.width   # map plus the legend underneath


def test_spawn_command(bot):
    reply = bot.handle("spawn rex island", CTX)[0]
    assert reply.embed["title"] == "Where Rex spawns · The Island"
    name, data = reply.files[0]
    assert reply.embed["image"]["url"] == f"attachment://{name}" and data[:2] == b"\xff\xd8"
    assert "ASE" not in reply.embed["description"]
    assert any(cmd == "!spawn Rex ragnarok" for _, cmd in reply.buttons)


def test_spawn_mentions_ase_data(bot):
    reply = bot.handle("spawn rex lost island", CTX)[0]
    assert "ARK: Survival Evolved" in reply.embed["description"]


def test_spawn_asks_for_a_map_then_uses_the_profile_map(bot):
    reply = bot.handle("spawn rex", CTX)[0]
    assert "Which map?" in reply.text and ("The Island", "!spawn Rex island") in reply.buttons
    bot.handle("map ragnarok", CTX)
    assert "Ragnarok" in bot.handle("spawn rex", CTX)[0].embed["title"]


def test_spawn_not_on_that_map(bot):
    reply = bot.handle("spawn rock drake island", CTX)[0]
    assert "doesn't spawn in the wild on The Island" in reply.text
    assert ("Aberration", "!spawn Rock Drake aberration") in reply.buttons


def test_spawn_unknown_creature(bot):
    assert "Nothing called" in bot.handle("spawn qwertyzzz", CTX)[0].text
    assert "Which map? **Raptor**" in bot.handle("spawn rapt", CTX)[0].text     # one name starts like that
    assert "Did you mean" in bot.handle("spawn wyvern", CTX)[0].text            # Fire Wyvern, Ice Wyvern ...


def test_map_shows_the_picture(bot):
    reply = bot.handle("map gen2", CTX)[0]
    assert "Genesis: Part 2" in reply.embed["title"] and reply.files[0][0] == "map-genesis2.jpg"
    assert bot.settings.profile["map"] == "genesis2"
    assert "map-genesis2.jpg" == bot.handle("map", CTX)[0].files[0][0]
    assert "any map" in bot.handle("tank land", CTX)[0].embed["title"]    # !best has no picks for Gen 2


def test_hub_drops_the_picture(bot):
    from hub_bridge import to_hub
    parts = to_hub(bot.handle("spawn rex island", CTX)[0])
    assert "image" not in parts[0]["embed"] and "only shows in Discord" in parts[1]["text"]


# ---------------- resources ----------------

def test_resource_maps(maps):
    assert maps.has_resource_map("island") and maps.resources_asa("island")
    assert not maps.has_resource_map("astraeos")          # the wiki has none
    metal = maps.nodes("ragnarok", "Metal")
    assert metal.count("surface") and metal.count("rich") and metal.count("cave")
    for key in maps.maps:
        for name, kinds in maps.resources(key).items():
            assert set(kinds) <= {"surface", "rich", "cave"}, (key, name)
            # in-game lat/lon; some nodes sit just past the 0-100 grid at the world's edge
            assert all(-10 <= lon <= 110 and -10 <= lat <= 110 for points in kinds.values() for lon, lat in points)


def test_oil_is_in_the_sea_not_the_jungle(maps):
    """The Island's oil sits off the coast and in the snow: nothing near the middle of the map."""
    points = maps.nodes("island", "Oil").points["surface"]
    assert points and not any(35 < lon < 65 and 40 < lat < 70 for lon, lat in points)


def test_item_creatures_exist(maps):
    """Every creature sources.json names is one the spawn data knows (a typo would never draw)."""
    creatures = maps.all_creatures()
    for name, item in maps.items.items():
        assert item.get("tips"), name
        assert set(item.get("creatures", [])) <= creatures, name


def test_find_resources_and_items(maps):
    assert maps.find("cement") == ("Cementing Paste", [])
    assert maps.find("black pearls") == ("Black Pearl", [])
    assert maps.find("silica") == ("Silica Pearls", [])
    assert maps.find("metal") == ("Metal", [])
    assert maps.find("t-rex") == ("Rex", [])
    assert maps.split_query("crystal crystal isles") == ("crystal", "crystalisles")


def test_render_nodes_and_layers(maps):
    picture = Image.open(io.BytesIO(maps.render_nodes(maps.nodes("island", "Metal"))))
    assert picture.format == "JPEG" and picture.height > picture.width
    layers = [maps.spawns("island", c) for c in maps.item_creatures("Pelt", "island")]
    assert Image.open(io.BytesIO(maps.render_layers("island", "Pelt", layers))).format == "JPEG"


def test_spawn_resource(bot):
    reply = bot.handle("spawn metal rag", CTX)[0]
    assert reply.embed["title"] == "Where to find Metal · Ragnarok"
    assert "rich deposits" in reply.embed["description"] and "ARK: Survival Evolved" in reply.embed["description"]
    name, data = reply.files[0]
    assert reply.embed["image"]["url"] == f"attachment://{name}" and data[:2] == b"\xff\xd8"
    assert ("🗺️ The Island", "!spawn Metal island") in reply.buttons


def test_spawn_cementing_paste_shows_beavers_and_tips(bot):
    reply = bot.handle("spawn cementing paste island", CTX)[0]
    description = reply.embed["description"]
    assert "Castoroides" in description and "Mortar and Pestle" in description
    assert ("🦖 Castoroides", "!spawn Castoroides island") in reply.buttons
    assert reply.files


def test_spawn_resource_falls_back_to_creatures(bot):
    """The Island's ASA resource map has no black pearls: show the creatures that drop them."""
    reply = bot.handle("spawn black pearl island", CTX)[0]
    assert "No Black Pearl nodes on The Island" in reply.embed["description"]
    assert "Eurypterid" in reply.embed["description"]


def test_spawn_resource_without_a_map(bot):
    assert "Which map?" in bot.handle("spawn obsidian", CTX)[0].text
    assert "no resource map for Astraeos" in bot.handle("spawn metal astraeos", CTX)[0].text
    wood = bot.handle("spawn wood", CTX)[0]
    assert wood.embed["title"] == "Where to get Wood" and not wood.files


def test_spawn_suggests_resources(bot):
    assert bot.suggest("!spawn cement") == ["!spawn Cementing Paste"]
