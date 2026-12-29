import array, math, queue, re, subprocess, sys, threading, time
from contextlib import contextmanager
from pathlib import Path
import psutil, pytest
from test_step4 import FakeListener, Model, Piper, say
from ultron import actions, config, desktop, listen, llm, wake as wake_mod
from ultron.assistant import Assistant
from ultron.brain import CHOICES
from ultron.listen import Heard, Listener
from ultron.rules import parse
from ultron.safety import Refused
from ultron.server import PageServer
from ultron.session import Session
from ultron.voice import Speaker
from ultron.wake import WakeWord, said_name

TONE = array.array("h", [int(3000 * math.sin(i / 3)) for i in range(320)]).tobytes()


class Mic(FakeListener):
    """A pretend microphone that counts how often it is open."""
    def __init__(self): super().__init__(); self.open = self.opened = 0; self.leads = []; self.on_mic = lambda x: None
    def pick(self): return {"name": "Mic"}, None
    @contextmanager
    def microphone(self):
        blocks = queue.Queue(); self.open += 1; self.opened += 1; self.on_mic(True); stop = threading.Event()
        def pump():
            while not stop.is_set(): blocks.put(TONE); time.sleep(0.002)
        threading.Thread(target=pump, daemon=True).start()
        try: yield "Mic", blocks
        finally: stop.set(); self.open -= 1; self.on_mic(False)
    def record(self, finished, lead=None):
        
        if not lead: self.leads.append(None); return super().record(finished)
        with lead as (name, blocks): assert self.open == 1; self.leads.append(lead.sound() + blocks.get(timeout=1)); return super().record(finished)


class Engine:
    made = []
    def __init__(self): self.fire = False; self.closed = False; Engine.made.append(self)
    def feed(self, pcm): pass
    def forget(self): self.fire = False
    def heard(self): f, self.fire = self.fire, False; return f
    def close(self): self.closed = True


@pytest.fixture
def s(monkeypatch, tmp_path):
    did = []; Engine.made.clear(); monkeypatch.setattr(listen, "blocked_by_windows", lambda: None); monkeypatch.setattr(llm, "free_ram_mb", lambda: 4000)
    monkeypatch.setattr(config, "CONFIRM_SECONDS", 5); monkeypatch.setattr(actions, "run_command", lambda c: did.append(c) or "ok")
    mic = Mic(); sp = Speaker(piper=Piper, play=lambda pcm, rate, stop: None, backup=lambda *a: None)
    bot = Assistant(practice=False, model=Model(), speaker=sp, listener=mic, wake=WakeWord(mic, engine=Engine)); bot.gate._seconds = 5
    bot.power._execute = did.append; bot.power.seconds = 0.01
    x = Session(bot, lambda t: x.shown.append(t)); x.shown = []; x.did = did; x.mic = mic
    yield x
    x.close()


