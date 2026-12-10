#!/usr/bin/env python3
"""Guard: onboarding main pushes must dispatch 999-setup pins-follow.yml.

Design: this test reads .github/workflows/pin-follow-trigger-999.yml and
.github/workflows/pin-follow-trigger-999-guard.yml as raw BYTES and requires
each to be byte-for-byte identical to the golden copy held below. There is no
splitting, stripping, comment skipping or any other normalisation. Any
difference at all (a comment, a space, a form feed, a no-break space, a tab)
fails. If you change a workflow on purpose, update the golden copy and its
sha256 below in the same pull request.

The dispatch workflow no longer runs on pull_request, so this test also checks
it is printable ASCII plus newline only and parses as YAML before merge.

Behavioural checks then run the real run: script against a stub gh on PATH.
"""
import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows" / "pin-follow-trigger-999.yml"
GUARD = ROOT / ".github" / "workflows" / "pin-follow-trigger-999-guard.yml"
EXPECTED_ARGS = "workflow run pins-follow.yml -R trevorotts1/999-setup --ref main"
UPDATE_MSG = (
    "the golden copy (and its sha256) in tests/unit/pin-follow-trigger-999.test.py "
    "must be updated in the same PR, on purpose, if this change is intended"
)

DISPATCH_SHA256 = "413afdc6f60bb9d43dd52f9377320d19f8a54695e3cfd9421eab28ff4dd883dc"
GUARD_SHA256 = "22730de1192e5c06ee64a79b7d08411f0151065a5d135522ff85319554f7820e"

DISPATCH_GOLDEN = r'''name: Pin follow trigger (999-setup)

# Event-driven pin following. The 999-setup helper pins follow onboarding main.
# On 2026-12-06 GitHub silently skipped the hourly schedules for 9-11 hours and
# the pins went stale. The moment onboarding main moves, this workflow tells
# 999-setup to run its pins-follow.yml right away. The hourly schedules in both
# repos stay as a backup only.
#
# Needs a secret named PIN_FOLLOW_DISPATCH_TOKEN: a token allowed to run
# workflows in trevorotts1/999-setup (fine-grained token, Actions: read and
# write on that repo). When it is missing this job prints a plain warning and
# succeeds, so it can never turn main red.
#
# The guard test for this file runs from pin-follow-trigger-999-guard.yml.
#
# Security note: no event field (title, body, branch name, commit message)
# reaches a shell. The only value used is the secret, passed through env.

on:
  push:
    branches: [main]
  workflow_dispatch:

permissions:
  contents: read

concurrency:
  group: pin-follow-trigger-999-${{ github.ref }}
  cancel-in-progress: false

jobs:
  dispatch-999-pins-follow:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - name: Dispatch 999-setup pins-follow.yml
        continue-on-error: true
        env:
          GH_TOKEN: ${{ secrets.PIN_FOLLOW_DISPATCH_TOKEN }}
        run: |
          if [ -z "${GH_TOKEN}" ]; then
            echo "::warning::Secret PIN_FOLLOW_DISPATCH_TOKEN is not set, so 999-setup pins-follow.yml was NOT triggered. Pins fall back to the hourly schedule until the secret is added."
            exit 0
          fi
          if gh workflow run pins-follow.yml -R trevorotts1/999-setup --ref main; then
            echo "Dispatched trevorotts1/999-setup pins-follow.yml"
          else
            echo "::warning::Dispatch to trevorotts1/999-setup pins-follow.yml failed. The hourly schedule is the backup."
          fi
          exit 0
'''.encode("ascii")

GUARD_GOLDEN = r'''name: Pin follow trigger guard (999-setup)

# Runs the guard test for pin-follow-trigger-999.yml. The test compares that
# workflow to a golden copy written inside the test, so any edit to the
# workflow must update the test in the same pull request, on purpose.

on:
  pull_request:
    paths:
      - .github/workflows/pin-follow-trigger-999.yml
      - .github/workflows/pin-follow-trigger-999-guard.yml
      - tests/unit/pin-follow-trigger-999.test.py
  push:
    branches: [main]
    paths:
      - .github/workflows/pin-follow-trigger-999.yml
      - .github/workflows/pin-follow-trigger-999-guard.yml
      - tests/unit/pin-follow-trigger-999.test.py

permissions:
  contents: read

jobs:
  guard:
    if: ${{ (startsWith(github.head_ref, 'batch/') || github.event_name != 'pull_request') }}
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@v4
      - name: Trigger wiring guard
        run: python3 -I tests/unit/pin-follow-trigger-999.test.py
'''.encode("ascii")


def first_difference(actual: bytes, golden: bytes) -> str:
    n = min(len(actual), len(golden))
    off = next((i for i in range(n) if actual[i] != golden[i]), n)
    line = actual[:off].count(b"\n") + 1
    a = actual[off:off + 1]
    g = golden[off:off + 1]
    return (f"first differing byte offset {off} (line {line}): "
            f"file has {a!r}, golden has {g!r}; file length {len(actual)}, "
            f"golden length {len(golden)}")


