#!/usr/bin/env python3
"""CUST-C: build the custom teams, and use the answers.

Run: HOME=$(mktemp -d) python3 -B 23-ai-workforce-blueprint/scripts/test_wfc_cust_c_custom_departments.py

Proof for build-doc unit CUST-C (fixes CUST-3, CUST-5, CUST-6):
  * a team name that overlaps billing creates NOTHING and routes to the
    departments that already own it (Finance and Legal);
  * a genuinely new name creates exactly one department, through the existing
    add-department.sh (a stub here -- no DB, no runtime, no network);
  * answers_to_config.py carries the custom teams and writes the collected-and-
    unused answers into one `ownerContext` block, verbatim;
  * build-workforce.py writes that block into the company settings
    (company-config.json) and keeps it across a rebuild.

The real net-new-department.py runs through this whole file (read-only in
--check-only mode). Nothing is written outside the temporary folder this file
creates.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CONFIG = HERE / "answers_to_config.py"
BUILDER = HERE / "build-workforce.py"
REGISTRY = HERE.parent / "interview" / "questions.v2.json"
NET_NEW = HERE / "net-new-department.py"

sys.path.insert(0, str(HERE))
from interview_gate import Gate, LOG_NAME, STATE_NAME  # noqa: E402

FAILS: list = []
CASES = 0

BILLING_AND_LEGAL = "Billing and Legal: sends invoices and reviews every contract"
GRANT_WRITING = "Grant Writing: finds grants and writes the applications"


def check(name: str, cond) -> None:
    global CASES
    CASES += 1
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def completed_fixture(state_dir: Path, extra: dict) -> None:
    """The whole interview answered through the gate, plus the CUST-A list answers."""
    def g() -> Gate:
        return Gate(REGISTRY, state_dir)

    def answer(qid: str, text: str, times: int = 1) -> None:
        for _ in range(times):
            rc, _out = g().cmd_answer(qid, text, "test", None)
        if rc != 0:
            raise SystemExit(f"fixture: answering {qid} exited {rc}")

    answer("company_name", "Fixture Co")
    answer("industry", "coaching")
    answer("what_you_sell", "Fixture offer", times=2)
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
    for qid, text in extra.items():
        answer(qid, text)
    rc, _out = g().cmd_complete_check()
    if rc != 0:
        raise SystemExit("fixture: the interview did not complete")


def run_config(state: Path, state_dir: Path, out: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-B", str(CONFIG), "--state", str(state),
                           "--state-dir", str(state_dir), "--out", str(out)],
                          capture_output=True, text=True, timeout=300)


def _function_nodes(names):
    """The named top-level functions of build-workforce.py, by AST (no import side effects)."""
    tree = ast.parse(BUILDER.read_text(encoding="utf-8"))
    nodes = [n for n in tree.body
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
    # Fable Dec 21 E1: the three alias tables are views built from
    # department-aliases.json by _alias_table; exec that helper too.
    helper = [n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "_alias_table"]
    assigns = [n for n in tree.body
               if isinstance(n, ast.Assign)
               and all(isinstance(t, ast.Name) for t in n.targets)
               and all(t.id in ("CANONICAL_ID_ALIASES", "CANONICAL_VARIANT_SLUGS",
                                "_CUSTOM_STOPWORDS") for t in n.targets)]
    return nodes + helper + assigns


def load_builder_surface(names):
    """Exec only the named functions/constants into a namespace; the module never runs."""
    nodes = _function_nodes(set(names))
    ns = {"os": os, "re": re, "json": json, "sys": sys, "subprocess": subprocess}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "builder", "exec"), ns)
    return ns


def write_stub(path: Path, body: str) -> Path:
    path.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


def build_surface(root: Path, add_stub: Path):
    """build-workforce's CUST-C functions + the one real helper they call, over a fixture."""
    surface = load_builder_surface({"apply_custom_departments", "_name_words",
                                    "_department_words", "_net_new_check",
                                    "_attach_sentence", "_collapse_to_canonical"})
    # _net_new_check must find the REAL net-new-department.py next to it, and
    # add-department.sh is stubbed by name through the env override the build uses
    # (a box without the script makes the same call fail soft, which is also covered).
    surface["__file__"] = str(BUILDER)
    return surface


