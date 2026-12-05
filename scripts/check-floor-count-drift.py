#!/usr/bin/env python3
"""
check-floor-count-drift.py — CI guard: department-floor.py must not contain
hardcoded floor-count integers in human-readable output strings.

The bug this guards against: docstrings, `reason=` values, and banner prints
in department-floor.py previously hardcoded the floor count (e.g. "28",
"16 mandatory", "7 universal") as static strings. When the mandatory list
changed the strings went stale — the reported number diverged from the live
computed floor. v12.3.1 fixes this by deriving all output from runtime data;
this CI guard ensures it can never regress.

WHAT IS CHECKED:
  1. The `reason` string returned by evaluate_floor() when the floor IS met
     must NOT contain a hardcoded integer that disagrees with the value
     evaluate_floor() actually computes (expected_floor_count).
  2. The human-readable banner printed by main() must NOT contain a hardcoded
     floor count that disagrees with what evaluate_floor() computes.
  3. The source file must NOT contain bare integer literals ≥ 20 that appear
     inside human-readable string literals in reason/banner output lines
     (pattern: `reason = "...NN-department..."` or `print("...NN-department...")`).
  4. BOTH DEPARTMENT LAYOUTS. A flat tree (departments/<specialty>/) must pass —
     that is the unmigrated layout every box has today. A migrated tree
     (departments/<department>/<specialty>/) must ALSO pass, ten folders with
     nine must fail, and ten folders with one required specialty missing must
     fail. The module advertises which shapes it understands with
     verdict["department_layout"]; while that key is absent the ten-folder
     matrix is reported SKIP, never FAILED, so an unmigrated box is never
     failed on a shape the module does not implement yet.

HOW THE CHECK WORKS:
  - Import evaluate_floor from the module under test (no side-effects).
  - Build a synthetic departments_dir with exactly the right set of folders
    so evaluate_floor() returns floor_met=True with zero declines.
  - Assert that the returned `reason` string embeds the computed
    expected_floor_count — not any other integer.
  - Parse the source with ast to find string literals in assignment/print
    nodes that contain a digit-department pattern and verify those digits
    match the computed floor.
  - Build the ten-department nested fixture from department-groups.json and
    run the plan's pass/nine/missing-specialty matrix when the module
    advertises the shape.

EXIT:
  0 — PASS (no drift)
  1 — FAIL (hardcoded mismatch detected or import failed)

Usage:
  python3 scripts/check-floor-count-drift.py
"""
import ast
import json
import os
import re
import sys
import tempfile
from pathlib import Path

# ── Locate department-floor.py ───────────────────────────────────────────────
REPO_ROOT = Path(__file__).resolve().parent.parent
FLOOR_PY = REPO_ROOT / "23-ai-workforce-blueprint" / "scripts" / "department-floor.py"
if not FLOOR_PY.exists():
    print(f"[FAIL] department-floor.py not found at expected path: {FLOOR_PY}", file=sys.stderr)
    sys.exit(1)

# ── Import evaluate_floor (filename has a hyphen — use importlib.util) ──────
import importlib.util
spec = importlib.util.spec_from_file_location("department_floor", FLOOR_PY)
if spec is None or spec.loader is None:
    print(f"[FAIL] Could not load spec for {FLOOR_PY}", file=sys.stderr)
    sys.exit(1)
floor_mod = importlib.util.module_from_spec(spec)
try:
    # Add the scripts dir to sys.path so department-floor.py can find its siblings
    sys.path.insert(0, str(FLOOR_PY.parent))
    spec.loader.exec_module(floor_mod)  # type: ignore[attr-defined]
except Exception as exc:
    print(f"[FAIL] Could not exec {FLOOR_PY}: {exc}", file=sys.stderr)
    sys.exit(1)

try:
    evaluate_floor = floor_mod.evaluate_floor
    HARDCODED_MANDATORY = floor_mod.HARDCODED_MANDATORY
    universal_primary_vertical_departments = floor_mod.universal_primary_vertical_departments
    load_naming_map = floor_mod.load_naming_map
    mandatory_ids = floor_mod.mandatory_ids
