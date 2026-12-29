"""The AI model: a private Ollama server that only exists while needed.

- models live on E:, all layers on the NVIDIA GPU, small context
- memory is checked first; if low, we warn instead of loading
- after a few idle minutes the model AND the server are stopped
"""
import ctypes
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from ctypes import wintypes
from pathlib import Path

import psutil

from . import config
from .safety import Refused

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateJobObjectW.restype = wintypes.HANDLE
_k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
_k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                         ctypes.c_void_p, wintypes.DWORD]
_k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
_k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.SetProcessWorkingSetSize.argtypes = [wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t]


def _new_job():
    """Windows kills everything in this job when Friday exits or crashes."""
    job = _k32.CreateJobObjectW(None, None)
    info = (ctypes.c_byte * 144)()       # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    ctypes.c_uint32.from_buffer(info, 16).value = 0x2000   # KILL_ON_JOB_CLOSE
    if not job or not _k32.SetInformationJobObject(job, 9, info, 144):
        raise OSError("could not create a job object")
    return job


def trim_memory(pid: int):
    """Hand start-up data a process no longer uses back to Windows."""
    h = _k32.OpenProcess(0x0100 | 0x0400, False, pid)   # SET_QUOTA | QUERY
    if h:
        all_ = ctypes.c_size_t(-1)
        _k32.SetProcessWorkingSetSize(h, all_, all_)
        _k32.CloseHandle(h)


def free_ram_mb() -> int:
    return psutil.virtual_memory().available // 2**20


