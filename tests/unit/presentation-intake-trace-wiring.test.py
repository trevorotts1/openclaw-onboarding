#!/usr/bin/env python3
"""tests/unit/presentation-intake-trace-wiring.test.py

REGRESSION GUARD — T0-12 / A10: the intake-trace checker was declared advisory.

51-signature-presentation/SKILL.md states that EVERY rule is machine-enforced by
a fail-closed prover and never advisory, yet the intake-trace checker (the rule
that defines this skill's value — choice-first, one question per turn) was the
one rule nothing enforced. prove_sp_routing.py's required-wrapper list did not
name _chk_sp_intake_trace, so --check-wiring could not refuse an engine that
dropped the gate: an eight-question batched interaction that supplied its own
intake RECORD as the only evidence of how the intake was CONDUCTED sailed
through every preflight to a signed certificate.

THE FIX (already on main, commit 1b2664e6): _chk_sp_intake_trace joins the
required list, so check_wiring() refuses an engine that does not DEFINE and
REGISTER the wrapper. Commit 75bd7a067 moved that list from a module-level
WIRE_SYMBOLS into a local `required = [...]` inside _check_wiring; this test
reads it from the prover's own source with ast.

WHAT THIS FILE PROVES (hermetic: staged engine sources in a tempdir; no network,
no box state, nothing outside the checkout is written):

  T1  the REAL engine build_deck.py passes --check-wiring (all five wrappers
      defined + registered, including _chk_sp_intake_trace)
  T2  the prover's `required` list names _chk_sp_intake_trace (the promotion is
      load-bearing)
  T3  an engine MISSING the _chk_sp_intake_trace definition -> refused
  T4  an engine that DEFINES but does not REGISTER _chk_sp_intake_trace ->
      refused (defined-but-unregistered is still a gap)
  T5  MUTATION PROOF: drop _chk_sp_intake_trace from the prover's `required`
      list and the missing-wrapper engine from T3 silently PASSES (RED);
      restore it and the engine is refused again (GREEN). This is the exact
      regression the fix closes — without the symbol in the list, the gate can
      vanish unnoticed.
  T6  an engine missing the _chk_sp_intake (8 Questions) DEFINITION while
      _chk_sp_intake_trace is kept -> refused (a name matched as loose text
      would find it inside _chk_sp_intake_trace)
  T7  an engine that DEFINES _chk_sp_intake but drops its REGISTRATION while
      _chk_sp_intake_trace is kept -> refused
  T8  each of the other four gates, definition removed or registration removed
      -> refused

Run: python3 tests/unit/presentation-intake-trace-wiring.test.py
"""
from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import shutil
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SKILL51 = REPO_ROOT / "51-signature-presentation"
PROVER = SKILL51 / "scripts" / "prove_sp_routing.py"
ENGINE = (REPO_ROOT / "23-ai-workforce-blueprint" / "templates" / "role-library"
          / "presentations" / "scripts" / "build_deck.py")

PASSN = 0
FAILN = 0


def pass_(m):
    global PASSN
    PASSN += 1
    print("  PASS: %s" % m)


def fail_(m, extra=""):
    global FAILN
    FAILN += 1
    print("  FAIL: %s" % m)
    if extra:
        print("        %s" % extra)


