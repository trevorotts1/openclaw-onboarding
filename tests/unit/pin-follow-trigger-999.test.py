#!/usr/bin/env python3
"""Guard: onboarding main pushes must dispatch 999-setup pins-follow.yml.

Design: this test does NOT pattern-match individual keys. It holds a fixed
golden copy of every top-level block of
.github/workflows/pin-follow-trigger-999.yml and compares the file's actual
blocks to it EXACTLY (only trailing whitespace is normalised; whole-line comments are ignored). Any change at
all, including quoting a key, a space before a colon, an added step, shell,
container, working-directory, runs-on, strategy, needs or env line, fails.
If you change the workflow on purpose, update the golden text below in the
same pull request.

Behavioural checks then run the real run: script against a stub gh on PATH.
"""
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
EXPECTED_ARGS = "workflow run pins-follow.yml -R trevorotts1/999-setup --ref main"
TOP_KEYS = ["name", "on", "permissions", "concurrency", "jobs"]
JOB_KEYS = ["dispatch-999-pins-follow"]

GOLDEN = {
    "on": r'''on:
  push:
    branches: [main]
  workflow_dispatch:''',
    "permissions": r'''permissions:
  contents: read''',
    "concurrency": r'''concurrency:
  group: pin-follow-trigger-999-${{ github.ref }}
  cancel-in-progress: false''',
    "jobs": r'''jobs:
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
          exit 0''',
}
GOLDEN_NAME = "name: Pin follow trigger (999-setup)"
UPDATE_MSG = (
    "the golden copy in tests/unit/pin-follow-trigger-999.test.py must be "
    "updated in the same PR, on purpose, if this change is intended"
)


def norm(text: str) -> str:
    return "\n".join(l.rstrip() for l in text.rstrip().splitlines())


def top_level_chunks(text: str):
    """Split into (key_line, chunk_text) per top-level (column 0, non-comment) line."""
    lines = text.splitlines()
    starts = [n for n, l in enumerate(lines) if l and not l[0].isspace() and not l.startswith("#")]
    out = []
    for k, n in enumerate(starts):
        end = starts[k + 1] if k + 1 < len(starts) else len(lines)
        body = [l for l in lines[n:end] if not l.lstrip().startswith("#")]
        out.append((lines[n].rstrip(), norm("\n".join(body))))
    return out


def job_keys(jobs_chunk: str):
    return [m.group(1) for m in re.finditer(r"^  (\S.*?):\s*$", jobs_chunk, re.M)]


def extract_run_script(jobs_chunk: str) -> str:
    m = re.search(r"^        run: \|\s*\n((?:(?:          .*)?\n)+)", jobs_chunk + "\n", re.M)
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
    if not WF.is_file():
        print(f"FAIL: {WF} is missing")
        return 1
    text = WF.read_text()
    errors = []
    chunks = top_level_chunks(text)
    keys = [c[0].split(":")[0] for c in chunks]
    if keys != TOP_KEYS:
        errors.append(f"top-level keys are {keys!r}, expected exactly {TOP_KEYS!r}; {UPDATE_MSG}")
    by_key = {}
    for line, body in chunks:
        by_key[line.split(":")[0]] = body
    if by_key.get("name") != GOLDEN_NAME:
        errors.append(f"name line differs from golden {GOLDEN_NAME!r}; {UPDATE_MSG}")
    for key, golden in GOLDEN.items():
        actual = by_key.get(key)
        if actual != golden:
            errors.append(f"the '{key}:' block differs from the golden copy; {UPDATE_MSG}")
    jobs_chunk = by_key.get("jobs", "")
    if job_keys(jobs_chunk) != JOB_KEYS:
        errors.append(f"jobs are {job_keys(jobs_chunk)!r}, expected exactly {JOB_KEYS!r}; {UPDATE_MSG}")

    script = extract_run_script(jobs_chunk)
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
    print("PASS: pin-follow-trigger-999 golden copy and dispatch behaviour are intact")
    return 0


if __name__ == "__main__":
    sys.exit(main())
