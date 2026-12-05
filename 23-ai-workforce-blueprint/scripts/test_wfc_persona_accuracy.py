#!/usr/bin/env python3
"""
test_wfc_persona_accuracy.py — D-05 (FABLE-PERSONA-DESIGN-ANSWERS-20261205).

A persona accuracy NUMBER, on GitHub. Loads fixtures/persona-accuracy.json
(~60 labeled cases: request, team, acceptable persona domains) and runs the
REAL selector (persona-selector-v2.py) in its fallback scoring path
(SCORING_MODE=heuristic: no keys, no network, no model) inside a throwaway
HOME seeded with the shipped persona catalog.

Prints exactly three numbers:
  1. percent-with-acceptable-persona — the pick's domain set intersects the
     case's acceptable set;
  2. alphabetical-tie picks — the top score is shared with another finalist in
     the reported top 3 AND the selected persona is the alphabetically first
     of that tied group (i.e. the answer carries no signal beyond name order);
  3. leadership-only pools on craft teams — craft cases whose Stage-B
     candidate pool is entirely leadership-domain personas (the P-01 defect).

Exits 0 when percent-with-acceptable is at or above the fixture floor and no
craft case has a leadership-only pool; 1 otherwise.

Floor provenance: measured on fix/wfc-d05-persona-accuracy AFTER
fix/wfc-persona-laneA (P-01/P-05/P-04) merged: 57/62 = 91.9%. The same
fixture measured on fb93103a (before those fixes) is 53/62 = 85.5%, with
31 alphabetical-tie picks and 2 leadership-only craft pools — i.e. the floor
genuinely separates the fixed selector from the old one.

Usage:
    HOME=$(mktemp -d) python3 test_wfc_persona_accuracy.py [REPO_ROOT]

Runs IN-PROCESS (imports the real module) so the funnel and candidate pool
are inspectable; no selector file is modified, nothing is written outside the
throwaway HOME.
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
FIXTURE = SCRIPTS / "fixtures" / "persona-accuracy.json"
CATALOG = REPO / "22-book-to-persona-coaching-leadership-system" / "persona-categories.json"


def die(msg, code=2):
    print(f"FATAL: {msg}")
    sys.exit(code)


if not FIXTURE.exists():
    die(f"missing {FIXTURE}")
if not CATALOG.exists():
    die(f"missing {CATALOG}")

FIX = json.loads(FIXTURE.read_text(encoding="utf-8"))
CASES = FIX["cases"]
FLOOR = float(FIX.get("floor_percent_with_acceptable", 90.0))
META = json.loads(CATALOG.read_text(encoding="utf-8"))["personas"]

# ── Throwaway HOME: seed the canonical catalog, strip every credential ──────
HOME = Path(tempfile.mkdtemp(prefix="wfc-d05-acc-"))
SEED = HOME / ".openclaw" / "workspace" / "data" / "coaching-personas"
SEED.mkdir(parents=True)
shutil.copy(CATALOG, SEED / "persona-categories.json")
os.environ["HOME"] = str(HOME)
os.environ["OPENCLAW_PLATFORM"] = "mac"
os.environ["SCORING_MODE"] = "heuristic"          # fallback scorer, no LLM
os.environ["PERSONA_CATEGORIES_PATH"] = str(SEED / "persona-categories.json")
os.environ.pop("LLM_SCORE_CHAIN", None)
for _k in [k for k in os.environ if k.endswith(("_API_KEY", "_TOKEN"))]:
    os.environ.pop(_k, None)

sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(REPO / "shared-utils"))
try:
    spec = importlib.util.spec_from_file_location("psel_d05", str(SCRIPTS / "persona-selector-v2.py"))
    sel = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sel)
except Exception as e:  # pragma: no cover - import failure is a hard fail
    shutil.rmtree(HOME, ignore_errors=True)
    die(f"could not import persona-selector-v2.py: {e}")

paths = sel.get_openclaw_paths()
all_personas = sel.list_available_personas(paths)
if not all_personas:
    shutil.rmtree(HOME, ignore_errors=True)
    die("selector sees zero personas with the seeded catalog")

DB = HOME / "throwaway.sqlite"     # read-only by construction: no record path used

leadership = {pid for pid, info in META.items() if "leadership" in (info.get("domain") or [])}
n = ok = alpha_ties = craft = lead_only = 0
misses = []

for case in CASES:
    n += 1
    task, team = case["request"], case["team"]
    acceptable = set(case["acceptable"])

    # Real CLI-equivalent path: interaction mode, then that mode's weights.
    mode = sel.detect_interaction_mode(task)
    if mode == "hybrid":
        mode = "leadership"        # main()'s leader half is the primary answer
    weights = sel.get_weights_for_task(task, mode)
    res = sel.select_persona(task, team, mode, weights, paths, DB, variety=False)
    pid = res["persona_id"]
    domains = set((META.get(pid) or {}).get("domain") or [])
    if domains & acceptable:
        ok += 1
    else:
        misses.append((case["id"], team, pid, sorted(domains), round(res.get("score", 0), 3)))

    top = (res.get("breakdown") or {}).get("top_3") or []
    if len(top) >= 2 and abs(top[0]["score"] - top[1]["score"]) < 1e-9:
        tied = [t["persona_id"] for t in top if abs(t["score"] - top[0]["score"]) < 1e-9]
        if len(tied) >= 2 and pid == sorted(tied)[0]:
            alpha_ties += 1

    if case.get("craft"):
        craft += 1
        cands, _funnel, _order = sel.build_candidate_pool(task, team, all_personas, paths)
        if cands and all(p in leadership for p in cands):
            lead_only += 1

pct = (ok / n * 100.0) if n else 0.0
print(f"cases={n}")
print(f"percent_with_acceptable={pct:.1f} ({ok}/{n}) floor={FLOOR:.1f}")
print(f"alphabetical_tie_picks={alpha_ties}")
print(f"leadership_only_pools_on_craft_teams={lead_only} ({craft} craft cases)")
for m in misses:
    print(f"  MISS {m[0]} team={m[1]} picked={m[2]} domains={m[3]} score={m[4]}")

passed = pct >= FLOOR and lead_only == 0
print("RESULT: " + ("PASS" if passed else "FAIL"))
if not passed:
    print(f"  floor requires >= {FLOOR:.1f}% acceptable and 0 leadership-only craft pools")
shutil.rmtree(HOME, ignore_errors=True)
sys.exit(0 if passed else 1)
