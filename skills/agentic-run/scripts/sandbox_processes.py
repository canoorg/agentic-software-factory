"""The processes a Codex session left behind, ended so that none runs on. This is tidiness and no boundary: a chain of
short-lived forks gets past it, so a worker never writes where its commit is judged and merged (`work_checkouts`).

A process cannot leave its sandbox, whatever group, session or environment it gives itself. On macOS the sandbox of a
session is the one that may write its own temporary folder and not the folder above it. On Linux it is a process
namespace that ends with the session."""
import ctypes
import os
import signal
import subprocess
import sys
import time

FILTER_PATH = 1
END_SECONDS = 10
PAUSE_SECONDS = 0.1


def sandboxed_to(folder):
    check = ctypes.CDLL("/usr/lib/libSystem.B.dylib").sandbox_check
    check.argtypes, check.restype = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int], ctypes.c_int

    def may_write(pid, path):
        return check(pid, b"file-write-data", FILTER_PATH, ctypes.c_char_p(os.fsencode(path))) == 0

    listed = subprocess.run(["/bin/ps", "-axo", "pid="], capture_output=True, text=True, timeout=30, check=True).stdout
    own = os.path.realpath(folder)
    return [pid for pid in map(int, listed.split()) if may_write(pid, own) and not may_write(pid, os.path.dirname(own))]


def end_processes(folder):
    """Ends every process of the session whose temporary folder this is; TimeoutError when one stays."""
    if sys.platform != "darwin":
        return
    deadline = time.monotonic() + END_SECONDS
    while left := sandboxed_to(folder):
        if time.monotonic() > deadline:
            raise TimeoutError("Processes of the Codex session do not end: %s" % left)
        for pid in left:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                continue
        time.sleep(PAUSE_SECONDS)
