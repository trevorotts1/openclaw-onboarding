"""F24 hash-lock gate must be green at HEAD (swept by GitHub under runner/tests)."""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parents[7]
CHECKER = REPO / "scripts" / "check-shared-script-drift.py"


def test_shared_script_hashlock_gate_is_green():
    proc = subprocess.run(
        [sys.executable, str(CHECKER), "--check"],
        capture_output=True, text=True, timeout=180, cwd=str(REPO),
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
