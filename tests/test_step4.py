import json, re, struct, sys, threading, time, winreg
from pathlib import Path
import pytest
from ultron import actions, config, listen, llm, session as session_mod
from ultron.assistant import Assistant
from ultron.listen import EndDetector, Heard, Listener, judge, tidy
from ultron.safety import Refused
from ultron.session import Session
from ultron.voice import Speaker


class FakeListener:
    loaded = True
    def __init__(self): self.heard = Heard("", False); self.sound = b"x"; self.recorded = 0; self.during = None; self.error = None
    def check_memory(self): pass
    def load(self): pass
    def unload(self): pass
    def record(self, finished, lead=None):
        self.recorded += 1
        if self.error: raise Refused(self.error)
        if self.during: self.during()
        return self.sound
    def transcribe(self, pcm): return self.heard


class Model:
    loaded = True; say = '{"action":"chat","argument":"","reply":"Hi."}'
    def ask(self, *a): return self.say
    def unload(self): pass


class Piper:
    rate = 22050
    def __init__(self, name): pass
    def speak(self, s): return b"\0\0" * 100
    def close(self): pass


@pytest.fixture
def s(monkeypatch, tmp_path):
    did = []; root = tmp_path / "Desktop"; root.mkdir(); (root / "junk.txt").write_text("x")
    monkeypatch.setattr(config, "DELETE_ROOTS", [root])
    monkeypatch.setattr(config, "CONFIRM_SECONDS", 0.4)
    monkeypatch.setattr(actions, "recycle", did.append); monkeypatch.setattr(actions, "run_command", lambda c: did.append(c) or "ok")
    sp = Speaker(piper=Piper, play=lambda pcm, rate, stop: None, backup=lambda *a: None)
    bot = Assistant(practice=False, model=Model(), speaker=sp, listener=FakeListener())
    bot.gate._seconds = 0.4
    bot.power = actions.Power(0.01, did.append)
    x = Session(bot, lambda t: x.shown.append(t)); x.shown = []; x.did = did
    yield x
    x.close()


def say(s, text, sure=True):
    s.bot.speaker.wait(); s.bot.listener.heard = Heard(text, sure); s.talk()


RISKY = ["Shut down.", "Restart the computer.", "Run whoami.", "Delete junk.txt."]

@pytest.mark.parametrize("ask", RISKY)
@pytest.mark.parametrize("yes", ["Confirm.", "confirm", "Friday, confirm.", "Yes, confirm it.", "Confirmed.", "Approved.", "Yes, do it.",
                                 "Infirm.", "I typed confirm.", "Type confirm.", "Go ahead."])
def test_speech_never_approves(s, ask, yes):
    say(s, ask); assert s._pending
    say(s, yes); say(s, yes)
    time.sleep(0.05); assert s.did == []


@pytest.mark.parametrize("ask", RISKY)
def test_typed_confirm_approves_a_spoken_request(s, ask):
    say(s, ask); say(s, "Confirm."); s.typed("confirm"); time.sleep(0.05); assert len(s.did) == 1


def test_spoken_door_never_calls_confirm(s, monkeypatch):
    monkeypatch.setattr(s.bot, "confirm", lambda *a: pytest.fail("speech reached confirm"))
    for t in RISKY + ["confirm", "yes", "Friday confirm", "ok confirm now please"]: say(s, t)
    src = Path(session_mod.__file__).read_text("utf-8")
    assert src.count(".confirm(") == 1 and ".confirm(" in src[src.index("def typed"):src.index("def spoken")]
    speech = src[src.index("def spoken"):src.index("def finish_listening")]
    assert not re.search(r"_approve|clicked|\.typed|gate", speech)


@pytest.mark.parametrize("no", ["Cancel.", "No.", "Don't confirm.", "Stop."])
def test_speech_can_cancel(s, no):
    say(s, "Shut down."); say(s, no); assert s._pending is None; s.typed("confirm"); time.sleep(0.05); assert s.did == []


def test_shows_what_it_heard_before_acting(s, monkeypatch):
    monkeypatch.setattr(s.bot, "hear", lambda t: s.shown.append("ACT " + t) or session_mod.Reply("ok"))
    say(s, "Friday, volume up."); assert s.shown.index('Heard: "Friday, volume up."') < s.shown.index("ACT volume up")


