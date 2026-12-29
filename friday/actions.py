"""Everything Friday can do. Risky functions are only called via the Gate."""
import base64
import ctypes
import difflib
import json
import os
import re
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

import psutil

from . import config
from .safety import Refused

NO_WINDOW = subprocess.CREATE_NO_WINDOW


def powershell(script: str, timeout: float) -> tuple[int, str]:
    """Run one script exactly as given; stop it and its children on timeout."""
    script = "[Console]::OutputEncoding=[Text.Encoding]::UTF8;$ProgressPreference='SilentlyContinue';" + script
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    p = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-OutputFormat",
         "Text", "-EncodedCommand", enc],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            tree = psutil.Process(p.pid).children(recursive=True)
        except psutil.Error:
            tree = []
        for proc in [*tree, p]:
            try:
                proc.kill()
            except (psutil.Error, OSError):
                pass
        raise Refused(f"I stopped that because it took over {timeout:g} seconds.") from None
    return p.returncode, out.decode("utf-8", "replace").strip()


# ---------- apps ----------
_apps: dict[str, str] | None = None


def installed_apps() -> dict[str, str]:
    global _apps
    if _apps is None:
        code, out = powershell(
            "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress", 30)
        if code:
            raise Refused("I couldn't read the list of installed apps.")
        _apps = {a["Name"]: a["AppID"] for a in json.loads(out)}
    return _apps


NICKNAMES = {"vs code": "visual studio code", "vscode": "visual studio code",
             "cmd": "command prompt", "explorer": "file explorer",
             "browser": "google chrome"}


def match_app(name: str, apps, exact_only=False) -> str | None:
    want = name.lower().strip()
    want = NICKNAMES.get(want, want)
    lower = {a.lower(): a for a in apps}
    if want in lower:
        return lower[want]
    if exact_only or len(want) < 3:
        return None
    ok = [a for a in lower if "uninstall" not in a]
    whole_word = re.compile(rf"\b{re.escape(want)}\b")
    hits = [a for a in ok if whole_word.search(a)]
    if hits:
        return lower[min(hits, key=len)]
    close = difflib.get_close_matches(want, ok, 1, 0.8)
    return lower[close[0]] if close else None


def open_app(name: str) -> str:
    apps = installed_apps()
    found = match_app(name, apps)
    if not found:
        raise Refused(f"I couldn't find an app called {name}.")
    # The ID comes from Windows' own list, never from the user's words.
    subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + apps[found]])
    return f"Opening {found}."


# ---------- websites ----------
SITES = {"youtube": "youtube.com", "google": "google.com", "gmail": "mail.google.com",
         "github": "github.com", "facebook": "facebook.com", "instagram": "instagram.com",
         "whatsapp": "web.whatsapp.com", "wikipedia": "wikipedia.org",
         "reddit": "reddit.com", "netflix": "netflix.com", "claude": "claude.ai",
         "google maps": "maps.google.com", "linkedin": "linkedin.com"}


def site_url(name: str) -> str | None:
    """A safe http(s) address, or None if this isn't a website."""
    text = name.strip()
    text = SITES.get(text.lower(), text)
    if "://" not in text:
        if not re.match(r"^[\w-]+(\.[\w-]+)+([:/?#]|$)", text):
            return None
        text = "https://" + text
    try:
        u = urlsplit(text)
        u.port  # raises ValueError if malformed
    except ValueError:
        return None
    if u.scheme.lower() not in ("http", "https") or not u.hostname \
            or u.username is not None or re.search(r'[\s"<>\\^`{}|]', text):
        return None
    return text


def open_website(name: str) -> str:
    url = site_url(name)
    if not url:
        raise Refused(f"{name} isn't a web address I can open.")
    os.startfile(url)
    return f"Opening {urlsplit(url).hostname}."


def open_mic_settings():
    os.startfile("ms-settings:privacy-microphone")


def web_search(query: str) -> str:
    os.startfile("https://www.google.com/search?q=" + quote_plus(query))
    return f"Searching the web for {query}."


# ---------- files ----------
def _is_link(entry: os.DirEntry) -> bool:
    return entry.is_symlink() or entry.is_junction()


def find_files(query: str, roots=None, limit=config.SEARCH_RESULTS,
               seconds=config.SEARCH_SECONDS, exact=False) -> tuple[list[Path], bool]:
    """Search names, nearest folders first. Returns (matches, finished)."""
    q = query.lower().strip()
    if not q:
        raise Refused("Tell me what file name to look for.")
    words = q.split()
    end = time.monotonic() + seconds
    level = [Path(r) for r in (config.SEARCH_ROOTS if roots is None else roots)]
    found: list[Path] = []
    while level:
        deeper = []
        for folder in level:
            if time.monotonic() > end:
                return found, False
            try:
                with os.scandir(folder) as it:
                    for e in it:
                        n = e.name.lower()
                        hit = (n == q or os.path.splitext(n)[0] == q) if exact \
                            else all(w in n for w in words)
                        if hit:
                            found.append(Path(e.path))
                            if len(found) >= limit:
                                return found, False
                        if n not in config.SKIP_DIRS and e.is_dir(follow_symlinks=False) \
                                and not _is_link(e):
                            deeper.append(e.path)
            except OSError:
                continue       # no permission, or it vanished
        level = deeper
    return found, True


