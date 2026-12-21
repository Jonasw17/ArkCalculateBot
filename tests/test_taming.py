import pytest

import taming
from commands import Commands
from dino_data import DinoData
from replies import Context
from settings_store import KEYS, SettingsStore
from timers import TimerStore

ONE_X = {k: 1.0 for k in KEYS}


@pytest.fixture(scope="module")
def dinos():
    return DinoData()


@pytest.fixture
def bot(tmp_path, dinos):
    return Commands(SettingsStore(tmp_path / "s.json"), dinos, TimerStore(tmp_path / "t.json"))


def run(bot, query):
    return bot.handle(query, Context(user_id="1", channel_id=5))


def _result(dinos, name, level, food, m=ONE_X):
    dino = dinos.get(name)
    foods = taming.foods_for(dino["taming"], dinos.default_food)
    return taming.compute(name, dino, dinos.default_food, level, m, [taming.find_food(food, foods)])


def test_rex_150_prime_at_1x(dinos):
    info = _result(dinos, "Rex", 150, "prime")
    r = info.results[0]
    assert info.affinity_needed == 3450 + 150 * 150
    assert r.food.names == ["Raw Prime Meat"]
    assert r.pieces == 44                                  # ceil(25950 / (150 x 4))
    assert r.seconds == pytest.approx(44 * 50 / (0.002314 * 180.0634), abs=1)
    assert info.total_torpor == pytest.approx(1550 * (1 + 0.06 * 149))
    assert r.bonus_levels == int(150 * r.effectiveness / 2)


def test_taming_speed_multiplier(dinos):
    fast = _result(dinos, "Rex", 150, "prime", {**ONE_X, "TamingSpeedMultiplier": 5})
    assert fast.results[0].pieces == 9                     # ceil(25950 / (150 x 4 x 5))


def test_food_drain_makes_it_faster(dinos):
    slow = _result(dinos, "Rex", 150, "prime").results[0].seconds
    fast = _result(dinos, "Rex", 150, "prime", {**ONE_X, "WildDinoCharacterFoodDrainMultiplier": 2.5}).results[0]
    assert fast.seconds == pytest.approx(slow / 2.5, abs=1)


def test_passive_tame_has_no_torpor(dinos):
    info = _result(dinos, "Gigantopithecus", 150, "mejoberry")
    assert info.passive and info.total_torpor == 0 and info.results[0].torpor_items == {}


def test_narcotics_when_food_is_slow(dinos):
    r = _result(dinos, "Giganotosaurus", 140, "prime").results[0]
    assert r.torpor_items["Narcotics"] > 0
    assert r.torpor_items["Narcoberries"] > r.torpor_items["Narcotics"] > r.torpor_items["Bio Toxins"]


def test_kibble_tiers_grouped(dinos):
    foods = taming.foods_for(dinos.get("Rex")["taming"], dinos.default_food)
    labels = [f.label for f in foods]
    assert "Exceptional/Extraordinary Kibble" in labels
    assert not any(f.names == ["Kibble"] for f in foods)   # the generic one is hidden behind the tiers


@pytest.mark.parametrize("query,name", [("mutton", "Raw Mutton"), ("prime", "Raw Prime Meat"),
                                        ("meat", "Raw Meat"), ("exceptional kibble", "Exceptional Kibble")])
def test_find_food(dinos, query, name):
    foods = taming.foods_for(dinos.get("Rex")["taming"], dinos.default_food)
    assert name in taming.find_food(query, foods).names


def test_tame_overview(bot):
    reply = run(bot, "tame rex 150")[0]
    assert reply.embed["title"] == "Rex level 150: taming"
    assert "Raw Mutton" in reply.embed["description"] and "Knock it out" in reply.embed["description"]
    assert ("Raw Mutton", "!tame Rex 150 Raw Mutton") in reply.buttons


def test_tame_default_level_and_food_without_level(bot):
    assert run(bot, "tame rex")[0].embed["title"] == "Rex level 150: taming"
    assert run(bot, "tame woolly rhino mejo")[0].embed["title"] == "Woolly Rhino level 150: Mejoberry"
    assert "doesn't eat `mutton`" in run(bot, "tame woolly rhino mutton")[0].text


def test_tame_detail_has_timer_button(bot):
    reply = run(bot, "tame rex 150 prime")[0]
    assert reply.embed["title"] == "Rex level 150: Raw Prime Meat"
    label, command = reply.buttons[0]
    assert command.startswith("!timer ") and command.endswith("Rex lvl 150 tamed")
    assert run(bot, command[1:])[0].text.startswith("⏰ **#1** Rex lvl 150 tamed")


def test_tame_errors(bot):
    assert "between 1 and 1000" in run(bot, "tame rex 5000")[0].text
    assert "taming data" in run(bot, "tame qqqqq")[0].text


def test_tame_suggest(bot):
    assert "!tame Quetzal" in bot.suggest("!tame quet")


def test_knockout_head_hits(dinos):
    ptera = taming.compute("Pteranodon", dinos.get("Pteranodon"), dinos.default_food, 140, ONE_X, [])
    assert ptera.headshot == 3
    assert ("Tranq arrows (crossbow)", 8, 3) in ptera.knockout()
    trike = taming.compute("Triceratops", dinos.get("Triceratops"), dinos.default_food, 140, ONE_X, [])
    assert all(head is None for _, _, head in trike.knockout())


def test_tame_shows_head_hits(bot):
    assert "8 / 3 tranq arrows (crossbow)" in run(bot, "tame pteranodon 140")[0].embed["description"]
    assert "Aim for the body" in run(bot, "tame trike 140")[0].embed["description"]


def test_tame_creature_without_food_data(bot):
    reply = run(bot, "tame deinotherium")[0]
    assert reply.embed["title"] == "Deinotherium: taming"
    assert "Passive tame" in reply.embed["description"] and "No food numbers" in reply.embed["description"]
    # an exact name wins over a close typo match that has food data (Deinonychus)
    assert run(bot, "tame deinosuchus")[0].embed["title"] == "Deinosuchus: taming"
    carcha = run(bot, "tame carcha 150")[0].embed
    assert carcha["title"] == "Carcharodontosaurus level 150: taming" and "Knock out" in carcha["description"]
    assert run(bot, "tame deinonychus")[0].embed["title"] == "Deinonychus: taming"
    assert ("Deinotherium", "!tame Deinotherium") in run(bot, "tame dein")[0].buttons
    assert "I don't know a creature" in run(bot, "tame qwertyzzz")[0].text
