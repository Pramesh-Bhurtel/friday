import re, time
import pytest
from ultron import actions, config, voice
from ultron.assistant import Assistant
from ultron.rules import parse
from ultron.voice import Speaker, speakable


class FakePiper:
    rate = 22050
    def __init__(self, name): self.name = name; self.said = []; made.append(self); self.closed = False
    def speak(self, s):
        if "BOOM" in s: raise OSError("crashed")
        self.said.append(s); return b"\0\0" * 100
    def close(self): self.closed = True

made = []

@pytest.fixture
def sp():
    made.clear(); s = Speaker(piper=FakePiper, play=lambda pcm, rate, stop: None, backup=lambda t, stop: s.backup_said.append(t))
    s.backup_said = []; s.problems = []; s.on_problem = s.problems.append
    yield s
    s.stop(); s.unload()


class NoModel:
    loaded = False
    def ask(self, *a): raise AssertionError("AI must not be needed")
    def unload(self): pass


@pytest.mark.parametrize("text,want", [
    ("One. Two! Three? Four.", "One. Two!"),
    ("I found 2:\nC:\\Users\\a\\x.txt\nE:\\y.txt", "I found 2"),
    ("I'm not allowed to delete E:\\PRIVATE. I can only delete inside Desktop.", "I'm not allowed to delete PRIVATE. I can only delete inside Desktop."),
    ("The PC has 1.1 of 7.3 GB free. Ok. More.", "The PC has 1.1 of 7.3 GB free. Ok."),
    ("", ""), ("**Bold** _x_", "Bold x")])
def test_speakable(text, want): assert speakable(text) == want


def test_long_text_is_cut():
    assert len(speakable("word " * 500)) <= voice.MAX_CHARS + 1


def test_uses_piper_then_falls_back_midway(sp):
    sp.say("Hello there. Second."); sp.wait(); assert made[0].said == ["Hello there.", "Second."] and not sp.backup_said
    sp.say("Fine. BOOM."); sp.wait()
    assert sp.backup_said == ["BOOM."] and made[0].closed and "Windows voice" in sp.problems[0]
    sp.say("Back."); sp.wait(); assert made[1].said == ["Back."]


def test_missing_voice_file_or_low_memory_falls_back(sp, monkeypatch, tmp_path):
    sp._make = voice.PiperProcess
    monkeypatch.setattr(voice.llm, "free_ram_mb", lambda: 100)
    sp.say("Low memory."); sp.wait(); assert sp.backup_said == ["Low memory."]
    monkeypatch.setattr(config, "PIPER_DIR", tmp_path)
    sp.say("No file."); sp.wait(); assert sp.backup_said[-1] == "No file."


def test_stop_is_fast_and_skips_the_rest(sp):
    sp._play = lambda pcm, rate, stop: stop.wait(30)
    sp.say("Long one. Never said."); time.sleep(0.2); assert sp.speaking
    t = time.monotonic(); assert sp.stop() is True
    assert time.monotonic() - t < 0.5 and not sp.speaking and made[0].said == ["Long one."]
    assert sp.stop() is False and not sp.backup_said


def test_new_speech_replaces_old(sp):
    sp._play = lambda pcm, rate, stop: stop.wait(0.3)
    sp.say("First. Second."); time.sleep(0.05); sp.say("Third."); sp.wait()
    assert made[0].said == ["First.", "Third."]


def test_idle_unloads_piper(sp):
    sp.idle_seconds = 0.2; sp.say("Hi."); sp.wait(); assert sp.loaded
    time.sleep(0.5); assert not sp.loaded and made[0].closed


def test_mute_voice_is_separate_from_pc_volume(sp, monkeypatch):
    monkeypatch.setattr(actions, "_endpoint", lambda: pytest.fail("touched the PC volume"))
    bot = Assistant(model=NoModel(), speaker=sp)
    bot.speak(bot.hear("mute voice")); assert sp.muted
    sp.say("Hello."); sp.wait(); assert not made
    assert Speaker().muted                       # remembered after a restart
    bot.speak(bot.hear("unmute voice")); sp.wait(); assert made[0].said == ["My voice is back on."]
    assert not Speaker().muted


