#!/usr/bin/env python3
"""ROW D3 — a department head picks from its department's personas, never the generic pool.

The selector's Stage B is the only stage that removes personas before scoring. Its
tag set comes from _stage_b_dept_tags(), which returns [] for any department that is
not in _NO_SHRINK_FILTERED_TEAMS — and [] means "no department filter" (the full
105-persona pool, i.e. the generic pool).

The ten department identifiers were added to DEPT_DOMAIN_TAGS AFTER that frozenset was
frozen on 2026-12-05, so every one of them passed T7/T8 (which read the map) while
Stage B silently dropped it. No head existed to notice. This test exercises the
function the head's task actually travels through, and it is the first test that does.

Runs green on main   -> the order is already honoured.
Runs red   on main   -> this file is the failing proof, and the fix is one line in
                        _stage_b_dept_tags.
"""
import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(REPO / "shared-utils"))

from canonical_slug import canonical_dept_slug  # type: ignore  # noqa: E402


def _load_selector():
    spec = importlib.util.spec_from_file_location(
        "persona_selector_v2_row_d3", SCRIPTS / "persona-selector-v2.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEL = _load_selector()

GROUPS = json.loads(
    (REPO / "23-ai-workforce-blueprint" / "department-groups.json").read_text("utf-8")
)["departments"]
ALL_IDS = sorted(GROUPS)

# "general" is the General department. Its head is dept-general-task, whose selector
# key is "general-task" — a pre-existing specialty entry, not one of the ten group ids.
TEN = [d for d in ALL_IDS if d != "general"]

FAILURES = []


def check(name, ok, detail=""):
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, (" — " + detail) if detail else ""))
    if not ok:
        FAILURES.append(name)


print("DEPARTMENT IDENTIFIERS — %d total (ten departments + general)" % len(ALL_IDS))
check("T0 TEN-IDS", len(TEN) == 10 and "general" in ALL_IDS, ",".join(ALL_IDS))

# D3-A: the head's own agent id form resolves to the same slug as the department id.
# Converter names heads "dept-<id>" (core_roster.py GENERAL_ID / "dept-%s").
for dept in TEN:
    check("D3-A head-id-form %s" % dept,
          canonical_dept_slug("dept-" + dept) == dept,
          "canonical_dept_slug('dept-%s') == %r" % (dept, canonical_dept_slug("dept-" + dept)))

# General's head carries the existing "general-task" selector key, not "general".
check("D3-A head-id-form general",
      canonical_dept_slug("dept-general-task") == "general-task",
      "canonical_dept_slug('dept-general-task') == %r" % (canonical_dept_slug("dept-general-task"),))

# D3-B: the map knows the department (this is all T7/T8 ever proved).
# D3-C: Stage B — the function a head's task actually calls — must not drop it.
#       [] here means the generic pool, which is exactly what Trevor's order forbids.
for dept in TEN:
    mapped = SEL.DEPT_DOMAIN_TAGS.get(dept) or []
    stage_b = SEL._stage_b_dept_tags(dept)
    check("D3-B map %s" % dept, bool(mapped), "%d tags" % len(mapped))
    check("D3-C stage-b %s" % dept, bool(stage_b),
          "stage_b=%r ([] = generic pool)" % (stage_b,))
    check("D3-D head-pool==dept-pool %s" % dept,
          set(stage_b) == set(SEL._dept_tags(dept)),
          "stage_b=%r _dept_tags=%r" % (stage_b, SEL._dept_tags(dept)))

# D3-E: General is a head too, and it keeps its own leadership pool unchanged.
check("D3-E general-task", bool(SEL._stage_b_dept_tags("general-task")),
      "stage_b=%r" % (SEL._stage_b_dept_tags("general-task"),))

# D3-F: a truly unknown identifier still falls back to the historical empty set,
# never invented tags. This keeps the fix from widening every unknown string.
check("D3-F unknown-still-empty",
      SEL._stage_b_dept_tags("no-such-department-xyz") == [],
      "stage_b=%r" % (SEL._stage_b_dept_tags("no-such-department-xyz"),))

print("=" * 70)
if FAILURES:
    print("RESULT: %d FAILED -> %s" % (len(FAILURES), ", ".join(FAILURES)))
    sys.exit(1)
print("RESULT: PASS — all ten heads keep their department pool at Stage B")
sys.exit(0)
