"""Friday's spoken voice: Piper first, the built-in Windows voice as backup.

Speaking happens in the background. stop() silences it at once, and muting
the voice never touches the PC volume.
"""
import ctypes
import io
import json
import re
import struct
import threading
import wave

from . import config, llm
from .helper import HelperProcess

MAX_SENTENCES, MAX_CHARS = 2, 260
_FOLDERS = re.compile(r"[A-Za-z]:[\\/](?:[^\\/\n\"]+[\\/])*")


def speakable(text: str) -> str:
    """The short version to say aloud; the screen always has the full text."""
    text = text.strip().split("\n")[0]
    text = _FOLDERS.sub("", text)                   # say names, not whole paths
    text = re.sub(r"https?://\S+", "the link", text)
    text = re.sub(r"[*_#`\[\]<>|]", " ", text)
    text = re.sub(r"\s+", " ", text).strip().rstrip(":")
    parts = re.split(r"(?<=[.!?])\s+", text)[:MAX_SENTENCES]
    short = " ".join(parts)
    if len(short) > MAX_CHARS:
        short = short[:MAX_CHARS].rsplit(" ", 1)[0] + "."
    return short


class PiperProcess(HelperProcess):
    """One loaded Piper voice in a helper process."""
    label = "Piper"

    def __init__(self, name: str):
        v = config.VOICES[name]
        model = config.PIPER_DIR / v["file"]
        if not model.is_file():
            raise OSError(f"voice file missing: {model.name}")
        if llm.free_ram_mb() < config.MIN_FREE_RAM_VOICE_MB:
            raise OSError("not enough free memory for Piper")
        # Playing slightly slower than recorded lowers the pitch; speaking
        # faster by the same amount keeps the pace calm but not sluggish.
        super().__init__("friday.piper_worker", str(model), str(v.get("pace", 1.05) * v["deepen"]))
        try:
            self.rate = round(struct.unpack("<I", self.next(20))[0] * v["deepen"])
        except Exception:
            self.close()
            raise

    def speak(self, sentence: str) -> bytes:
        self.send(json.dumps(sentence).encode() + b"\n")
        sound = b""
        while data := self.next(15):
            sound += data
        if not sound:
            raise OSError("Piper made no sound")
        self.trim()
        return sound


def play(pcm: bytes, rate: int, stop: threading.Event):
    """Play from memory on the current default speakers; stops within ~20 ms."""
    f = io.BytesIO()
    with wave.open(f, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(pcm)
    data = f.getvalue()                 # must stay alive while playing
    winmm = ctypes.windll.winmm
    if stop.is_set():
        return
    if not winmm.PlaySoundW(ctypes.c_char_p(data), None, 0x0004 | 0x0001 | 0x0002):
        raise OSError("Windows could not play the sound")   # MEMORY|ASYNC|NODEFAULT
    stop.wait(len(pcm) / 2 / rate + 0.1)
    winmm.PlaySoundW(None, None, 0)


def windows_speak(text: str, stop: threading.Event):
    """The backup voice that is built into Windows."""
    import comtypes
    import comtypes.client
    comtypes.CoInitialize()
    try:
        v = comtypes.client.CreateObject("SAPI.SpVoice", dynamic=True)
        for token in v.GetVoices("Gender=Female;Language=409"):
            v.Voice = token
            break
        v.Rate = -1
        v.Speak(text, 1 | 16)           # in the background, plain text only
        while not v.WaitUntilDone(20):
            if stop.is_set():
                v.Speak("", 1 | 2)      # drop everything still queued
                break
        del v
    finally:
        comtypes.CoUninitialize()


class Speaker:
    def __init__(self, idle_seconds=config.IDLE_SECONDS, piper=PiperProcess,
                 play=play, backup=windows_speak):
        self._make, self._play, self._backup = piper, play, backup
        self.idle_seconds = idle_seconds
        self.on_problem = lambda text: None
        self.on_speaking = lambda active: None     # for the visual page later
        self.hold = False                          # True while recording
        self._piper = self._timer = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()             # starting and stopping
        self._engine = threading.RLock()           # using Piper
        self.voice, self.muted = config.DEFAULT_VOICE, False
        self._read_settings()

    # ----- settings that survive a restart -----
    def _read_settings(self):
        s = config.load_settings()
        if s.get("voice") in config.VOICES:
            self.voice = s["voice"]
        self.muted = s.get("voice_muted") is True

    def _save(self):
        config.save_settings(voice=self.voice, voice_muted=self.muted)

    def mute(self):
        self.muted = True
        self._save()
        self.stop()
        self.unload()

    def unmute(self):
        self.muted = False
        self._save()

    def choose(self, name: str):
        self.voice = name
        self._save()
        self.stop()
        self.unload()

    # ----- speaking -----
    @property
    def loaded(self) -> bool:
        return self._piper is not None

    @property
    def speaking(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def say(self, text: str, done=None):
        """Start saying the short version of text, replacing current speech.
        done() is called once when it ends, however it ends."""
        with self._lock:
            self.stop()
            text = speakable(text)
            if self.muted or self.hold or not text:
                if done:
                    done()
                return
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run,
                                            args=(text, self._stop, done),
                                            daemon=True)
            self._thread.start()

    def stop(self) -> bool:
        """Silence. Returns True if something was being said."""
        with self._lock:
            t = self._thread
            was = self.speaking and not self._stop.is_set()
            self._stop.set()
            if t and t is not threading.current_thread():
                t.join(3)
            return was

    def wait(self, seconds=30):
        if self._thread:
            self._thread.join(seconds)

    def _run(self, text: str, stop: threading.Event, done):
        try:
            self._speak(text, stop)
        finally:
            if done:
                done()

    def _speak(self, text: str, stop: threading.Event):
        with self._engine:
            if stop.is_set():
                return
            self._cancel_timer()
            self.on_speaking(True)
            left = re.split(r"(?<=[.!?])\s+", text)
            try:
                try:
                    if self._piper is None:
                        self._piper = self._make(self.voice)
                    while left and not stop.is_set():
                        self._play(self._piper.speak(left[0]), self._piper.rate, stop)
                        left.pop(0)
                except Exception as e:
                    self._drop()
                    if not stop.is_set():
                        self.on_problem(f"Piper problem ({e}). Using the Windows voice.")
                        self._backup(" ".join(left), stop)
            except Exception as e:
                self.on_problem(f"I can't speak right now: {e}")
            finally:
                self.on_speaking(False)
                if self._piper:
                    self._start_timer()

    # ----- memory -----
    def _drop(self):
        p, self._piper = self._piper, None
        if p:
            p.close()

    def _cancel_timer(self):
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def _start_timer(self):
        def idle():
            with self._engine:
                if self._timer is t:
                    self.unload()
        t = threading.Timer(self.idle_seconds, idle)
        t.daemon = True
        self._timer = t
        t.start()

    def unload(self):
        with self._engine:
            self._cancel_timer()
            self._drop()
