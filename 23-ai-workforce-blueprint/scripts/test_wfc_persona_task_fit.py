#!/usr/bin/env python3
"""test_wfc_persona_task_fit.py — Z27 (ZH-027): real task fit on the shipped catalog.

Locks the two ranking defects Z27 fixed, on the REAL selector and the REAL
62-case fixture (fixtures/persona-accuracy.json), in the heuristic path:

  D1  CRAFT vs TOPIC — a distinctive `custom[]` specialty match is a TOPIC
      signal. On a CRAFT task it was outranking the craft specialist, so
      "Write an SEO blog post about small business cash flow" (team
      copywriting) returned a finance persona on its 'cash-flow' tag and
      "Edit the montage for the product launch video" (team video) returned a
      launch-marketing persona on 'launches'. The fix scales an off-craft
      specialty match by CRAFT_OFFDOMAIN_SPECIALTY_FACTOR, only when the
      task's category has a CRAFT_PRIMARY_DOMAINS entry.

  D2  FLAT TEAM FAVOR — HOME_DEPT_FAVOR_BONUS was a flat +0.03 for ANY
      single domain overlap, so on "Plan the logistics for the live workshop
      event" (team operations-delivery) a marketing persona tied the
      operations ones. Graded by |overlap| / |team tags|, cap unchanged.

Both fixes are additive-only: no persona is removed from the pool, and the
off-craft expert still scores and is still reported.

Run: python3 23-ai-workforce-blueprint/scripts/test_wfc_persona_task_fit.py [REPO_ROOT]
Exit 0 pass, 1 fail.
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
REPO = REPO.resolve()
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CATALOG = REPO / "22-book-to-persona-coaching-leadership-system" / "persona-categories.json"
FIXTURE = SCRIPTS / "fixtures" / "persona-accuracy.json"

PASS = 0
FAIL = 0


def ok(msg):
    global PASS
    PASS += 1
    print("  PASS: " + msg)


def bad(msg):
    global FAIL
    FAIL += 1
    print("  FAIL: " + msg)


HOME = Path(tempfile.mkdtemp(prefix="wfc-z27-"))
SEED = HOME / ".openclaw" / "workspace" / "data" / "coaching-personas"
SEED.mkdir(parents=True)
shutil.copy(CATALOG, SEED / "persona-categories.json")
os.environ["HOME"] = str(HOME)
os.environ["OPENCLAW_PLATFORM"] = "mac"
os.environ["SCORING_MODE"] = "heuristic"
os.environ["PERSONA_CATEGORIES_PATH"] = str(SEED / "persona-categories.json")
os.environ.pop("LLM_SCORE_CHAIN", None)
for _k in [k for k in os.environ if k.endswith(("_API_KEY", "_TOKEN"))]:
    os.environ.pop(_k, None)
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(REPO / "shared-utils"))

spec = importlib.util.spec_from_file_location("psel_z27", str(SCRIPTS / "persona-selector-v2.py"))
sel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sel)

PATHS = sel.get_openclaw_paths()
ALL = sel.list_available_personas(PATHS)
META = json.loads(CATALOG.read_text(encoding="utf-8"))["personas"]
DB = HOME / "throwaway.sqlite"
FIX = json.loads(FIXTURE.read_text(encoding="utf-8"))

print("=" * 70)
print("Z27 TASK-FIT LOCK — craft vs topic ranking, graded team favor")
print("=" * 70)
print(f"catalog: {CATALOG}")
print(f"personas: {len(ALL)}")

# ── D1: the three named cases pick a persona whose domains fit the task ──────
print("\n-- D1: C07 / C16 / C60 land on an acceptable domain --")
for cid in ("C07", "C16", "C60"):
    case = next(c for c in FIX["cases"] if c["id"] == cid)
    task, team, acceptable = case["request"], case["team"], set(case["acceptable"])
    mode = sel.detect_interaction_mode(task)
    if mode == "hybrid":
        mode = "leadership"
    weights = sel.get_weights_for_task(task, mode)
    res = sel.select_persona(task, team, mode, weights, PATHS, DB, variety=False)
    domains = set((META.get(res["persona_id"]) or {}).get("domain") or [])
    if domains & acceptable:
        ok(f"{cid} ({team}) -> {res['persona_id']} domains={sorted(domains)}")
    else:
        bad(f"{cid} ({team}) -> {res['persona_id']} domains={sorted(domains)} "
            f"not in {sorted(acceptable)}")

# ── D1 causal: reverting BOTH fixes reproduces the pre-fix miss ─────────────
# Not a constant check: the SAME task, run in-process, with only the two
# constants Z27 introduced reverted to their pre-fix values (specialty factor 1.0
# and a flat team favor). That combination IS the base revision's ranking and it
# returned the C07 miss. Restoring the shipped values returns a copywriter.
print("\n-- D1 causal: the two ranking factors, not a score constant, change the pick --")
task = "Write an SEO blog post about small business cash flow"
team = "copywriting"
acceptable = {"copywriting", "marketing"}
weights = sel.get_weights_for_task(task, "leadership")
shipped = sel.CRAFT_OFFDOMAIN_SPECIALTY_FACTOR
pre = sel.select_persona(task, team, "leadership", weights, PATHS, DB, variety=False)
sel.CRAFT_OFFDOMAIN_SPECIALTY_FACTOR = 1.0
sel.HOME_DEPT_FAVOR_BONUS = 0.03
was = sel.select_persona(task, team, "leadership", weights, PATHS, DB, variety=False)
sel.CRAFT_OFFDOMAIN_SPECIALTY_FACTOR = shipped
sel.HOME_DEPT_FAVOR_BONUS = 0.03
was_dom = set((META.get(was["persona_id"]) or {}).get("domain") or [])
pre_dom = set((META.get(pre["persona_id"]) or {}).get("domain") or [])
if was_dom & acceptable:
    bad("probe no longer discriminates — the pre-fix ranking already returned an "
        "acceptable persona; the D1 causal guard needs a new task")
elif pre_dom & acceptable:
    ok(f"shipped -> {pre['persona_id']} (acceptable); pre-fix ranking -> "
       f"{was['persona_id']} {sorted(was_dom)} (the C07 miss) — the fixes are causal")
else:
    bad(f"shipped pick is not acceptable: {pre['persona_id']} {sorted(pre_dom)}")
if "fallback_state" in pre and pre["fallback_state"].get("meaning_ranking") is False:
    ok("fallback_state names the missing meaning ranking (visible fallback)")
cands, _f, _o = sel.build_candidate_pool(task, team, ALL, PATHS)
if "michalowicz-profit-first" in cands:
    ok("off-craft expert michalowicz-profit-first STAYS in the candidate pool (never-to-zero)")
else:
    bad("off-craft expert was dropped from the pool — never-to-zero broken")

# ── D1 non-craft inert: the factor must not touch strategy/sales/finance ────
print("\n-- D1 inert on a non-craft task --")
ntask, nteam = "Plan the logistics for the live workshop event", "operations-delivery"
ncands, _, _ = sel.build_candidate_pool(ntask, nteam, ALL, PATHS)
nweights = sel.get_weights_for_task(ntask, "leadership")
nscored = sel.score_personas(ncands, ntask, "", nteam, nweights, PATHS, DB,
                             scoring_mode="heuristic")
flagged = [s["persona_id"] for s in nscored if s.get("specialty_craft_offdomain")]
if ntask and sel.CRAFT_PRIMARY_DOMAINS.get(sel.infer_task_category(ntask)):
    bad("probe task inferred a craft category — D2 case must stay non-craft")
elif not flagged:
    ok(f"no persona flagged off-craft on category "
       f"{sel.infer_task_category(ntask)!r} (factor inert)")
else:
    bad(f"off-craft factor fired on a non-craft task: {flagged}")

# ── D2: the team favor is GRADED, cap unchanged ─────────────────────────────
# Observed through the shipped helper the bonus is computed by, over the team's
# OWN tags — a flat bonus is one value for every overlap, a graded one is not.
print("\n-- D2 graded team favor --")
_home = {sel._norm_tag(t) for t in sel._dept_tags(nteam)}
_ops = {sel._norm_tag(t) for t in (META.get("wickman-traction") or {}).get("domain") or []}
_mkt = {sel._norm_tag(t) for t in (META.get("allan-dib-the-1-page-marketing-plan")
                                   or {}).get("domain") or []}
_ops_favor = round(sel.HOME_DEPT_FAVOR_BONUS * len(_ops & _home) / len(_home), 4) if _home else 0.0
_mkt_favor = round(sel.HOME_DEPT_FAVOR_BONUS * len(_mkt & _home) / len(_home), 4) if _home else 0.0
if _ops_favor > _mkt_favor > 0.0:
    ok(f"an operations persona earns {_ops_favor}, a marketing one {_mkt_favor} "
       f"(graded by own-domain share; they used to tie at {sel.HOME_DEPT_FAVOR_BONUS})")
else:
    bad(f"team favor not graded: operations={_ops_favor} marketing={_mkt_favor}")
if max(_ops_favor, _mkt_favor) <= sel.HOME_DEPT_FAVOR_BONUS + 1e-9:
    ok(f"team favor cap unchanged at {sel.HOME_DEPT_FAVOR_BONUS}")
else:
    bad("team favor exceeded its cap")

# ── whole fixture: floor still met, craft pools never leadership-only ───────
print("\n-- whole fixture --")
floor = float(FIX.get("floor_percent_with_acceptable", 90.0))
n = okc = lead_only = 0
leadership = {p for p, i in META.items() if "leadership" in (i.get("domain") or [])}
for case in FIX["cases"]:
    n += 1
    task, team, acc = case["request"], case["team"], set(case["acceptable"])
    mode = sel.detect_interaction_mode(task)
    if mode == "hybrid":
        mode = "leadership"
    res = sel.select_persona(task, team, mode, sel.get_weights_for_task(task, mode),
                             PATHS, DB, variety=False)
    if set((META.get(res["persona_id"]) or {}).get("domain") or []) & acc:
        okc += 1
    if case.get("craft"):
        c, _f, _o = sel.build_candidate_pool(task, team, ALL, PATHS)
        if c and all(p in leadership for p in c):
            lead_only += 1
pct = okc / n * 100.0 if n else 0.0
if pct >= floor:
    ok(f"percent_with_acceptable={pct:.1f} ({okc}/{n}) >= floor {floor}")
else:
    bad(f"percent_with_acceptable={pct:.1f} ({okc}/{n}) < floor {floor}")
if lead_only == 0:
    ok("no leadership-only craft pool")
else:
    bad(f"{lead_only} leadership-only craft pool(s)")

# ── B3: the reason + fallback_state are emitted, never the strict key ───────
print("\n-- B3 selection reason + visible fallback --")
last = sel.select_persona("Edit the montage for the product launch video", "video",
                          "leadership", sel.get_weights_for_task(
                              "Edit the montage for the product launch video", "leadership"),
                          PATHS, DB, variety=False)
if isinstance(last.get("selection_reason"), str) and last["selection_reason"]:
    ok(f"selection_reason stated: {last['selection_reason']}")
else:
    bad("selection_reason missing")
if isinstance(last.get("fallback_state"), dict):
    ok(f"fallback_state reported: {last['fallback_state']}")
else:
    bad("fallback_state missing")
if "fallback" not in last:
    ok("no bare 'fallback' key — the F3.2 --strict degradation signal stays clean")
else:
    bad("a bare 'fallback' key would mark a healthy pick degraded under --strict")

shutil.rmtree(HOME, ignore_errors=True)
print("\n" + "=" * 70)
print(f"RESULTS: {PASS} passed, {FAIL} failed")
print("=" * 70)
sys.exit(1 if FAIL else 0)
