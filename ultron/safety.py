"""The confirmation gate and the delete rules.

Risky actions can only run through Gate.confirm(). Nothing here trusts the
AI: the gate lives in code and holds the exact action the user was shown.
"""
import re
import secrets
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from . import config


class Refused(Exception):
    """An action that is not allowed; the message is shown to the user."""


@dataclass(frozen=True)
class Pending:
    id: str
    summary: str               # exactly what the user is approving
    run: Callable[[], str]
    expires: float
    title: str = ""            # the parts shown on the page
    exact: str = ""
    button: str = "Confirm"
    counting: bool = False


class Gate:
    """Holds at most one action. Each approval works once and expires."""

    def __init__(self, seconds=config.CONFIRM_SECONDS, clock=time.monotonic):
        self._seconds, self._clock = seconds, clock
        self._lock = threading.Lock()
        self._pending: Pending | None = None

    def ask(self, summary: str, run: Callable[[], str], title="", exact="",
            button="Confirm") -> Pending:
        p = Pending(secrets.token_urlsafe(16), summary, run,
                    self._clock() + self._seconds + config.SPEAKING_GRACE,
                    title or summary, exact or summary, button)
        with self._lock:
            self._pending = p      # a new request replaces the old one
        return p

    def start_clock(self, pending_id: str) -> bool:
        """Begin the real time limit, once the request has been read aloud."""
        with self._lock:
            p = self._pending
            if p is None or p.id != pending_id:
                return False
            self._pending = replace(p, counting=True, expires=min(
                p.expires, self._clock() + self._seconds))
            return True

    def time_left(self, pending_id: str) -> float | None:
        """Seconds left, or None if the countdown hasn't started."""
        with self._lock:
            p = self._pending
            if p is None or p.id != pending_id:
                return 0.0
            return max(0.0, p.expires - self._clock()) if p.counting else None

    def confirm(self, pending_id: str) -> str:
        with self._lock:
            p = self._pending
            if p is None or not secrets.compare_digest(p.id, pending_id):
                raise Refused("There is nothing waiting for that confirmation.")
            self._pending = None
            if self._clock() >= p.expires:
                raise Refused("That request timed out, so I cancelled it.")
        return p.run()

    def cancel(self, pending_id: str | None = None) -> bool:
        with self._lock:
            p = self._pending
            if p is None or (pending_id is not None and p.id != pending_id):
                return False
            self._pending = None
            return True


def check_deletable(path: Path, roots=None) -> Path:
    """Return the real path if it is strictly inside an allowed folder."""
    roots = config.DELETE_ROOTS if roots is None else roots
    try:
        # resolve() follows '..', links and junctions to the true location
        real = Path(path).resolve(strict=True)
    except (OSError, ValueError):
        raise Refused(f"I can't find {path}.") from None
    real_roots = [Path(r).resolve() for r in roots]
    if not any(r in real.parents for r in real_roots):
        raise Refused(f"I'm not allowed to delete {real}. I can only delete "
                      "inside Desktop and Downloads.")
    if any(real in r.parents for r in real_roots):
        raise Refused(f"{real} contains a protected folder.")
    return real


def visible(text: str) -> str:
    """Make hidden or direction-changing characters visible, so a file name
    can't pretend to be something else."""
    return "".join(c if c.isprintable() else f"[U+{ord(c):04X}]" for c in text)


def fingerprint(path: Path) -> tuple:
    """Detects a file being swapped or changed while waiting for approval."""
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


# Commands must not be a way around the delete folders or the shutdown
# countdown. This catches the ordinary ways, not every possible trick; the
# confirmation showing the exact command is the real protection.
_POWER = re.compile(r"(?<![\w-])(shutdown|stop-computer|restart-computer|logoff)(?![\w-])", re.I)
_DESTROY = re.compile(
    r"(?<![\w-])(remove-item|rm|ri|del|erase|rd|rmdir|unlink|clear-content|clc|"
    r"clear-recyclebin|format|format-volume|clear-disk|remove-partition|diskpart|"
    r"cipher|robocopy)(?![\w-])|delete", re.I)


def check_command(command: str) -> str:
    command = command.strip()
    if not command:
        raise Refused("There is no command to run.")
    # Hidden or line-breaking characters could make the prompt misleading.
    if not command.isprintable():
        raise Refused("That command has hidden characters, so I won't run it.")
    if _POWER.search(command):
        raise Refused("I don't do that with a command. Just say shut down or "
                      "restart, so you get the countdown.")
    if _DESTROY.search(command):
        raise Refused("I don't run commands that delete things. Use delete, which "
                      "only works in Desktop and Downloads.")
    if len(command) > 500:
        raise Refused("That command is too long to review safely.")
    return command