def _load_prover(path=None):
    spec = importlib.util.spec_from_file_location("prove_sp_routing_under_test", path or PROVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_wiring(prover, engine):
    """check_wiring returns 0 (PASS) or 1 (refused) and prints its verdict."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = prover.check_wiring(engine)
    return rc, out.getvalue()


def _required_assignment(src: str) -> ast.Assign:
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "required" for t in node.targets)):
            return node
    raise AssertionError("no `required = [...]` list in prove_sp_routing.py")


def _required_from_prover_source():
    return ast.literal_eval(_required_assignment(PROVER.read_text(encoding="utf-8")).value)


def _mutated_prover_without(tmp: Path, symbol: str) -> Path:
    """A copy of the prover whose `required` list leaves *symbol* out."""
    src = PROVER.read_text(encoding="utf-8")
    node = _required_assignment(src)
    names = [n for n in ast.literal_eval(node.value) if n != symbol]
    assert symbol not in names, "mutation did not drop %s" % symbol
    segment = ast.get_source_segment(src, node.value)
    mutated = src.replace(segment, repr(names), 1)
    assert mutated != src
    p = tmp / ("prove_sp_routing_without_%s.py" % symbol)
    p.write_text(mutated, encoding="utf-8")
    return p


def _engine_missing_def(tmp: Path, symbol: str) -> Path:
    """An engine that drops the definition line of *symbol* only."""
    src = ENGINE.read_text(encoding="utf-8")
    lines = src.splitlines()
    kept = [ln for ln in lines if ("def %s(" % symbol) not in ln]
    assert len(kept) == len(lines) - 1, "expected one def line for %s" % symbol
    p = tmp / ("build_deck_no_%s_def.py" % symbol.lstrip("_"))
    p.write_text("\n".join(kept) + "\n", encoding="utf-8")
    return p


def _engine_unregistered(tmp: Path, symbol: str) -> Path:
    """An engine that DEFINES *symbol* but never REGISTERS it in
    PREFLIGHT_REQUIRED (the '<sym>)' reference is stripped)."""
    src = ENGINE.read_text(encoding="utf-8")
    old = symbol + ")"
    assert src.count(old) >= 1, "no registration of %s in the engine" % symbol
    new = src.replace(old, "_REMOVED)")
    assert new.count(old) == 0
    assert ("def %s(" % symbol) in new, "%s definition must stay" % symbol
    p = tmp / ("build_deck_unregistered_%s.py" % symbol.lstrip("_"))
    p.write_text(new, encoding="utf-8")
    return p


def main() -> int:
    prover = _load_prover()
    required = _required_from_prover_source()
    tmp = Path(tempfile.mkdtemp(prefix="spwire_"))
    try:
        # ---- T1: real engine passes --check-wiring -------------------------
        if not ENGINE.is_file():
            fail_("T1 engine build_deck.py not found at %s" % ENGINE)
        else:
            rc, out = _run_wiring(prover, ENGINE)
            if rc == 0 and "PASS" in out:
                pass_("T1 real engine passes --check-wiring (all five wrappers wired)")
            else:
                fail_("T1 real engine FAILED --check-wiring", (out + " rc=%r" % rc)[:400])

        # ---- T2: the required list names the intake-trace wrapper ----------
        if "_chk_sp_intake_trace" in required:
            pass_("T2 the prover's required list includes _chk_sp_intake_trace (promotion load-bearing)")
        else:
            fail_("T2 _chk_sp_intake_trace missing from the prover's required list", str(required))

        # ---- T3: engine missing the definition -> refused ------------------
        if ENGINE.is_file():
            no_def = _engine_missing_def(tmp, "_chk_sp_intake_trace")
            rc, out = _run_wiring(prover, no_def)
            if rc != 0 and "_chk_sp_intake_trace" in out:
                pass_("T3 engine missing _chk_sp_intake_trace def -> refused")
            else:
                fail_("T3 missing-def engine was NOT refused", (out + " rc=%r" % rc)[:400])

            # ---- T4: defined but not registered -> refused -----------------
            unreg = _engine_unregistered(tmp, "_chk_sp_intake_trace")
            rc, out = _run_wiring(prover, unreg)
            if rc != 0 and "_chk_sp_intake_trace" in out:
                pass_("T4 defined-but-unregistered _chk_sp_intake_trace -> refused")
            else:
                fail_("T4 unregistered engine was NOT refused", (out + " rc=%r" % rc)[:400])

            # ---- T6: _chk_sp_intake definition removed, _trace kept --------
            intake_no_def = _engine_missing_def(tmp, "_chk_sp_intake")
            if "def _chk_sp_intake_trace(" in intake_no_def.read_text(encoding="utf-8"):
                rc, out = _run_wiring(prover, intake_no_def)
                if rc != 0 and "_chk_sp_intake" in out:
                    pass_("T6 engine missing _chk_sp_intake def (trace kept) -> refused")
                else:
                    fail_("T6 missing-def _chk_sp_intake engine was NOT refused",
                          (out + " rc=%r" % rc)[:400])
            else:
                fail_("T6 staged engine lost _chk_sp_intake_trace too")

            # ---- T7: _chk_sp_intake unregistered, _trace kept --------------
            intake_unreg = _engine_unregistered(tmp, "_chk_sp_intake")
            if "def _chk_sp_intake_trace(" in intake_unreg.read_text(encoding="utf-8"):
                rc, out = _run_wiring(prover, intake_unreg)
                if rc != 0 and "_chk_sp_intake" in out:
                    pass_("T7 defined-but-unregistered _chk_sp_intake (trace kept) -> refused")
                else:
                    fail_("T7 unregistered _chk_sp_intake engine was NOT refused",
                          (out + " rc=%r" % rc)[:400])
            else:
                fail_("T7 staged engine lost _chk_sp_intake_trace too")

            # ---- T8: the other four gates are still guarded ----------------
            for gate in ("_chk_sp_claim", "_chk_sp_structure",
                         "_chk_sp_no_pitch", "_chk_sp_intake_trace"):
                rc, out = _run_wiring(prover, _engine_missing_def(tmp, gate))
                if rc != 0 and gate in out:
                    pass_("T8 %s definition removed -> refused" % gate)
                else:
                    fail_("T8 missing-def %s engine was NOT refused" % gate,
                          (out + " rc=%r" % rc)[:400])
                rc, out = _run_wiring(prover, _engine_unregistered(tmp, gate))
                if rc != 0 and gate in out:
                    pass_("T8 %s unregistered -> refused" % gate)
                else:
                    fail_("T8 unregistered %s engine was NOT refused" % gate,
                          (out + " rc=%r" % rc)[:400])

        # ---- T5: MUTATION PROOF --------------------------------------------
        # Mutate: drop _chk_sp_intake_trace from the prover's required list. The
        # missing-def engine from T3 must now silently PASS (the regression the
        # fix closes).
        mutated = _load_prover(_mutated_prover_without(tmp, "_chk_sp_intake_trace"))
        no_def = _engine_missing_def(tmp, "_chk_sp_intake_trace")
        rc_mutated, out_mutated = _run_wiring(mutated, no_def)
        if rc_mutated == 0 and "PASS" in out_mutated:
            pass_("T5 RED: with _chk_sp_intake_trace dropped from the required list, "
                  "the missing-wrapper engine silently passes (regression exposed)")
        else:
            fail_("T5 mutation did not expose the regression",
                  (out_mutated + " rc=%r" % rc_mutated)[:400])

        # Revert proof: with the symbol restored, the engine is refused again.
        rc_restored, out_restored = _run_wiring(prover, no_def)
        if rc_restored != 0 and "_chk_sp_intake_trace" in out_restored:
            pass_("T5 GREEN: with _chk_sp_intake_trace in the required list, the "
                  "missing-wrapper engine is refused again")
        else:
            fail_("T5 revert did not restore enforcement",
                  (out_restored + " rc=%r" % rc_restored)[:400])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n=== %d passed, %d failed ===" % (PASSN, FAILN))
    return 1 if FAILN else 0


if __name__ == "__main__":
    sys.exit(main())
