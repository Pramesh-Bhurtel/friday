"""Real microphone check: plays commands on the speakers and listens to them.
   .venv/Scripts/python.exe tests/live_mic_check.py     (practice mode; nothing is saved)
   Add --direct to listen through Stereo Mix, because many laptops remove their own
   speaker sound from the microphone."""
import sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from ultron import actions, config, listen, llm, voice
from ultron.assistant import Assistant
from ultron.session import Session
sys.stdout.reconfigure(errors="replace")
config.SETTINGS_FILE = config.PROJECT / ".cache" / "check-settings.json"
config.save_settings(microphone=config.json.loads((config.PROJECT / "settings.json").read_text()).get("microphone") if (config.PROJECT / "settings.json").exists() else None)
if "--direct" in sys.argv:
    config.save_settings(microphone=next(m["name"] for m in listen.microphones()[0] if listen.is_loopback(m["name"])))
opened = []; actions.open_app = lambda n: opened.append(n) or f"(would open {n})"
bot = Assistant(); show = lambda t: print("  ", t, flush=True); s = Session(bot, show)
bot.speaker.on_problem = show
print("Windows block:", listen.blocked_by_windows()); print(bot._mics().text)
p = voice.PiperProcess("cori"); clips = {t: p.speak(t) for t in ["Open calculator.", "Why is the sky blue?", "Shut down.", "Confirm."]}; rate = p.rate; p.close()
def talk(text):
    bot.speaker.wait(); time.sleep(0.5); orig = bot.listener.record
    def record(finished):
        if text: threading.Timer(1.0, voice.play, (clips[text], rate, threading.Event())).start()
        t = time.monotonic(); got = orig(finished)
        print(f"   [recorded {time.monotonic()-t:.1f}s, {len(got)//1024} KB, loudest {max((listen.loudness(got[i:i+640]) for i in range(0, len(got), 640)), default=0):.0f}]"); return got
    bot.listener.record = record; print(f"\nPLAYING {text!r}", flush=True); t = time.monotonic()
    try: s.talk()
    finally: bot.listener.record = orig
    print(f"   [total {time.monotonic()-t:.1f}s]")
def split():
    import psutil
    for c in psutil.Process().children(recursive=True):
        try:
            if c.memory_info().rss > 20 << 20: print(f"     {c.name()} {' '.join(a for a in c.cmdline() if 'ultron.' in a)}: {c.memory_info().rss >> 20} MB")
        except psutil.Error: pass
vol = actions.get_volume(); print("RAM free at start:", llm.free_ram_mb(), "MB, volume", vol)
try:
    actions.set_volume(max(vol, 50))
    talk(None); talk("Open calculator."); talk("Why is the sky blue?"); bot.speaker.wait()
    print("\nALL LOADED:", bot._memory(), "free", llm.free_ram_mb())
    talk("Shut down."); waiting = s._pending; talk("Confirm.")
    print("still waiting, not approved:", s._pending is not None and s._pending is waiting)
    s.typed("confirm"); bot.speaker.wait(); time.sleep(3)
    print("\nALL LOADED, settled:", bot._memory(), "free", llm.free_ram_mb()); split()
finally:
    actions.set_volume(vol); s.close(); config.SETTINGS_FILE.unlink(missing_ok=True)
time.sleep(1); print("CLOSED:", bot._memory(), "| volume back to", actions.get_volume())
