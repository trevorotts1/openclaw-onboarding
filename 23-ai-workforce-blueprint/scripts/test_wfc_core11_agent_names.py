#!/usr/bin/env python3
"""CORE-11: the optional names question, and "or a helper".

Run: HOME=$(mktemp -d) python3 -B 23-ai-workforce-blueprint/scripts/test_wfc_core11_agent_names.py [REPO_ROOT]

Proof for build-doc unit CORE-11 (section 7D.3):
  * a names question exists, is optional, is asked with the team screen and is
    stored at company.agentNames;
  * CUST-A's custom-team question now says "a team or a helper";
  * the names answer is validated, stored, and survives a cold reload;
  * an interview that skips the names question still completes;
  * a name longer than 24 characters is trimmed to 24;
  * the required count is still 15.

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
from interview_gate import Gate  # noqa: E402

FAILS: list = []
CASES = 0

TWO_NAMES = "Marketing: Tom, Sales: Ana"
LONG_NAME = "Bartholomewmaximilianjohn"
LONG_LINE = "Marketing: " + LONG_NAME          # 29 characters, over the 24 limit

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

def finish_interview(sd: Path) -> None:
    def g() -> Gate:
        return Gate(REGISTRY, sd)

    g().cmd_answer("department_review", "keep-all", "test", None)
    g().cmd_answer("focus_dept_1", "Twenty new leads a month", "test", None)

def main() -> int:
    if not REGISTRY.is_file() or not GATE.is_file():
        print(f"FAIL registry or gate missing: {REGISTRY} {GATE}")
        return 1
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    questions = sorted(registry["questions"], key=lambda q: q["order"])
    by_id = {q["id"]: q for q in questions}

    # ---- the registry: one optional names question, asked with the team screen ----
    names_q = by_id.get("agent_names") or {}
    check("a names question exists", "agent_names" in by_id)
    check("it is optional", names_q.get("required") is False)
    check("it is asked with the team screen", names_q.get("askedWith") == "department_review")
    check("it is stored at company.agentNames", names_q.get("storeOn") == "company.agentNames")
    prompt = str(names_q.get("prompt", ""))
    check('the prompt asks "Want to give your team leaders names?"',
          "Want to give your team leaders names?" in prompt)
    check('the prompt offers a name like Tom and skipping',
          "Tom" in prompt and "skip this" in prompt and "keep their titles" in prompt)
    team_q = by_id.get("custom_departments") or {}
    check('the custom-team question says "a team or a helper"',
          team_q.get("prompt") == "Is there a team or a helper you need that is not on this list?")
    check("the required count in the registry stays 15",
          sum(1 for q in questions if q.get("required")) == 15)

    tmp_root = Path(tempfile.mkdtemp(prefix="core11-"))
    try:
        # ---- the team screen carries it; the answer validates and survives a reload
        d1 = tmp_root / "named"
        d1.mkdir()
        answer_to_team_screen(d1)

        def g1() -> Gate:
            return Gate(REGISTRY, d1)

        rc, n = g1().cmd_next()
        check("the team screen is next", rc == 0 and n.get("id") == "department_review")
        inline = [q.get("id") for q in (n.get("inlineQuestions") or [])]
        check("the team screen advertises the names question", "agent_names" in inline)
        check("the count stays 15 on the team screen", n.get("requiredTotal") == 15)

        rc, r = g1().cmd_answer("agent_names", TWO_NAMES, "test", None)
        check("two names are accepted while the team screen is current",
              rc == 0 and r.get("accepted") is True)
        stored = (Gate(REGISTRY, d1).state["answers"].get("agent_names") or {}).get("value", "")
        check("both names survive a cold reload",
              "Marketing: Tom" in stored and "Sales: Ana" in stored)

        rc, r = g1().cmd_answer("agent_names", LONG_NAME, "test", None)
        bare = (Gate(REGISTRY, d1).state["answers"].get("agent_names") or {}).get("value", "")
        check("a bare name with no title is trimmed whole",
              rc == 0 and bare == LONG_NAME[:24])

        rc, r = g1().cmd_answer("agent_names", LONG_LINE, "test", None)
        trimmed = (Gate(REGISTRY, d1).state["answers"].get("agent_names") or {}).get("value", "")
        kept = trimmed.split(":", 1)[1].strip() if ":" in trimmed else ""
        check("a name over 24 characters is trimmed to 24",
              rc == 0 and kept == LONG_NAME[:24] and len(kept) == 24)
        reloaded = (Gate(REGISTRY, d1).state["answers"].get("agent_names") or {}).get("value", "")
        check("the trimmed answer survives a cold reload", trimmed and trimmed == reloaded)

        rc, r = g1().cmd_answer("agent_names", "   ", "test", None)
        check("an empty names answer is refused", rc == 3)

        # -- the walk never stops on the names question -------------------------
        finish_interview(d1)
        rc, r = g1().cmd_complete_check()
        check("the interview completes with the names answered", rc == 0
              and r.get("requiredAnswered") == 15 and r.get("requiredTotal") == 15)
        rc, n = g1().cmd_next()
        check("the names question is never a walked step",
              rc == 0 and (n.get("done") is True or n.get("id") != "agent_names"))

        # ---- skipping the names question still completes ----------------------
        d2 = tmp_root / "skipped"
        d2.mkdir()
        answer_to_team_screen(d2)

        def g2() -> Gate:
            return Gate(REGISTRY, d2)

        rc, r = g2().cmd_skip("agent_names", False)
        check("the names question can be skipped while the team screen is current",
              rc == 0 and r.get("skipped") is True)
        finish_interview(d2)
        rc, r = g2().cmd_complete_check()
        check("skipping the names question still completes", rc == 0
              and r.get("requiredAnswered") == 15 and r.get("requiredTotal") == 15)
        check("no names answer is stored after a skip",
              "agent_names" not in Gate(REGISTRY, d2).state["answers"])

        # ---- an interview finished before this change is never re-asked -------
        d3 = tmp_root / "old-registry"
        shutil.copytree(d2, d3)
        old_state = json.loads((d3 / "interview-gate-state.json").read_text(encoding="utf-8"))
        old_state["registryVersion"] = "2.0.0"
        (d3 / "interview-gate-state.json").write_text(json.dumps(old_state), encoding="utf-8")
        rc, n = Gate(REGISTRY, d3).cmd_next()
        check("a finished older interview is never walked into the names question",
              rc == 0 and (n.get("done") is True or n.get("id") != "agent_names"))
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    if FAILS:
        print(f"FAIL {len(FAILS)} of {CASES} cases: {FAILS}")
        return 1
    print(f"PASS {CASES} cases, registry {REGISTRY.name}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