def free_gpu_mb() -> int:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW).stdout
        return int(out.split()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return 0


class _MemStatus(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
        (n, ctypes.c_uint64) for n in ("total_phys", "avail_phys", "total_page",
                                       "avail_page", "total_virt", "avail_virt", "ext")]


def free_commit_mb() -> int:
    m = _MemStatus(length=ctypes.sizeof(_MemStatus))
    _k32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.avail_page // 2**20


def check_memory():
    ram, gpu = free_ram_mb(), free_gpu_mb()
    if ram < config.MIN_FREE_RAM_MB:
        raise Refused(
            f"Memory is too low to load the AI model: {ram} MB is free and I want "
            f"at least {config.MIN_FREE_RAM_MB} MB. Close some apps or browser tabs "
            "and try again. Simple commands still work.")
    if free_commit_mb() < config.MIN_FREE_COMMIT_MB:
        raise Refused("Windows is close to its total memory limit, so I won't load "
                      "the AI model. Close some apps and try again. "
                      "Simple commands still work.")
    if gpu < config.MIN_FREE_GPU_MB:
        raise Refused(
            f"Graphics memory is too low to load the AI model: {gpu} MB is free and "
            f"I need {config.MIN_FREE_GPU_MB} MB. Simple commands still work.")


class Model:
    def __init__(self, idle_seconds=config.IDLE_SECONDS):
        self.idle_seconds = idle_seconds
        self._lock = threading.RLock()
        self._proc = self._job = self._timer = None
        self._port = 0
        # never send local requests through a proxy
        self._http = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @property
    def loaded(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _post(self, path, body=None, timeout=90):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self._port}{path}",
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"})
        with self._http.open(req, timeout=timeout) as r:
            return json.load(r)

    def load(self):
        with self._lock:
            if self.loaded:
                return
            self.unload()
            check_memory()
            exe = shutil.which("ollama") or str(
                Path(os.environ["LOCALAPPDATA"], "Programs/Ollama/ollama.exe"))
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                self._port = s.getsockname()[1]
            env = {**os.environ,
                   "OLLAMA_HOST": f"127.0.0.1:{self._port}",
                   "OLLAMA_MODELS": str(config.MODELS_DIR),
                   "OLLAMA_CONTEXT_LENGTH": str(config.CONTEXT_TOKENS),
                   "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
                   "OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_NO_CLOUD": "1",
                   "OLLAMA_NOPRUNE": "1",
                   # Keep RAM free: put the word table on the GPU as well, and
                   # turn off the prompt cache that would otherwise live in RAM.
                   "LLAMA_ARG_OVERRIDE_TENSOR": "token_embd.weight=CUDA0",
                   "LLAMA_ARG_CACHE_RAM": "0"}
            config.LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            try:
                self._job = _new_job()
                with open(config.LOG_FILE, "wb") as log:
                    self._proc = subprocess.Popen(
                        [exe, "serve"], env=env, stdin=subprocess.DEVNULL,
                        stdout=log, stderr=log,
                        creationflags=subprocess.CREATE_NO_WINDOW)
                if not _k32.AssignProcessToJobObject(self._job, int(self._proc._handle)):
                    raise OSError("could not contain the AI server")
                self._wait_ready()
                self._ensure_text_only()
                self._post("/api/generate", self._common())    # loads the model
                info = self._post("/api/ps")["models"][0]
                if info["size_vram"] < info["size"]:
                    raise Refused("The AI model did not fit fully on the graphics "
                                  "card, so I unloaded it to protect your RAM.")
                self._trim()
            except Refused:
                self.unload()
                raise
            except Exception as e:
                self.unload()
                raise Refused(f"The AI model could not start: {e}. "
                              f"Details are in {config.LOG_FILE}.") from e
            self._touch()

    def _wait_ready(self):
        end = time.monotonic() + 30
        while True:
            try:
                self._post("/api/version", timeout=2)
                return
            except (OSError, urllib.error.URLError):
                if self._proc.poll() is not None or time.monotonic() > end:
                    raise OSError("the server did not start") from None
                time.sleep(0.2)

    def _ensure_text_only(self):
        """Make a version of the model without its image reader (saves ~900 MB).
        It shares the same file on E:, so it takes no extra disk space."""
        names = {m["name"].removesuffix(":latest")
                 for m in self._post("/api/tags")["models"]}
        if config.MODEL in names:
            return
        manifest = json.loads((config.MODELS_DIR / "manifests/registry.ollama.ai/library"
                               / config.BASE_MODEL.replace(":", "/")).read_text("utf-8"))
        weights = next(x["digest"] for x in manifest["layers"]
                       if x["mediaType"] == "application/vnd.ollama.image.model")
        self._post("/api/create", {
            "model": config.MODEL, "files": {"model.gguf": weights},
            "renderer": "qwen3.5", "parser": "qwen3.5",
            "template": "{{ .Prompt }}", "stream": False})

    @staticmethod
    def _common() -> dict:
        return {"model": config.MODEL, "stream": False, "keep_alive": -1,
                "options": {"num_ctx": config.CONTEXT_TOKENS, "num_gpu": 99,
                            "temperature": 0, "num_predict": config.REPLY_TOKENS}}

    def ask(self, messages: list[dict], schema: dict) -> str:
        with self._lock:
            self.load()
            self._stop_timer()
            try:
                out = self._post("/api/chat", {**self._common(), "think": False,
                                               "messages": messages, "format": schema})
                self._trim()
                return out["message"]["content"]
            except (OSError, KeyError, ValueError) as e:
                self.unload()
                raise Refused(f"The AI model stopped working: {e}") from e
            finally:
                if self.loaded:
                    self._touch()

    def _trim(self):
        try:
            for child in psutil.Process(self._proc.pid).children(recursive=True):
                trim_memory(child.pid)
        except psutil.Error:
            pass

    def _stop_timer(self):
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def _touch(self):
        self._stop_timer()
        t = threading.Timer(self.idle_seconds, lambda: self._idle(t))
        t.daemon = True
        self._timer = t
        t.start()

    def _idle(self, timer):
        with self._lock:
            if self._timer is timer:    # not if a new request came in meanwhile
                self.unload()

    def unload(self):
        with self._lock:
            self._stop_timer()
            helpers = []
            if self.loaded:
                try:
                    helpers = psutil.Process(self._proc.pid).children(recursive=True)
                except psutil.Error:
                    pass
            if self._job:
                _k32.TerminateJobObject(self._job, 0)
                _k32.CloseHandle(self._job)
            if self._proc:
                if self._proc.poll() is None:
                    self._proc.kill()
                self._proc.wait(10)
            psutil.wait_procs(helpers, timeout=10)   # memory is really free now
            self._proc = self._job = None
