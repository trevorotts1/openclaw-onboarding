"""A stand-in for runner.py (U7). It writes down how it was started and what it has loaded.

Files a test may put in the run folder first: `stay` keeps it running until the file is gone,
`exit-with` holds the exit code to end with.
"""

import json
import os
import sys
import time
from pathlib import Path

run_dir = Path(sys.argv[sys.argv.index("--run-dir") + 1])
report = {
    "pid": os.getpid(),
    "arguments": sys.argv[1:],
    "folder": os.getcwd(),
    "mode": os.environ.get("PRESENTATION_MODE"),
    "own_group": os.getpgrp() == os.getpid(),
    "old_engine": sorted(m for m in sys.modules if m.split(".")[0] == "presentation_job"),
}
part = run_dir / f"new-runner-{os.getpid()}.part"
part.write_text(json.dumps(report))
part.rename(part.with_suffix(".json"))

give_up = time.time() + 30
while (run_dir / "stay").exists() and time.time() < give_up:
    time.sleep(0.05)
code = run_dir / "exit-with"
sys.exit(int(code.read_text()) if code.exists() else 0)
