#!/usr/bin/env python3
"""tests/unit/check-cc-token-parity.test.py — ORDER F13 proof.

Two directions, hermetic (a temp HOME, no real store is ever read):

  1. every store carries one value      -> check exits 0
  2. the Command Center's .env.local
     carries a different value          -> check exits 1 AND prints only store
                                           labels, never a credential value

On `main` this file fails at import time: `scripts/check-cc-token-parity.py`
does not exist there. That is the main-fails / branch-passes proof.

Run: python3 tests/unit/check-cc-token-parity.test.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CHECK = REPO_ROOT / "scripts" / "check-cc-token-parity.py"

PASS = 0
FAIL = 0


def ok(msg: str) -> None:
    global PASS
    PASS += 1
    print(f"PASS: {msg}")


def bad(msg: str) -> None:
    global FAIL
    FAIL += 1
    print(f"FAIL: {msg}", file=sys.stderr)


def write_store(p: Path, value: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"MC_API_TOKEN={value}\n", encoding="utf-8")


def run_check(home: Path) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "MC_API_TOKEN"}
    env["HOME"] = str(home)
    return subprocess.run(
        [sys.executable, "-I", str(CHECK)],
        capture_output=True, text=True, env=env, timeout=30,
    )


def main() -> int:
    if not CHECK.is_file():
        bad(f"{CHECK} missing — this is the main-fails case")
        return 1

    st = subprocess.run([sys.executable, "-I", str(CHECK), "--self-test"],
                        capture_output=True, text=True, timeout=60)
    if st.returncode == 0:
        ok("script --self-test passes (agree=0, split=1, no value printed)")
    else:
        bad(f"--self-test exit {st.returncode}: {st.stdout}{st.stderr}")

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        write_store(home / ".openclaw" / "secrets" / ".env", "one-value-aaa")
        write_store(home / "clawd" / "secrets" / ".env", "one-value-aaa")
        write_store(home / "projects" / "mission-control" / ".env.local", "one-value-aaa")
        r = run_check(home)
        if r.returncode == 0:
            ok("three agreeing stores -> exit 0")
        else:
            bad(f"agreeing stores gave exit {r.returncode}: {r.stdout}{r.stderr}")

        write_store(home / "projects" / "mission-control" / ".env.local", "other-value-bbb")
        r = run_check(home)
        printed = r.stdout + r.stderr
        if r.returncode != 1:
            bad(f"split stores gave exit {r.returncode}, want 1: {printed}")
        elif "one-value-aaa" in printed or "other-value-bbb" in printed:
            bad("split output leaked a credential value")
        elif "cc:mission-control/.env.local" not in printed:
            bad(f"split output did not name the disagreeing store: {printed}")
        else:
            ok("split stores -> exit 1, labels only, names the Command Center store")

    print(f"\n{PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
