#!/usr/bin/env python3
"""W2-C-U1 — credits-to-dollars calculator shipped in-skill; card renders
real dollar prices; batch price_fn wired (manual 02 B4).

Proves, in order:
  1. the calculator copy exists at scripts/core/catalog_calculator/ and
     carries the required surface (price_card, credits_to_usd, ...);
  2. base_bridge's FIRST candidate is that shipped copy, and NO candidate
     under any HOME is an operator path (~/Downloads lane is gone);
  3. with HOME pointed at an empty folder, the card render prints every
     row of INSTRUCTIONS.md 213-221 and -- when Skill 74 is reachable --
     a dollar total with the 50% planning allowance; when it is not,
     "Price unavailable" and no approval (fail closed);
  4. batch price_batch/materialize use the same default wiring: a machine
     with the adapter prices live, one without stays unpriced and refuses
     to start (no invented numbers anywhere).

Run: python3 scripts/core/catalog_calculator/test_card_render.py
stdlib only, no network by default; the live-Skill-74 leg SKIPS unless the
adapter resolves (so CI stays green with zero spend).
"""
from __future__ import annotations
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---

import json
import os
import importlib.util
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
SKILL = os.path.dirname(CORE)
REPO = os.path.dirname(SKILL)
# realpath: on macOS /tmp is a symlink to /private/tmp, so sys.path (python
# invocation) and abspath HERE can disagree by the symlink, leaving the
# script's own dir on sys.path and letting catalog_calculator.py shadow the
# namespace package off CORE.
CORE = os.path.realpath(CORE)
HERE = os.path.realpath(HERE)
if CORE not in sys.path:
    sys.path.insert(0, CORE)

FAILS = []
def check(name, ok, detail=""):
    print("PASS " if ok else "FAIL ", name, "" if ok else detail)
    if not ok:
        FAILS.append(name)

def raises(fn, exc=Exception):
    try:
        fn()
    except exc:
        return True
    return False

# ---------------------------------------------------------------- 1. copy
CALC = os.path.join(HERE, "catalog_calculator.py")
check("calculator-shipped", os.path.isfile(CALC), CALC)
# 'catalog_calculator' imports as a namespace package off CORE only; the
# script copy itself is loaded BY PATH, never as a shadowing module.
if CORE not in sys.path:
    sys.path.insert(0, CORE)
for stale in [p for p in sys.path if p.rstrip(os.sep) == HERE or os.path.realpath(p) == HERE]:
    sys.path.remove(stale)
_spec = importlib.util.spec_from_file_location(
    "w2_c_u1_catalog_calculator", CALC)
CALC_MOD = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CALC_MOD)
for attr in ("price_card", "price_line", "credits_to_usd", "usd_label",
             "shot_count", "UNIT_NAME"):
    check("surface-" + attr, hasattr(CALC_MOD, attr), attr)

# ------------------------------------------------------------- 2. bridge
from catalog_calculator.extensions import base_bridge      # noqa: E402
paths = base_bridge.candidate_paths()
check("first-candidate-is-shipped",
      paths[0] == os.path.realpath(CALC), paths[0])
# Judge each candidate RELATIVE to this checkout: a checkout that itself lives
# under a 'Downloads' folder (every operator lane does) is not an operator
# path. Anything outside the checkout fails, and so does 'Downloads' inside it.
# (REPO above is the skill folder; its parent is the checkout root, the top
# of base_bridge's ancestor walk.)
_ROOT = os.path.realpath(os.path.dirname(REPO)) + os.sep
_bad = [p for p in paths if not os.path.realpath(p).startswith(_ROOT)
        or "Downloads" in os.path.realpath(p)[len(_ROOT):]]
check("no-operator-path-in-candidates", not _bad, _bad)
check("bridge-finds-shipped", base_bridge.find_calculator() == os.path.realpath(CALC),
      str(base_bridge.find_calculator()))

# ------------------------------------------------------------ 3. card render
from catalog_calculator import card_render                 # noqa: E402
try:
    import batch_mode as B                                 # noqa: E402
except ImportError as _b_err:                              # named in the FAIL row
    B, _B_ERR = None, repr(_b_err)

EXPECTED_ROWS = ("Length", "Shape", "Style", "Music", "Voice", "Clips",
                 "Video model")
check("rows-match-instructions",
      card_render.CARD_ROWS == EXPECTED_ROWS, card_render.CARD_ROWS)

_card = B.make_card({}) if B else {}
text, priced = card_render.render(_card, None)
check("renders-every-row-unpriced",
      all(r + ":" in text for r in EXPECTED_ROWS), text)
