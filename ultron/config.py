"""Settings: which folders Friday may search and delete from, and time limits."""
import ctypes
import json
import os
import uuid
import winreg
from pathlib import Path

CONFIRM_SECONDS = 20     # no answer this long after I finish speaking = cancel
SPEAKING_GRACE = 60      # hard limit in case speaking never finishes
SHUTDOWN_SECONDS = 30    # cancellable countdown after confirming
COMMAND_SECONDS = 60     # a confirmed command is stopped after this
SEARCH_SECONDS = 10
SEARCH_RESULTS = 10


def _known_folder(guid: str) -> Path:
    """Ask Windows where a folder really is (OneDrive can move Documents)."""
    fid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(guid).bytes_le)
    out = ctypes.c_wchar_p()
    err = ctypes.windll.shell32.SHGetKnownFolderPath(
        ctypes.byref(fid), 0, None, ctypes.byref(out))
    try:
        if err or not out.value:
            raise OSError(f"Windows could not find folder {guid}")
        return Path(out.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(out)


def onedrive_folders() -> list[Path]:
    """Every OneDrive folder set up on this PC."""
    found = {os.environ.get(v) for v in
             ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\OneDrive\Accounts") as accounts:
            for i in range(winreg.QueryInfoKey(accounts)[0]):
                try:
                    with winreg.OpenKey(accounts, winreg.EnumKey(accounts, i)) as a:
                        found.add(winreg.QueryValueEx(a, "UserFolder")[0])
                except OSError:
                    pass
    except OSError:
        pass
    return [Path(f).resolve() for f in found if f]


def without_onedrive(folders, synced) -> list[Path]:
    return [f for f in folders
            if not any(o == f.resolve() or o in f.resolve().parents for o in synced)]


# Deleting is allowed ONLY inside these. Checked at every start: if OneDrive
# ever takes one over, it is dropped from the list automatically.
def desktop_folder() -> Path:
    return _known_folder("B4BFCC3A-DB2C-424C-B029-7FE99A87C641")


DELETE_ROOTS = without_onedrive([
    desktop_folder(),
    _known_folder("374DE290-123F-4565-9164-39C4925E467B"),  # Downloads
], onedrive_folders())
SEARCH_ROOTS = [Path.home(), Path("E:/")]
SKIP_DIRS = {"appdata", "node_modules", ".git", ".venv", "venv", "__pycache__",
             ".cache", "$recycle.bin", "system volume information", "windows"}

# ---------- AI model ----------
PROJECT = Path(__file__).resolve().parent.parent
MODELS_DIR = PROJECT / "models" / "ollama"
LOG_FILE = PROJECT / ".cache" / "ollama.log"
BASE_MODEL = "qwen3.5:2b"
MODEL = "ultron-text"        # made from BASE_MODEL, without its image reader
CONTEXT_TOKENS = 2048
REPLY_TOKENS = 200
IDLE_SECONDS = 180          # unload after 3 idle minutes
# Measured: loading peaks at ~680 MB RAM, 2100 MB GPU, 3000 MB page file.
MIN_FREE_RAM_MB = 1000      # below this: warn, don't load
MIN_FREE_GPU_MB = 2600
MIN_FREE_COMMIT_MB = 3500   # RAM + page file Windows can still promise

# ---------- voice ----------
PIPER_DIR = PROJECT / "models" / "piper"
SETTINGS_FILE = PROJECT / "settings.json"
MIN_FREE_RAM_VOICE_MB = 350     # Piper needs ~150 MB; below this use Windows' voice
# deepen: below 1.0 lowers the pitch a little. pace: above 1.0 speaks more slowly
VOICES = {
    "cori": {"file": "en_GB-cori-medium.onnx", "deepen": 1.0, "pace": 1.22},
    "jenny": {"file": "en_GB-jenny_dioco-medium.onnx", "deepen": 1.0, "pace": 1.17,
              "credit": "Jenny (Dioco)"},          # its licence asks for this name
    "kristin": {"file": "en_US-kristin-medium.onnx", "deepen": 1.0, "pace": 1.12},
    "john": {"file": "en_US-john-medium.onnx", "deepen": 0.91},
    "norman": {"file": "en_US-norman-medium.onnx", "deepen": 0.91},
}
DEFAULT_VOICE = "jenny"

# ---------- listening ----------
WHISPER_DIR = PROJECT / "models" / "whisper" / "small.en"
CUDA_DIR = PROJECT / "models" / "cuda"
# Measured: loading peaks at ~620 MB RAM, then settles near 200; 570 MB GPU.
MIN_FREE_RAM_LISTEN_MB = 800
MIN_FREE_GPU_LISTEN_MB = 900
WAIT_FOR_SPEECH = 6             # give up if you say nothing
MAX_RECORD_SECONDS = 15
END_SILENCE = 1.2               # this much quiet means you've finished
MIN_LOUDNESS = 60               # out of 32767; ignores a quiet room
# "Not sure" limits: ask to repeat instead of guessing
MIN_LOGPROB = -0.6
MAX_NO_SPEECH = 0.6
WORD_UNSURE = 0.4               # any word below this = ask again...
# ...except complete, known commands. Single words score low with many accents even
# when they are right, so there only the whole sentence counts.
KNOWN_MIN_LOGPROB = -0.8
KNOWN_WORD_UNSURE = 0.0
# Written as proper sentences: lower-case hints made it doubt first words.
HEARING_HINTS = ("Friday, open Calculator. Open YouTube. Volume 30. Volume up. Mute. "
                 "Unmute. Cancel. Confirm. Shut down. Restart. Delete junk.txt. "
                 "Find my budget. Memory. What is the weather in Kathmandu?")
# Plain noise can bring out the full question above, so it must be heard clearly.
LEAKY_HINT = "What is the weather in Kathmandu"
LEAKY_MIN_LOGPROB = -0.4


# ---------- wake word ----------
WAKE_DIR = PROJECT / "models" / "wake"
MIN_FREE_RAM_WAKE_MB = 300
# "Friday" is also an everyday word. "Friday night was fun" isn't talking to me,
# but "Friday, open YouTube" is. These words right after it mean the weekday.
WEEKDAY_WORDS = set("""night nights morning mornings afternoon evening evenings noon lunch
    dinner prayer prayers sermon market is was will would at and or to through the after
    before in of with for we i he she they it you should works came comes has had then but
    because so since until a week next last first january february march april may june
    july august september october november december""".split())


def load_settings() -> dict:
    try:
        s = json.loads(SETTINGS_FILE.read_text("utf-8"))
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(**changes):
    try:
        SETTINGS_FILE.write_text(json.dumps({**load_settings(), **changes}), "utf-8")
    except OSError:
        pass
