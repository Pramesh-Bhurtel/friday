"""Sets Friday up after downloading it from GitHub. Double-click setup.bat, or:

    py -3.12 setup_friday.py [--no-shortcut] [--check]

Everything goes inside this folder: a private Python environment in .venv and
about 3.8 GB of models in models. Safe to run again: finished parts are skipped
and broken downloads continue. --check only reports what is missing.
"""
import argparse
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODELS = ROOT / "models"
TEMP = ROOT / ".cache" / "setup"
VENV_PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
AI_MODEL = "qwen3.5:2b"
AI_MANIFEST = MODELS / "ollama/manifests/registry.ollama.ai/library" / AI_MODEL.replace(":", "/")
FREE_DISK_GB = 7

# Fixed versions with their SHA-256, so everyone gets the files Friday was tested with.
VOICES_URL = ("https://huggingface.co/rhasspy/piper-voices/resolve/"
              "b35e8d70c72a6e090b48d2886a80bce91d8a9593/en/")
WHISPER_URL = ("https://huggingface.co/Systran/faster-whisper-small.en/resolve/"
               "d1d751a5f8271d482d14ca55d9e2deeebbae577f/")
FILES = [(f"piper/{Path(u).name}", VOICES_URL + u, h) for u, h in (
    ("en_GB/jenny_dioco/medium/en_GB-jenny_dioco-medium.onnx",
     "62ba183a504cfcd8816ec1b50ee856ed318ccc9dd22fd0bedd7d839c95dfa20e"),
    ("en_GB/jenny_dioco/medium/en_GB-jenny_dioco-medium.onnx.json",
     "2d28804145e37cf6b277d17417769a2c84f6e4157273678dfe495240cc6e00e9"),
    ("en_GB/cori/medium/en_GB-cori-medium.onnx",
     "2e0a55e140de672aa19b182602b407607bd2e6c35fc6020c0b1516053c02e995"),
    ("en_GB/cori/medium/en_GB-cori-medium.onnx.json",
     "7204f5ead17759278419129290e51ebb414f09f7ac6cd0e567532592956bbbac"),
    ("en_US/kristin/medium/en_US-kristin-medium.onnx",
     "5849957f929cbf720c258f8458692d6103fff2f0e3d3b19c8259474bb06a18d4"),
    ("en_US/kristin/medium/en_US-kristin-medium.onnx.json",
     "5681426d4aead22195de70531eeeeddb46493cfaffc5764b2ea3db73428b651c"),
    ("en_US/john/medium/en_US-john-medium.onnx",
     "789c6c875726e627ddee93d51d8727859abe9c091c3d141591f4b83c2072e988"),
    ("en_US/john/medium/en_US-john-medium.onnx.json",
     "af60f177b6b550f3d7a302720c0fb89e7f94a82b5dca464775ef63b1c69ba09a"),
    ("en_US/norman/medium/en_US-norman-medium.onnx",
     "b9739443232a80a59c7d18810dd856899bf16a7964725f5ab81ea49b1351cb71"),
    ("en_US/norman/medium/en_US-norman-medium.onnx.json",
     "6c2db7f558a4a8deb9fe822583c1c5105f6c4e834dd0f9de8ad17a888ee9fe1d"),
)] + [(f"whisper/small.en/{n}", WHISPER_URL + n, h) for n, h in (
    ("config.json", "666a9605530ac1f61fa8177f3702b4dacec9966749e42610839fcc32661d5fae"),
    ("tokenizer.json", "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df"),
    ("vocabulary.txt", "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf"),
    ("model.bin", "62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a"),
)]
WAKE_NAME = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
WAKE_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{WAKE_NAME}.tar.bz2"
WAKE = {        # our name: (name in the archive, sha256)
    "encoder.onnx": ("encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
                     "1e721676515bcd42a186979733981213c66c80db680e1cc582dfedf3be76e678"),
    "decoder.onnx": ("decoder-epoch-12-avg-2-chunk-16-left-64.onnx",
                     "f61ebd3eed3773a44d088d53dfae92dbb6aec4839f4dcaee2d402414741663a3"),
    "joiner.onnx": ("joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
                    "eae9da0c7e1e6c6a3f4cc42d167899c388f6c6701b94cb96320e4f55df79624c"),
    "tokens.txt": ("tokens.txt",
                   "fd2ded4050a55d2b1578870ba8697d02371980217806b7558bd0a5cc60f3ba53"),
}
CUDA_DLLS = ("cublas64_12.dll", "cublasLt64_12.dll")
CUDA_WHEEL = "nvidia-cublas-cu12==12.9.1.4"