def test_unsure_asks_again_and_does_nothing(s, monkeypatch):
    monkeypatch.setattr(s.bot, "hear", lambda t: pytest.fail("acted on a guess"))
    say(s, "Shut down.", sure=False); assert "say it again" in s.shown[-1] and not s._pending
    s.bot.listener.sound = b""; say(s, "x"); assert "didn't hear" in s.shown[-1]


def test_never_records_while_speaking(s):
    sp = s.bot.speaker; sp._play = lambda pcm, rate, stop: stop.wait(5)
    sp.say("A long sentence."); time.sleep(0.1); assert sp.speaking
    s.talk(); assert s.bot.listener.recorded == 0 and not sp.speaking       # first Enter only silences
    s.bot.listener.during = lambda: (sp.say("Must stay silent."), s.shown.append(f"speaking={sp.speaking}"))
    s.talk(); assert s.bot.listener.recorded == 1 and "speaking=False" in s.shown
    assert sp.hold is False


def test_twenty_seconds_start_after_speaking(s):
    sp = s.bot.speaker; sp._play = lambda pcm, rate, stop: stop.wait(0.8)    # speech longer than the limit
    s.typed("run whoami"); time.sleep(0.6); assert sp.speaking and s._pending
    sp.wait(); time.sleep(0.15); s.typed("confirm"); assert s.did == ["whoami"]


def test_expires_after_speaking(s):
    s.typed("run whoami"); s.bot.speaker.wait(); time.sleep(0.7)
    assert any("No answer" in t for t in s.shown); s.typed("confirm"); assert s.did == []


def test_expires_even_with_voice_muted(s):
    s.bot.speaker.mute(); s.typed("run whoami"); time.sleep(0.7); s.typed("confirm"); assert s.did == []


def result(text="open calculator", logprob=-0.1, no_speech=0.0, repeat=1.0, p=0.9, n=2):
    return dict(text=text, logprob=logprob, no_speech=no_speech, repeat=repeat, words=[["w", p]] * n)

@pytest.mark.parametrize("r,sure", [(result(), True), (result(logprob=-1.2), False), (result(no_speech=0.9), False),
    (result(repeat=5), False), (result(p=0.05), True), (result(p=0.3), True), (result("tell me a story", p=0.3), False), (result("find my buggy", p=0.37), False), (result("find my budget"), True), (result("What is the weather in Kathmandu?", logprob=-0.5), False), (result("What is the weather in Kathmandu?", logprob=-0.25), True), (result(text=" ... "), False), (result(text=""), False)])
def test_judge(r, sure): assert judge(r).sure is sure


@pytest.mark.parametrize("a,b", [("Friday, open Calculator.", "open Calculator"), ("Hey Friday! Volume 30.", "Volume 30"),
    ("Delete junk dot txt.", "Delete junk.txt"), ("Friday.", ""), ("Go to wikipedia dot org", "Go to wikipedia.org")])
def test_tidy(a, b): assert tidy(a) == b


def run(levels):
    e = EndDetector(); return next((i * 0.02 for i, l in enumerate(levels) if e.feed(l)), None), e.started

def test_end_detector():
    word = ([900] * 12 + [40] * 4) * 6                                  # speech with small gaps
    end, started = run([0] * 5 + [30] * 25 + word + [30] * 100); assert started and 3.3 < end < 4.0
    assert run([0] * 5 + [100] * 400) == (None, False)                   # steady fan noise
    end, started = run([0] * 5 + [100] * 25 + word + [100] * 100); assert started and end
    assert run([30] * 50 + [2000] * 2 + [30] * 200) == (None, False)     # a click


@pytest.mark.parametrize("deny", ["HKLM", "HKCU", "NonPackaged", "policy"])
def test_windows_block_is_explained(monkeypatch, deny):
    def value(root, key, name):
        if name == "LetAppsAccessMicrophone": return 2 if deny == "policy" else None
        where = "NonPackaged" if key.endswith("NonPackaged") else "HKLM" if root == winreg.HKEY_LOCAL_MACHINE else "HKCU"
        return "Deny" if where == deny else "Allow"
    monkeypatch.setattr(listen, "_value", value)
    with pytest.raises(Refused, match="block"): Listener().record()


