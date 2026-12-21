import pytest

from commands import Commands
from dino_data import DinoData
from replies import Context
from roles import RoleData
from settings_store import SettingsStore
from timers import TimerStore

CTX = Context(user_id=1, user_name="tester", channel_id=99, source="discord")


@pytest.fixture(scope="module")
def roles():
    return RoleData()


@pytest.fixture(scope="module")
def dinos():
    return DinoData()


@pytest.fixture
def bot(tmp_path, dinos, roles):
    return Commands(SettingsStore(tmp_path / "s.json"), dinos, TimerStore(tmp_path / "t.json"), roles=roles)


def names(reply):
    return [line.split("**")[1].split(". ", 1)[1] for line in reply.embed["description"].split("\n\n")]


def test_data_names_match_creature_data(roles, dinos):
    for key, info in roles.maps.items():
        assert info["creatures"], key
        assert not [n for n in info["creatures"] if n not in dinos.dinos], key
    for name, info in roles.creatures.items():
        assert name in dinos.dinos, name
        assert set(info["habitat"]) <= {"land", "air", "water"} and info["habitat"], name
        assert all(1 <= info[r] <= 5 for r in ("tank", "damage", "speed")), name
        assert any(name in m["creatures"] for m in roles.maps.values()), f"{name} is on no map"


def test_parse_any_order_and_two_word_maps(roles):
    q = roles.parse("water fast damage the island")
    assert q.roles == ["speed", "damage"] and q.habitats == {"water"} and q.map_key == "island"
    q = roles.parse("lost colony tanky flyer")
    assert q.map_key == "lostcolony" and q.roles == ["tank"] and q.habitats == {"air"}
    assert roles.parse("tank rag").map_key == "ragnarok"
    assert roles.parse("tank narnia").unknown == ["narnia"]


def test_tank_land_ragnarok(bot, roles):
    reply = bot.handle("tank land ragnarok", CTX)[0]
    assert "Ragnarok" in reply.embed["title"]
    listed = names(reply)
    assert listed[0] in ("Rock Elemental", "Doedicurus")
    on_map = roles.on_map("ragnarok")
    assert all(n in on_map for n in listed)
    assert all("air" not in roles.creatures[n]["habitat"] or "land" in roles.creatures[n]["habitat"] for n in listed)


def test_air_damage_only_flyers(bot, roles):
    listed = names(bot.handle("air damage ragnarok", CTX)[0])
    assert all("air" in roles.creatures[n]["habitat"] for n in listed)
    assert "Griffin" in listed and "Phoenix" not in listed   # Phoenix is Scorched Earth, not Ragnarok


def test_first_role_weighs_most(bot):
    listed = names(bot.handle("water fast damage ragnarok", CTX)[0])
    assert listed[0] in ("Xiphactinus", "Manta", "Helicoprion")
    assert "Dunkleosteus" not in listed[:5]


def test_aberrant_variants_only_where_needed(bot):
    aberration = names(bot.handle("fast aberration", CTX)[0])
    assert any(n.startswith("Aberrant ") for n in aberration)
    assert not any(n.startswith("Aberrant ") for n in names(bot.handle("fast", CTX)[0]))


def test_profile_map_is_default(bot):
    bot.handle("map rag", CTX)
    reply = bot.handle("tank land", CTX)[0]
    assert "Ragnarok" in reply.embed["title"] and "profile" in reply.embed["footer"]["text"]
    assert "Island" in bot.handle("tank land island", CTX)[0].embed["title"]   # typed map wins
    bot.handle("map off", CTX)
    assert "any map" in bot.handle("tank land", CTX)[0].embed["title"]


def test_settings_reset_keeps_map(bot):
    bot.handle("map ragnarok", CTX)
    bot.handle("settings reset", CTX)
    assert bot.settings.profile.get("map") == "ragnarok"


def test_errors(bot):
    assert "don't know" in bot.handle("tank narnia", CTX)[0].text
    assert "What should it be good at" in bot.handle("best", CTX)[0].text
    assert "Unknown map" in bot.handle("map narnia", CTX)[0].text


def test_buttons_and_suggest(bot):
    reply = bot.handle("tank land island", CTX)[0]
    assert reply.buttons and all(cmd.startswith(("!tame ", "!breed ")) for _, cmd in reply.buttons)
    assert "!tank land ragnarok" in bot.suggest("!tank land rag")
    assert "!map valguero" in bot.suggest("!map v")


def test_xp_tips_for_every_map(bot, roles):
    assert set(bot.leveling["maps"]) == set(roles.maps)
    reply = bot.handle("xp ragnarok", CTX)[0]
    assert reply.embed["title"] == "Leveling up · Ragnarok"
    assert "Deathworms" in reply.embed["description"] and "On every map" in reply.embed["description"]
    assert bot.handle("level the island", CTX)[0].embed["title"] == "Leveling up · The Island"


def test_xp_uses_profile_map(bot):
    assert bot.handle("xp", CTX)[0].embed["title"] == "Leveling up"
    bot.handle("map scorched", CTX)
    reply = bot.handle("xp", CTX)[0]
    assert reply.embed["title"] == "Leveling up · Scorched Earth" and "from your profile" in reply.embed["footer"]["text"]
    assert "Unknown map" in bot.handle("xp narnia", CTX)[0].text
    assert "!xp ragnarok" in bot.suggest("!xp rag")
