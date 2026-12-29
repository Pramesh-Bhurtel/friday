"""A stand-in Friday for tests/live_page_check.mjs: real server and session,
but risky actions, speech and hearing are replaced with recorders."""
import json, sys, tempfile, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from friday import actions, config
from friday.assistant import Assistant
from friday.listen import Heard
from friday.server import PageServer
from friday.session import Session
from friday.voice import Speaker
tmp = Path(tempfile.mkdtemp()); (tmp / "Desktop").mkdir(); (tmp / "Desktop" / "junk.txt").write_text("x")
config.SETTINGS_FILE = tmp / "s.json"; config.DELETE_ROOTS = [tmp / "Desktop"]; config.CONFIRM_SECONDS = 6
did = []; actions.recycle = lambda p: did.append(str(p)); actions.run_command = lambda c: did.append(c) or "ok"
class P:
    rate = 22050
    def __init__(self, n): pass
    def speak(self, s): return b"\0\0" * int(22050 * hold["speech"])
    def close(self): pass
hold = {"speech": 0.05, "think": 0.0}
class M:
    loaded = True
    def ask(self, *a): time.sleep(hold["think"]); return '{"action":"chat","argument":"","reply":"Air scatters blue light more than red light."}'
    def unload(self): pass
class L:
    loaded = True; next = "Hello."; error = None
    def check_memory(self): pass
    def load(self): pass
    def unload(self): pass
    on_mic = staticmethod(lambda x: None)
    def record(self, finished, lead=None):
        s._mic(True)
        try: return self._record(finished)
        finally: s._mic(False)
    def _record(self, finished):
        from friday.safety import Refused
        if self.error: raise Refused(self.error)
        for i in range(400):
            self.on_level(600 + 2400 * (i % 7) / 7); time.sleep(0.03)
            if finished(): break
        self.on_level(0); return b"x"
    def transcribe(self, b): return Heard(self.next, True)
class W:
    on = False
    def start(self): self.on = True; s._mic(True)
    def stop(self):
        if self.on: self.on = False; s._mic(False)
bot = Assistant(practice="--real" not in sys.argv, model=M(), listener=L(), wake=W(), speaker=Speaker(piper=P, play=lambda pcm, r, stop: stop.wait(len(pcm) / 2 / r), backup=lambda *a: None))
bot.gate._seconds = 6; bot.power = actions.Power(30, did.append)
s = Session(bot, lambda t: None); w = PageServer(s); w.on_quit = w.close
print(json.dumps(w.link()), flush=True)
for line in sys.stdin:
    name, _, arg = line.strip().partition(" ")
    if name == "heard": L.next = arg
    elif name == "error": L.error = arg or None
    elif name in hold: hold[name] = float(arg)
    elif name == "close": w.close()
    print(json.dumps({"did": did, "state": s.snapshot()["state"], "lines": len(s.log), "link": w.link() if name == "link" else None}), flush=True)