def folder_size(path: Path) -> tuple[int, int]:
    count = size = 0
    for base, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if not os.path.isjunction(os.path.join(base, d))]
        for f in files:
            count += 1
            try:
                size += os.lstat(os.path.join(base, f)).st_size
            except OSError:
                pass
    return count, size


class _FileOp(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p),
                ("fFlags", ctypes.c_ushort), ("aborted", wintypes.BOOL),
                ("mappings", ctypes.c_void_p), ("title", wintypes.LPCWSTR)]


def recycle(path: Path) -> None:
    """Move to the Recycle Bin. If Windows can't recycle it (too big, bin
    turned off), WANTNUKEWARNING makes Windows ask instead of destroying it."""
    text = str(path)
    if "*" in text or "?" in text or len(text) >= 260:
        raise Refused("That path is too long or unusual for me to delete safely.")
    buf = ctypes.create_unicode_buffer(text + "\0")
    op = _FileOp(wFunc=3, pFrom=ctypes.addressof(buf),
                 fFlags=0x0040 | 0x0010 | 0x0004 | 0x4000)
    # ALLOWUNDO | NOCONFIRMATION | SILENT | WANTNUKEWARNING
    err = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if err or op.aborted or path.exists():
        raise Refused(f"Windows did not delete {path.name} (code {err}).")


# ---------- volume ----------
def _endpoint():
    import comtypes
    from pycaw.pycaw import AudioUtilities
    comtypes.CoInitialize()
    return AudioUtilities.GetSpeakers().EndpointVolume


def get_volume() -> int:
    return round(_endpoint().GetMasterVolumeLevelScalar() * 100)


def set_volume(percent: int) -> str:
    percent = max(0, min(100, int(percent)))
    _endpoint().SetMasterVolumeLevelScalar(percent / 100, None)
    return f"Volume is {percent} percent."


def change_volume(delta: int) -> str:
    return set_volume(get_volume() + delta)


def set_mute(on: bool) -> str:
    _endpoint().SetMute(int(on), None)
    return "Muted." if on else "Unmuted."


# ---------- commands and power ----------
def run_command(command: str) -> str:
    code, out = powershell(command, config.COMMAND_SECONDS)
    out = out[:2000] or "(no output)"
    return out if code == 0 else f"The command failed (code {code}).\n{out}"


class Power:
    """Own countdown: Windows' built-in one force-closes apps and can lose
    unsaved work. This one can be cancelled and lets apps ask to save."""

    def __init__(self, seconds=config.SHUTDOWN_SECONDS, execute=None):
        self.seconds = seconds
        self._execute = execute or (lambda flag: subprocess.run(
            ["shutdown.exe", flag, "/t", "0"], creationflags=NO_WINDOW))
        self._timer: threading.Timer | None = None
        self._ends, self._restart = 0.0, False

    def status(self) -> dict | None:
        """The countdown that is running now, if any."""
        t = self._timer
        if t is None or not t.is_alive():
            return None
        return {"restart": self._restart, "left": max(0.0, self._ends - time.monotonic())}

    def start(self, restart: bool) -> str:
        self.cancel()
        self._timer = threading.Timer(self.seconds, self._execute,
                                      ["/r" if restart else "/s"])
        self._timer.daemon = True     # closing Friday also cancels it
        self._ends, self._restart = time.monotonic() + self.seconds, restart
        self._timer.start()
        word = "Restarting" if restart else "Shutting down"
        return f"{word} in {self.seconds:g} seconds. Say cancel to stop it."

    def cancel(self) -> bool:
        t, self._timer = self._timer, None
        if t is None or not t.is_alive():
            return False
        t.cancel()
        return True


# ---------- memory ----------
def memory_report() -> str:
    me = psutil.Process()
    mine = me.memory_info().rss
    for c in me.children(recursive=True):
        try:
            mine += c.memory_info().rss
        except psutil.Error:
            pass
    vm = psutil.virtual_memory()
    text = (f"Friday is actively using {mine / 2**20:.0f} MB. The PC has "
            f"{vm.available / 2**30:.1f} of {vm.total / 2**30:.1f} GB memory available.")
    try:
        gpu = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total",
             "--format=csv,noheader,nounits"], capture_output=True, text=True,
            timeout=5, creationflags=NO_WINDOW).stdout.strip().split(",")
        text += f" Graphics memory: {int(gpu[0])} of {int(gpu[1])} MB used."
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        pass
    return text
