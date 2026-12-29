"""Windows bits: the Ctrl+Alt+U hotkey, the window title, one copy at a time,
and the desktop shortcut."""
import ctypes
import struct
import subprocess
import sys
import threading
import zlib
from ctypes import wintypes

from . import config

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateMutexW.restype = _k32.CreateEventW.restype = wintypes.HANDLE
_k32.SetEvent.argtypes = [wintypes.HANDLE]
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
ERROR_TAKEN, ERROR_EXISTS = 1409, 183


class Hotkey:
    """Ctrl+Alt+U, wherever you are in Windows, while Friday is open."""

    def __init__(self, action):
        self._action, self._ready = action, threading.Event()
        self.problem: str | None = None
        self._thread_id = 0
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(5)

    def _run(self):
        self._thread_id = _k32.GetCurrentThreadId()
        # MOD_ALT | MOD_CONTROL | MOD_NOREPEAT, U
        if not _u32.RegisterHotKey(None, 1, 0x4003, 0x55):
            self.problem = (
                "Ctrl+Alt+U is already used by another app, so it won't start Friday. "
                "Close that app and restart Friday, or use Enter or the Talk button."
                if ctypes.get_last_error() == ERROR_TAKEN else
                "Windows wouldn't let me use Ctrl+Alt+U. Use Enter or the Talk button.")
            self._ready.set()
            return
        self._ready.set()
        msg = wintypes.MSG()
        while _u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:              # WM_HOTKEY
                threading.Thread(target=self._action, daemon=True).start()
        _u32.UnregisterHotKey(None, 1)

    def close(self):
        if self._thread_id and self._thread.is_alive():
            _u32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)     # WM_QUIT
            self._thread.join(2)


def set_title(text: str):
    _k32.SetConsoleTitleW(text)


class OnlyOne:
    """Opening Friday twice would load everything twice. The second copy just
    asks the first one to show its page."""

    def __init__(self, name="FridayAssistant"):
        self._mutex = _k32.CreateMutexW(None, False, f"Local\\{name}")
        self.first = ctypes.get_last_error() != ERROR_EXISTS
        self._event = _k32.CreateEventW(None, False, False, f"Local\\{name}Page")

    def ask_first_copy(self):
        _k32.SetEvent(self._event)

    def when_asked(self, action):
        def wait():
            while _k32.WaitForSingleObject(self._event, 0xFFFFFFFF) == 0:
                action()
        threading.Thread(target=wait, daemon=True).start()


def make_icon(path):
    """Draws the ring lamp as a 64x64 icon."""
    size, rows = 64, bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            r = ((x - 31.5) ** 2 + (y - 31.5) ** 2) ** 0.5
            lit = r < 5 or any(abs(r - k) < 2.1 for k in (11, 18, 25))
            rows += bytes((245, 184, 79, 255) if lit else (14, 39, 46, 255) if r < 31 else (0, 0, 0, 0))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))
    path.write_bytes(struct.pack("<HHH", 0, 1, 1)
                     + struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(png), 22) + png)


def make_shortcut(folder=None):
    """Create "Friday" on the desktop: python -m friday.desktop"""
    icon = config.PROJECT / "friday" / "web" / "friday.ico"
    make_icon(icon)
    folder = folder or config.desktop_folder()
    quote = lambda p: "'" + str(p).replace("'", "''") + "'"
    target = config.PROJECT / ".venv" / "Scripts" / "python.exe"
    link = folder / "Friday.lnk"
    if link.exists():                   # never replace another program's shortcut
        now = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command",
             f"(New-Object -ComObject WScript.Shell).CreateShortcut({quote(link)}).TargetPath"],
            capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if now.stdout.strip().lower() != str(target).lower():
            link = folder / "Friday Voice Assistant.lnk"
    script = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({quote(link)});"
              f"$s.TargetPath={quote(target)};"
              "$s.Arguments='-m friday --page';"
              f"$s.WorkingDirectory={quote(config.PROJECT)};$s.IconLocation={quote(icon)};"
              "$s.Description='Friday voice assistant';$s.Save()")
    subprocess.run(["powershell.exe", "-NoProfile", "-Command", script], check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    return link


if __name__ == "__main__":
    print("Created", make_shortcut())
    sys.exit(0)