@pytest.mark.parametrize("text,action", [("mute voice", "mute_voice"), ("unmute voice", "unmute_voice"),
    ("unmute your voice", "unmute_voice"), ("Friday, mute your voice.", "mute_voice"), ("mute", "mute"), ("unmute", "unmute"),
    ("mute the pc", "mute"), ("be quiet", "stop_talking"), ("stop talking", "stop_talking"), ("stop", "cancel"), ("voices", "voices")])
def test_rules(text, action): assert parse(text)[0] == action


def test_choosing_a_voice(sp):
    bot = Assistant(model=NoModel(), speaker=sp)
    bot.speak(bot.hear("voice 2")); sp.wait()
    assert made[0].name == "jenny" == Speaker().voice


@pytest.mark.parametrize("practice", [True, False])
def test_risky_speech_describes_and_never_approves(sp, monkeypatch, tmp_path, practice):
    did = []; root = tmp_path / "Desktop"; root.mkdir(); (root / "junk.txt").write_text("x")
    monkeypatch.setattr(config, "DELETE_ROOTS", [root])
    monkeypatch.setattr(actions, "recycle", did.append); monkeypatch.setattr(actions, "run_command", lambda c: did.append(c) or "ok")
    bot = Assistant(practice=practice, model=NoModel(), speaker=sp); bot.power = actions.Power(0.01, did.append)
    for text, word in [("delete junk.txt", "junk.txt, from Desktop"), ("run whoami", "whoami"), ("shut down", "shut down"), ("restart", "restart"),
                       ("run echo " + "a" * 100, "shown on your screen")]:
        r = bot.hear(text); bot.speak(r); sp.wait()
        said = " ".join(made[0].said); made[0].said.clear()
        assert r.pending and word in said and "only if you type confirm" in said
        assert ("Practice mode" in said) == practice
        assert len(re.split(r"(?<=[.!?])\s+", said)) <= 2
    time.sleep(0.1); assert did == []


def test_real_piper_makes_sound_and_exits():
    p = voice.PiperProcess(config.DEFAULT_VOICE)
    try:
        pcm = p.speak("Hello."); assert len(pcm) > 10000 and any(pcm)
    finally: p.close()
    assert p._proc.poll() is not None
    with pytest.raises(OSError): p.speak("Gone.")


@pytest.mark.parametrize("name", ["Wait. What. Really. no.txt", "x" * 180 + ".txt"])
def test_odd_names_keep_the_spoken_warning(sp, monkeypatch, tmp_path, name):
    root = tmp_path / "D"; root.mkdir(); (root / name).write_text("x")
    monkeypatch.setattr(config, "DELETE_ROOTS", [root])
    r = Assistant(model=NoModel(), speaker=sp).hear("delete " + name)
    assert r.pending and speakable(r.say).endswith("only if you type confirm.")


@pytest.mark.parametrize("free,kept", [(900, False), (3000, True)])
def test_voice_makes_room_for_the_ai_when_memory_is_low(sp, monkeypatch, free, kept):
    class Chatty(NoModel):
        def ask(self, *a): return '{"action":"chat","argument":"","reply":"Hi."}'
    monkeypatch.setattr(voice.llm, "free_ram_mb", lambda: free)
    sp.say("Hello."); sp.wait(); assert sp.loaded
    assert Assistant(model=Chatty(), speaker=sp).hear("how are you today").text == "Hi."
    assert sp.loaded == kept


def test_jenny_is_the_default_and_always_named_in_full(sp):
    from pathlib import Path
    assert config.DEFAULT_VOICE == "jenny" == Speaker().voice
    config.save_settings(voice="joe"); assert Speaker().voice == "jenny"          # an old setting can't bring Joe back
    assert (config.PIPER_DIR / config.VOICES["jenny"]["file"]).is_file()
    bot = Assistant(model=NoModel(), speaker=sp)
    assert "2. Jenny (Dioco)  (in use)" in bot.hear("voices").text and "Jenny (Dioco)" in bot.hear("voice jenny").text
    assert "get('credit'" in (Path(config.__file__).parent / "__main__.py").read_text("utf-8")