def check_exact(path: Path, golden: bytes, sha: str, errors: list) -> bytes:
    if not path.is_file():
        errors.append(f"{path} is missing")
        return b""
    actual = path.read_bytes()
    if hashlib.sha256(golden).hexdigest() != sha:
        errors.append(f"internal: golden bytes for {path.name} do not match their sha256")
    if actual != golden:
        errors.append(f"{path.name} is not byte-for-byte identical to the golden copy: "
                      f"{first_difference(actual, golden)}; {UPDATE_MSG}")
    return actual


def check_ascii(name: str, data: bytes, errors: list) -> None:
    for i, b in enumerate(data):
        if b == 0x0A or 0x20 <= b <= 0x7E:
            continue
        line = data[:i].count(b"\n") + 1
        errors.append(f"{name} has a forbidden byte 0x{b:02x} at offset {i} (line {line}); "
                      "only printable ASCII and newline are allowed")
        return


def check_yaml(name: str, data: bytes, errors: list) -> None:
    text = data.decode("ascii", "replace")
    try:
        import yaml  # type: ignore
    except ImportError:
        yaml = None
    if yaml is not None:
        try:
            doc = yaml.safe_load(text)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name} is not valid YAML: {exc}")
            return
        if not isinstance(doc, dict) or "jobs" not in doc:
            errors.append(f"{name} parsed as YAML but has no jobs mapping")
        return
    # Minimal structural check when PyYAML is not importable.
    if "\t" in text:
        errors.append(f"{name} contains a tab")
    top = [l.split(":")[0] for l in text.split("\n") if l and l[0] not in " #"]
    if not top or top[0] != "name" or "jobs" not in top or "on" not in top:
        errors.append(f"{name} fails the minimal structural check (top-level keys {top!r})")


def extract_run_script(text: str) -> str:
    m = re.search(r"^        run: \|\s*\n((?:(?:          .*)?\n)+)", text + "\n", re.M)
    return textwrap.dedent(m.group(1)) if m else ""


def run_dispatch(script: str, token) -> tuple:
    with tempfile.TemporaryDirectory() as td:
        log = Path(td) / "gh-calls.log"
        tok = Path(td) / "gh-token.log"
        stub = Path(td) / "gh"
        stub.write_text(
            '#!/bin/sh\necho "$@" >> "$GH_STUB_LOG"\n'
            'printf "%s" "$GH_TOKEN" >> "$GH_STUB_TOKEN_LOG"\nexit 0\n'
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
        env = {"PATH": f"{td}:/usr/bin:/bin", "GH_STUB_LOG": str(log),
               "GH_STUB_TOKEN_LOG": str(tok)}
        if token is not None:
            env["GH_TOKEN"] = token
        r = subprocess.run(["bash", "-e", "-c", script], env=env, cwd=td,
                           capture_output=True, text=True, timeout=30)
        calls = log.read_text().splitlines() if log.exists() else []
        seen = tok.read_text() if tok.exists() else None
        return r.returncode, r.stdout + r.stderr, calls, seen


def main() -> int:
    errors = []
    actual = check_exact(WF, DISPATCH_GOLDEN, DISPATCH_SHA256, errors)
    check_exact(GUARD, GUARD_GOLDEN, GUARD_SHA256, errors)
    if actual:
        check_ascii(WF.name, actual, errors)
        check_yaml(WF.name, actual, errors)
    script = extract_run_script(actual.decode("ascii", "replace")) if actual else ""
    if not script:
        errors.append("could not extract the dispatch run script")
    else:
        for label, tok in (("unset", None), ("empty", "")):
            rc, out, calls, _ = run_dispatch(script, tok)
            if rc != 0:
                errors.append(f"{label}-token run exited {rc}, must exit 0")
            if "::warning::" not in out:
                errors.append(f"{label}-token run printed no ::warning::")
            if calls:
                errors.append(f"{label}-token run called gh: {calls}")
        rc, out, calls, seen = run_dispatch(script, "dummy-token-value")
        if rc != 0:
            errors.append(f"token-set run exited {rc}, must exit 0")
        if calls != [EXPECTED_ARGS]:
            errors.append(f"token-set run gh calls {calls!r}, expected [{EXPECTED_ARGS!r}]")
        if seen != "dummy-token-value":
            errors.append(f"gh did not receive the token value, saw {seen!r}")
    if errors:
        for e in errors:
            print("FAIL:", e)
        return 1
    print("PASS: pin-follow-trigger-999 byte-exact golden copies and dispatch behaviour are intact")
    return 0


if __name__ == "__main__":
    sys.exit(main())