except AttributeError as exc:
    print(f"[FAIL] department_floor missing expected symbol: {exc}", file=sys.stderr)
    sys.exit(1)

# ── Compute the expected floor count from live data ──────────────────────────
nm = load_naming_map()
mandatory_count = len(HARDCODED_MANDATORY)
universal_primaries = universal_primary_vertical_departments(nm)
universal_count = len(universal_primaries)
expected_floor_count = mandatory_count + universal_count

print(f"[INFO] HARDCODED_MANDATORY count : {mandatory_count}")
print(f"[INFO] universal_primary count   : {universal_count}")
print(f"[INFO] expected_floor_count      : {expected_floor_count}")

# ── Build a synthetic departments_dir with all required folders ──────────────
failures = []
with tempfile.TemporaryDirectory() as tmpdir:
    depts_dir = Path(tmpdir) / "departments"
    depts_dir.mkdir()
    # Create one folder per expected floor department (mandatory + universal primary)
    all_floor_ids = mandatory_ids(nm) + universal_primaries
    for did in all_floor_ids:
        (depts_dir / did).mkdir(exist_ok=True)

    verdict = evaluate_floor(
        departments_dir=depts_dir,
        build_state={},   # no declines
        core_answers={},
    )

# ── Check 1: floor_met must be True ─────────────────────────────────────────
if not verdict["floor_met"]:
    failures.append(
        f"Check 1 FAIL: evaluate_floor() returned floor_met=False even with all "
        f"required folders present. missing_mandatory={verdict['missing_mandatory']}, "
        f"missing_universal_primary={verdict['missing_universal_primary']}"
    )

# ── Check 1b: the TEN-DEPARTMENT FOLDER shape — accept BOTH layouts ──────────
# A box that has NOT been migrated (departments/<specialty>/ flat) is Check 1
# above and must keep passing. A migrated box (departments/<department>/
# <specialty>/) must ALSO pass. The module advertises which shapes it
# understands with verdict["department_layout"]; while that key is absent the
# ten-folder matrix is SKIPPED, never failed, so this guard cannot fail an
# box on a shape the module does not implement yet. Once the key appears the
# matrix is ENFORCED: ten folders pass, nine fail, and ten folders with one
# required specialty missing fail.
GROUP_MAP = FLOOR_PY.parent.parent / "department-groups.json"

try:
    _gm = json.loads(GROUP_MAP.read_text(encoding="utf-8"))
    _depts = _gm.get("departments") if isinstance(_gm, dict) else None
except (OSError, json.JSONDecodeError):
    _depts = None

_floor_ids = set(mandatory_ids(nm)) | set(universal_primaries)
group_specs = {}
if isinstance(_depts, dict):
    for _dep, _data in _depts.items():
        if not isinstance(_data, dict):
            continue
        group_specs[_dep] = [s for s in (_data.get("specialties") or []) if s in _floor_ids]


