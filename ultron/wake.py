"""The optional wake word. Off every time Friday starts.

Hearing "Friday" only does what the Talk button does: it starts listening.
It has no access to requests or approvals.
"""
import queue
import re
import struct
import threading
import time
from collections import deque

from . import config, listen, llm
from .helper import HelperProcess
from .safety import Refused

KEEP_SECONDS = 1.6           # enough to hold the word itself, for the double-check


def said_name(text: str) -> bool:
    """Second check, on what the speech recogniser understood: was I spoken to?

    The name must come first ("Friday, ..." or "Hey Friday ..."), not inside a
    sentence such as "see you on Friday", and not begin one about the weekday.
    """
    m = re.match(rf"\W*(?:(?:hey|hi|hello|okay|ok)\b\W*)?{listen.NAME}\b(?!['’]\w)(?P<mark>[,.!?:;]*)\s*"
                 r"(?P<next>[a-z']*)", text.lower())
    if not m:
        return False
    return bool(m["mark"]) or m["next"] not in config.WEEKDAY_WORDS


class WakeProcess(HelperProcess):
    label = "The wake word listener"

    def __init__(self):
        super().__init__("ultron.wake_worker", str(config.WAKE_DIR))
        try:
            self.next(30)
            self.trim()
        except Exception:
            self.close()
            raise

    def feed(self, pcm: bytes):
        self.send(struct.pack("<I", len(pcm)) + pcm)

    def forget(self):
        self.send(struct.pack("<I", 0))
        while not self._frames.empty():
            if self._frames.get() is None:
                raise OSError(f"{self.label} stopped")

    def heard(self) -> bool:
        try:
            data = self._frames.get_nowait()
        except queue.Empty:
            return False
        if data is None:
            raise OSError(f"{self.label} stopped")
        return data == b"wake"


class WakeWord:
    def __init__(self, listener: "listen.Listener", engine=WakeProcess):
        self.listener, self._make = listener, engine
        self.paused = lambda: False         # True while speaking or busy
        self.on_wake = lambda lead: None    # lead: a Lead, see below
        self.on_change = lambda: None
        self.on_problem = lambda text: None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def on(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    def start(self):
        with self._lock:
            if self.on:
                return
            why = listen.blocked_by_windows()
            if why:
                raise Refused(why)
            if llm.free_ram_mb() < config.MIN_FREE_RAM_WAKE_MB:
                raise Refused("Memory is too low for the wake word listener. "
                              "Close some apps and try again.")
            self.listener.pick()            # a clear message if there is no microphone
            try:
                engine = self._make()
            except Exception as e:
                raise Refused(f"The wake word listener could not start: {e}") from e
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run, args=(engine, self._stop),
                                            daemon=True)
            self._thread.start()
        self.on_change()

    def stop(self):
        with self._lock:
            t = self._thread
            self._stop.set()
            if t and t is not threading.current_thread():
                t.join(5)
            self._thread = None
        self.on_change()

    def _run(self, engine, stop):
        try:
            while not stop.is_set():
                if self.paused():
                    stop.wait(0.1)          # the microphone is closed meanwhile
                    continue
                engine.forget()
                self._wait_for_word(engine, stop)
        except Exception as e:
            if not stop.is_set():
                stop.set()
                self.on_problem(f"The wake word has turned itself off: {e}")
        finally:
            engine.close()
            self.on_change()

    def _wait_for_word(self, engine, stop):
        recent: deque = deque(maxlen=int(KEEP_SECONDS / 0.02))
        batch = bytearray()
        with self.listener.microphone() as (name, blocks):
            while not stop.is_set() and not self.paused():
                block = blocks.get(timeout=3)
                recent.append(block)
                batch += block
                if len(batch) >= 3200:              # 0.1 s
                    engine.feed(bytes(batch))
                    batch.clear()
                if engine.heard():
                    # The recording carries on with this same open microphone,
                    # so "Friday, open calculator" works in one breath.
                    lead = Lead(name, blocks, recent)

                    def tell():
                        try:
                            self.on_wake(lead)
                        finally:
                            lead.done.set()        # also when Friday was busy
                    threading.Thread(target=tell, daemon=True).start()
                    while not lead.done.wait(0.05) and not stop.is_set():
                        pass
                    return


class Lead:
    """The open microphone, handed over once. Closes when the recording ends."""

    def __init__(self, name, blocks, recent):
        self._mic, self._recent = (name, blocks), recent
        self.done = threading.Event()

    def __enter__(self):
        return self._mic

    def __exit__(self, *exc):
        self.done.set()

    def sound(self) -> bytes:
        early = b"".join(self._recent)
        self._recent = ()
        return early
