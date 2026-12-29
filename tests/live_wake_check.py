"""Real wake word check, listening to this PC's own sound through Stereo Mix.
   .venv/Scripts/python.exe tests/live_wake_check.py             (says "Friday ..." aloud)
   .venv/Scripts/python.exe tests/live_wake_check.py youtube 60  (plays videos, 60 s each, in a hidden Edge)
Practice mode; nothing is saved; opening apps is replaced by a note."""
import shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from friday import actions, config, listen, llm, voice
from friday.assistant import Assistant
from friday.session import Session
sys.stdout.reconfigure(errors="replace"); config.SETTINGS_FILE = Path(tempfile.mkdtemp()) / "s.json"
config.save_settings(microphone=next(m["name"] for m in listen.microphones()[0] if listen.is_loopback(m["name"])))
opened = []; actions.open_app = lambda n: opened.append(n) or f"(would open {n})"
bot = Assistant(); lines = []; s = Session(bot, lambda t: (lines.append(t), print("  ", t.strip(), flush=True))); vol = actions.get_volume(); woke = []
real = bot.wake.on_wake; bot.wake.on_wake = lambda lead: (woke.append(1), real(lead))
VIDEOS = {"talk (TED)": "iG9CE55wbtY", "pop song": "dQw4w9WgXcQ", "dance song": "9bZkp7q19f0", "talk 2 (TED)": "arj7oStGLkU"}
try:
    actions.set_volume(35)
    if "youtube" in sys.argv:
        secs = int(sys.argv[-1]); peak = [0]; mic = bot.listener.microphone
        from contextlib import contextmanager
        @contextmanager
        def watched():
            with mic() as (n, q):
                get = q.get
                def g(*a, **k): b = get(*a, **k); peak.append(listen.loudness(b)); return b
                q.get = g; yield n, q
        bot.listener.microphone = watched; bot.wake.start()
        for name, vid in list(VIDEOS.items())[2:] if "last" in sys.argv else VIDEOS.items():
            tmp = tempfile.mkdtemp(); peak.clear(); woke.clear(); n = len(lines)
            e = subprocess.Popen(["C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "--headless=new", "--no-first-run", "--autoplay-policy=no-user-gesture-required", f"--user-data-dir={tmp}", f"https://www.youtube.com/watch?v={vid}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(secs); import psutil
            for c in [*psutil.Process(e.pid).children(recursive=True), e]:
                try: c.kill()
                except psutil.Error: pass
            loud = sum(x > config.MIN_LOUDNESS for x in peak) / max(1, len(peak))
            print(f"{name}: listened {len(peak) * .02:.0f} s, sound in {loud:.0%} of it, triggers {len(woke)}, acted on {sum('Heard:' in l for l in lines[n:])}", flush=True); time.sleep(1); shutil.rmtree(tmp, ignore_errors=True)
    else:
        p = voice.PiperProcess("john"); say = ["Friday, open calculator.", "Friday.", "See you on Friday.", "Friday, shut down.", "Friday, confirm."]; clips = {t: p.speak(t) for t in say + ["Open notepad."]}; rate = p.rate; p.close(); play = lambda t: voice.play(clips[t], rate, threading.Event())
        bot.listener.load(); bot.wake.start(); time.sleep(1.5)
        for t in say:
            print(f"\nPLAYING {t!r}", flush=True); play(t)
            if t == "Friday.": time.sleep(5); print("PLAYING 'Open notepad.'"); play("Open notepad.")
            time.sleep(7); end = time.monotonic() + 25
            while (s.busy or bot.speaker.speaking) and time.monotonic() < end: time.sleep(0.1)
            if t == "Friday, shut down.": waiting = s._pending; print("   asking:", waiting and waiting.title)
        print("\nopened:", opened, "| triggers:", len(woke), "| shutdown approved by speech:", bot.power.status() is not None); print("free with hearing + wake:", llm.free_ram_mb(), "MB")
finally:
    s.close(); actions.set_volume(vol); shutil.rmtree(config.SETTINGS_FILE.parent, ignore_errors=True)
