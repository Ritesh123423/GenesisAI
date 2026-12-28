"""Where a program written by the model runs, whatever it says.

The program gets a folder of its own. It can read the files that were put into that folder and nothing else of the user's, it can
write only into the folder's ``output``, it has no network and cannot start another program, and it is stopped after a time.
The rules are those of the macOS sandbox, so they hold for everything the program does and not only for what it is told.
"""

from __future__ import annotations

import json
import os
import resource
import subprocess
import sys
from pathlib import Path
from typing import Any

SECONDS = 120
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


def run(script: str, folder: Path, *, writable: Path | None = None, seconds: float = SECONDS) -> tuple[bool, str]:
    """Run ``script`` (a file in ``folder``). (whether it ended well, what it printed or the error)."""
    if why := available():
        return False, why
    folder = folder.resolve()
    place = (writable or folder / "output").resolve()
    place.mkdir(parents=True, exist_ok=True)
    try:
        done = subprocess.run(["/usr/bin/sandbox-exec", "-p", rules(folder, place), sys.executable, "-I", "-B", script], cwd=folder,
                              env={"PATH": "/usr/bin:/bin", "TMPDIR": str(place), "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "2"},
                              capture_output=True, text=True, errors="replace", timeout=seconds, preexec_fn=step_back)
    except subprocess.TimeoutExpired:
        return False, f"The program ran for more than {seconds:g} seconds."
    return done.returncode == 0, (done.stdout if done.returncode == 0 else done.stderr or done.stdout)[-3000:]
