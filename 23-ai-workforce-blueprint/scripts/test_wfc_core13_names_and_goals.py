#!/usr/bin/env python3
"""CORE-13: names and goals reach the build.

Run: HOME=$(mktemp -d) python3 -B 23-ai-workforce-blueprint/scripts/test_wfc_core13_names_and_goals.py

Proof for build-doc unit CORE-13 (fixes requirements 3 and 10):
  * a full answer set carries the five goal answers into CUST-C's `ownerContext`
    block, verbatim: the 12-month sales win, the five-year vision, what eats the
    owner's time, the biggest frustration, what the owner loves doing;
  * the names answer reaches the build config as `agentNames`, keyed by the
    department it names (the CEO included), with a name for a team that is not
    on the list kept under `custom:<slug>`;
  * an unanswered goal is left out of the block, never written empty;
  * no names answer writes no `agentNames` key at all (never an empty object);
  * a line with no department title names no team and is left out, never
    guessed onto one;
  * everything CUST-C wrote before (the seven owner answers, the custom team,
    every config key) is still there.

The completed interview is answered through the gate itself; the five goal
answers and the names answer are then written into the gate state the way a
recorded answer sits there, because the deep-dive pack is never part of
completion (questions.v2.json `optionalDeepDivePack.rules`). Nothing is written
outside the temporary folder this file creates.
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
CONFIG = HERE / "answers_to_config.py"
REGISTRY = HERE.parent / "interview" / "questions.v2.json"

sys.path.insert(0, str(HERE))
from interview_gate import Gate, LOG_NAME, STATE_NAME  # noqa: E402

FAILS: list = []
CASES = 0

SALES_WIN = "Half a million in booked sales"
VISION = "A business that runs without me for a month"
TIME_EATER = "Quoting every job by hand"
FRUSTRATION = "Chasing invoices that are 60 days late"
LOVE = "Designing the actual programs for clients"
NAMES = ("CEO: Ava\n"
         "Marketing: Tom\n"
         "Grant Writing: Ana\n"
         "Bob")

GOAL_ANSWERS = {
    "revenue_goal_12mo": SALES_WIN,
    "five_year_vision": VISION,
    "time_drain": TIME_EATER,
    "biggest_frustration": FRUSTRATION,
    "what_you_love": LOVE,
}


def check(name: str, cond) -> None:
    global CASES
    CASES += 1
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def completed_fixture(state_dir: Path) -> None:
    """The whole interview answered through the gate (the shape a real one leaves)."""
    def g() -> Gate:
        return Gate(REGISTRY, state_dir)

    def answer(qid: str, text: str, times: int = 1) -> None:
        for _ in range(times):
            rc, _out = g().cmd_answer(qid, text, "test", None)
        if rc != 0:
            raise SystemExit(f"fixture: answering {qid} exited {rc}")

    answer("company_name", "Fixture Co")
    answer("industry", "coaching")
    answer("what_you_sell", "A coaching program and a monthly group call")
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
    answer("department_review", "keep-all")
    answer("focus_dept_1", "Twenty new leads a month")
    answer("custom_departments", "Grant Writing: finds grants and writes the applications")
    answer("special_procedure", "Refunds within 24 hours")
    answer("anything_else", "I answer email best in the morning.")
    rc, _out = g().cmd_complete_check()
    if rc != 0:
        raise SystemExit("fixture: the interview did not complete")


def record_answers(state_dir: Path, answers: dict) -> None:
    """A later recorded answer, written into the gate state the way cmd_answer stores one."""
    path = state_dir / STATE_NAME
    data = json.loads(path.read_text(encoding="utf-8"))
    for qid, value in answers.items():
        data["answers"][qid] = {"qid": qid, "value": value, "source": "test",
                                "at": "2026-12-06T00:00:00Z"}
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def run_config(state: Path, state_dir: Path, out: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-B", str(CONFIG), "--state", str(state),
                           "--state-dir", str(state_dir), "--out", str(out)],
                          capture_output=True, text=True, timeout=300)


def main() -> int:
    if not (CONFIG.is_file() and REGISTRY.is_file()):
        print("FAIL required file missing")
        return 1

    tmp_root = Path(tempfile.mkdtemp(prefix="core13-"))
    try:
        state = tmp_root / "build-state.json"
        state.write_text(json.dumps({"canonicalReconciliation": {"decisions": {}}}), encoding="utf-8")

        # ---- a full answer set: every goal and the names reach the build -------------
        sd = tmp_root / "answers"
        sd.mkdir()
        completed_fixture(sd)
        record_answers(sd, dict(GOAL_ANSWERS, agent_names=NAMES))
        out = tmp_root / "config.json"
        p = run_config(state, sd, out)
        check("a completed interview with goals and names exits 0", p.returncode == 0)
        config = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
        owner = (json.loads(state.read_text(encoding="utf-8")).get("ownerContext") or {})

        check("the 12-month sales win is in the block", owner.get("salesWin12Months") == SALES_WIN)
        check("the five-year vision is in the block", owner.get("fiveYearVision") == VISION)
        check("what eats the owner's time is in the block", owner.get("timeDrain") == TIME_EATER)
        check("the biggest frustration is in the block",
              owner.get("biggestFrustration") == FRUSTRATION)
        check("what the owner loves doing is in the block", owner.get("whatYouLove") == LOVE)

        names = config.get("agentNames")
        check("the names ride the build config", isinstance(names, dict) and names)
        check("the CEO's name is recorded under the CEO", (names or {}).get("ceo") == "Ava")
        check("a department's name is recorded under its department id",
              (names or {}).get("marketing") == "Tom")
        check("a team not on the list keeps its name under custom:<slug>",
              (names or {}).get("custom:grant-writing") == "Ana")
        check("a line with no department title names no team and is left out",
              all("bob" not in str(k).lower() for k in (names or {}))
              and "bob" not in [str(v).lower() for v in (names or {}).values()])

        # ---- nothing CUST-C wrote shrank ------------------------------------------
        check("the best customer answer is still in the block",
              owner.get("bestCustomer") == "New managers at mid-size firms")
        check("why customers choose the company is still in the block",
              owner.get("whyCustomersChooseYou") == "I did their job for ten years")
        check("the 90-day priority is still in the block",
              owner.get("priority90Days") == "Get more leads")
        check("anything else is still in the block",
              owner.get("anythingElse") == "I answer email best in the morning.")
        teams = config.get("customDepartments")
        check("the custom team still rides the build config",
              isinstance(teams, list) and teams and teams[0].get("name") == "Grant Writing")
        for key in ("company_name", "industry", "company_description", "tools",
                    "biggest_challenge", "option", "departments", "departmentGroups"):
            check(f"config still carries {key}", key in config)

        # ---- an unanswered goal is left out, never written empty -------------------
        # A fresh build state and a fresh answers folder: this is a first build.
        state_fresh = tmp_root / "build-state-fresh.json"
        state_fresh.write_text(json.dumps({"canonicalReconciliation": {"decisions": {}}}),
                               encoding="utf-8")
        sd2 = tmp_root / "answers-unanswered"
        sd2.mkdir()
        completed_fixture(sd2)
        partial = {k: v for k, v in GOAL_ANSWERS.items() if k != "what_you_love"}
        record_answers(sd2, partial)
        out2 = tmp_root / "config-unanswered.json"
        p = run_config(state_fresh, sd2, out2)
        owner2 = (json.loads(state_fresh.read_text(encoding="utf-8")).get("ownerContext") or {})
        check("an interview with one goal unanswered exits 0", p.returncode == 0)
        check("the answered goals are recorded", owner2.get("fiveYearVision") == VISION)
        check("the unanswered goal adds no key at all", "whatYouLove" not in owner2)
        check("no goal is ever written as an empty string",
              all(v != "" for v in owner2.values()))

        # ---- no names answer: no agentNames key at all -----------------------------
        namesless = json.loads(out2.read_text(encoding="utf-8")) if out2.is_file() else {}
        check("no names answer writes no agentNames key",
              "agentNames" not in namesless)

        # ---- every earlier answer still lands where CUST-C put it -------------------
        check("the recorded time-drain answer still reaches biggest_challenge",
              namesless.get("biggest_challenge") == TIME_EATER)
        check("an unanswered goal adds nothing anywhere in the config",
              "whatYouLove" not in json.dumps(namesless))

        # ---- a name kept across a rebuild, and dropped when its team is declined ------
        state_keep = tmp_root / "build-state-keep.json"
        state_keep.write_text(json.dumps({
            "canonicalReconciliation": {"decisions": {}},
            "agentNames": {"ceo": "Ava", "video": "Sam"}}), encoding="utf-8")
        sd3 = tmp_root / "answers-keep"
        sd3.mkdir()
        completed_fixture(sd3)
        out3 = tmp_root / "config-keep.json"
        p = run_config(state_keep, sd3, out3)
        kept = (json.loads(out3.read_text(encoding="utf-8")).get("agentNames") or {}) if out3.is_file() else {}
        check("a rebuild with no names answer keeps the names already recorded",
              p.returncode == 0 and kept.get("ceo") == "Ava")
        out4 = tmp_root / "config-keep-declined.json"
        state_keep2 = tmp_root / "build-state-keep-declined.json"
        state_keep2.write_text(json.dumps({
            "canonicalReconciliation": {"decisions": {
                "video": {"decision": "no", "source": "owner-interview",
                          "decidedAt": "2026-01-01T00:00:00Z", "decidedBy": "owner"}}},
            "agentNames": {"ceo": "Ava", "video": "Sam"}}), encoding="utf-8")
        p = run_config(state_keep2, sd3, out4)
        dropped = (json.loads(out4.read_text(encoding="utf-8")).get("agentNames") or {}) if out4.is_file() else {}
        check("a declined team's name is dropped, never kept for an agent that will not exist",
              p.returncode == 0 and "video" not in dropped and dropped.get("ceo") == "Ava")

        # ---- the answers log path is untouched ------------------------------------
        check("the answers log path is still recorded",
              str(config.get("_answersLog", "")).endswith(LOG_NAME) and "answers" in str(config.get("_answersLog")))
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    if FAILS:
        print(f"FAIL {len(FAILS)} of {CASES} cases: {FAILS}")
        return 1
    print(f"PASS {CASES} cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
