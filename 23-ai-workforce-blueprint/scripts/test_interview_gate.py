#!/usr/bin/env python3
"""Tests for interview_gate.py (moved out of the gate's own --selftest).

Run: python3 -B scripts/test_interview_gate.py
Prints PASS for every case, exits 0 when all pass. Nothing is written outside the
temporary folder this file creates, and the HOME folder an acceptance run hands in
(env -i HOME="$(mktemp -d)") is asserted empty at the end.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
GATE = HERE / "interview_gate.py"
REGISTRY = HERE.parent / "interview" / "questions.v2.json"

sys.path.insert(0, str(HERE))
from interview_gate import Gate, LOG_NAME, STATE_NAME  # noqa: E402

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


def run_gate(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-B", str(GATE), "--registry", str(REGISTRY), *args],
                          capture_output=True, text=True)


def main() -> int:
    if not REGISTRY.exists():
        print(f"FAIL registry missing at {REGISTRY}")
        return 1

    tmp_root = Path(tempfile.mkdtemp(prefix="interview-gate-test-"))
    home = Path(os.environ.get("HOME", ""))
    home_before = sorted(p.name for p in home.iterdir()) if home.is_dir() else []
    try:
        sd = tmp_root / "answers"
        sd.mkdir()

        def g() -> Gate:
            return Gate(REGISTRY, sd)

        rc, n = g().cmd_next(); check("first question is company_name", n["id"] == "company_name")
        rc, n2 = g().cmd_next(); check("next is idempotent", n2["id"] == "company_name")
        check("required total is 15 before any answer", n["requiredTotal"] == 15)
        rc, r = g().cmd_answer("industry", "Coaching", "test", None); check("out-of-order refused", rc == 2)
        rc, r = g().cmd_answer("company_name", "", "test", None); check("empty refused", rc == 3)
        rc, r = g().cmd_answer("company_name", "Acme", "test", None); check("4-letter company name accepted", rc == 0)
        rc, r = g().cmd_skip("industry", False); check("required skip refused", rc == 2)
        rc, r = g().cmd_answer("industry", "coaching", "test", None); check("one-word industry accepted", rc == 0)
        rc, r = g().cmd_answer("what_you_sell", "Stuff", "test", None)
        check("short answer gets one follow-up", rc == 3 and r["reason"] == "too-short")
        rc, r = g().cmd_answer("what_you_sell", "Stuff", "test", None)
        check("second short answer accepted, flagged", rc == 0 and r["shortAccepted"])
        rc, r = g().cmd_complete_check(); check("not complete early", rc == 3)

        answers = {"business_stage": "Steady customers", "ideal_customer": "New managers at mid-size firms",
                   "unique_differentiator": "I did their job for ten years", "customer_feeling": "Relieved",
                   "brand_descriptors": "Honest, fast, friendly"}
        for k, v in answers.items():
            rc, r = g().cmd_answer(k, v, "test", None); check(f"{k} accepted", rc == 0)
        for opt in ("brand_evokes", "brand_voice", "brand_primary_color", "brand_logo"):
            rc, r = g().cmd_skip(opt, False); check(f"{opt} optional skip", rc == 0)
        rc, n = g().cmd_next(); check("resume lands on revenue goal after cold reload", n["id"] == "revenue_goal_12mo")
        rc, r = g().cmd_answer("revenue_goal_12mo", "A zillion", "test", None); check("bad choice refused", rc == 3)
        for k, v in {"revenue_goal_12mo": "Up to $100,000", "top_priority_90d": "Get more leads",
                     "time_drain": "Chasing invoices", "tools_used": "Stripe|Canva",
                     "customer_channels": "Instagram"}.items():
            rc, r = g().cmd_answer(k, v, "test", None); check(f"{k} accepted", rc == 0)
        rc, r = g().cmd_answer("department_review", "whatever", "test", None)
        check("board refuses a value that is not keep-all or edited", rc == 3)
        rc, r = g().cmd_answer("department_review", "keep-all", "test", None); check("board keep-all accepted", rc == 0)
        rc, n = g().cmd_next()
        check("{team} renders Marketing for Get more leads", n["id"] == "focus_dept_1" and "Marketing department" in n["prompt"])
        rc, n = g().cmd_next("Growth"); check("--team-name overrides the map", "Growth department" in n["prompt"])
        rc, r = g().cmd_answer("focus_dept_1", "Twenty new leads a month", "test", None); check("focus_dept_1 accepted", rc == 0)
        rc, r = g().cmd_complete_check(); check("complete with required only", rc == 0 and r["requiredAnswered"] == 15)
        rc, r = g().cmd_answer("brand_logo", "https://example.com/l.png", "test", None); check("circle back to a skip", rc == 0)

        before = (sd / LOG_NAME).read_text().strip().splitlines()
        rc, r = g().cmd_answer("company_name", "Acme", "test", None)
        check("identical re-submission is a no-op", rc == 0 and r.get("duplicate"))
        after = (sd / LOG_NAME).read_text().strip().splitlines()
        check("no log line for an identical re-submission", len(after) == len(before))
        check("log holds one line per accepted answer", len(after) == len(g().state["answers"]))
        check("answers log is mode 0600", (os.stat(sd / LOG_NAME).st_mode & 0o777) == 0o600)
        check("state file is mode 0600", (os.stat(sd / STATE_NAME).st_mode & 0o777) == 0o600)

        p = g().write_handoff()
        text = p.read_text()
        keys = ["status:", "next_question_number:", "last_question_number:", "total_questions_answered:",
                "total_questions_estimated:", "skipped_questions:", "started_date:", "last_updated:"]
        starts = [ln.split(" ")[0] for ln in text.splitlines()]
        check("handoff holds the eight keys at line starts", all(k in starts for k in keys))
        check("handoff says ready and 15 planned",
              "status: ready" in text.splitlines() and "total_questions_estimated: 15" in text.splitlines())

        # a torn last line in the answers log must not stop `next` or `status`
        with (sd / LOG_NAME).open("a", encoding="utf-8") as fh:
            fh.write('{"qid": "torn", "val')
        rc, n = g().cmd_next(); check("torn log line does not stop next", rc == 0)
        rc, s = g().cmd_status(); check("torn log line does not stop status", rc == 0)

        # two processes answering the same question at once -> exactly one log line
        d2 = tmp_root / "concurrent"
        d2.mkdir()
        cmd = [sys.executable, "-B", str(GATE), "--registry", str(REGISTRY), "--state-dir", str(d2),
               "answer", "--qid", "company_name", "--text", "Acme", "--source", "test"]
        procs = [subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(6)]
        codes = [p.wait() for p in procs]
        for p in procs:
            p.stdout.close()
            p.stderr.close()
        lines = (d2 / LOG_NAME).read_text().strip().splitlines()
        check("six concurrent identical answers all exit 0", codes == [0] * 6)
        check("six concurrent identical answers leave exactly one log line", len(lines) == 1)

        # an unreadable state file is a TOOLING error (exit 1), never "not complete" (exit 3)
        d3 = tmp_root / "unreadable"
        d3.mkdir()
        (d3 / STATE_NAME).write_text("{ this is not json", encoding="utf-8")
        p = run_gate("--state-dir", str(d3), "complete-check")
        check("unreadable state -> exit 1, not 3", p.returncode == 1)
        p = run_gate("--state-dir", str(d3), "next")
        out = json.loads(p.stdout or "{}")
        check("unreadable state says undetermined, never 'not answered'", out.get("undetermined") is True)
        missing = tmp_root / "no-such-registry.json"
        p = subprocess.run([sys.executable, "-B", str(GATE), "--registry", str(missing),
                            "--state-dir", str(d3), "next"], capture_output=True, text=True)
        check("missing registry -> exit 1", p.returncode == 1)

        # I4: the board answer "edited" is accepted ONLY with a non-empty decisions object.
        # At the start pin a bare "edited" was accepted (rc 0) and --decisions did not exist,
        # so this block fails there and passes on the fix.
        d4 = tmp_root / "board"
        d4.mkdir()

        def g4() -> Gate:
            return Gate(REGISTRY, d4)

        for k, v in (("company_name", "Acme"), ("industry", "coaching"), ("what_you_sell", "Stuff")):
            g4().cmd_answer(k, v, "test", None)
        g4().cmd_answer("what_you_sell", "Stuff", "test", None)   # second short answer accepted
        for k, v in {"business_stage": "Steady customers", "ideal_customer": "New managers at mid-size firms",
                     "unique_differentiator": "I did their job for ten years", "customer_feeling": "Relieved",
                     "brand_descriptors": "Honest, fast, friendly"}.items():
            g4().cmd_answer(k, v, "test", None)
        for opt in ("brand_evokes", "brand_voice", "brand_primary_color", "brand_logo"):
            g4().cmd_skip(opt, False)
        for k, v in {"revenue_goal_12mo": "Up to $100,000", "top_priority_90d": "Get more leads",
                     "time_drain": "Chasing invoices", "tools_used": "Stripe|Canva",
                     "customer_channels": "Instagram"}.items():
            g4().cmd_answer(k, v, "test", None)
        rc, n = g4().cmd_next()
        check("board question reached for the edited rule", n["id"] == "department_review")

        rc, r = g4().cmd_answer("department_review", "edited", "test", None)
        check("edited refused without a decisions object", rc == 2 and r.get("reason") == "edited-needs-decisions")
        p = subprocess.run([sys.executable, "-B", str(GATE), "--registry", str(REGISTRY),
                            "--state-dir", str(d4), "answer", "--qid", "department_review",
                            "--text", "edited", "--source", "test", "--decisions", "{}"],
                           capture_output=True, text=True)
        check("edited refused with an empty decisions object",
              p.returncode == 2 and json.loads(p.stdout or "{}").get("reason") == "edited-needs-decisions")
        rc, r = g4().cmd_answer("department_review", "keep-all", "test", None)
        check("keep-all still accepted with no decisions object", rc == 0)

        dec = {"sales-partnerships": {"decision": "no", "source": "owner-interview"}}
        p = subprocess.run([sys.executable, "-B", str(GATE), "--registry", str(REGISTRY),
                            "--state-dir", str(d4), "answer", "--qid", "department_review",
                            "--text", "edited", "--source", "test", "--decisions", json.dumps(dec)],
                           capture_output=True, text=True)
        out = json.loads(p.stdout or "{}")
        check("edited accepted with a non-empty decisions object (CLI)", p.returncode == 0 and out.get("accepted"))
        stored = (Gate(REGISTRY, d4).state["answers"].get("department_review") or {}).get("decisions")
        check("accepted decisions object is stored on the answer", stored == dec)

        # I4 FOLLOW-UP (SUP-1796395900 MF-1) + FX-01: the Command Center sends `edited`
        # with NO --decisions; DepartmentBoard writes the board's decisions into the
        # workspace build state (canonicalReconciliation.decisions) BEFORE it answers.
        # The gate accepts that non-empty record as the owner's edit. With nothing saved
        # (empty or absent) the web team-screen Continue means "no change" and continues
        # as keep-all (FX-01); Telegram has no team screen, so it still refuses.
        # These runs use the EXACT argument list CC's runGate builds.
        registry_questions = json.loads(REGISTRY.read_text(encoding="utf-8"))["questions"]
        clean_env = {k: v for k, v in os.environ.items()
                     if k not in ("WORKFORCE_BUILD_STATE_FILE", "ZHC_STATE_FILE",
                                  "WORKFORCE_BUILD_STATE_PATH")}

        def seed_board_workspace(ws_dir: Path) -> Path:
            sdir = ws_dir / "company-discovery"
            sdir.mkdir(parents=True)
            answers = {q["id"]: {"qid": q["id"], "value": "seeded", "at": "2026-01-01T00:00:00Z",
                                 "source": "test"}
                       for q in registry_questions if q["order"] < 18}
            (sdir / STATE_NAME).write_text(json.dumps(
                {"version": 1, "answers": answers, "skipped": [], "unsure": [], "attempts": {}}),
                encoding="utf-8")
            return sdir

        def cc_edited(sdir: Path) -> subprocess.CompletedProcess:
            return subprocess.run(
                [sys.executable, "-B", str(GATE), "--registry", str(REGISTRY),
                 "--state-dir", str(sdir), "answer", "--qid", "department_review",
                 "--text", "edited", "--source", "web"],
                capture_output=True, text=True, env=clean_env)

        ws5 = tmp_root / "cc-ws-decided"
        sd5 = seed_board_workspace(ws5)
        dec5 = {"sales-partnerships": {"decision": "no", "source": "owner-interview"}}
        (ws5 / ".workforce-build-state.json").write_text(json.dumps(
            {"canonicalReconciliation": {"decisions": dec5}}), encoding="utf-8")
        p = cc_edited(sd5)
        out = json.loads(p.stdout or "{}")
        check("CC's exact 'edited' answer accepted from the build-state decisions",
              p.returncode == 0 and out.get("accepted") is True)
        stored5 = (Gate(REGISTRY, sd5).state["answers"].get("department_review") or {}).get("decisions")
        check("build-state decisions object is stored on the answer", stored5 == dec5)

        ws6 = tmp_root / "cc-ws-empty"
        sd6 = seed_board_workspace(ws6)
        (ws6 / ".workforce-build-state.json").write_text(json.dumps(
            {"canonicalReconciliation": {"decisions": {}}}), encoding="utf-8")
        p = cc_edited(sd6)
        st6 = json.loads((sd6 / STATE_NAME).read_text(encoding="utf-8"))
        check("web edited with an empty decisions object continues as keep-all (FX-01)",
              p.returncode == 0
              and (st6["answers"].get("department_review") or {}).get("value") == "keep-all")

        sd7 = seed_board_workspace(tmp_root / "cc-ws-missing")
        p = cc_edited(sd7)
        st7 = json.loads((sd7 / STATE_NAME).read_text(encoding="utf-8"))
        check("web edited with no build state continues as keep-all (FX-01)",
              p.returncode == 0
              and (st7["answers"].get("department_review") or {}).get("value") == "keep-all")


        # the platform workspace resolver: environment first, then $HOME/.openclaw/workspace
        p = subprocess.run([sys.executable, "-B", "-c",
                            "import sys; sys.path.insert(0, sys.argv[1]); import interview_gate as g;"
                            " print(g.default_state_dir())",
                            str(HERE)],
                           capture_output=True, text=True,
                           env={"HOME": str(tmp_root / "fake-home"), "PATH": os.environ.get("PATH", ""),
                                "OPENCLAW_WORKSPACE_PATH": str(tmp_root / "ws")})
        check("default state dir follows OPENCLAW_WORKSPACE_PATH",
              p.returncode == 0 and p.stdout.strip() == str(tmp_root / "ws" / "company-discovery"))
        p = subprocess.run([sys.executable, "-B", "-c",
                            "import sys; sys.path.insert(0, sys.argv[1]); import interview_gate as g;"
                            " print(g.default_state_dir())",
                            str(HERE)],
                           capture_output=True, text=True,
                           env={"HOME": str(tmp_root / "fake-home"), "PATH": os.environ.get("PATH", ""),
                                "OPENCLAW_WORKSPACE_ROOT": str(tmp_root / "ws2")})
        check("default state dir follows OPENCLAW_WORKSPACE_ROOT",
              p.returncode == 0 and p.stdout.strip() == str(tmp_root / "ws2" / "company-discovery"))

        # nothing NEW was written into the HOME folder handed in by the acceptance run
        home_entries = sorted(p.name for p in home.iterdir()) if home.is_dir() else []
        check("HOME folder stays empty", home_entries == home_before)

        # ---- the team screen's Continue (FX-01) ------------------------------------------
        # Command Center sends `answer --qid department_review --text edited --source web`
        # with no --decisions: the page saved each change to the build state first.
        def board_answer(payload: dict) -> str:
            kind = payload.get("kind", "text")
            if kind in ("choice", "multi"):
                return (payload.get("choices") or ["fixture"])[0]
            if kind == "url":
                return "https://example.com/fixture-logo.png"
            if kind == "board":
                return "keep-all"
            if kind == "color":
                return "other"
            return "A fixture answer long enough for the gate to accept it."

        base = tmp_root / "ws0" / "company-discovery"
        base.mkdir(parents=True)
        for _ in range(60):
            p = run_gate("--state-dir", str(base), "next")
            body = json.loads(p.stdout or "{}")
            if body.get("done") or body.get("id") == "department_review":
                break
            ans = run_gate("--state-dir", str(base), "answer", "--qid", body["id"],
                           "--text", board_answer(body), "--source", "test")
            if ans.returncode not in (0, 3):
                break

        def board_box(name: str, decisions=None, unreadable: bool = False) -> Path:
            folder = tmp_root / name / "company-discovery"
            shutil.copytree(base, folder)
            if unreadable:
                (folder.parent / ".workforce-build-state.json").write_text("{ this is not json")
            elif decisions is not None:
                (folder.parent / ".workforce-build-state.json").write_text(json.dumps(
                    {"canonicalReconciliation": {"decisions": decisions}}))
            return folder

        one_decision = {"video": {"decision": "no", "source": "owner-interview"}}
        ws1 = board_box("ws1")
        p = run_gate("--state-dir", str(ws1), "answer", "--qid", "department_review",
                     "--text", "edited", "--source", "web")
        check("team screen Continue with no change exits 0", p.returncode == 0)
        st = json.loads((ws1 / STATE_NAME).read_text(encoding="utf-8"))
        check("team screen Continue with no change stores keep-all",
              (st["answers"].get("department_review") or {}).get("value") == "keep-all")

        ws2 = board_box("ws2")
        p = run_gate("--state-dir", str(ws2), "answer", "--qid", "department_review",
                     "--text", "edited", "--source", "telegram")
        body = json.loads(p.stdout or "{}")
        check("Telegram edited with no saved decision is refused",
              p.returncode == 2 and body.get("reason") == "edited-needs-decisions")

        ws3 = board_box("ws3", one_decision)
        p = run_gate("--state-dir", str(ws3), "answer", "--qid", "department_review",
                     "--text", "edited", "--source", "web")
        st = json.loads((ws3 / STATE_NAME).read_text(encoding="utf-8"))
        nxt = json.loads(run_gate("--state-dir", str(ws3), "next").stdout or "{}")
        check("team screen Continue with a saved change is accepted as edited",
              p.returncode == 0 and (st["answers"].get("department_review") or {}).get("value") == "edited")
        check("after the saved change next is focus_dept_1", nxt.get("id") == "focus_dept_1")

        ws4 = board_box("ws4", one_decision)
        p = run_gate("--state-dir", str(ws4), "answer", "--qid", "department_review",
                     "--text", "edited", "--source", "telegram")
        check("Telegram edited with a saved change is accepted", p.returncode == 0)

        ws5 = board_box("ws5", unreadable=True)
        p = run_gate("--state-dir", str(ws5), "answer", "--qid", "department_review",
                     "--text", "edited", "--source", "telegram")
        check("an unreadable build state refuses (exit 2), never a tooling error", p.returncode == 2)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    if FAILS:
        print(f"FAIL {len(FAILS)} of {CASES} cases: {FAILS}")
        return 1
    print(f"PASS {CASES} cases, registry {REGISTRY.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
