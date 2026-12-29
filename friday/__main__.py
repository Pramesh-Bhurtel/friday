"""Talk to Friday by typing, or press Enter and speak."""
import msvcrt
import os
import sys
import threading
import time

from . import config
from .assistant import Assistant
from .desktop import Hotkey, OnlyOne, set_title
from .server import PageServer
from .session import Session

HELP = """Try:
  open calculator          open youtube           go to wikipedia.org
  find budget              google weather today
  volume 30                volume up / down       mute / unmute
  mute voice               unmute voice          voices
  mics                     mic 1                  mic settings
  wake word on             wake word off
  real mode                practice mode
  memory                   unload everything      page         help         quit
Or say it your own way, and the AI works it out:
  it's too loud in here    where is my CV         why is the sky blue
These always ask you first:
  delete NAME or FULL PATH      run COMMAND      shut down      restart"""


def drop_typed_ahead():
    """Forget keys pressed before now, so an early "confirm" can't approve
    something you haven't seen yet."""
    while sys.stdin.isatty() and msvcrt.kbhit():
        msvcrt.getwch()


def enter_pressed() -> bool:
    while sys.stdin.isatty() and msvcrt.kbhit():
        if msvcrt.getwch() in "\r\n":
            return True
    return False


def main():
    sys.stdout.reconfigure(errors="replace")
    only = OnlyOne()
    if not only.first:
        only.ask_first_copy()
        print("Friday is already open, so I asked it to show its page.")
        time.sleep(3)
        return
    bot = Assistant()                   # always starts in practice mode
    show = lambda text: print(text, flush=True)
    session = Session(bot, show)
    page, closing = None, threading.Lock()

    def title(mic_on=False):
        set_title(("MIC ON - " if mic_on else "") + "Friday - "
                  + ("practice mode" if bot.practice else "REAL MODE"))

    def open_page():
        nonlocal page
        try:
            if page is None:
                page = PageServer(session)
                page.on_quit = lambda: close(hard=True)
                changed = session.on_change
                session.on_change = lambda: (changed(), title(session._mics > 0))
            page.open()
            print("The page is opening in your browser. Keep this window open.", flush=True)
        except OSError as e:
            print(f"I couldn't open the page ({e}). You can keep typing here.")

    def close(hard=False):
        """Stop every part of Friday and give its memory back."""
        if not closing.acquire(blocking=False):
            return
        print("\nClosing Friday...", flush=True)
        for step in (hotkey.close, session.close, page.close if page else lambda: None):
            try:
                step()
            except Exception as e:
                print(f"({e})")
        print("Goodbye.", flush=True)
        if hard:                        # the main thread is waiting for typing
            os._exit(0)

    hotkey = Hotkey(session.hotkey)
    session.on_mic = title
    session.on_change = lambda: title(session._mics > 0)
    title()
    bot.speaker.on_problem = lambda text: show(f"\n({text})")
    print("FRIDAY")
    print("PRACTICE MODE: deleting, commands and shutdown are only pretended.")
    print(HELP)
    print(f"Voice: {config.VOICES[bot.speaker.voice].get('credit', bot.speaker.voice)}" + (" (muted)" if bot.speaker.muted else "")
          + ". Wake word: off.")
    print("Press Enter to TALK, or Ctrl+Alt+U from any app. Press again to stop me speaking.")
    if hotkey.problem:
        print("NOTE: " + hotkey.problem)
        session._write("friday", hotkey.problem)
    if "--real" in sys.argv:
        print("Friday always starts in practice mode. Type real mode to switch.")
    only.when_asked(open_page)
    if "--page" in sys.argv:
        open_page()
    else:
        print("Type page to open the visual page.")
    while True:
        try:
            text = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() in ("quit", "exit"):
            break
        if text.lower() == "help":
            print(HELP)
        elif text.lower() in ("page", "open page", "open the page"):
            open_page()
        elif text:
            session.typed(text)
        else:
            session.talk(enter_pressed)
        drop_typed_ahead()
    close()


if __name__ == "__main__":
    main()