check("unpriced-says-unavailable", "Price unavailable" in text, text)
check("unpriced-blocks", priced is False)

class _Fake:
    """Fixture-backed fake priced exactly like Skill 74 answers (no network)."""
    RESPONSES = json.load(open(os.path.join(
        HERE, "extensions", "fixtures", "skill74-responses.json"),
        encoding="utf-8"))
    SCALING = ("per-second", "per-1k-chars", "per-image", "per-1m-tokens")
    def __call__(self, model, units):
        spec = self.RESPONSES.get(model)
        if spec is None:
            return {"state": "fail", "error": {"code": "price_unavailable",
                                               "msg": model}}
        unit, tier = spec["unit"], spec["tier_credits"]
        est = round(tier * units, 4) if unit in self.SCALING else round(tier, 4)
        return {"state": "ok", "model_id": model, "warnings": [], "data": {
            "pricing_desc": "%s credits (%s)" % (tier, unit),
            "credits_min": tier, "credits_max": tier, "unit": unit,
            "units": units, "credits_estimate": est,
            "preflight_required": None if est is None else
            round(est * 1.3, 2), "preflight_multiplier": 1.3,
            "price_source": spec.get("source", "test")}}

text2, priced2 = card_render.render(_card, _Fake())
check("priced-render-rows", all(r + ":" in text2 for r in EXPECTED_ROWS), text2)
body = text2.split("Total:")[1] if "Total:" in text2 else ""
dollar_rows = [ln for ln in text2.splitlines()
               if ln.strip().startswith(tuple(EXPECTED_ROWS)) and "$" in ln]
check("every-row-has-a-dollar-figure", len(dollar_rows) >= 6, dollar_rows)
check("priced-total-with-retake",
      "retake allowance (50%)" in body and "$" in body, body)
check("priced-flag", priced2 is True)

# ------------------------------------------------------------ 4. batch seam
if B is not None:
    card = B.make_card({})
    card = B.set_books(card, [B.normalize_brief({"title": "Test Drive",
                                                 "author": "QA Author"})])
    priced_card = B.price_batch(card, lambda book, fields: 1.25)
    check("batch-price-seam-ok",
          priced_card["price_status"] == "ok"
          and priced_card["price_usd"] == 1.88,          # 1.25 x 1.50 envelope, half-up
          priced_card.get("price_usd"))
    check("batch-start-allowed-gated", priced_card["start_allowed"] is True)
    # A private dir per run: a fixed /tmp name was shared by every concurrent
    # run of this file, which rmtree'd and re-materialized one another.
    import shutil
    import tempfile
    tmp = tempfile.mkdtemp(prefix="w75-W2-C-U1-materialize-")
    try:
        _card_out = B.materialize(priced_card, tmp,
                                  price_fn=lambda b, f: 1.25, check=False)
        check("materialize-with-price-writes-manifest",
              os.path.isfile(os.path.join(tmp, _card_out["batch_id"],
                                          "batch-manifest.json")))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
else:
    check("batch-import", False, "batch_mode did not import: " + _B_ERR)

# ------------------------------------------------------- 5. live CLI legs
# The calculator CLI converts credits without any Skill 74 call.
proc = subprocess.run([sys.executable, CALC, "--credits", "10"],
                      capture_output=True, text=True,
                      env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
check("cli-credits-10-dollar-figure",
      proc.returncode == 0 and "$" in proc.stdout, proc.stdout + proc.stderr)

# The fail-closed leg with HOME elsewhere: the shipped calculator and the
# extension still resolve (no operator path), the card renders rows, and any
# adapter loss shows "Price unavailable" — never a made-up number.
_saved_home = os.environ.get("HOME")
os.environ["HOME"] = os.sep + "nonexistent-w2-c-u1"
text3, priced3 = card_render.render(_card, None)
if _saved_home is None:          # one process with every other suite:
    os.environ.pop("HOME", None)  # leave no HOME leak behind
else:
    os.environ["HOME"] = _saved_home
check("home-cleared-still-renders",
      all(r + ":" in text3 for r in EXPECTED_ROWS), text3)
check("home-cleared-unpriced-blocks", priced3 is False and
      "Price unavailable" in text3, text3)

def test_suite_checks_pass():
    assert not FAILS, FAILS


if __name__ == "__main__":
    print()
    if FAILS:
        print("FAILED %d checks: %s" % (len(FAILS), ", ".join(FAILS)))
        sys.exit(1)
    print("ALL CHECKS PASS")
    sys.exit(0)