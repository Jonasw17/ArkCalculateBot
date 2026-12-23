import pytest

from commands import Commands
from dino_data import DinoData
from replies import Context
from settings_store import SettingsStore
from timers import TimerStore
from tests.test_core import GAME_INI


@pytest.fixture(scope="module")
def dinos():
    return DinoData()


@pytest.fixture
def bot(tmp_path, dinos):
    return Commands(SettingsStore(tmp_path / "s.json"), dinos, TimerStore(tmp_path / "t.json"), reminder_channel_id=None)


def ctx(**kw):
    return Context(user_id="111", channel_id=5, **kw)


def run(bot, query, **kw):
    return bot.handle(query, ctx(**kw))


def test_help_lists_commands(bot):
    out = run(bot, "help")[0].text
    assert "!breed" in out and "!settings" in out


def test_breed_info(bot):
    reply = run(bot, "breed rex")[0]
    assert reply.embed["title"] == "Rex: breeding"
    assert [label for label, _ in reply.buttons][0].startswith("🥚")
    assert ("🍼 Baby born: start", "!breed Rex born") in reply.buttons


def test_breed_start_and_cuddle_flow(bot):
    reply = run(bot, "breed woolly rhino born Fluffy")[0]
    assert "#1 Woolly Rhino \"Fluffy\"" in reply.text and "this channel" in reply.text
    assert ("✅ Cuddled", "!cuddled 1") in reply.buttons
    job = bot.timers.jobs[1]
    assert job["notify"] == {"channel_id": 5, "user_id": "111"} and not job["from_egg"]
    assert "Cuddle 1 of" in run(bot, "cuddled")[0].text
    assert "already counted" in run(bot, "cuddled 1")[0].text
    assert "#1" in run(bot, "timers")[0].text
    assert "Cancelled #1" in run(bot, "cancel 1")[0].text
    assert "Nothing running" in run(bot, "timers")[0].text


def test_baby_died_stops_reminders(bot):
    reply = run(bot, "breed rex born")[0]
    assert ("💀 Baby died", "!died 1") in reply.buttons
    assert "reminders are stopped" in run(bot, "died")[0].text
    assert "Nothing running" in run(bot, "timers")[0].text
    assert "nothing to stop" in run(bot, "died")[0].text


def test_reminders_without_channel_go_where_started(bot):
    bot.handle("breed rex egg", Context(user_id="111", source="hub"))
    bot.handle("timer 1h x", Context(user_id="111", channel_id=None))
    assert [j["notify"]["channel_id"] for j in bot.timers.jobs.values()] == [None, None]   # DMs


def test_reminder_channel_wins(bot):
    bot.reminder_channel_id = 99
    hub = bot.handle("breed rex egg", Context(user_id="111", source="hub"))[0].text
    here = run(bot, "timer 1h x")[0].text
    assert "the Discord reminder channel" in hub and "<#99>" in here
    assert [j["notify"]["channel_id"] for j in bot.timers.jobs.values()] == [99, 99]


def test_unknown_dino_suggests(bot):
    reply = run(bot, "breed wyvern")[0]
    assert "Did you mean" in reply.text and all(cmd.startswith("!breed ") for _, cmd in reply.buttons)
    assert "don't know" in run(bot, "breed qqqqqq")[0].text


def test_settings_import_from_file(bot):
    reply = run(bot, "settings", files=[("Game.ini", GAME_INI.encode())])[0]
    assert "BabyMatureSpeedMultiplier` = **50**" in reply.text
    assert "GestationSpeedMultiplier" in reply.text           # the note about the non-ARK key
    assert bot.settings.effective()["BabyMatureSpeedMultiplier"] == 50
    # imprint warning gone, 100% in one cuddle
    embed = run(bot, "breed rex")[0].embed
    assert any("1 cuddle → 100%" in f["value"] for f in embed["fields"])


def test_settings_import_utf16(bot):
    data = GAME_INI.encode("utf-16")
    run(bot, "settings", files=[("Game.ini", data)])
    assert bot.settings.effective()["EggHatchSpeedMultiplier"] == 25


def test_settings_set_and_singleplayer(bot):
    assert "**10**" in run(bot, "settings set mature 10")[0].text
    run(bot, "settings singleplayer on")
    shown = run(bot, "settings")[0].embed["description"]
    assert "×36.8 SP" in shown


def test_calibrate_matches_observed_time(bot):
    run(bot, "settings set mature 10")
    run(bot, "calibrate rex 5h")
    t = bot._times("Rex")
    assert t.maturation == pytest.approx(5 * 3600)
    run(bot, "calibrate rex 20m hatch")
    assert bot._times("Rex").incubation == pytest.approx(20 * 60)


def test_profiles(bot):
    assert "Created" in run(bot, "profile friend")[0].text
    assert bot.settings.active == "friend"
    assert "(active)" in run(bot, "profile")[0].text


def test_timer_and_mating(bot):
    assert "Gen fuel" in run(bot, "timer add 2h Gen fuel")[0].text
    assert "Usage" in run(bot, "timer soon")[0].text
    assert "can mate again after" in run(bot, "mating argy")[0].text
    assert "Started **#2**" in run(bot, "mating argy start")[0].text


def test_suggest(bot):
    assert "!breed " in bot.suggest("!br")
    assert "!breed Rex" in bot.suggest("!breed re")
