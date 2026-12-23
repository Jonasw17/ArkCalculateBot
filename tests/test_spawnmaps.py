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
