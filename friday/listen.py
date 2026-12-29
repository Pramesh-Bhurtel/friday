"""Hearing: one push-to-talk recording at a time, turned into text on this PC.

The microphone is open only during record(). Sound stays in memory and is
dropped as soon as it has been turned into text.
"""
import array
import json
import math
import queue
import re
import struct
import threading
import time
import winreg
from contextlib import contextmanager
from collections import deque
from dataclasses import dataclass

from . import actions, config, llm
from .helper import HelperProcess
from .rules import parse
from .safety import Refused

RATE = 16000
BLOCK = 320                                    # 20 ms
_CONSENT = (r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager"
            r"\ConsentStore\microphone")
FIX = ("Open Settings, Privacy & security, Microphone, and turn on "
       "microphone access and \"Let desktop apps access your microphone\". "
       "Or type: mic settings")


def _value(root, key, name):
    try:
        with winreg.OpenKey(root, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def blocked_by_windows() -> str | None:
    """Why Windows won't let us use the microphone, or None if it's allowed."""
    if _value(winreg.HKEY_LOCAL_MACHINE,
              r"SOFTWARE\Policies\Microsoft\Windows\AppPrivacy",
              "LetAppsAccessMicrophone") == 2:
        return "A policy on this PC blocks the microphone for all apps."
    for root, key, what in [
            (winreg.HKEY_LOCAL_MACHINE, _CONSENT, "for this whole PC"),
            (winreg.HKEY_CURRENT_USER, _CONSENT, "for your account"),
            (winreg.HKEY_CURRENT_USER, _CONSENT + r"\NonPackaged", "for desktop apps")]:
        if _value(root, key, "Value") == "Deny":
            return f"Windows is blocking the microphone {what}. {FIX}"
    return None


@dataclass
class Heard:
    text: str
    sure: bool
    after: "Heard | None" = None     # only what came after "Friday" (for the wake word)


NAME = r"(?:friday|fryday|fri day|fridy)"


def tidy(text: str) -> str:
    """Turn dictated text into the way you'd type it."""
    text = re.sub(rf"^\W*(?:hey |okay |ok )?{NAME}\b[\s,.!:?]*",
                  "", text.strip(), flags=re.I)
    text = re.sub(r"\s+dot\s+(txt|pdf|docx?|xlsx?|pptx?|png|jpe?g|mp[34]|zip|csv|com|org|net)\b",
                  r".\1", text, flags=re.I)
    return text.rstrip(" .!?,")


def is_known_command(text: str) -> bool:
    """A complete command with nothing left open to mishearing, such as
    "volume up" or "open calculator" - but not "find ..." or "delete ..."."""
    found = parse(tidy(text))
    if not found:
        return False
    action, args = found
    if action == "open":
        name = args["name"].lower()
        try:
            return name in actions.SITES or bool(
                actions.match_app(name, actions.installed_apps(), exact_only=True))
        except Refused:
            return False
    return not args or action in ("set_volume", "change_volume", "use_voice", "use_mic")


def judge(r: dict) -> Heard:
    """Decide whether the speech model is sure enough to act on."""
    text = r["text"].strip()
    if not re.search(r"\w", text):
        return Heard("", False)
    known = is_known_command(text)
    word_min = config.KNOWN_WORD_UNSURE if known else config.WORD_UNSURE
    least = config.KNOWN_MIN_LOGPROB if known else config.MIN_LOGPROB
    if config.LEAKY_HINT.lower() in text.lower():
        least = config.LEAKY_MIN_LOGPROB
    # Its own name is a rare word, so a low score there means nothing.
    after = None
    for i, (w, _) in enumerate(r["words"][:5]):
        if re.fullmatch(rf"\W*{NAME}\W*", w, re.I):
            rest = r["words"][i + 1:]
            if rest:
                after = judge({**r, "text": " ".join(w for w, _ in rest), "words": rest})
            break
    words = [p for w, p in r["words"] if not re.fullmatch(rf"\W*{NAME}\W*", w, re.I)]
    return Heard(text, r["logprob"] >= least
                 and r["no_speech"] <= config.MAX_NO_SPEECH
                 and r["repeat"] <= 2.4                 # not stuck in a loop
                 and all(p >= word_min for p in words), after)


class WhisperProcess(HelperProcess):
    label = "Speech recognition"

    def __init__(self):
        super().__init__("friday.whisper_worker", str(config.WHISPER_DIR),
                         str(config.CUDA_DIR), config.HEARING_HINTS)
        try:
            self.next(60)
            self.trim()
        except Exception:
            self.close()
            raise

    def transcribe(self, pcm: bytes) -> dict:
        self.send(struct.pack("<I", len(pcm)) + pcm)
        answer = json.loads(self.next(30))
        self.trim()
        return answer


# ---------- microphones ----------
_DEVICES = threading.RLock()
_open_streams: list = []


def microphones() -> tuple[list[dict], str | None]:
    """All connected microphones, and the name of Windows' default one."""
    with _DEVICES:
        return _microphones()


def _microphones():
    import sounddevice as sd
    if not _open_streams:         # a reset would cut off a microphone in use
        sd._terminate()           # look again: one may have been plugged in
        sd._initialize()
    api = next((a for a in sd.query_hostapis() if "WASAPI" in a["name"]), None)
    if api is None:
        return [], None
    found = [{"index": i, "name": sd.query_devices(i)["name"]}
             for i in api["devices"] if sd.query_devices(i)["max_input_channels"] > 0]
    default = next((m["name"] for m in found
                    if m["index"] == api["default_input_device"]), None)
    return found, default


def is_loopback(name: str) -> bool:
    """These record what the PC plays, not what you say."""
    return bool(re.search(r"stereo mix|what u hear|loopback", name, re.I))


def loudness(block: bytes) -> float:
    a = array.array("h", block)
    return math.sqrt(sum(x * x for x in a) / len(a)) if a else 0.0


class EndDetector:
    """Notices when you start and stop talking, by loudness over the room."""

    def __init__(self):
        self.recent = deque(maxlen=100)           # the last 2 seconds
        self.voiced, self.quiet, self.started = 0, 0, False

    def feed(self, level: float) -> bool:
        """Returns True once you have finished speaking."""
        if level > 0:                    # the mic can send zeros as it opens
            self.recent.append(level)
        room = min(self.recent, default=0)      # gaps between words show it
        talking = level > max(room * 2.5, config.MIN_LOUDNESS)
        if talking:
            self.voiced += 1
            self.quiet = 0
            self.started = self.started or self.voiced >= 6      # 0.12 s
        else:
            self.quiet += 1
            if not self.started and self.quiet > 10:
                self.voiced = 0
        return self.started and self.quiet * 0.02 >= config.END_SILENCE


class Listener:
    def __init__(self, idle_seconds=config.IDLE_SECONDS, engine=WhisperProcess):
        self._make, self.idle_seconds = engine, idle_seconds
        self.on_note = lambda text: None
        self.on_level = lambda level: None
        self.on_mic = lambda is_open: None       # called whenever the mic opens or closes
        self._engine = self._timer = None
        self._lock = threading.RLock()

    # ----- choosing the microphone -----
    def pick(self) -> tuple[dict, str | None]:
        """The microphone to use, plus a note if it isn't the chosen one."""
        found, default = microphones()
        if not found:
            raise Refused("I can't find a microphone. Plug one in, or check that it is "
                          "turned on in Settings, System, Sound.")
        chosen = config.load_settings().get("microphone")
        for m in found:
            if m["name"] == chosen:
                return m, None
        note = f"{chosen} isn't connected, so I'm using another microphone." if chosen else None
        real = [m for m in found if not is_loopback(m["name"])]
        if not real:
            raise Refused("I can only find Stereo Mix, which records the PC's own sound. "
                          "Connect or turn on a real microphone.")
        return next((m for m in real if m["name"] == default), real[0]), note

    # ----- recording -----
    @contextmanager
    def microphone(self):
        """The only place that opens the microphone. Gives (name, blocks)."""
        import sounddevice as sd
        why = blocked_by_windows()
        if why:
            raise Refused(why)
        with _DEVICES:                       # looking for devices resets the sound system
            mic, note = self.pick()
            if note:
                self.on_note(note)
            blocks: queue.Queue = queue.Queue()
            try:
                stream = sd.RawInputStream(
                    samplerate=RATE, channels=1, dtype="int16", blocksize=BLOCK,
                    device=mic["index"],
                    extra_settings=sd.WasapiSettings(auto_convert=True),
                    callback=lambda data, *_: blocks.put(bytes(data)))
                try:
                    stream.start()
                except sd.PortAudioError:      # Windows is sometimes briefly busy
                    time.sleep(0.3)
                    stream.start()
            except sd.PortAudioError as e:
                raise Refused(
                    f"I couldn't open {mic['name']}. Another app may be using it, "
                    f"or Windows is blocking it. {FIX} ({e.args[0]})") from None
            _open_streams.append(stream)
        self.on_mic(True)
        try:
            yield mic["name"], blocks
        except queue.Empty:
            raise Refused(f"{mic['name']} isn't sending any sound. Try another one: "
                          "type mics to see the list.") from None
        finally:
            with _DEVICES:
                _open_streams.remove(stream)
                stream.close()
            self.on_mic(False)

    def record(self, finished=lambda: False, lead=None) -> bytes:
        """Record until you stop talking, finished() is true, or time runs out.
        lead: the wake word listener's open microphone and the sound it already has."""
        sound, ear, count = bytearray(), EndDetector(), 0
        try:
            with lead or self.microphone() as (name, blocks):
                early = lead.sound() if lead else b""
                for i in range(0, len(early), BLOCK * 2):
                    ear.feed(loudness(early[i:i + BLOCK * 2]))
                sound += early
                start = time.monotonic()
                while True:
                    block = blocks.get(timeout=3)
                    sound += block
                    waited = time.monotonic() - start
                    loud = loudness(block)
                    count += 1
                    if count % 4 == 0:          # 12 times a second is plenty
                        self.on_level(loud)
                    if ear.feed(loud) or finished() \
                            or waited > config.MAX_RECORD_SECONDS \
                            or (not ear.started and waited > config.WAIT_FOR_SPEECH):
                        break
        finally:
            self.on_level(0)
        if not any(sound):
            raise Refused(f"{name} is sending pure silence. It is probably muted "
                          f"by a key or switch, or blocked by Windows. {FIX}")
        return bytes(sound) if ear.started else b""

    # ----- understanding -----
    @property
    def loaded(self) -> bool:
        return self._engine is not None

    def check_memory(self):
        if self.loaded:
            return
        ram, gpu = llm.free_ram_mb(), llm.free_gpu_mb()
        if ram < config.MIN_FREE_RAM_LISTEN_MB:
            raise Refused(f"Memory is too low to load speech recognition: {ram} MB is free "
                          f"and I want {config.MIN_FREE_RAM_LISTEN_MB} MB. Close some apps, "
                          "or type unload everything. You can still type to me.")
        if gpu < config.MIN_FREE_GPU_LISTEN_MB:
            raise Refused(f"Graphics memory is too low for speech recognition: {gpu} MB is "
                          f"free and I need {config.MIN_FREE_GPU_LISTEN_MB} MB. "
                          "You can still type to me.")

    def load(self):
        with self._lock:
            self._cancel_timer()
            if self._engine is None:
                self.check_memory()
                try:
                    self._engine = self._make()
                except Exception as e:
                    raise Refused(f"Speech recognition could not start: {e}. "
                                  "You can still type to me.") from e
            self._start_timer()

    def transcribe(self, pcm: bytes) -> Heard:
        with self._lock:
            self.load()
            self._cancel_timer()
            try:
                return judge(self._engine.transcribe(pcm))
            except Exception as e:
                self.unload()
                raise Refused(f"Speech recognition stopped working: {e}. "
                              "Please try again.") from e
            finally:
                if self._engine:
                    self._start_timer()

    def _cancel_timer(self):
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def _start_timer(self):
        def idle():
            with self._lock:
                if self._timer is t:
                    self.unload()
        self._cancel_timer()
        t = threading.Timer(self.idle_seconds, idle)
        t.daemon = True
        self._timer = t
        t.start()

    def unload(self):
        with self._lock:
            self._cancel_timer()
            e, self._engine = self._engine, None
            if e:
                e.close()
