"""Live check: plays real sound. Needs about 1.3 GB free RAM for the AI part.
   .venv/Scripts/python.exe tests/live_voice_check.py"""
import sys, time, wave
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import comtypes
from comtypes import CLSCTX_ALL
from pycaw.api.endpointvolume import IAudioMeterInformation
from pycaw.pycaw import AudioUtilities
from ultron import actions, config, llm, voice
from ultron.assistant import Assistant

meter = AudioUtilities.GetSpeakers()._dev.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None).QueryInterface(IAudioMeterInformation)
def loudest(seconds):
    end, top = time.monotonic() + seconds, 0.0
    while time.monotonic() < end: top = max(top, meter.GetPeakValue()); time.sleep(0.01)
    return top

config.SETTINGS_FILE = config.PROJECT / ".cache" / "check-settings.json"
out = config.PROJECT / ".cache" / "voice-check"; out.mkdir(parents=True, exist_ok=True)
for i, name in enumerate(config.VOICES, 1):
    p = voice.PiperProcess(name)
    pcm = b"".join(p.speak(s) + b"\0\0" * (p.rate // 3) for s in ["Good evening.", "I am Friday, and all systems are ready.", "Tell me what you need, and I will take care of it."])
    with wave.open(str(out / f"{i}-{name}.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(p.rate); w.writeframes(pcm)
    p.close(); print("sample", i, name, f"{len(pcm)/2/p.rate:.1f}s")

bot = Assistant(); sp = bot.speaker; problems = []; sp.on_problem = problems.append
vol = actions.get_volume()
print("quiet before:", round(loudest(0.5), 4))
t = time.monotonic(); sp.say("This is a long test sentence, which you should hear being cut off in the middle, well before I ever reach the final word.")
while meter.GetPeakValue() < 0.001 and time.monotonic() - t < 15: time.sleep(0.01)
print(f"first sound after {time.monotonic()-t:.1f}s, level {loudest(1.5):.3f}")
t = time.monotonic(); sp.stop(); took = time.monotonic() - t
while meter.GetPeakValue() > 0.001 and time.monotonic() - t < 5: time.sleep(0.005)
print(f"stop() took {took*1000:.0f} ms, speakers silent after {(time.monotonic()-t)*1000:.0f} ms"); assert loudest(1) < 0.01
t = time.monotonic(); sp.say("Quick reply."); 
while meter.GetPeakValue() < 0.001 and time.monotonic() - t < 15: time.sleep(0.01)
print(f"with voice loaded, sound after {time.monotonic()-t:.1f}s"); sp.wait()
sp._piper._proc.kill(); time.sleep(0.3); sp.say("Piper has failed, so this is the Windows voice."); print("fallback level", round(loudest(4), 3)); sp.wait(); print(problems); assert problems and not sp.loaded
sp.mute(); sp.say("You must not hear this."); print("muted level", round(loudest(1), 4)); sp.unmute()
assert actions.get_volume() == vol; print("PC volume unchanged:", vol)
r = bot.hear("shut down"); bot.speak(r); sp.wait(); bot.gate.cancel(); print("said:", voice.speakable(r.say))
print("\nVOICE ONLY:", bot._memory()); print("RAM free:", llm.free_ram_mb())
r = bot.hear("why is the sky blue"); print("AI:", r.text); bot.speak(r); print("BOTH, speaking:", bot._memory()); sp.wait(); print("BOTH, idle:", bot._memory(), llm.free_ram_mb(), "MB")
bot.close(); print("CLOSED:", bot._memory(), llm.free_ram_mb(), "MB"); config.SETTINGS_FILE.unlink(missing_ok=True)
