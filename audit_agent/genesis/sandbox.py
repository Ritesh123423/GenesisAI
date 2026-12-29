"""Where a program written by the model runs, whatever it says.

The program gets a folder of its own. It can read the files that were put into that folder and nothing else of the user's, it can
write only into the folder's ``output``, it has no network and cannot start another program, and it is stopped after a time or when it
takes too much memory, with every copy it made of itself. The rules are those of the macOS sandbox, so they hold for everything the
program does and not only for what it is told.
"""

from __future__ import annotations

import ctypes
import json
import os
import resource
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

SECONDS = 120
MEMORY_GB = 4.0        # all processes of one program together; the Mac has 16 GB, and the user is working on it
_LOOK_EVERY = 0.05     # seconds between two looks at the memory
_PRIVATE = ("/Users", "/Volumes", "/Network", "/private/tmp", "/private/var/folders", "/private/var/root", "/private/var/db", "/private/var/log", "/private/etc/ssh", "/Library/Keychains", "/Library/Preferences")


def step_back() -> None:
    """Below the apps the user is working in, and with a limit on processor time and on the size of a file."""
    try:
        os.nice(10)
    except OSError:
        pass
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (300_000_000, 300_000_000))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (OSError, ValueError):
        pass


def available() -> str:
    """Empty when programs can run here, else the reason why not."""
    return "" if Path("/usr/bin/sandbox-exec").exists() else "programs can only be run in the macOS sandbox, which this computer does not have"


def rules(folder: Path, writable: Path) -> str:
    """The sandbox profile. Later rules win over earlier ones, so what is allowed again stands after what is denied."""
    def quote(p: Any) -> str:
        return json.dumps(str(p))
    homes = {Path(sys.prefix), Path(sys.base_prefix), Path(sys.executable).resolve().parent.parent}
    return f"""(version 1)
(allow default)
(deny network*)
(deny mach-lookup)
(deny appleevent-send)
(deny process-exec*)
(allow process-exec* (subpath {quote(Path(sys.base_prefix).resolve())}) (literal {quote(sys.executable)}) (literal {quote(Path(sys.executable).resolve())}))
(deny file-write*)
(allow file-write* (subpath {quote(writable)}) (literal "/dev/null"))
(deny file-read-data {' '.join(f'(subpath {quote(p)})' for p in _PRIVATE)})
(allow file-read-data {' '.join(f'(subpath {quote(p)})' for p in sorted(homes))} (subpath {quote(folder)}))"""


class _Usage(ctypes.Structure):
    """rusage_info_v0 of <sys/resource.h>. The footprint is what Activity Monitor shows as Memory, compressed pages included."""
    _fields_ = [("uuid", ctypes.c_uint8 * 16), *((n, ctypes.c_uint64) for n in (
        "user_time", "system_time", "idle_wakeups", "interrupt_wakeups", "pageins", "wired", "resident", "footprint", "started", "exited"))]


_GROUP_ONLY = 2        # PROC_PGRP_ONLY of <sys/proc_info.h>


class _Watch:
    """The processes of one program: its group, and what a member of it started."""

    def __init__(self, leader: int) -> None:
        self.leader, self.seen = leader, {leader}
        self.system: Any = ctypes.CDLL("/usr/lib/libproc.dylib")

    def _list(self, call: str, *what: int) -> list[int]:
        room = (ctypes.c_int32 * 1024)()
        getattr(self.system, call)(*what, ctypes.byref(room), ctypes.sizeof(room))
        return [p for p in room if p > 0]

    def members(self) -> set[int]:
        found = set(self._list("proc_listpids", _GROUP_ONLY, self.leader))
        for p in list(self.seen | found):              # a child that left the group is still the child of one of them
            found.update(self._list("proc_listchildpids", p))
        self.seen |= found
        return found

    def gigabytes(self) -> float:
        held = 0
        for p in self.members():
            use = _Usage()
            if self.system.proc_pid_rusage(p, 0, ctypes.byref(use)) == 0:
                held += use.footprint
        return held / 1e9

    def stop(self) -> None:
        """The whole group at once, and then whoever left it."""
        self.members()
        try:
            os.killpg(self.leader, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        for p in self.seen - {self.leader}:
            try:
                os.kill(p, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass


def _end_of(file: Any) -> str:
    file.seek(0, os.SEEK_END)
    file.seek(max(0, file.tell() - 12000))
    return file.read().decode("utf-8", errors="replace")[-3000:]


def run(script: str, folder: Path, *, writable: Path | None = None, seconds: float = SECONDS, memory_gb: float = MEMORY_GB) -> tuple[bool, str]:
    """Run ``script`` (a file in ``folder``). (whether it ended well, what it printed or the error)."""
    if why := available():
        return False, why
    folder = folder.resolve()
    place = (writable or folder / "output").resolve()
    place.mkdir(parents=True, exist_ok=True)
    stopped = ""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:      # files, so that a program that prints without end fills no memory
        program = subprocess.Popen(["/usr/bin/sandbox-exec", "-p", rules(folder, place), sys.executable, "-I", "-B", script], cwd=folder,
                                   env={"PATH": "/usr/bin:/bin", "TMPDIR": str(place), "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "2"},
                                   stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True, preexec_fn=step_back)
        watch, ends = _Watch(program.pid), time.monotonic() + seconds
        try:
            while program.poll() is None and not stopped:
                if time.monotonic() > ends:
                    stopped = f"The program ran for more than {seconds:g} seconds."
                elif watch.gigabytes() > memory_gb:
                    stopped = f"The program was stopped because it took more than {memory_gb:g} GB of memory."
                else:
                    time.sleep(_LOOK_EVERY)
        finally:
            watch.stop()                               # also when it ended well: nothing it started may run on
            program.wait()
        if stopped:
            return False, stopped
        said = _end_of(out) if program.returncode == 0 else _end_of(err) or _end_of(out)
    return program.returncode == 0, said
