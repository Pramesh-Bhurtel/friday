"""Turns an action name + arguments into a result, asking first if risky.

Every input (typing now, voice and AI later) goes through Assistant.do().
"""
import re
import time
from dataclasses import dataclass
from pathlib import Path

from . import actions, config, llm
from .brain import Brain
from .listen import Listener, blocked_by_windows, is_loopback, microphones
from .llm import Model
from .rules import parse
from .voice import Speaker
from .wake import WakeWord
from .safety import (Gate, Pending, Refused, check_command, check_deletable,
                     fingerprint, visible)


@dataclass
class Reply:
    text: str
    pending: Pending | None = None
    say: str | None = None     # what to speak; None = short version of text
    error: bool = False


def _size(n: float) -> str:
    for unit in ("bytes", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


class Assistant:
    def __init__(self, practice=True, gate=None, model=None, speaker=None,
                 listener=None, wake=None):
        """practice=True: delete, commands and power only pretend to run."""
        self.practice = practice
        self.gate = gate or Gate()
        self.power = actions.Power()
        shut_down = self.power._execute
        self.power._execute = lambda flag: None if self.practice else shut_down(flag)
        self.model = model or Model()
        self.brain = Brain(self.model)
        self.speaker = speaker or Speaker()
        self.listener = listener or Listener()
        self.wake = wake or WakeWord(self.listener)
        self.on_thinking = lambda loading: None   # lets the screen show progress
        self._handlers = {
            "open": lambda name: self._open(name),
            "open_app": actions.open_app,
            "open_website": actions.open_website,
            "web_search": actions.web_search,
            "search_files": self._search,
            "set_volume": actions.set_volume,
            "change_volume": actions.change_volume,
            "get_volume": lambda: f"Volume is {actions.get_volume()} percent.",
            "mute": lambda: actions.set_mute(True),
            "unmute": lambda: actions.set_mute(False),
            "memory": self._memory,
            "unload": self._unload,
            "mute_voice": self._mute_voice,
            "unmute_voice": self._unmute_voice,
            "stop_talking": lambda: Reply("Okay.", say=""),
            "wake_on": self._wake_on,
            "wake_off": self._wake_off,
            "real_mode": self._ask_real_mode,
            "practice_mode": self._practice_mode,
            "mics": self._mics,
            "use_mic": self._use_mic,
            "mic_settings": self._mic_settings,
            "unload_all": self._unload_all,
            "voices": self._voices,
            "use_voice": self._use_voice,
            "not_confirmed": lambda: "Nothing was approved. To approve a request, "
                                     "type just the word confirm while it is waiting.",
            "cancel": self._cancel,
            # risky: these only ever return a pending request
            "delete": self._ask_delete,
            "run_command": self._ask_command,
            "shutdown": lambda: self._ask_power(False),
            "restart": lambda: self._ask_power(True),
        }

    def hear(self, text: str) -> Reply:
        """Any request in plain words: simple rules first, then the AI."""
        known = parse(text)
        if known and known[0] == "open" and not self._can_open(known[1]["name"]):
            known = None       # e.g. "open something to draw with"
        if known:
            return self.do(known[0], **known[1])
        self.gate.cancel()     # moving on drops any unanswered request

        def think():
            self.on_thinking(not self.model.loaded)
            if not self.model.loaded:
                self.make_room(config.MIN_FREE_RAM_MB)
            action, args = self.brain.decide(text)
            return args["reply"] if action == "chat" else self.do(action, **args)
        return self._safely(think)

    def make_room(self, needed_mb: int, listening=False):
        """If memory is tight, unload the parts that reload in a few seconds."""
        if listening and self.listener.loaded:
            return
        for part in (self.speaker, self.listener):
            if llm.free_ram_mb() >= needed_mb + 100:
                return
            if part.loaded:
                if part is self.speaker:
                    part.stop()
                part.unload()
                # Windows needs a moment before the memory counts as free.
                end = time.monotonic() + 3
                while llm.free_ram_mb() < needed_mb + 100 and time.monotonic() < end:
                    time.sleep(0.1)

    def speak(self, reply: Reply, done=None):
        """Say a reply. Speaking never approves anything."""
        self.speaker.say(reply.text if reply.say is None else reply.say, done)

    def close(self):
        self.wake.stop()
        self.speaker.stop()
        self.speaker.unload()
        self.listener.unload()
        self.gate.cancel()
        self.power.cancel()
        self.model.unload()

    def do(self, action: str, **args) -> Reply:
        if action != "cancel":
            self.gate.cancel()     # moving on drops any unanswered request
        handler = self._handlers.get(action)
        if handler is None:
            return Reply("I don't know how to do that.")
        return self._safely(lambda: handler(**args))

    def confirm(self, pending_id: str) -> Reply:
        return self._safely(lambda: self.gate.confirm(pending_id))

    @staticmethod
    def _safely(fn) -> Reply:
        try:
            r = fn()
            return r if isinstance(r, Reply) else Reply(r)
        except Refused as e:
            return Reply(str(e), error=True)
        except Exception as e:
            return Reply(f"That didn't work: {e}", error=True)

    # ----- harmless -----
    @staticmethod
    def _can_open(name: str) -> bool:
        try:
            return bool(actions.site_url(name)
                        or actions.match_app(name, actions.installed_apps()))
        except Refused:
            return True        # let the normal path report the problem

    def _memory(self) -> str:
        parts = [("AI", self.model), ("voice", self.speaker), ("speech recognition", self.listener)]
        on = [name for name, part in parts if part.loaded]
        if self.wake.on:
            on.append("wake word listener")
        return f"{actions.memory_report()} Loaded now: {', '.join(on) or 'nothing'}."

    def _unload(self) -> str:
        self.model.unload()
        return "The AI model is unloaded."

    def _wake_on(self) -> str:
        self.wake.start()
        return ("The wake word is on. The microphone stays on until you turn it off. "
                "Say Friday, then your request. Sound stays on this PC and is never saved.")

    def _wake_off(self) -> str:
        self.wake.stop()
        return "The wake word is off, and the microphone is off."

    def _ask_real_mode(self) -> Reply | str:
        """Real mode itself needs the same approval as any risky action."""
        if not self.practice:
            return "Real mode is already on. Say practice mode to go back."

        def run():
            self.practice = False
            return ("REAL MODE is on. Approved deletes, commands and shutdowns now really "
                    "happen, until you type practice mode or close Friday.")
        p = self.gate.ask(
            "WARNING: switch to REAL MODE. Deletes, commands and shutdowns that you "
            "approve will really happen", run, "Switch to REAL MODE?",
            "Warning: deletes, commands and shutdowns that you approve will really happen. "
            "This lasts until you switch back or close Friday.", "Confirm real mode")
        return Reply(p.summary, p, say="Warning. In real mode, what you approve really "
                                       "happens. I will switch only if you type confirm.")

    def _practice_mode(self) -> str:
        self.power.cancel()
        self.practice = True
        return "Practice mode is on. Nothing risky will really happen."

    def _unload_all(self) -> Reply:
        for part in (self.speaker, self.listener, self.model):
            part.unload()
        return Reply("Everything is unloaded.", say="")

    def _mics(self) -> Reply:
        found, default = microphones()
        chosen = config.load_settings().get("microphone")
        rows = []
        for i, m in enumerate(found, 1):
            tags = [t for t, yes in [
                ("chosen", m["name"] == chosen), ("Windows default", m["name"] == default),
                ("records the PC's own sound, not you", is_loopback(m["name"]))] if yes]
            rows.append(f"  {i}. {m['name']}" + (f"  ({', '.join(tags)})" if tags else ""))
        text = "Microphones:\n" + "\n".join(rows) if rows else "I can't find any microphones."
        text += "\nType mic and a number, for example: mic 1. Or: mic default"
        why = blocked_by_windows()
        return Reply(text + (f"\n{why}" if why else ""),
                     say=why or "Here are your microphones.")

    def _use_mic(self, name: str) -> str:
        if name.lower() == "default":
            config.save_settings(microphone=None)
            return "I'll use the Windows default microphone."
        found, _ = microphones()
        if not 1 <= int(name) <= len(found):
            raise Refused("There is no microphone with that number. Type mics to see them.")
        pick = found[int(name) - 1]["name"]
        config.save_settings(microphone=pick)
        return f"I'll listen with {pick}."

    def _mic_settings(self) -> str:
        actions.open_mic_settings()
        return "Opening the Windows microphone settings."

    def _mute_voice(self) -> Reply:
        self.speaker.mute()
        return Reply("My voice is muted. The PC volume has not changed.", say="")

    def _unmute_voice(self) -> str:
        self.speaker.unmute()
        return "My voice is back on."

    def _voices(self) -> Reply:
        rows = [f"  {i}. {v.get('credit', n)}{'  (in use)' if n == self.speaker.voice else ''}"
                for i, (n, v) in enumerate(config.VOICES.items(), 1)]
        return Reply("Voices:\n" + "\n".join(rows) + "\nType voice and a number, "
                     "for example: voice 2", say="Here are my voices.")

    def _use_voice(self, name: str) -> str:
        names = list(config.VOICES)
        name = names[int(name) - 1] if name.isdigit() else name.lower()
        self.speaker.choose(name)
        return f"This is the {config.VOICES[name].get('credit', name)} voice. All systems are ready."

    def _open(self, name: str) -> str:
        """'open X': web address, exact app, known site, then similar app."""
        if name.lower() not in actions.SITES and actions.site_url(name):
            return actions.open_website(name)
        if name.lower() in actions.SITES and not actions.match_app(
                name, actions.installed_apps(), exact_only=True):
            return actions.open_website(name)
        return actions.open_app(name)

    def _search(self, query: str) -> str:
        found, finished = actions.find_files(query)
        if not found:
            return (f"I found nothing named {query}." if finished else
                    f"I found nothing named {query} before the time limit.")
        more = "" if finished else " (there may be more)"
        return f"I found {len(found)}{more}:\n" + "\n".join(map(str, found))

    def _cancel(self) -> str | Reply:
        dropped, stopped = self.gate.cancel(), self.power.cancel()
        return "Cancelled." if dropped or stopped else Reply("Okay.", say="")

    # ----- risky -----
    def _ask(self, summary: str, run, aloud: str, title: str, exact: str,
             button: str) -> Reply:
        if self.practice:
            summary, real = "[PRACTICE] " + summary, summary
            run = lambda: f"[PRACTICE] Nothing happened. I would now: {real}"
        # Odd or long names must not push the "type confirm" part out.
        aloud = re.sub(r"[.!?]+\s+", " ", aloud)
        if len(aloud) > 150:
            aloud = aloud[:150] + " and so on"
        if self.practice:
            title = "Practice only: " + title
        p = self.gate.ask(visible(summary), run, title, visible(exact), button)
        return Reply(p.summary, p, say=("Practice mode. " if self.practice else "")
                     + f"I will {aloud}, but only if you type confirm.")

    def _ask_delete(self, target: str) -> Reply:
        target = target.strip().strip('"')
        if re.search(r"[\\/:]", target):
            path = Path(target)
            if not path.is_absolute():
                raise Refused("Give me just the name, or the full path.")
        else:
            found, finished = actions.find_files(
                target, roots=config.DELETE_ROOTS, exact=True)
            if not found:
                raise Refused(f"I found nothing called exactly {target} in "
                              "Desktop or Downloads."
                              + ("" if finished else " The search ran out of time."))
            if len(found) > 1:
                raise Refused("More than one item matches, so I won't guess. "
                              "Use the full path:\n" + "\n".join(map(str, found)))
            if not finished:
                raise Refused("I couldn't check every folder in time, so I won't "
                              f"guess. Use the full path, for example:\n{found[0]}")
            path = found[0]
        real = check_deletable(path)
        mark = fingerprint(real)
        if real.is_dir():
            count, size = actions.folder_size(real)
            what = f"the folder and all {count} files inside ({_size(size)})"
        else:
            what = f"the file ({_size(real.stat().st_size)})"

        def run():
            # Check again: things may have changed while waiting.
            if check_deletable(real) != real or fingerprint(real) != mark:
                raise Refused("That item changed while I was waiting, so I left it alone.")
            actions.recycle(real)
            return f"Moved {real.name} to the Recycle Bin."

        kind = "folder" if real.is_dir() else "file"
        return self._ask(f"Move {what} to the Recycle Bin: {real}", run,
                         f"move the {kind} {real.name}, from {real.parent.name}, "
                         "to the Recycle Bin",
                         f"Move this {what[4:]} to the Recycle Bin?", str(real),
                         "Confirm delete")

    def _ask_command(self, command: str) -> Reply:
        command = check_command(command)
        return self._ask(f"Run this PowerShell command: {command}",
                         lambda: actions.run_command(command),
                         f"run the command {command}" if len(command) <= 60 else
                         "run the long command shown on your screen",
                         "Run this PowerShell command?", command, "Confirm run")

    def _ask_power(self, restart: bool) -> Reply:
        return self._ask(f"{'Restart' if restart else 'Shut down'} this PC after a "
                         f"{self.power.seconds:g} second countdown",
                         lambda: self.power.start(restart),
                         f"{'restart' if restart else 'shut down'} this PC after "
                         f"{self.power.seconds:g} seconds",
                         f"{'Restart' if restart else 'Shut down'} this PC?",
                         f"{'Restart' if restart else 'Shut down'} after a "
                         f"{self.power.seconds:g} second countdown you can still cancel",
                         f"Confirm {'restart' if restart else 'shutdown'}")