class Problem(Exception):
    """Something the person has to fix. Shown without a technical trace."""


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def good(path: Path, digest: str) -> bool:
    return path.is_file() and sha256(path) == digest


def download(url: str, target: Path):
    """Continues where a broken download stopped."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    for attempt in range(5):
        have = part.stat().st_size if part.exists() else 0
        ask = urllib.request.Request(url, headers={"User-Agent": "friday-setup"})
        if have:
            ask.add_header("Range", f"bytes={have}-")
        try:
            with urllib.request.urlopen(ask, timeout=60) as r:
                if r.status != 206:         # the server started again from zero
                    have = 0
                total, shown = have + int(r.headers.get("Content-Length") or 0), 0.0
                with open(part, "ab" if have else "wb") as f:
                    while data := r.read(1 << 20):
                        f.write(data)
                        have += len(data)
                        if total > 5e6 and time.monotonic() - shown > 0.5:
                            shown = time.monotonic()
                            print(f"\r  {target.name}: {have * 100 // total}%   ", end="", flush=True)
            if have < total:
                raise OSError("the connection was cut")
            print(f"\r  {target.name}: done   ")
            part.replace(target)
            return
        except urllib.error.HTTPError as e:
            if e.code != 416:
                error = e
            else:                           # what we kept is unusable: start again
                part.unlink(missing_ok=True)
                error = e
        except OSError as e:
            error = e
        time.sleep(2 * attempt)
    raise Problem(f"Could not download {target.name} ({error}). "
                  "Check your internet and run setup again; it will continue.")


def fetch(url: str, target: Path, digest: str):
    download(url, target)
    if sha256(target) != digest:
        target.unlink()
        raise Problem(f"{target.name} arrived damaged, so I removed it. Run setup again.")


def find_ollama() -> str | None:
    usual = Path(os.environ.get("LOCALAPPDATA", ""), "Programs/Ollama/ollama.exe")
    return shutil.which("ollama") or (str(usual) if usual.is_file() else None)


def check_pc():
    if sys.platform != "win32":
        raise Problem("Friday works only on Windows.")
    if sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        raise Problem("Friday needs 64-bit Python 3.12 (this is "
                      f"{sys.version.split()[0]}). Get it from python.org.")
    try:
        gpu = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        gpu = None
    if gpu is None or gpu.returncode:
        raise Problem("No NVIDIA graphics card (or its driver) was found. "
                      "Friday needs one for hearing and AI.")
    print("  Graphics card:", gpu.stdout.strip().splitlines()[0])
    if not find_ollama():
        raise Problem("Ollama is not installed. Get it from https://ollama.com/download, "
                      "then run setup again.")


def packages_ready() -> bool:
    """Every pinned package is installed in exactly the listed version."""
    if not VENV_PYTHON.is_file():
        return False
    test = ("import sys\nfrom importlib.metadata import version\n"
            "for line in open(sys.argv[1]):\n"
            "    if line.strip():\n"
            "        name, want = line.strip().split('==')\n"
            "        assert version(name) == want")
    return subprocess.run([str(VENV_PYTHON), "-c", test, str(ROOT / "requirements.txt")],
                          capture_output=True).returncode == 0


def install_packages():
    if not VENV_PYTHON.is_file():
        subprocess.run([sys.executable, "-m", "venv", str(ROOT / ".venv")], check=True)
    pip = [str(VENV_PYTHON), "-m", "pip"]
    if subprocess.run([*pip, "--version"], capture_output=True).returncode:
        subprocess.run([str(VENV_PYTHON), "-m", "ensurepip"], check=True)
    subprocess.run([*pip, "install", "--no-cache-dir", "--disable-pip-version-check", "-q",
                    "-r", str(ROOT / "requirements.txt")], check=True)


def missing_files():
    return [f for f in FILES if not good(MODELS / f[0], f[2])]


def wake_ready() -> bool:
    return all(good(MODELS / "wake" / n, h) for n, (_, h) in WAKE.items())


def install_wake():
    archive = TEMP / "wake.tar.bz2"
    download(WAKE_URL, archive)
    (MODELS / "wake").mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as t:
        for name, (inside, _) in WAKE.items():
            with t.extractfile(f"{WAKE_NAME}/{inside}") as src, \
                    open(MODELS / "wake" / name, "wb") as out:
                shutil.copyfileobj(src, out)
    if not wake_ready():
        raise Problem("The wake word files arrived damaged. Run setup again.")


def cuda_ready() -> bool:
    return all((MODELS / "cuda" / n).is_file() for n in CUDA_DLLS)


def install_cuda():
    """Ollama already brings these NVIDIA files, so usually this is just a copy."""
    folder = MODELS / "cuda"
    folder.mkdir(parents=True, exist_ok=True)
    theirs = Path(find_ollama()).parent / "lib" / "ollama" / "cuda_v12"
    if all((theirs / n).is_file() for n in CUDA_DLLS):
        for n in CUDA_DLLS:
            shutil.copyfile(theirs / n, folder / (n + ".part"))
            (folder / (n + ".part")).replace(folder / n)
        return
    print("  Not found in Ollama; downloading them from NVIDIA's package (about 550 MB).")
    subprocess.run([str(VENV_PYTHON), "-m", "pip", "download", "--no-cache-dir", "--no-deps",
                    "--disable-pip-version-check", "-d", str(TEMP), CUDA_WHEEL], check=True)
    with zipfile.ZipFile(next(TEMP.glob("nvidia_cublas_cu12*.whl"))) as z:
        for name in z.namelist():
            if Path(name).name in CUDA_DLLS:
                with z.open(name) as src, open(folder / Path(name).name, "wb") as out:
                    shutil.copyfileobj(src, out)
    if not cuda_ready():
        raise Problem("The NVIDIA files were not in the package I expected.")


def ai_ready() -> bool:
    return AI_MANIFEST.is_file()


def install_ai():
    """Uses its own short-lived Ollama server, so your normal Ollama models stay separate."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "OLLAMA_HOST": f"127.0.0.1:{port}",
           "OLLAMA_MODELS": str(MODELS / "ollama"), "OLLAMA_NOPRUNE": "1"}
    ollama = find_ollama()
    server = subprocess.Popen([ollama, "serve"], env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(60):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            if server.poll() is not None:
                raise Problem("Ollama could not start. Open the Ollama app once, then run setup again.")
            time.sleep(0.5)
        if subprocess.run([ollama, "pull", AI_MODEL], env=env).returncode or not ai_ready():
            raise Problem("The AI model did not finish downloading. Run setup again; it will continue.")
    finally:
        server.terminate()
        server.wait(10)


def main() -> int:
    ap = argparse.ArgumentParser(description="Set up Friday in this folder.")
    ap.add_argument("--no-shortcut", action="store_true", help="don't make a desktop shortcut")
    ap.add_argument("--check", action="store_true", help="only report what is missing")
    args = ap.parse_args()
    print("Checking this PC")
    check_pc()
    if args.check:
        lacking = [f"models/{f[0]}" for f in missing_files()]
        for name, ok in (("Python packages (.venv)", packages_ready()), ("models/wake", wake_ready()),
                         ("models/cuda", cuda_ready()), ("models/ollama", ai_ready())):
            if not ok:
                lacking.append(name)
        print("Missing:\n  " + "\n  ".join(lacking) if lacking else "Everything is in place.")
        return bool(lacking)

    voices = missing_files()
    if not ai_ready() and shutil.disk_usage(ROOT).free < FREE_DISK_GB * 2**30:
        raise Problem(f"Setup needs about {FREE_DISK_GB} GB free on this drive.")
    print("1/5 Python packages")
    if not packages_ready():
        install_packages()
    print("2/5 Voices and hearing")
    for name, url, digest in voices:
        fetch(url, MODELS / name, digest)
    print("3/5 Wake word")
    if not wake_ready():
        install_wake()
    print("4/5 NVIDIA files for hearing")
    if not cuda_ready():
        install_cuda()
    print("5/5 AI model")
    if not ai_ready():
        install_ai()
    shutil.rmtree(TEMP, ignore_errors=True)
    if not args.no_shortcut:
        subprocess.run([str(VENV_PYTHON), "-m", "friday.desktop"], cwd=ROOT, check=True)
    print("\nFriday is ready. Double-click friday-page.bat"
          + ("." if args.no_shortcut else ", or Friday on your desktop."))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Problem as e:
        print(f"\nSETUP STOPPED: {e}")
    except subprocess.CalledProcessError as e:
        print(f"\nSETUP STOPPED: this step failed: {' '.join(map(str, e.cmd))}\nRun setup again to retry.")
    except KeyboardInterrupt:
        print("\nStopped. Run setup again to continue.")
    sys.exit(1)
