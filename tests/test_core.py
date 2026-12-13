import pytest

from breeding import CUDDLE_BASE, compute
from dino_data import ALIASES, DinoData
from settings_store import SettingsStore, parse_ini
from timefmt import fmt_duration, parse_duration
from timers import TimerStore

# The breeding part of a real unofficial server's Game.ini
GAME_INI = """
[/script/shootergame.shootergamemode]
LayEggIntervalMultiplier=0.1
MatingIntervalMultiplier=0.01
GestationSpeedMultiplier=7.0
EggHatchSpeedMultiplier=25
BabyMatureSpeedMultiplier=50
BabyFoodConsumptionSpeedMultiplier=0.2
BabyCuddleIntervalMultiplier=0.1
BabyImprintAmountMultiplier=2.0
TamingSpeedMultiplier=40.0
"""

ONE_X = {k: 1.0 for k in ("EggHatchSpeedMultiplier", "BabyMatureSpeedMultiplier", "BabyCuddleIntervalMultiplier",
                          "BabyImprintAmountMultiplier", "MatingIntervalMultiplier", "TamingSpeedMultiplier",
                          "BabyFoodConsumptionSpeedMultiplier")}


@pytest.fixture(scope="module")
def dinos():
    return DinoData()


# ---------------- durations ----------------

@pytest.mark.parametrize("text,seconds", [
    ("2h30m", 9000), ("45m", 2700), ("1d4h", 100800), ("90s", 90), ("1:30", 5400),
    ("1:30:15", 5415), ("1.5h", 5400), ("1d 4h", 100800),
])
def test_parse_duration(text, seconds):
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "abc", "0m", "1:75", "h"])
def test_parse_duration_rejects(text):
    assert parse_duration(text) is None


def test_fmt_duration():
    assert fmt_duration(45) == "45s"
    assert fmt_duration(9000) == "2h 30m"
    assert fmt_duration(333333) == "3d 20h"


# ---------------- creature names ----------------

def test_aliases_point_at_real_creatures(dinos):
    missing = {alias: name for alias, name in ALIASES.items() if name not in dinos.dinos}
    assert not missing


@pytest.mark.parametrize("query,name", [
    ("rex", "Rex"), ("REX", "Rex"), ("argy", "Argentavis"), ("woolly rhino", "Woolly Rhino"),
    ("theriz", "Therizinosaur"), ("quetzal", "Quetzal"), ("raptr", "Raptor"), ("shadowmane", "Shadowmane"),
])
def test_find(dinos, query, name):
    assert dinos.find(query, need="breeding") == (name, [])


def test_find_ambiguous_gives_suggestions(dinos):
    name, suggestions = dinos.find("wyvern", need="breeding")
    assert name is None and "Fire Wyvern" in suggestions


# ---------------- breeding math ----------------

def test_rex_at_1x(dinos):
    t = compute(dinos.get("Rex")["breeding"], ONE_X)
    assert not t.gestation
    assert t.incubation == pytest.approx(17998.56, abs=0.01)     # ~5h
    assert t.maturation == pytest.approx(333333.333, abs=0.01)   # ~92.6h
    assert t.cuddle_interval == CUDDLE_BASE
    assert t.imprint_per_cuddle == pytest.approx(1 / (333333.333 / CUDDLE_BASE - 0.25))
    assert t.cuddles_possible == 11
    assert t.egg_temp == (32, 34)
    assert (t.mating_min, t.mating_max) == (64800, 172800)


def test_rex_on_fast_server(dinos):
    values, _, _ = parse_ini(GAME_INI)
    t = compute(dinos.get("Rex")["breeding"], {**ONE_X, **values})
    assert t.maturation == pytest.approx(333333.333 / 50)
    assert t.incubation == pytest.approx(17998.56 / 25)
    assert t.cuddle_interval == pytest.approx(2880)
    assert t.imprint_per_cuddle == 1.0
    assert t.cuddles_planned == 1 and t.max_imprint == 1.0


def test_gestation_creature(dinos):
    t = compute(dinos.get("Shadowmane")["breeding"], ONE_X)
    assert t.gestation and t.egg_temp is None and t.incubation > 0


def test_too_fast_to_imprint(dinos):
    t = compute(dinos.get("Raptor")["breeding"], {**ONE_X, "BabyMatureSpeedMultiplier": 100})
    assert t.cuddles_possible == 0 and t.max_imprint == 0


# ---------------- settings ----------------

