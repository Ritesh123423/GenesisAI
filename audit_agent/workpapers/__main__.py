"""Make a working paper from the command line: python -m audit_agent.workpapers "request" file.xlsx [file.xlsx …]"""

from __future__ import annotations

import shutil
import sys
import warnings
from pathlib import Path

from . import maker


def main() -> None:
    warnings.simplefilter("ignore")
    if len(sys.argv) < 3:
        sys.exit('Usage: python -m audit_agent.workpapers "what you want" file.xlsx [more files]')
    request, files = sys.argv[1], [Path(p) for p in sys.argv[2:]]
    missing = [str(p) for p in files if not p.is_file()]
    if missing:
        sys.exit(f"Not found: {missing}")
    problem = maker.available()
    if problem:
        sys.exit(problem)
    outcome = maker.make(request, [(p, p.name) for p in files])
    if not outcome.path:
        sys.exit(f"No working paper: {outcome.error}")
    target = Path.cwd() / f"workpaper_{outcome.sheets[0].replace(' ', '_') if outcome.sheets else 'result'}.xlsx"
    shutil.move(outcome.path, target)
    print(f"\nSaved: {target}\n{len(outcome.confirmed)} figures agree with your files.")
    for point in outcome.analysis:
        print(f"- {point}")
    if outcome.faults:
        print("Still wrong, check these:\n- " + "\n- ".join(outcome.faults))


if __name__ == "__main__":
    main()
