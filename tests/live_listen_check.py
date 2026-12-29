"""Speech recognition with computer-made speech and added noise (no microphone).
   .venv/Scripts/python.exe tests/live_listen_check.py"""
import re, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import numpy as np
from friday import config, listen, llm, voice
SAY = ["Open calculator.", "Volume thirty.", "Shut down.", "Delete junk dot txt.", "Why is the sky blue?", "Find my budget.",
       "Friday, open YouTube.", "Mute.", "What is the weather in Kathmandu?", "Cancel."]
norm = lambda t: re.sub(r"\W", "", listen.tidy(t).lower().replace("thirty", "30"))
print("free RAM", llm.free_ram_mb()); t = time.time(); w = listen.WhisperProcess(); print(f"loaded in {time.time()-t:.1f}s, free RAM {llm.free_ram_mb()}, GPU free {llm.free_gpu_mb()}")
clips = []
HELD_OUT = ["Turn the volume down.", "Restart the computer.", "Open notepad.", "How many planets are there?", "Unmute.",
            "Friday, tell me a joke.", "Look for my passport.", "Stop talking.", "Open settings.", "Who invented the telephone?"]
UNSEEN = ["Turn up the volume.", "Launch Paint.", "Show me my photos folder.", "Unmute your voice.", "What is the capital of Japan?",
          "Go to Wikipedia.", "Reboot the laptop.", "Search the web for pasta recipes.", "Be quiet.", "It is too loud in here."]
if "unseen" in sys.argv: HELD_OUT = UNSEEN; sys.argv.append("new")
new = "new" in sys.argv          # "new" = a voice and sentences not used for tuning
for v in ["john"] if new else ["cori", "norman"]:
    p = voice.PiperProcess(v)
    for s in HELD_OUT if new else SAY:
        a = np.frombuffer(p.speak(s), np.int16).astype(float); n = int(len(a) * 16000 / p.rate)
        clips.append((v, s, np.concatenate([np.zeros(6000), np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a) * 0.3, np.zeros(12000)])))
    p.close()
rng = np.random.default_rng(1); rows = []; times = []
for snr in [None, 15, 5, 0, -5]:
    good = asked = bad = 0
    for v, s, a in clips:
        x = a if snr is None else a + rng.normal(0, np.sqrt((a[a != 0] ** 2).mean() / 10 ** (snr / 10)), len(a))
        t = time.time(); r = w.transcribe(np.clip(x, -32768, 32767).astype(np.int16).tobytes()); times.append(time.time() - t)
        h = listen.judge(r); right = norm(h.text) == norm(s)
        good += h.sure and right; asked += not h.sure; bad += h.sure and not right
        if h.sure != right: print("   ", snr, v, repr(s), "->", repr(h.text), "sure" if h.sure else "unsure", round(r["logprob"], 2), round(r["no_speech"], 2), r["words"])
    print(f"noise {'none' if snr is None else str(snr)+' dB'}: right {good}, asked again {asked}, WRONG {bad} of {len(clips)}")
for name, x in [("silence", np.zeros(48000)), ("hiss", rng.normal(0, 500, 48000)), ("hum", 1500 * np.sin(np.arange(48000) * 0.05)), ("babble", sum(c[2][:14000] for c in clips[:8]))]:
    r = w.transcribe(np.clip(x, -32768, 32767).astype(np.int16).tobytes()); print(name, listen.judge(r), round(r["logprob"], 2))
print(f"average {np.mean(times):.2f}s"); w.close(); time.sleep(1); print("closed, free RAM", llm.free_ram_mb())