def test_parse_ini():
    values, singleplayer, notes = parse_ini(GAME_INI + "\nbUseSingleplayerSettings=True\nHarvestAmountMultiplier=5\n")
    assert values == {"MatingIntervalMultiplier": 0.01, "EggHatchSpeedMultiplier": 25.0,
                      "BabyMatureSpeedMultiplier": 50.0, "BabyFoodConsumptionSpeedMultiplier": 0.2,
                      "BabyCuddleIntervalMultiplier": 0.1, "BabyImprintAmountMultiplier": 2.0,
                      "TamingSpeedMultiplier": 40.0}
    assert singleplayer is True
    assert any("GestationSpeedMultiplier" in n for n in notes)


def test_parse_ini_zero_becomes_one():
    values, _, notes = parse_ini("BabyMatureSpeedMultiplier=0")
    assert values == {"BabyMatureSpeedMultiplier": 1.0} and notes


def test_effective_with_singleplayer_and_calibration(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    store.import_values({"BabyMatureSpeedMultiplier": 2.0}, singleplayer=True)
    assert store.effective()["BabyMatureSpeedMultiplier"] == pytest.approx(2.0 * 36.799)
    store.set_calibration("BabyMatureSpeedMultiplier", 0.5)
    assert store.effective()["BabyMatureSpeedMultiplier"] == pytest.approx(36.799)
    store.set_singleplayer(False)          # clears calibration
    assert store.effective()["BabyMatureSpeedMultiplier"] == 2.0


def test_profiles_persist(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    store.set_value("BabyMatureSpeedMultiplier", 5)
    assert store.use("Friend") is True
    store.set_value("BabyMatureSpeedMultiplier", 20)
    again = SettingsStore(path)
    assert again.active == "friend"
    assert again.effective()["BabyMatureSpeedMultiplier"] == 20
    again.use("default")
    assert again.effective()["BabyMatureSpeedMultiplier"] == 5
    assert not again.delete("default")     # active profile can't be deleted
    assert again.delete("friend")


# ---------------- timers ----------------

def _rex_job(store, dinos, from_egg=True, now=1000.0):
    t = compute(dinos.get("Rex")["breeding"], ONE_X)
    return t, store.add_breed("1", {"channel_id": 5, "user_id": "1"}, "Rex", t, from_egg=from_egg,
                              nickname="Bob", now=now)


def test_breed_events(tmp_path, dinos):
    store = TimerStore(tmp_path / "timers.json")
    t, job = _rex_job(store, dinos)
    keys = [e.key for e in store.upcoming(job)]
    assert keys[0] == "hatch" and keys[-1] == "adult"
    assert [k for k in keys if k.startswith("cuddle")] == [f"cuddle:{n}" for n in range(1, 12)]
    born = 1000 + t.incubation
    assert store.upcoming(job)[1].at == pytest.approx(born + CUDDLE_BASE)


def test_due_fires_once_and_finishes(tmp_path, dinos):
    store = TimerStore(tmp_path / "timers.json")
    t, job = _rex_job(store, dinos, from_egg=False)
    first = store.due(now=1000 + CUDDLE_BASE + 1)
    assert [e.key for _, e in first] == ["cuddle:1"]
    assert store.due(now=1000 + CUDDLE_BASE + 2) == []
    assert TimerStore(tmp_path / "timers.json").jobs[job["id"]]["fired"] == ["cuddle:1"]   # saved
    store.due(now=1000 + t.maturation + 1)
    assert job["id"] not in store.jobs


def test_cuddled_moves_next_cuddle(tmp_path, dinos):
    store = TimerStore(tmp_path / "timers.json")
    t, job = _rex_job(store, dinos, from_egg=False)
    store.due(now=1000 + CUDDLE_BASE)                  # cuddle 1 reminder sent
    late = 1000 + CUDDLE_BASE + 1800                   # done 30 minutes late
    status, job = store.cuddled(job["id"], now=late)
    assert status == "ok" and job["cuddles_done"] == 1
    nxt = next(e for e in store.upcoming(job) if e.cuddle)
    assert nxt.cuddle == 2 and nxt.at == pytest.approx(late + CUDDLE_BASE)
    assert store.cuddled(job["id"], now=late + 60)[0] == "too_soon"


def test_timers_survive_restart(tmp_path, dinos):
    path = tmp_path / "timers.json"
    store = TimerStore(path)
    store.add_timer("1", {"channel_id": None, "user_id": "1"}, 3600, "Gen fuel", now=0)
    again = TimerStore(path)
    assert [j["label"] for j in again.jobs.values()] == ["Gen fuel"]
    assert again.add_timer("1", {}, 60, "x")["id"] == 2
