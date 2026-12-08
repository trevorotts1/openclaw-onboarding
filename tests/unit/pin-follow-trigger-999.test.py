#!/usr/bin/env python3
"""Guard: onboarding main pushes must dispatch 999-setup pins-follow.yml.

Static checks prove the wiring; behavioural checks run the real dispatch script
from the workflow with a stub "gh" first on PATH (the real gh is never called).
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
JOB = "dispatch-999-pins-follow"
STEP_NAME = "Dispatch 999-setup pins-follow.yml"
EXPECTED_ARGS = "workflow run pins-follow.yml -R trevorotts1/999-setup --ref main"


def job_block(text: str) -> str:
    m = re.search(rf"^  {re.escape(JOB)}:\s*\n((?:(?:    .*)?\n)*)", text + "\n", re.M)
    return m.group(1) if m else ""


def split_steps(job: str) -> list:
    m = re.search(r"^    steps:\s*\n(.*)", job, re.M | re.S)
    if not m:
        return []
    parts = re.split(r"^      - ", m.group(1), flags=re.M)
    # Re-indent each step's first line (after "- ") so every key of the step,
    # including a key written on the dash line, sits at 8 spaces.
    return ["        " + p for p in parts[1:]]


def push_block_lines(on_text: str):
    """Return the meaningful lines under on.push, or None when push is absent."""
    lines = on_text.splitlines()
    for n, line in enumerate(lines):
        if re.fullmatch(r"  push:\s*", line):
            body = []
            for nxt in lines[n + 1:]:
                if nxt.strip() == "" or nxt.lstrip().startswith("#"):
                    continue
                if not nxt.startswith("    "):
                    break
                body.append(nxt.strip())
            return body
    return None


def eval_if(expr: str, event: str, head_ref: str = "") -> bool:
    """Evaluate the small GitHub expression subset used in 'if:' lines."""
    e = expr.strip()
    m = re.fullmatch(r"\$\{\{(.*)\}\}", e, re.S)
    if m:
        e = m.group(1).strip()
    if e == "true":
        return True
    e = re.sub(r"startsWith\(\s*github\.head_ref\s*,\s*('[^']*')\s*\)",
               r"HEAD_REF.startswith(\1)", e)
    e = e.replace("github.event_name", "EVENT").replace("&&", " and ").replace("||", " or ")
    e = re.sub(r"!(?!=)", " not ", e)
    if not re.fullmatch(r"[A-Za-z_\s\.\(\)'=!/\-]*", e):
        raise ValueError(f"unsupported if expression: {expr}")
    return bool(eval(e, {"__builtins__": {}}, {"EVENT": event, "HEAD_REF": head_ref}))


def extract_run_script(step: str) -> str:
    m = re.search(r"^        run: \|\s*\n((?:(?:          .*)?\n)+)", step + "\n", re.M)
    return textwrap.dedent(m.group(1)) if m else ""


def run_dispatch(script: str, token) -> tuple:
    with tempfile.TemporaryDirectory() as td:
        log = Path(td) / "gh-calls.log"
        stub = Path(td) / "gh"
        stub.write_text('#!/bin/sh\necho "$@" >> "$GH_STUB_LOG"\nexit 0\n')
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
        env = {"PATH": f"{td}:/usr/bin:/bin", "GH_STUB_LOG": str(log)}
        if token is not None:
            env["GH_TOKEN"] = token
        r = subprocess.run(["bash", "-e", "-c", script], env=env, cwd=td,
                           capture_output=True, text=True, timeout=30)
        calls = log.read_text().splitlines() if log.exists() else []
        return r.returncode, r.stdout + r.stderr, calls


def main() -> int:
    if not WF.is_file():
        print(f"FAIL: {WF} is missing")
        return 1
    text = WF.read_text()
    errors = []
    on_block = re.search(r"^on:\s*\n(.*?)^\S", text + "\nx", re.S | re.M)
    on_text = on_block.group(1) if on_block else ""
    push_lines = push_block_lines(on_text)
    if push_lines is None:
        errors.append("workflow does not run on push to main")
    elif push_lines != ["branches: [main]"]:
        errors.append(f"on.push must be exactly 'branches: [main]' with no filter keys, got {push_lines!r}")
    if "secrets.PIN_FOLLOW_DISPATCH_TOKEN" not in text:
        errors.append("dispatch token secret PIN_FOLLOW_DISPATCH_TOKEN not read")

    job = job_block(text)
    if not job:
        errors.append(f"job {JOB} is missing")
    else:
        m = re.search(r"^    if:\s*(.+)$", job, re.M)
        # An absent job-level if: means the job always runs, including on pull_request.
        job_if = m.group(1) if m else "true"
        try:
            if not eval_if(job_if, "push"):
                errors.append("dispatch job 'if:' skips the job on a push to main")
            if eval_if(job_if, "pull_request", "feature"):
                errors.append("dispatch job 'if:' is false on pull_request is required, but the job would run on pull_request events")
        except Exception as exc:  # unparseable condition cannot be proven safe
            errors.append(f"dispatch job 'if:' cannot be evaluated: {exc}")
        if re.search(r"^    needs:", job, re.M):
            errors.append("dispatch job has 'needs:' and could be skipped by another job")
        steps = split_steps(job)
        idx = [i for i, s in enumerate(steps) if "name: " + STEP_NAME in s]
        if len(idx) != 1:
            errors.append(f"expected exactly one step named '{STEP_NAME}'")
        else:
            i = idx[0]
            step = steps[i]
            if re.search(r"^        if:", step, re.M):
                errors.append("dispatch step has its own 'if:' that could skip it on push")
            if not re.search(r"^        continue-on-error:\s*true\s*$", step, re.M):
                errors.append("dispatch step lacks 'continue-on-error: true'")
            if not re.search(r"^        env:\s*\n\s+GH_TOKEN:\s*\$\{\{\s*secrets\.PIN_FOLLOW_DISPATCH_TOKEN\s*\}\}",
                             step, re.M):
                errors.append("dispatch step does not pass GH_TOKEN from the secret")
            script = extract_run_script(step)
            if not script:
                errors.append("could not extract the dispatch run script")
            else:
                rc, out, calls = run_dispatch(script, None)
                if rc != 0:
                    errors.append(f"missing-secret run exited {rc}, must exit 0")
                if "::warning::" not in out:
                    errors.append("missing-secret run printed no ::warning::")
                if calls:
                    errors.append(f"missing-secret run called gh: {calls}")
                rc, out, calls = run_dispatch(script, "")
                if rc != 0:
                    errors.append(f"empty-token run exited {rc}, must exit 0")
                if "::warning::" not in out:
                    errors.append("empty-token run printed no ::warning::")
                if calls:
                    errors.append(f"empty-token run called gh: {calls}")
                rc, out, calls = run_dispatch(script, "dummy-token")
                if rc != 0:
                    errors.append(f"token-set run exited {rc}, must exit 0")
                if calls != [EXPECTED_ARGS]:
                    errors.append(f"token-set run gh calls {calls!r}, expected [{EXPECTED_ARGS!r}]")
    if errors:
        for e in errors:
            print("FAIL:", e)
        return 1
    print("PASS: pin-follow-trigger-999 wiring and dispatch behaviour are intact")
    return 0


if __name__ == "__main__":
    sys.exit(main())
