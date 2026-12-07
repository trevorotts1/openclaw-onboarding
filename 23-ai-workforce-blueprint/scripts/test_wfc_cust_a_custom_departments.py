#!/usr/bin/env python3
"""CUST-A: the team the owner needs that is not on the list, and up to three titled procedures.

Run: HOME=$(mktemp -d) python3 -B 23-ai-workforce-blueprint/scripts/test_cust_a_custom_departments.py [REPO_ROOT]

Proof for build-doc unit CUST-A:
  * the required count stays 15 -- the promise the welcome screen makes;
  * the three answers round-trip through interview_gate.py: accepted, stored, and
    still there after a cold reload of the state file;
  * the new question is asked WITH the team screen, so no owner is ever walked
    into a new step (an interview from the older registry resumes with zero
    questions).

Nothing is written outside the temporary folder this file creates.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE.parent.parent
REGISTRY = ROOT / "23-ai-workforce-blueprint" / "interview" / "questions.v2.json"
GATE = ROOT / "23-ai-workforce-blueprint" / "scripts" / "interview_gate.py"

sys.path.insert(0, str(GATE.parent))
from interview_gate import Gate, STATE_NAME  # noqa: E402

FAILS: list = []
CASES = 0

THREE_TEAMS = ("Grant Writing: finds grants and writes the applications\n"
               "Podcast Editing: cuts each episode and writes the show notes\n"
               "Bookkeeping: keeps the books and files the quarterly returns")
UNTITLED_TEAM = ("Grant Writing: finds grants and writes the applications\n"
                 "Podcast Editing: cuts each episode and writes the show notes\n"
                 "someone for the books")
THREE_PROCEDURES = ("Refunds: refund within 24 hours, no questions asked\n"
                    "Welcome: send a welcome note and book a kickoff call the same week\n"
                    "Handover: write a handover note before any client leaves")
PLAIN_PROCEDURE = "Refunds within 24 hours, no questions asked."


def check(name: str, cond) -> None:
    global CASES
    CASES += 1
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def answer_to_team_screen(sd: Path) -> None:
    """The interview answered through the gate itself, up to the team screen."""
    def g() -> Gate:
        return Gate(REGISTRY, sd)

    def answer(qid: str, text: str, times: int = 1) -> None:
        for _ in range(times):
            rc, _out = g().cmd_answer(qid, text, "test", None)
        if rc != 0:
            raise SystemExit(f"fixture: answering {qid} exited {rc}")

    answer("company_name", "Acme")
    answer("industry", "coaching")
    answer("what_you_sell", "Stuff", times=2)      # one too-short follow-up, then accepted
    answer("business_stage", "Steady customers")
    answer("ideal_customer", "New managers at mid-size firms")
    answer("unique_differentiator", "I did their job for ten years")
    answer("customer_feeling", "Relieved")
    answer("brand_descriptors", "Honest, fast, friendly")
    for qid in ("brand_evokes", "brand_voice", "brand_primary_color", "brand_logo"):
        rc, _out = g().cmd_skip(qid, False)
        if rc != 0:
            raise SystemExit(f"fixture: skipping {qid} exited {rc}")
    answer("revenue_goal_12mo", "Up to $100,000")
    answer("top_priority_90d", "Get more leads")
    answer("time_drain", "Chasing invoices")
    answer("tools_used", "Stripe|Canva")
    answer("customer_channels", "Instagram")


def main() -> int:
    if not REGISTRY.is_file() or not GATE.is_file():
        print(f"FAIL registry or gate missing: {REGISTRY} {GATE}")
        return 1
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    questions = sorted(registry["questions"], key=lambda q: q["order"])
    by_id = {q["id"]: q for q in questions}

    # ---- the registry: one optional question, asked with the team screen ----------
    new_q = by_id.get("custom_departments") or {}
    check("a custom teams question exists", "custom_departments" in by_id)
    check("it is asked with the team screen", new_q.get("askedWith") == "department_review")
    check("it is optional", new_q.get("required") is False)
    check("it is stored at canonicalReconciliation.customDepartments",
          new_q.get("storeOn") == "canonicalReconciliation.customDepartments")
    check("it holds up to three", new_q.get("maxItems") == 3)
    check("its example is name-plus-sentence", new_q.get("example") ==
          "Grant Writing: finds grants and writes the applications")
    proc_q = by_id.get("special_procedure") or {}
    check("the special procedure question holds up to three", proc_q.get("maxItems") == 3)
    check("the special procedure example shows a short title",
          str(proc_q.get("example", "")).startswith("Refunds:"))
    check("the required count in the registry stays 15",
          sum(1 for q in questions if q.get("required")) == 15)

    tmp_root = Path(tempfile.mkdtemp(prefix="cust-a-"))
    try:
        # ---- the team screen carries the new question, and the walk never stops on it
        d1 = tmp_root / "walk"
        d1.mkdir()
        answer_to_team_screen(d1)

        def g1() -> Gate:
            return Gate(REGISTRY, d1)

        rc, n = g1().cmd_next()
        check("the team screen is next", rc == 0 and n.get("id") == "department_review")
        inline = n.get("inlineQuestions") or []
        check("the team screen advertises the extra-team question",
              any(q.get("id") == "custom_departments" for q in inline))
        check("the count stays 15 on the team screen", n.get("requiredTotal") == 15)

        rc, r = g1().cmd_answer("custom_departments", THREE_TEAMS, "test", None)
        check("three titled teams are accepted while the team screen is current",
              rc == 0 and r.get("accepted") is True)
        stored = Gate(REGISTRY, d1).state["answers"].get("custom_departments") or {}
        check("all three teams survive a cold reload",
              all(name in str(stored.get("value", ""))
                  for name in ("Grant Writing:", "Podcast Editing:", "Bookkeeping:")))

        rc, r = g1().cmd_answer("department_review", "keep-all", "test", None)
        check("the team screen still answers keep-all", rc == 0)
        rc, n = g1().cmd_next()
        check("the walk moves on to focus_dept_1, never to a separate new step",
              n.get("id") == "focus_dept_1")

        # ---- three teams: shape rules ---------------------------------------------
        d2 = tmp_root / "shapes"
        d2.mkdir()
        answer_to_team_screen(d2)

        def g2() -> Gate:
            return Gate(REGISTRY, d2)

        four = THREE_TEAMS + "\nSocial Media: posts every day on every channel"
        rc, r = g2().cmd_answer("custom_departments", four, "test", None)
        check("a fourth team is refused", rc == 3 and r.get("reason") == "too-many")
        rc, r = g2().cmd_answer("custom_departments", UNTITLED_TEAM, "test", None)
        check("three teams where one has no short title is refused",
              rc == 3 and r.get("reason") == "needs-title")
        rc, r = g2().cmd_answer("custom_departments", "We need someone for grants", "test", None)
        check("one plain team needs no title", rc == 0 and r.get("accepted") is True)

        g2().cmd_answer("department_review", "keep-all", "test", None)
        g2().cmd_answer("focus_dept_1", "Twenty new leads a month", "test", None)
        rc, r = g2().cmd_answer("special_procedure", THREE_PROCEDURES, "test", None)
        check("three titled procedures are accepted", rc == 0 and r.get("accepted") is True)
        stored = Gate(REGISTRY, d2).state["answers"].get("special_procedure") or {}
        check("all three procedures survive a cold reload",
              all(title in str(stored.get("value", ""))
                  for title in ("Refunds:", "Welcome:", "Handover:")))
        rc, r = g2().cmd_complete_check()
        check("the interview completes with required answers only", rc == 0
              and r.get("requiredAnswered") == 15 and r.get("requiredTotal") == 15)

        d2b = tmp_root / "plain-procedure"
        d2b.mkdir()
        answer_to_team_screen(d2b)

        def g2b() -> Gate:
            return Gate(REGISTRY, d2b)

        g2b().cmd_answer("department_review", "keep-all", "test", None)
        g2b().cmd_answer("focus_dept_1", "Twenty new leads a month", "test", None)
        rc, r = g2b().cmd_answer("special_procedure", PLAIN_PROCEDURE, "test", None)
        check("one plain procedure with no title is still accepted", rc == 0)
        stored = Gate(REGISTRY, d2b).state["answers"].get("special_procedure") or {}
        check("the plain procedure is the stored answer", stored.get("value") == PLAIN_PROCEDURE)

        # ---- an interview started under the older registry is never asked it ------
        d3 = tmp_root / "old-registry"
        shutil.copytree(d2b, d3)
        state_path = d3 / STATE_NAME
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["registryVersion"] = "2.0.0"          # the registry the interview started on
        state_path.write_text(json.dumps(state), encoding="utf-8")
        rc, n = Gate(REGISTRY, d3).cmd_next()
        check("an interview from the older registry is never walked into the new question",
              rc == 0 and n.get("id") == "anything_else")
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    if FAILS:
        print(f"FAIL {len(FAILS)} of {CASES} cases: {FAILS}")
        return 1
    print(f"PASS {CASES} cases, registry {REGISTRY.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