def _nested_verdict(omit_department=None, drop_specialty=None):
    """evaluate_floor() on a nested departments/<department>/<specialty>/ tree."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir) / "departments"
        root.mkdir()
        for dep, specs in group_specs.items():
            if dep == omit_department:
                continue
            dd = root / dep
            dd.mkdir()
            for spec in specs:
                if spec != drop_specialty:
                    (dd / spec).mkdir()
        return evaluate_floor(
            departments_dir=root,
            build_state={},
            core_answers={},
        )


layout_checked = False
if not group_specs:
    print("[SKIP] ten-folder shape: department-groups.json absent or unreadable — "
          "flat layout only")
elif "department_layout" not in verdict:
    print("[SKIP] ten-folder shape: department-floor.py does not advertise "
          "'department_layout' yet — flat layout accepted, shape not enforced")
else:
    layout_checked = True
    ten = _nested_verdict()
    if not ten.get("floor_met"):
        failures.append(
            f"Check 1b FAIL: the ten-department nested layout "
            f"(departments/<department>/<specialty>/) returned floor_met=False; "
            f"reason={ten.get('reason')!r}"
        )
    first_dep = sorted(group_specs)[0]
    nine = _nested_verdict(omit_department=first_dep)
    if nine.get("floor_met"):
        failures.append(
            f"Check 1b FAIL: nine department folders (omitting {first_dep!r}) "
            f"returned floor_met=True; the ten-folder shape must fail at nine"
        )
    drop_dep, drop_spec = next(
        (d, s) for d, specs in sorted(group_specs.items()) for s in sorted(specs)
    )
    missing = _nested_verdict(drop_specialty=drop_spec)
    if missing.get("floor_met"):
        failures.append(
            f"Check 1b FAIL: ten department folders missing required specialty "
            f"{drop_dep}/{drop_spec} returned floor_met=True; a missing required "
            f"specialty must fail"
        )

# ── Check 2: when floor is met, reason must embed the computed total floor ────
# The reason string may include sub-counts (mandatory count, universal count,
# declined count) as well as the total. We only require that the TOTAL
# expected_floor_count appears somewhere in the reason, and that no integer
# in the reason exceeds the total (which would indicate a stale hardcoded value
# from a previously larger floor that has since changed).
reason = verdict.get("reason", "")
if verdict.get("floor_met"):
    reason_integers = [int(m) for m in re.findall(r"\b(\d{2,})\b", reason)]
    # Any integer LARGER than expected_floor_count is definitely stale.
    stale_in_reason = [n for n in reason_integers if n > expected_floor_count]
    if stale_in_reason:
        failures.append(
            f"Check 2 FAIL: reason string contains integer(s) {stale_in_reason} "
            f"larger than the computed expected_floor_count={expected_floor_count}. "
            f"These are stale hardcoded values. reason={reason!r}"
        )
    elif reason_integers and expected_floor_count not in reason_integers:
        # Reason has integers but the total is missing — still a problem
        failures.append(
            f"Check 2 FAIL: reason string integers {reason_integers} do not include "
            f"expected_floor_count={expected_floor_count} (the total floor). "
            f"reason={reason!r}"
        )

# ── Check 3: scan for hardcoded floor integers — string literals AND comments ─
# TWO FIXES over the original Check 3 (both proven blind by the OQ-7-style drift
# this file itself carried until v2.8.0: stale "22 + 6 = 28" / "23 + 6 = 29"
# comments sat right next to a module docstring that had already moved past
# them, and Check 3 never caught it):
#
#   1. PATTERN was ONLY `(\d{2,})-department` (a literal hyphen joining the
#      number to the word "department"). None of this file's actual floor
#      prose is phrased that way — it is phrased as "NN mandatory", "NN
#      universal-primary", and "A + B = NN" arithmetic. HARDCODED_FLOOR_PATTERNS
#      below adds all three so an equation like "22 + 6 = 28" or a bare
#      "23 mandatory canonical" is no longer invisible to this guard.
#   2. SOURCE was ONLY ast.Constant string literals (docstrings, print() /
#      f-string arguments) via ast.walk(). Python's ast module does not
#      represent `#` comments at all — they are discarded by the tokenizer
#      before parsing ever sees them — so every one of this file's extensive
#      `#`-prefixed explanatory comments (which is where MOST of its floor
#      prose actually lives) was structurally invisible to Check 3, no matter
#      what pattern it used. COMMENT_TEXTS below extracts real COMMENT tokens
#      via the `tokenize` module (the correct way to see comments — never
#      regex-split on a bare "#", which false-fires inside string literals)
#      and scans them with the same pattern set.
source = FLOOR_PY.read_text(encoding="utf-8")

# Each pattern is paired with the QUANTITY it captures — "NN mandatory" and
# "NN universal-primary" are legitimate SUB-counts (must equal mandatory_count
# / universal_count respectively, NOT the total floor), while "NN-department"
# and "A + B = NN" arithmetic assert the TOTAL. Comparing every capture against
# expected_floor_count (the original design's implicit assumption) would make
# a CORRECT "24 mandatory" line false-fire, since 24 != 30.
HARDCODED_FLOOR_PATTERNS = [
    # "28-department" / "30-department" (original pattern, kept) — TOTAL.
    (re.compile(r"(\d{2,})-department"), "expected_floor_count"),
    # "22 mandatory" / "23 mandatory canonical" (word boundary so "223" or an
    # ordinal like "23rd mandatory" does not false-match) — MANDATORY sub-count.
    (re.compile(r"\b(\d{2,})\s+mandatory\b"), "mandatory_count"),
    # "7 universal-primary" / "6 universal primary" — UNIVERSAL-PRIMARY sub-count.
    (re.compile(r"\b(\d+)\s+universal[\s-]primary\b"), "universal_count"),
    # "22 + 6 = 28" style arithmetic — capture the right-hand TOTAL.
    (re.compile(r"\d+\s*\+\s*\d+\s*=\s*(\d{2,})\b"), "expected_floor_count"),
]
_EXPECTED_VALUES = {
    "expected_floor_count": expected_floor_count,
    "mandatory_count": mandatory_count,
    "universal_count": universal_count,
}


def _find_floor_mismatches(text, line_no, label):
    out = []
    for pattern, quantity in HARDCODED_FLOOR_PATTERNS:
        expected = _EXPECTED_VALUES[quantity]
        for m in pattern.finditer(text):
            n = int(m.group(1))
            if n != expected:
                out.append(
                    f"Check 3 FAIL: {label} line {line_no}: contains "
                    f"'{m.group(0)}' ({quantity}={n}) but computed {quantity}={expected}. "
                    f"Text: {text[max(0, m.start() - 40):m.end() + 20]!r}"
                )
    return out


try:
    tree = ast.parse(source)
except SyntaxError as exc:
    failures.append(f"Check 3 FAIL: could not parse {FLOOR_PY}: {exc}")
    tree = None

if tree is not None:
    # 3a. String literals (docstrings, print()/f-string arguments).
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant):
            continue
        if not isinstance(node.value, str):
            continue
        failures.extend(_find_floor_mismatches(node.value, node.lineno, "string literal"))

    # 3b. `#` comments — invisible to ast.walk(); tokenize is the only correct
    # way to see them (a bare `"#" in line` regex would false-fire on a "#"
    # that appears inside a string literal, e.g. a URL fragment or MCP-server
    # id, of which this file's later utility code has a few).
    try:
        import io
        import tokenize as _tokenize
        for tok in _tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == _tokenize.COMMENT:
                failures.extend(_find_floor_mismatches(tok.string, tok.start[0], "comment"))
    except _tokenize.TokenizeError as exc:  # pragma: no cover - defensive
        failures.append(f"Check 3 FAIL: could not tokenize {FLOOR_PY} for comments: {exc}")

# ── Check 4: expected_floor_count in verdict matches our independently computed value ──
if verdict.get("expected_floor_count") != expected_floor_count:
    failures.append(
        f"Check 4 FAIL: verdict['expected_floor_count']={verdict.get('expected_floor_count')} "
        f"!= independently computed {expected_floor_count}"
    )

# ── Report ───────────────────────────────────────────────────────────────────
if failures:
    print("", file=sys.stderr)
    print("FLOOR COUNT DRIFT DETECTED", file=sys.stderr)
    for f in failures:
        print(f"  {f}", file=sys.stderr)
    print("", file=sys.stderr)
    print(
        f"FIX: department-floor.py must derive all floor counts from runtime data "
        f"(len(HARDCODED_MANDATORY) + len(universal_primary_vertical_departments())). "
        f"The computed floor is currently {expected_floor_count}.",
        file=sys.stderr,
    )
    sys.exit(1)

print(
    f"[PASS] department-floor.py floor count drift check — "
    f"no hardcoded floor counts detected. "
    f"Computed floor = {expected_floor_count} "
    f"({mandatory_count} mandatory + {universal_count} universal-primary-vertical). "
    f"Layouts: flat PASS"
    + (
        f" + ten-department PASS ({len(group_specs)} folders, nine fails, "
        f"missing specialty fails)"
        if layout_checked
        else " (ten-department shape not enforced; module has not migrated)"
    )
    + "."
)
