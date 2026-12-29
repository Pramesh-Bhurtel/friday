"""One conversation, shared by the typing window and the web page.

Typed, clicked and spoken input arrive through separate doors. Only typed()
and clicked() can approve a risky action. spoken() has no way to do it.
"""
import re
import threading
import time
from collections import deque

from . import config
from .assistant import Assistant, Reply
from .listen import tidy
from .safety import Pending, Refused
from .wake import said_name

MIN_LOOK_SECONDS = 0.8       # a click sooner than this can't be a decision


class Session:
    def __init__(self, bot: Assistant, show=print):
        self.bot, self.show = bot, show
        self.on_change = lambda: None              # the page listens here
        self.on_level = lambda level: None
        self._turn = threading.Lock()              # one request at a time
        self._state = threading.RLock()            # guards the fields below
        self._pending: Pending | None = None
        self._asked = 0.0
        self._timer: threading.Timer | None = None
        self._phase, self._detail, self._error = "idle", "", ""
        self._finish = threading.Event()
        self.log: deque = deque(maxlen=100)        # in memory only
        self._count = 0
        bot.listener.on_note = lambda text: self._note(f"({text})")
        bot.listener.on_level = lambda level: self.on_level(level)
        bot.on_thinking = self._thinking
        self._aloud = False
        self._mics = 0                             # how many streams are open now
        self.on_mic = lambda is_open: None
        bot.listener.on_mic = self._mic
        bot.wake.paused = lambda: self.busy or bot.speaker.speaking
        bot.wake.on_wake = self.woken
        bot.wake.on_change = lambda: self.on_change()
        bot.wake.on_problem = lambda text: self._note(f"({text})")
        bot.speaker.on_speaking = self._speaking

    # ----- the two doors that can approve -----
    def typed(self, text: str, shown_id: str | None = None):
        """shown_id: the request the page was showing, so a typed confirm can
        never approve a different one that has just appeared."""
        with self._turn:
            self.bot.speaker.stop()
            text = text.strip()
            self._write("you", text)
            if text.lower() == "confirm":
                self._approve(shown_id)
            else:
                self._forget()
                self._act(text)

    def clicked(self, request_id: str):
        with self._turn:
            with self._state:
                p = self._pending
                if p and p.id == request_id and time.monotonic() - self._asked < MIN_LOOK_SECONDS:
                    return                         # it appeared under the mouse
            self.bot.speaker.stop()
            self._write("you", "Clicked Confirm")
            self._approve(request_id)

    def _approve(self, request_id: str | None):
        with self._state:
            p = self._pending
            if p is None or (request_id is not None and p.id != request_id):
                p = None
            else:
                self._forget()
        if p is None:
            return self._answer(Reply("There is nothing to confirm."), keep=True)
        self._set("thinking", "Doing it now.")
        self._answer(self.bot.confirm(p.id))

    # ----- speech -----
    def spoken(self, text: str):
        text = tidy(text)
        if not text:
            return self._answer(Reply("Yes?"), keep=True)
        refuses = re.search(r"\b(?:no|not|don'?t|cancel|stop|never)\b", text, re.I)
        if self._pending and not refuses and re.search(
                r"\b(?:(?:con|in)firm\w*|approved?|yes|yeah|yep|go ahead|do it)\b", text, re.I):
            return self._answer(Reply(
                "I can't take approval by voice. Please type confirm, or click it on the page."),
                keep=True)
        if self._pending and refuses and re.search(r"\bconfirm|^(?:no|cancel|stop)\b", text, re.I):
            text = "cancel"
        self._forget()
        self._act(text)

    def talk(self, finished=lambda: False):
        """Push to talk: record once, show what was heard, then act."""
        with self._turn:
            try:
                self._talk(finished)
            finally:
                if self._phase != "idle":
                    self._set("idle")

    def woken(self, lead):
        """The wake word was heard. Does what the Talk button does, no more."""
        if not self._turn.acquire(blocking=False):
            return
        try:
            self._talk(lambda: False, lead)
        finally:
            if self._phase != "idle":
                self._set("idle")
            self._turn.release()

    def hotkey(self):
        """Ctrl+Alt+U: the same as pressing Talk."""
        if self._phase == "listening":
            self.finish_listening()
        elif self.bot.speaker.speaking:
            self.hush()
        elif not self.busy:
            self.talk()

    def _talk(self, finished, lead=None):
        bot = self.bot
        if bot.speaker.speaking:
            bot.speaker.stop()             # Enter while speaking only silences
            return
        self._error = ""
        self._finish.clear()
        try:
            bot.make_room(config.MIN_FREE_RAM_LISTEN_MB, listening=True)
            bot.listener.check_memory()
            loader = threading.Thread(target=self._preload, daemon=True)
            bot.speaker.hold = True        # Friday can't speak while recording
            try:
                loader.start()             # load while you talk, to save time
                if not lead:               # react to the wake word only once it's confirmed
                    self.show("(Listening... speak now. Press Enter when you're done.)")
                    self._set("listening")
                sound = bot.listener.record(
                    lambda: self._finish.is_set() or finished(), **({"lead": lead} if lead else {}))
            finally:
                bot.speaker.hold = False
            if not lead:
                self._set("thinking", "Working out what you said.")
            if not sound and lead:
                return                     # a false trigger: say nothing
            if not sound:
                return self._answer(Reply("I didn't hear anything. Press Enter to try again.",
                                          say="I didn't hear anything."), keep=True)
            if not lead:
                self.show("(Working out what you said...)")
            heard = bot.listener.transcribe(sound)
            del sound
        except Refused as e:
            return self._answer(Reply(str(e), error=True), keep=True)
        except Exception as e:
            return self._answer(Reply(f"Listening didn't work: {e}", error=True), keep=True)
        if lead:
            # Double-check: act only if the recogniser heard the name as well.
            if not said_name(heard.text):
                return                     # something else sounded like it: stay silent
            rest = tidy(heard.text)
            if not re.search(r"\w", rest) or said_name(rest) and len(rest.split()) == 1:
                self._answer(Reply("Yes?"), keep=True)     # only the name: ask, then listen
                bot.speaker.wait(5)
                return self._talk(finished)
            heard = heard.after or heard           # what was asked, without the name
        if not heard.text:
            return self._answer(Reply("I couldn't make out any words. Please say it again."),
                                keep=True)
        if not heard.sure:
            self._write("you", f"{heard.text} (not sure)")
            self.show(f'Heard (not sure): "{heard.text}"')
            self._answer(Reply("I'm not sure I heard that right. Please say it again."),
                         keep=True)
            if lead:                       # no need to repeat the wake word
                bot.speaker.wait(8)
                self._talk(finished)
            return
        self._write("you", heard.text)
        self.show(f'Heard: "{heard.text}"')
        self.spoken(heard.text)

    def _preload(self):
        try:
            self.bot.listener.load()
        except Refused:
            pass                           # transcribe() reports the problem

    # ----- buttons that are always safe, even while busy -----
    def finish_listening(self):
        self._finish.set()

    def hush(self):
        self.bot.speaker.stop()

    def cancel(self):
        """Drops a waiting request and stops a shutdown countdown."""
        self.bot.speaker.stop()
        waiting = self._forget()
        dropped, stopped = self.bot.gate.cancel(), self.bot.power.cancel()
        if waiting or dropped or stopped:
            self._write("friday", "Cancelled.")
            self.show("Friday: Cancelled.")
        self.on_change()

    def back_to_practice(self):
        """Always works, even while busy. Drops anything waiting."""
        self.cancel()
        text = self.bot._practice_mode()
        self.show("Friday: " + text)
        self._write("friday", text)

    def set_voice_muted(self, muted: bool):
        (self.bot.speaker.mute if muted else self.bot.speaker.unmute)()
        self.on_change()

    @property
    def busy(self) -> bool:
        return self._turn.locked()

    # ----- answering -----
    def _act(self, text: str):
        self._error = ""
        self._set("thinking")
        self._answer(self.bot.hear(text))

    def _forget(self) -> Pending | None:
        with self._state:
            p, self._pending = self._pending, None
            if self._timer:
                self._timer.cancel()
                self._timer = None
        return p

    def _answer(self, reply: Reply, keep=False):
        """keep=True leaves a request that is waiting for approval alone."""
        self.show("Friday: " + reply.text)
        self._write("friday", reply.text)
        p = reply.pending
        with self._state:
            if not keep:
                self._pending, self._asked = p, time.monotonic()
            self._error = reply.text if reply.error else ""
        if p:
            self.show("        Type confirm to go ahead. Anything else cancels. Your "
                      f"{config.CONFIRM_SECONDS} seconds start when I finish speaking.")
        self._phase, self._detail = "idle", ""
        self.bot.speak(reply, done=(lambda: self._start_clock(p)) if p else None)
        self.on_change()

    def _start_clock(self, p: Pending):
        def expire():
            if self.bot.gate.cancel(p.id):
                with self._state:
                    if self._pending and self._pending.id == p.id:
                        self._pending = None
                self._note("\nFriday: No answer, so I cancelled it.",
                           "No answer, so I cancelled it.")
        with self._state:
            if not self._pending or self._pending.id != p.id \
                    or not self.bot.gate.start_clock(p.id):
                return                     # already answered or replaced
            t = threading.Timer(config.CONFIRM_SECONDS, expire)
            t.daemon = True
            self._timer = t
            t.start()
        self.on_change()

    # ----- what the page shows -----
    def _write(self, who: str, text: str):
        self._count += 1
        self.log.append({"n": self._count, "who": who, "text": text[:4000]})
        self.on_change()

    def _note(self, text: str, line: str | None = None):
        self.show(text)
        self._write("friday", line or text.strip("()"))

    def _speaking(self, active: bool):
        self._aloud = active
        self.on_change()

    def _mic(self, is_open: bool):
        with self._state:
            self._mics += 1 if is_open else -1
            now = self._mics > 0
        self.on_mic(now)
        self.on_change()

    def set_wake(self, on: bool):
        self.typed("wake word on" if on else "wake word off")

    def _set(self, phase: str, detail=""):
        self._phase, self._detail = phase, detail
        self.on_change()

    def _thinking(self, loading: bool):
        self.show("(loading the AI model, about 15 seconds...)" if loading else "(thinking...)")
        self._set("thinking", "Loading the AI model, about 15 seconds." if loading else "")

    def snapshot(self) -> dict:
        with self._state:
            p, waiting = self._pending, None
            if p:
                left = self.bot.gate.time_left(p.id)
                waiting = {"id": p.id, "title": p.title, "exact": p.exact,
                           "button": p.button, "left": left}
            speaking = self._aloud
            state = (self._phase if self._phase != "idle" else "confirm" if p
                     else "error" if self._error else "speaking" if speaking else "idle")
            return {"state": state, "detail": self._error if state == "error" else self._detail,
                    "speaking": speaking, "practice": self.bot.practice,
                    "muted": self.bot.speaker.muted,
                    "wake": self.bot.wake.on, "mic": self._mics > 0, "waiting": waiting,
                    "limit": config.CONFIRM_SECONDS, "power": self.bot.power.status()}

    def close(self):
        self._forget()
        self.bot.close()
