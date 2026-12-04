#!/usr/bin/env python3
"""test_wfc_resume_fixture.py -- WFC row I-05 / invariant I8.

A client who FINISHED the interview before the change resumes with ZERO
re-asked questions after it.

The fixture is a real finished-interview state created by the interview gate
AS IT SHIPPED AT THE START PIN: the pin's own interview_gate.py answers every
question of the pin's registry into a client-shaped state directory, next to
the `.workforce-build-state.json` of a finished client (`interviewComplete`
true). The test then loads that state with the gate ON THE LANE HEAD and
asserts the resume asks nothing:

  * the pin's gate marks the fixture complete (the fixture is a genuine
    finished state, not one shaped by the current code);
  * the lane-head gate's `complete-check` still exits 0;
  * the lane-head gate's `next` returns `done: true` with no question, so
    the number of re-asked questions is exactly 0;
  * `status` keeps every answer, with an empty `missingRequired`.

A negative control deletes ONE required answer from a copy of the fixture and
asserts the lane-head gate asks for it, so the zero above cannot pass vacuously.

Run: python3 -B scripts/test_wfc_resume_fixture.py
Env: WFC_START_PIN overrides the start pin. The default is the documented
start commit (WFC_START_PIN_DEFAULT). It must not default to the merge-base of
HEAD and the base branch: on main that is HEAD itself, the fixture is then
built by the very code under test, and the invariant passes vacuously.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# The workforce-consolidation start pin (Onboarding 1fdaa68d). The fixture must
# be created by the gate as it shipped BEFORE this change.
WFC_START_PIN_DEFAULT = "1fdaa68d041a60f8f70a622094ab4a7921d4cfbf"

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
LANE_GATE = HERE / "interview_gate.py"
LANE_REGISTRY = HERE.parent / "interview" / "questions.v2.json"
S23_REL = HERE.relative_to(REPO)                       # 23-ai-workforce-blueprint/scripts
REGISTRY_REL = (LANE_REGISTRY.relative_to(REPO)).as_posix()

FAILS = []
CASES = 0


def check(name: str, cond) -> None:
    global CASES
    CASES += 1
    if cond:
        print(f"PASS {name}")
    else:
        print(f"FAIL {name}")
        FAILS.append(name)


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True)


def resolve_pin() -> str:
    explicit = os.environ.get("WFC_START_PIN", "").strip()
    if explicit:
        return explicit
    if git("cat-file", "-e", WFC_START_PIN_DEFAULT + "^{commit}").returncode == 0:
        return WFC_START_PIN_DEFAULT
    for base in ("origin/main", "main", "origin/HEAD"):
        merged = git("merge-base", "HEAD", base)
        if merged.returncode == 0 and merged.stdout.strip():
            return merged.stdout.strip()
    raise RuntimeError("cannot resolve the start pin: no base branch ref; set WFC_START_PIN")


def gate_run(gate: Path, registry: Path, state_dir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(gate), "--registry", str(registry), "--state-dir", str(state_dir), *args],
        capture_output=True, text=True)


def payload(proc: subprocess.CompletedProcess) -> dict:
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def answer_for(question: dict) -> str:
    kind = question.get("kind", "text")
    if kind == "board":
        return "keep-all"
    if kind == "color":
        return "other"
    if kind == "url":
        return "https://example.com/fixture-logo.png"
    if kind in ("choice", "multi"):
        choices = question.get("choices") or []
        return choices[0] if choices else "fixture"
    return f"Fixture answer for {question['id']} kept from the finished interview."


def main() -> int:
    if not LANE_GATE.exists() or not LANE_REGISTRY.exists():
        print(f"FAIL lane gate or registry missing: {LANE_GATE} {LANE_REGISTRY}")
        return 1

    try:
        pin = resolve_pin()
    except RuntimeError as exc:
        print(f"FAIL {exc}")
        return 1
    print(f"PIN {pin}")
    check("start pin differs from the lane head",
          pin != git("rev-parse", "HEAD").stdout.strip())

    pin_registry_text = git("show", f"{pin}:{REGISTRY_REL}")
    pin_gate_text = git("show", f"{pin}:{S23_REL.as_posix()}/interview_gate.py")
    if pin_registry_text.returncode != 0 or pin_gate_text.returncode != 0:
        print("FAIL could not read the interview registry / gate at the start pin")
        return 1

    tmp_root = Path(tempfile.mkdtemp(prefix="wfc-resume-fixture-"))
    try:
        pin_dir = tmp_root / "pin"
        pin_dir.mkdir()
        pin_gate = pin_dir / "interview_gate.py"
        pin_gate.write_text(pin_gate_text.stdout, encoding="utf-8")
        pin_registry = pin_dir / "questions.v2.json"
        pin_registry.write_text(pin_registry_text.stdout, encoding="utf-8")

        workspace = tmp_root / "home" / ".openclaw" / "workspace"
        state_dir = workspace / "company-discovery"
        state_dir.mkdir(parents=True)
        (workspace / ".workforce-build-state.json").write_text(json.dumps({
            "companySlug": "fixture-finished-client",
            "interviewComplete": True,
            "interviewCompletedAt": "2026-06-01T00:00:00Z",
            "interviewQc": {"status": "pass"},
            "departments": [{"slug": "marketing", "status": "done"}],
        }, indent=2) + "\n", encoding="utf-8")

        pin_questions = json.loads(pin_registry_text.stdout)["questions"]
        expected_answers = len(pin_questions)

        # ---- create the fixture with the gate as it shipped at the pin ----------
        for _ in range(expected_answers * 3 + 10):
            nxt = gate_run(pin_gate, pin_registry, state_dir, "next")
            body = payload(nxt)
            if nxt.returncode != 0:
                print(f"FAIL pin gate `next` exited {nxt.returncode}: {nxt.stderr.strip()[:200]}")
                break
            if body.get("done"):
                break
            qid = body.get("id")
            if not qid:
                print("FAIL pin gate `next` returned neither a question nor done")
                break
            proc = gate_run(pin_gate, pin_registry, state_dir,
                            "answer", "--qid", qid, "--text", answer_for(body), "--source", "fixture")
            if proc.returncode not in (0, 3):        # 3 = one length follow-up, retried next loop
                print(f"FAIL pin gate refused answer for {qid}: {proc.stdout.strip()[:200]}")
                break

        pin_done = gate_run(pin_gate, pin_registry, state_dir, "complete-check")
        check("fixture state is complete at the start pin", pin_done.returncode == 0
              and payload(pin_done).get("complete") is True)
        pin_status = payload(gate_run(pin_gate, pin_registry, state_dir, "status"))
        check("fixture answered every question of the pin registry",
              pin_status.get("answeredTotal") == expected_answers and not pin_status.get("missingRequired"))
        build_state = json.loads((workspace / ".workforce-build-state.json").read_text(encoding="utf-8"))
        check("fixture client has interviewComplete true", build_state.get("interviewComplete") is True)

        # ---- resume on the lane head -------------------------------------------
        lane_done = gate_run(LANE_GATE, LANE_REGISTRY, state_dir, "complete-check")
        check("lane head: finished state is still complete", lane_done.returncode == 0
              and payload(lane_done).get("complete") is True)

        lane_first = gate_run(LANE_GATE, LANE_REGISTRY, state_dir, "next")
        first_body = payload(lane_first)
        reasked = []
        if lane_first.returncode == 0 and not first_body.get("done"):
            reasked.append(first_body.get("id"))
        check("lane head: resume asks zero questions", lane_first.returncode == 0
              and first_body.get("done") is True and not reasked)

        lane_status = payload(gate_run(LANE_GATE, LANE_REGISTRY, state_dir, "status"))
        check("lane head: every prior answer survives the resume",
              lane_status.get("answeredTotal") == expected_answers)
        check("lane head: no required question is missing", not lane_status.get("missingRequired"))

        check("lane head: the re-asked count is exactly 0", len(reasked) == 0)

        # ---- negative control: the check can see a re-ask ----------------------
        control_dir = tmp_root / "control-state"
        shutil.copytree(state_dir, control_dir)
        control_state = control_dir / "interview-gate-state.json"
        state = json.loads(control_state.read_text(encoding="utf-8"))
        control_qid = "company_name"
        state["answers"].pop(control_qid, None)
        control_state.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        control_next = payload(gate_run(LANE_GATE, LANE_REGISTRY, control_dir, "next"))
        check("negative control: one deleted required answer is asked again",
              control_next.get("done") is False and control_next.get("id") == control_qid)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    if FAILS:
        print(f"FAIL {len(FAILS)} of {CASES} cases: {FAILS}")
        return 1
    print(f"PASS {CASES} cases, zero questions re-asked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