def main() -> int:
    if not (CONFIG.is_file() and BUILDER.is_file() and REGISTRY.is_file() and NET_NEW.is_file()):
        print("FAIL required file missing")
        return 1

    tmp_root = Path(tempfile.mkdtemp(prefix="cust-c-"))
    try:
        # ---- answers_to_config: the teams and the unused answers ---------------------
        sd = tmp_root / "answers"
        sd.mkdir()
        completed_fixture(sd, {"custom_departments": "Billing and Legal: sends invoices",
                               "special_procedure":
                                   "Refunds: refund within 24 hours\n"
                                   "Welcome: a welcome note the same week",
                               "anything_else": "I answer email best in the morning."})
        state = tmp_root / "build-state.json"
        state.write_text(json.dumps({"canonicalReconciliation": {"decisions": {}}}), encoding="utf-8")
        out = tmp_root / "config.json"

        p = run_config(state, sd, out)
        check("a completed interview with a custom team exits 0", p.returncode == 0)
        config = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}

        teams = config.get("customDepartments")
        check("the custom team rides the build config", isinstance(teams, list) and len(teams) == 1)
        team = (teams or [{}])[0]
        check("the custom team keeps the owner's name", team.get("name") == "Billing and Legal")
        check("the custom team keeps the owner's sentence",
              team.get("sentence") == "sends invoices")

        # CUST-6: the answers nothing read are now one settings block.
        state_now = json.loads(state.read_text(encoding="utf-8"))
        owner = state_now.get("ownerContext") or {}
        check("the owner context block is recorded in the build state", isinstance(owner, dict) and owner)
        check("the best customer answer is in the block",
              owner.get("bestCustomer") == "New managers at mid-size firms")
        check("why customers choose the company is in the block",
              owner.get("whyCustomersChooseYou") == "I did their job for ten years")
        check("how a customer should feel is in the block",
              owner.get("customerFeeling") == "Relieved")
        check("where customers find the company is in the block",
              owner.get("whereCustomersFindYou") == "Instagram")
        check("the business stage is in the block", owner.get("businessStage") == "Steady customers")
        check("the 90-day priority is in the block", owner.get("priority90Days") == "Get more leads")
        check("anything else is in the block", owner.get("anythingElse") == "I answer email best in the morning.")
        check("an unanswered question adds no key", "missingKey" not in owner
              and set(owner) <= {"bestCustomer", "whyCustomersChooseYou", "customerFeeling",
                                 "whereCustomersFindYou", "businessStage", "priority90Days",
                                 "anythingElse",
                                 # CORE-13 (build doc 7D, added 2:30 PM) adds five goal
                                 # answers to this same block; the closed set widens by
                                 # exactly those five and nothing else.
                                 "salesWin12Months", "fiveYearVision", "timeDrain",
                                 "biggestFrustration", "whatYouLove"})

        # CUST-5 (skill 1): up to three titled procedures are recorded, one each.
        sops = ((json.loads(state.read_text(encoding="utf-8")).get("canonicalReconciliation") or {})
                .get("customSops") or {})
        recorded = [e for entries in sops.values() for e in (entries or [])]
        check("both titled procedures are recorded", len(recorded) == 2)
        check("a titled procedure is kept whole, verbatim",
              "Refunds: refund within 24 hours" in recorded
              and "Welcome: a welcome note the same week" in recorded)

        # A company that has already been built gets the block in its settings file.
        company = tmp_root / "company"
        company.mkdir()
        (company / "company-config.json").write_text(
            json.dumps({"name": "Fixture Co", "ownerContext": {"bestCustomer": "old value"},
                        "companyId": "fixture-id"}), encoding="utf-8")
        state2 = tmp_root / "build-state-built.json"
        state2.write_text(json.dumps({"companyRoot": str(company),
                                      "canonicalReconciliation": {"decisions": {}}}), encoding="utf-8")
        out2 = tmp_root / "config2.json"
        p = run_config(state2, sd, out2)
        settings = json.loads((company / "company-config.json").read_text(encoding="utf-8"))
        check("an already-built company gets the block written", p.returncode == 0)
        check("a later answer replaces the older one",
              (settings.get("ownerContext") or {}).get("bestCustomer") == "New managers at mid-size firms")
        check("the rest of the settings file is untouched", settings.get("companyId") == "fixture-id")
        check("the settings file stays mode 0600",
              (os.stat(company / "company-config.json").st_mode & 0o777) == 0o600)

        # CUST-B: the team screen's "I removed them all" line is not a team. The
        # board saves "No custom teams" (DepartmentBoard's CUSTOM_NONE_ANSWER);
        # read as a team it would create a department under that name.
        import importlib.util
        spec = importlib.util.spec_from_file_location("atc", CONFIG)
        atc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(atc)
        check("the none sentinel parses to no teams", atc.custom_departments("No custom teams") == [])
        check("the none sentinel is case- and period-insensitive",
              atc.custom_departments("none.") == [])
        check("a real team beside the sentinel survives",
              [t["name"] for t in atc.custom_departments("No custom teams\nGrant Writing: finds grants")]
              == ["Grant Writing"])
        none_stub = write_stub(tmp_root / "add-none.sh", 'echo "{\\"status\\":\\"created\\"}"\nexit 0\n')
        os.environ["CUSTOM_DEPT_ADD_SCRIPT"] = str(none_stub)
        surface_none = build_surface(tmp_root, none_stub)
        sel_none, cfg_none = {}, {}
        recs_none = surface_none["apply_custom_departments"](
            {"customDepartments": atc.custom_departments("No custom teams")}, sel_none, cfg_none)
        check("no department is created from the none sentinel",
              recs_none == [] and sel_none == {} and cfg_none == {})
        os.environ.pop("CUSTOM_DEPT_ADD_SCRIPT", None)

        # No settings file yet: absent stays absent (the build writes it later).
        company_empty = tmp_root / "company-empty"
        company_empty.mkdir()
        state3 = tmp_root / "build-state-empty.json"
        state3.write_text(json.dumps({"companyRoot": str(company_empty),
                                      "canonicalReconciliation": {"decisions": {}}}), encoding="utf-8")
        p = run_config(state3, sd, tmp_root / "config3.json")
        check("no settings file is invented before the build",
              p.returncode == 0 and not (company_empty / "company-config.json").exists())

        # ---- build-workforce: route an overlapping name, create a new one ------------
        add_stub = write_stub(tmp_root / "add-department.sh",
                              'printf \'{"slug":"%s","status":"created"}\\n\' "$4"\nexit 0\n')
        os.environ["CUSTOM_DEPT_ADD_SCRIPT"] = str(add_stub)
        surface = build_surface(tmp_root, add_stub)
        apply_custom = surface["apply_custom_departments"]

        existing = {"billing-finance": {"name": "Billing & Finance", "description": ""},
                    "legal": {"name": "Legal", "description": ""}}
        cfg = {"departments": {"billing-finance": {"enabled": True}, "legal": {"enabled": True}},
               "customDepartments": [{"name": "Billing and Legal", "sentence": "sends invoices"}]}
        records = apply_custom(cfg, existing, cfg["departments"])
        check("a name that overlaps billing creates nothing",
              [r for r in records if r.get("outcome") == "created"] == [])
        routed = (records or [{}])[0].get("departments") or []
        check("it routes to Finance and Legal",
              "billing-finance" in routed and "legal" in routed)
        check("the owner's sentence is attached to the department it routes to",
              "sends invoices" in (cfg["departments"].get("billing-finance") or {}).get("activities", ""))
        check("routing adds no department", set(existing) == {"billing-finance", "legal"})

        fresh = {}
        cfg2 = {"departments": {}}
        records2 = apply_custom({"customDepartments": [
            {"name": "Grant Writing", "sentence": "finds grants and writes the applications"}]},
            fresh, cfg2["departments"])
        check("a new name creates exactly one department",
              len([r for r in records2 if r.get("outcome") == "created"]) == 1)
        check("the new department is keyed by its own slug", "grant-writing" in fresh)
        check("the new department carries the owner's sentence",
              (fresh.get("grant-writing") or {}).get("description") == "finds grants and writes the applications")
        check("the created team is buildable in the same pass",
              (cfg2["departments"].get("grant-writing") or {}).get("enabled") is True)

        # A name that is new but not creatable (no add-department.sh) fails soft.
        os.environ["CUSTOM_DEPT_ADD_SCRIPT"] = str(tmp_root / "missing-add.sh")
        records3 = apply_custom({"customDepartments": [
            {"name": "Investor Relations", "sentence": "keeps investors posted"}]},
            {}, {})
        check("a missing add-department.sh is reported, never raised",
              records3 and records3[0].get("outcome") == "failed")
        del os.environ["CUSTOM_DEPT_ADD_SCRIPT"]

        # ---- build-workforce: the settings block ------------------------------------
        settings_nodes = _function_nodes({"write_company_config_json"})
        check("write_company_config_json is present", bool(settings_nodes))
        src = ast.get_source_segment(BUILDER.read_text(encoding="utf-8"), settings_nodes[0]) or ""
        check("it writes ownerContext into the settings",
              'cfg["ownerContext"]' in src and "ownerContext" in src)
        check("a rebuild merges rather than drops a recorded block",
              "_prior_owner_context" in src and "_merged_owner_context" in src)

        # ---- no shrink: every earlier config key and department still there ----------
        base = json.loads(out.read_text(encoding="utf-8"))
        for key in ("company_name", "industry", "company_description", "tools",
                    "biggest_challenge", "option", "departments", "departmentGroups"):
            check(f"config still carries {key}", key in base)
    finally:
        os.environ.pop("CUSTOM_DEPT_ADD_SCRIPT", None)
        shutil.rmtree(tmp_root, ignore_errors=True)

    if FAILS:
        print(f"FAIL {len(FAILS)} of {CASES} cases: {FAILS}")
        return 1
    print(f"PASS {CASES} cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
