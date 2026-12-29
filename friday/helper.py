"""A model running in its own process, so its memory is fully released when
it is closed and a crash can't take Friday down."""
import os
import queue
import struct
import subprocess
import sys
import threading

from . import config, llm


class HelperProcess:
    """Sends requests to a worker and reads back length-prefixed frames."""
    label = "The helper"

    def __init__(self, module: str, *args: str):
        self._frames: queue.Queue = queue.Queue()
        self._job = llm._new_job()
        # A venv's python.exe only launches the real one as a second process.
        # Start the real one directly, so that limits, trimming and closing
        # apply to the process that actually holds the model.
        real = getattr(sys, "_base_executable", None) or sys.executable
        self._proc = subprocess.Popen(
            [real, "-m", module, *args], cwd=config.PROJECT,
            env={**os.environ, "__PYVENV_LAUNCHER__": sys.executable},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            if not llm._k32.AssignProcessToJobObject(self._job, int(self._proc._handle)):
                raise OSError(f"could not contain {self.label}")
            threading.Thread(target=self._read, daemon=True).start()
        except Exception:
            self.close()
            raise

    def _read(self):
        pipe = self._proc.stdout
        try:
            while len(head := pipe.read(4)) == 4:
                size = struct.unpack("<I", head)[0]
                data = pipe.read(size)
                if len(data) != size:
                    break
                self._frames.put(data)
        except (OSError, ValueError):
            pass
        self._frames.put(None)          # the helper has ended

    def next(self, seconds: float) -> bytes:
        try:
            data = self._frames.get(timeout=seconds)
        except queue.Empty:
            raise OSError(f"{self.label} took too long") from None
        if data is None:
            raise OSError(f"{self.label} stopped")
        return data

    def send(self, data: bytes):
        self._proc.stdin.write(data)
        self._proc.stdin.flush()

    def trim(self):
        llm.trim_memory(self._proc.pid)

    def close(self):
        if self._job:
            llm._k32.TerminateJobObject(self._job, 0)
            llm._k32.CloseHandle(self._job)
            self._job = None
        self._proc.kill()
        self._proc.wait(10)