def until(f, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := f(): return got
        time.sleep(0.01)
    return False


def wake(s, text, sure=True):
    until(lambda: s.mic.open == 1); s.mic.heard = Heard(text, sure); n = len(s.mic.leads); Engine.made[-1].fire = True
    assert until(lambda: len(s.mic.leads) > n); until(lambda: not s.busy); s.bot.speaker.wait()


def test_off_by_default_and_not_remembered(s):
    assert not s.bot.wake.on and s.mic.open == 0 and not s.snapshot()["wake"] and not s.snapshot()["mic"]
    s.typed("wake word on"); s.bot.speaker.wait(); assert until(lambda: s.mic.open == 1) and s.snapshot()["mic"] and s.snapshot()["wake"]
    assert "wake" not in str(config.load_settings())
    s.typed("wake word off"); assert s.mic.open == 0 and not s.snapshot()["mic"] and Engine.made[0].closed


def test_wake_starts_listening_with_the_sound_so_far(s):
    s.typed("wake word on"); wake(s, "Friday, volume up."); assert s.mic.leads[0] and any('Heard: "Friday, volume up."' in t for t in s.shown)


def test_false_trigger_is_ignored(s, monkeypatch):
    s.typed("wake word on"); s.typed("run whoami"); p = s._pending
    monkeypatch.setattr(s.bot, "hear", lambda t: pytest.fail("acted on a false trigger"))
    s.bot.speaker.wait(); until(lambda: not s.busy); shown = list(s.shown); states = []; old = s._set; monkeypatch.setattr(s, "_set", lambda *a: (states.append(a[0]), old(*a)))
    for t in ["See you on Friday.", "Friday night was fun.", "Shut down.", ""]: wake(s, t)
    assert s._pending is p and s.shown == shown and "listening" not in states


@pytest.mark.parametrize("ask", ["Friday, shut down.", "Friday, run whoami."])
@pytest.mark.parametrize("yes", ["Friday, confirm.", "Friday confirm it.", "Friday, yes, do it.", "Friday.", "Confirm."])
def test_wake_never_approves(s, ask, yes):
    s.typed("wake word on"); wake(s, ask); p = s._pending; assert p
    wake(s, yes); wake(s, yes); time.sleep(0.05); assert s.did == []
    src = Path(wake_mod.__file__).read_text("utf-8"); assert not re.search(r"confirm\(|_approve|clicked|\.typed|gate|_pending", src)


def test_only_the_name_asks_then_listens(s):
    s.typed("wake word on"); wake(s, "Friday."); assert len(s.mic.leads) >= 2 and s.mic.leads[1] is None and "Friday: Yes?" in s.shown


def test_unsure_after_the_name_listens_again(s, monkeypatch):
    monkeypatch.setattr(s.bot, "hear", lambda t: pytest.fail("acted on a guess"))
    s.bot.wake.start(); wake(s, "Friday, flub the wub.", sure=False)
    assert s.mic.leads[0] and s.mic.leads[1:] == [None]


def test_mic_closed_while_speaking_or_busy(s):
    s.typed("wake word on"); assert until(lambda: s.mic.open == 1)
    s.bot.speaker._play = lambda pcm, rate, stop: stop.wait(0.6); s.bot.speaker.say("Something long."); time.sleep(0.2); assert s.mic.open == 0
    s.bot.speaker.wait(); assert until(lambda: s.mic.open == 1)
    s._turn.acquire(); assert until(lambda: s.mic.open == 0); s._turn.release(); assert until(lambda: s.mic.open == 1)


def test_trigger_while_busy_closes_the_mic(s, monkeypatch):
    monkeypatch.setattr(s.bot.wake, "on_wake", lambda lead: None); s.typed("wake word on"); assert until(lambda: s.mic.open == 1)
    n = s.mic.opened; Engine.made[-1].fire = True; assert until(lambda: s.mic.opened > n, 1)          # closed and reopened, not stuck


def test_listener_crash_turns_it_off(s):
    s.typed("wake word on"); until(lambda: s.mic.open == 1); Engine.made[-1].heard = lambda: 1 / 0
    assert until(lambda: not s.bot.wake.on) and until(lambda: s.mic.open == 0) and any("turned itself off" in t for t in s.shown)


@pytest.mark.parametrize("t,yes", [("Friday.", 1), ("Friday", 1), ("Hey Friday, open YouTube", 1), ("Fryday, volume up", 1), ("Okay. Friday, why", 1), ("Friday open notepad", 1), ("Friday, is it raining?", 1),
    ("See you on Friday.", 0), ("On Friday we left", 0), ("Friday night was fun", 0), ("Friday is a holiday", 0), ("Last Friday, she called", 0), ("It is due by Friday, open the file", 0), ("Good Friday", 0),
    ("Black Friday deals", 0), ("Fridays are busy", 0), ("Friday's my favourite day", 0), ("Friday’s profile", 0), ("Fry it today", 0), ("The fridge is open", 0), ("Thursday, Friday, Saturday", 0), ("", 0), ("Ultron, open YouTube", 0)])
def test_double_check(t, yes): assert said_name(t) == bool(yes)


def test_real_mode_needs_typed_or_clicked_approval(s):
    s.bot.practice = True; s.typed("real mode"); p = s._pending; assert p and "Warning" in p.exact and s.bot.practice
    say(s, "Confirm."); say(s, "Yes, do it."); assert s.bot.practice
    s.typed("confirm"); assert not s.bot.practice and s.snapshot()["practice"] is False
    s.typed("run whoami"); s.back_to_practice(); assert s.bot.practice and s._pending is None; s.typed("confirm"); assert s.did == []
    assert not {"real_mode", "practice_mode", "wake_on"} & set(CHOICES)          # the AI can't choose them
    assert Assistant(model=Model(), listener=Mic()).practice


@pytest.mark.parametrize("t,a", [("wake word on", "wake_on"), ("Turn off the wake word.", "wake_off"), ("Friday, stop listening.", "wake_off"), ("real mode", "real_mode"), ("switch to real mode", "real_mode"), ("practice mode", "practice_mode")])
def test_rules(t, a): assert parse(t)[0] == a


def test_page_buttons(s, monkeypatch):
    w = PageServer(s); quits = []; w.on_quit = lambda: quits.append(1)
    try:
        assert w.command("wake", {"on": True}) == 202 and until(lambda: s.bot.wake.on); until(lambda: not s.busy)
        assert w.command("wake", {"on": False}) == 202 and until(lambda: not s.bot.wake.on); until(lambda: not s.busy)
        s.bot.practice = True; w.command("mode", {"practice": False}); assert until(lambda: s._pending) and s.bot.practice
        s.bot.practice = False; w.command("mode", {"practice": True}); assert s.bot.practice and s._pending is None
        w.command("quit", {}); assert until(lambda: quits)
    finally: w.close()


def test_hotkey_reports_a_clash_and_frees_it():
    a = desktop.Hotkey(lambda: None)
    if a.problem: pytest.skip("Friday or another app holds the hotkey now")
    b = desktop.Hotkey(lambda: None); assert "already used by another app" in b.problem
    a.close(); c = desktop.Hotkey(lambda: None); assert c.problem is None; c.close()


def test_hotkey_acts_like_the_talk_button(s, monkeypatch):
    calls = []; monkeypatch.setattr(s, "talk", lambda: calls.append("talk")); monkeypatch.setattr(s, "hush", lambda: calls.append("hush")); monkeypatch.setattr(s, "finish_listening", lambda: calls.append("done"))
    s.hotkey(); s._phase = "listening"; s.hotkey(); s._phase = "idle"
    s.bot.speaker._play = lambda pcm, rate, stop: stop.wait(1); s.bot.speaker.say("Long."); s.hotkey(); assert calls == ["talk", "done", "hush"]


def test_only_one_copy():
    a = desktop.OnlyOne("FridayTest"); b = desktop.OnlyOne("FridayTest"); got = threading.Event(); a.when_asked(got.set)
    assert a.first and not b.first; b.ask_first_copy(); assert got.wait(2)


def test_shortcut(tmp_path, monkeypatch):
    link = desktop.make_shortcut(tmp_path); assert link.exists()
    out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{link}');$s.TargetPath;$s.Arguments;$s.WorkingDirectory"], capture_output=True, text=True).stdout.split("\n")
    assert Path(out[0].strip()).exists() and out[1].strip() == "-m ultron --page" and Path(out[2].strip()) == config.PROJECT

    subprocess.run(["powershell.exe", "-NoProfile", "-Command", f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{link}');$s.TargetPath='C:\\Windows\\notepad.exe';$s.Save()"])
    assert desktop.make_shortcut(tmp_path).name == "Friday Voice Assistant.lnk"       # someone else's is kept


def test_nothing_starts_with_windows():
    src = "".join(p.read_text("utf-8") for p in (config.PROJECT / "ultron").glob("*.py")); assert not re.search(r"CurrentVersion\\+Run|Startup|schtasks", src)


def test_wake_worker_really_hears_the_word():
    import struct
    from ultron.voice import PiperProcess
    if llm.free_ram_mb() < 600: pytest.skip("not enough free memory right now")
    p = PiperProcess("john"); pcm = p.speak("Friday, open calculator."); rate = p.rate; p.close()
    a = array.array("h", pcm); n = int(len(a) * 16000 / rate); a = array.array("h", [int(a[int(i * rate / 16000)] * 0.4) for i in range(n - 1)]).tobytes()
    w = wake_mod.WakeProcess()
    try:
        quiet = bytes(32000); [w.feed(quiet[i:i + 3200]) for i in range(0, 32000, 3200)]; time.sleep(0.3); assert not w.heard()
        for i in range(0, len(a), 3200): w.feed(a[i:i + 3200])
        w.feed(quiet); assert until(w.heard); w.forget(); pid = w._proc.pid
    finally: w.close()
    assert w._proc.poll() is not None; del w
    assert not any(q.info["pid"] == pid and q.info["status"] != "stopped" and "wake_worker" in " ".join(q.info["cmdline"] or []) for q in psutil.process_iter(["pid", "status", "cmdline"]))


def test_words_before_the_name_do_not_count_and_the_button_is_unchanged():
    r = {"text": "Okay Friday. What is the weather?", "logprob": -0.35, "no_speech": 0, "repeat": 1, "words": [["Okay", .08], ["Friday.", .1], ["What", .9], ["is", .9], ["the", .9], ["weather?", .9]]}
    h = listen.judge(r); assert not h.sure and h.after.sure and h.after.text == "What is the weather?"
    r["words"][3][1] = 0.1; assert not listen.judge(r).after.sure
    assert listen.judge({**r, "text": "Friday.", "words": [["Friday.", .9]]}).after is None


@pytest.mark.parametrize("yes", ["Confirm.", "Yes, do it.", "confirm real mode"])
def test_wake_words_after_the_name_never_approve(s, yes):
    s.typed("wake word on"); s.typed("run whoami"); s.bot.speaker.wait(); until(lambda: s.mic.open == 1); n = len(s.mic.leads)
    s.mic.heard = Heard("Friday, " + yes, True, Heard(yes, True)); Engine.made[-1].fire = True
    assert until(lambda: len(s.mic.leads) > n); until(lambda: not s.busy); assert s.did == []


def test_wake_off_during_a_wake_recording_closes_the_mic(s):
    s.typed("wake word on"); assert until(lambda: s.mic.open == 1); s.bot.wake.on_wake = lambda lead: time.sleep(1); Engine.made[-1].fire = True; time.sleep(0.1)
    s.bot.wake.stop(); assert s.mic.open == 0


def test_known_commands_ignore_single_word_doubt_but_risky_and_open_ones_do_not():
    r = lambda t, lp, p: listen.judge({"text": t, "logprob": lp, "no_speech": 0, "repeat": 1, "words": [[w, p] for w in t.split()]}).sure
    assert r("Volume up.", -0.45, 0.01) and r("Volume 30.", -0.4, 0.0) and not r("Volume up.", -0.9, 0.9)
    assert not r("Delete junk.txt.", -0.3, 0.1) and not r("Run whoami.", -0.3, 0.1) and not r("Find my budget.", -0.3, 0.1)
    assert not r("Mute junk.txt.", -0.3, 0.1) and not r("Mute for my passport.", -0.3, 0.1)


@pytest.mark.parametrize("t,a", [("mute", "mute"), ("unmute", "unmute"), ("mute the sound", "mute"), ("unmute my laptop", "unmute"), ("mute it now", "mute"), ("mute please", "mute"), ("mute junk.txt", None), ("unmute for my passport", None)])
def test_mute_rule(t, a): got = parse(t); assert (got and got[0]) == a