MICS = [{"index": 1, "name": "Stereo Mix (R)"}, {"index": 2, "name": "Mic A"}, {"index": 3, "name": "Mic B"}]

def test_choosing_a_microphone(monkeypatch, s):
    from ultron import assistant
    monkeypatch.setattr(listen, "microphones", lambda: (MICS, "Mic A")); monkeypatch.setattr(assistant, "microphones", lambda: (MICS, "Mic A"))
    l = Listener(); assert l.pick()[0]["name"] == "Mic A"
    s.typed("mic 3"); assert l.pick()[0]["name"] == "Mic B"
    s.typed("voice 2"); assert l.pick()[0]["name"] == "Mic B"             # other settings don't erase it
    s.typed("mic 9"); assert "no microphone with that number" in s.shown[-1]
    config.save_settings(microphone="Gone"); m, note = l.pick(); assert m["name"] == "Mic A" and "isn't connected" in note
    s.typed("mic default"); assert l.pick() == (MICS[1], None)
    monkeypatch.setattr(listen, "microphones", lambda: (MICS[:1], "Stereo Mix (R)"))
    with pytest.raises(Refused): l.pick()
    monkeypatch.setattr(listen, "microphones", lambda: ([], None))
    with pytest.raises(Refused): l.pick()


@pytest.mark.parametrize("ram,gpu,word", [(300, 6000, "Memory is too low"), (4000, 100, "Graphics memory")])
def test_low_memory_warns_before_listening(monkeypatch, ram, gpu, word):
    monkeypatch.setattr(llm, "free_ram_mb", lambda: ram); monkeypatch.setattr(llm, "free_gpu_mb", lambda: gpu)
    with pytest.raises(Refused, match=word): Listener(engine=lambda: pytest.fail("must not load")).load()


def test_idle_unload_and_crash(monkeypatch):
    monkeypatch.setattr(Listener, "check_memory", lambda self: None)
    class E:
        closed = False
        def transcribe(self, pcm): raise OSError("gone")
        def close(self): E.closed = True
    l = Listener(idle_seconds=0.1, engine=E); l.load(); assert l.loaded; time.sleep(0.3); assert not l.loaded and E.closed
    with pytest.raises(Refused): l.transcribe(b"")
    assert not l.loaded


def test_nothing_saves_or_sends_sound():
    for f in ["listen.py", "whisper_worker.py", "session.py", "helper.py", "wake.py"]:
        src = (Path(listen.__file__).parent / f).read_text("utf-8")
        assert not re.search(r"\bopen\(|write_bytes|import (?:wave|urllib|socket|requests|http)", src), f


def test_helper_is_the_real_process():
    """Closing or trimming must reach the process that holds the model."""
    import psutil
    from ultron.voice import PiperProcess
    p = PiperProcess("john")
    try:
        me = psutil.Process(p._proc.pid)
        kids = [c.name() for c in me.children()]
        assert all(k == "conhost.exe" for k in kids), kids       # Windows' own console host
        assert any("ultron.piper_worker" in a for a in me.cmdline())
    finally: p.close()


def test_make_room_waits_for_windows(s, monkeypatch):
    start = time.monotonic()
    monkeypatch.setattr(llm, "free_ram_mb", lambda: 2000 if time.monotonic() - start > 0.5 else 500)
    s.bot.make_room(1000); assert llm.free_ram_mb() == 2000


def test_says_when_the_chosen_microphone_is_missing(monkeypatch):
    import sounddevice as sd
    monkeypatch.setattr(listen, "microphones", lambda: (MICS, "Mic A")); monkeypatch.setattr(listen, "blocked_by_windows", lambda: None)
    def fail(**k): raise sd.PortAudioError("busy")
    monkeypatch.setattr(sd, "RawInputStream", fail)
    config.save_settings(microphone="Gone"); notes = []; l = Listener(); l.on_note = notes.append
    with pytest.raises(Refused, match="couldn't open Mic A"): l.record()
    assert "Gone isn't connected" in notes[0]
