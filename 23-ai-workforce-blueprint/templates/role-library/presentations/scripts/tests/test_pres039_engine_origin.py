#!/usr/bin/env python3
"""test_pres039_engine_origin.py -- PRES-039: engine provenance + preflight.

WHAT THIS PROVES
----------------
The canonical engine (this tree, the authoritative ONB distributable) now
carries the engine_origin provenance preflight the CC vendored copy had
(FIX-PLAN Item 7, design Step 1 upstreaming). Ported from the CC copy's
tests/unit/pres039-engine-origin.test.sh assertions T1/T2/T4, plus the
canonical T5 recording path (cmd_new / cmd_status / describe_park) driven
against this checkout's REAL PIPELINE-MANIFEST.json:

  T1  engine_origin() reports the canonical identity: distributor ONB,
      copy role canonical-source-authoritative, contract v1, cutover
      PRES/PRES-049, dedup PRES-039, a 64-hex digest, and a package file
      count that matches the package dir's actual *.py + *.json census.
  T2  The digest is deterministic (two computations on the untouched tree
      agree) and a ONE-BYTE modification to a package file in a copied
      tree changes that tree's digest.
  T3  A stale duplicate on sys.path (subset copy, one file touched) makes
      preflight() refuse with exit 3 / AF-ENGINE-STALE-DUPLICATE.
  T4  An identical-byte mirror on sys.path is recorded, not fatal:
      preflight() returns 0 and notes the mirror.
  T5  The live contract holds on this tree (_check_contract -> no
      problems); a leftover launcher.py that reads
      "DISPATCH_NOTIFY_REFUSED = -70" is flagged naming
      DISPATCH_NOTIFY_REFUSED (the line-anchor regex rejects -70), and a
      tampered "DISPATCH_ENGINE_REFUSED = -120" is flagged likewise
      (canonical numbering: -8 is DISPATCH_OCR_REFUSED in this tree, so
      the PRES-039 engine sentinel is -12).
  T6  diagnose.describe_park prints the origin recorded in state.json, and
      a state without it reports origin NOT RECORDED (the pre-PRES-039 shape).
  T8  Step 6 digest exclusion: a PARITY-MANIFEST.json inside a copied
      tree changes neither its package_digest nor its census count (the
      recorded digest is computed over the manifest-excluded census, so
      runtime-reported digests agree across the sync).
  T9  Step 6 retirement: KNOWN_MISSING_VS_CANONICAL no longer exists on
      the module, and parity_problems() is inert (empty) on this tree,
      which carries no manifest.
  T10 Step 6 parity assertion: a copied tree carrying a faithful
      PARITY-MANIFEST.json (built from the copy's own bytes) shows no
      parity problems; tampering a manifest-covered file outside the
      digest census is named by parity_problems, an unlisted added file
      is named too, and preflight() refuses the tampered copy with
      exit 7 / AF-ENGINE-PARITY-DIVERGED.

No network, no provider call, no spend. Fixtures are copies of this
checkout's own package files, never hand-written stand-ins for them.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

PACKAGE = SCRIPTS / "presentation_job"


def _eo():
    from presentation_job import engine_origin
    return engine_origin


def _copy_top_level(dst_pkg: Path) -> Path:
    """Copy the package's top-level *.py + *.json (the digest census) into
    dst_pkg (a directory named presentation_job)."""
    dst_pkg.mkdir(parents=True)
    for p in sorted(PACKAGE.iterdir()):
        if p.is_file() and p.suffix in (".py", ".json"):
            shutil.copy2(p, dst_pkg / p.name)
    return dst_pkg


# ---------------------------------------------------------------------------
# T1 -- origin identity (CC pres039 T1, canonical values)
# ---------------------------------------------------------------------------
def test_t1_origin_identity():
    eo = _eo()
    origin = eo.engine_origin()
    assert origin["distributor"] == "ONB"
    assert origin["copy_role"] == "canonical-source-authoritative"
    assert origin["contract_version"] == 1
    assert origin["cutover_owner"] == "PRES"
    assert origin["cutover_task"] == "PRES-049"
    assert origin["dedup_task"] == "PRES-039"
    assert len(origin["package_digest"]) == 64
    census = sum(1 for p in PACKAGE.iterdir()
                 if p.is_file() and p.suffix in (".py", ".json"))
    assert origin["package_files"] == census
    assert origin["package_files"] >= 70
    line = eo.format_origin_line(origin)
    assert line.startswith("engine origin: distributor=ONB ")
    assert "role=canonical-source-authoritative" in line


# ---------------------------------------------------------------------------
# T2 -- digest determinism + one-byte modification detection
# ---------------------------------------------------------------------------
def test_t2_digest_deterministic_and_detects_one_byte(tmp_path):
    eo = _eo()
    d1 = eo.package_digest()
    d2 = eo.package_digest()
    assert d1["digest"] == d2["digest"]
    assert d1["files"] == d2["files"]

    mirror = _copy_top_level(tmp_path / "presentation_job")
    assert eo.package_digest(mirror)["digest"] == d1["digest"]

    victim = mirror / "state.py"
    with victim.open("ab") as fh:
        fh.write(b" ")
    changed = eo.package_digest(mirror)
    assert changed["digest"] != d1["digest"]
    # The untouched tree's digest is unaffected by the copy's modification.
    assert eo.package_digest()["digest"] == d1["digest"]


# ---------------------------------------------------------------------------
# T3 -- stale duplicate refuses (CC pres039 T2)
# ---------------------------------------------------------------------------
def test_t3_stale_duplicate_refused(tmp_path, monkeypatch):
    eo = _eo()
    stale = tmp_path / "stale" / "presentation_job"
    stale.mkdir(parents=True)
    for name in ("__init__.py", "engine_origin.py", "state.py",
                 "board.py"):
        shutil.copy2(PACKAGE / name, stale / name)
    with (stale / "state.py").open("a", encoding="utf-8") as fh:
        fh.write("\n# stale copy: one byte of drift is enough\n")
    monkeypatch.setattr(sys, "path", sys.path + [str(tmp_path / "stale")])
    code, report = eo.preflight()
    assert code == 3
    assert report["ok"] is False
    assert report["autofail"] == "AF-ENGINE-STALE-DUPLICATE"


# ---------------------------------------------------------------------------
# T4 -- identical-byte mirror recorded, not fatal (CC pres039 T3)
# ---------------------------------------------------------------------------
def test_t4_identical_mirror_tolerated(tmp_path, monkeypatch):
    eo = _eo()
    _copy_top_level(tmp_path / "mirror" / "presentation_job")
    monkeypatch.setattr(sys, "path", sys.path + [str(tmp_path / "mirror")])
    code, report = eo.preflight()
    assert code == 0
    assert report["ok"] is True
    assert any("identical-byte mirror" in n for n in report.get("notes", []))


# ---------------------------------------------------------------------------
# T5 -- contract holds live; tampered copies flagged (CC pres039 T4/T4b)
# ---------------------------------------------------------------------------
def test_t5_contract_holds_and_tamper_detected(tmp_path):
    eo = _eo()
    ok, problems = eo._check_contract()
    assert ok is True
    assert problems == []

    code, report = eo.preflight()
    assert code == 0
    assert report["contract_problems"] == []

    drift = tmp_path / "drift" / "presentation_job"
    drift.mkdir(parents=True)
    for name in ("__init__.py", "engine_origin.py", "state.py",
                 "board.py"):
        shutil.copy2(PACKAGE / name, drift / name)
    assert eo._check_contract(drift) == (True, [])
    # A box updated in place can still hold the old launcher; its numbers are still checked.
    launcher_copy = drift / "launcher.py"
    src = ("DISPATCH_CAPACITY_REFUSED = -4\nDISPATCH_UNKNOWN_DECK_TYPE = -5\n"
           "DISPATCH_CREDIT_REFUSED = -6\nDISPATCH_NOTIFY_REFUSED = -7\n"
           "DISPATCH_ENGINE_REFUSED = -12\nCAPACITY_STATUS_UNDETERMINED = 1\n")
    launcher_copy.write_text(src, encoding="utf-8")
    assert eo._check_contract(drift) == (True, [])
    launcher_copy.write_text(
        src.replace("DISPATCH_NOTIFY_REFUSED = -7",
                    "DISPATCH_NOTIFY_REFUSED = -70"), encoding="utf-8")
    ok2, problems2 = eo._check_contract(drift)
    assert ok2 is False
    assert any("DISPATCH_NOTIFY_REFUSED" in p for p in problems2)

    src2 = launcher_copy.read_text(encoding="utf-8")
    assert "DISPATCH_ENGINE_REFUSED = -12" in src2
    launcher_copy.write_text(
        src2.replace("DISPATCH_ENGINE_REFUSED = -12",
                     "DISPATCH_ENGINE_REFUSED = -120"), encoding="utf-8")
    ok3, problems3 = eo._check_contract(drift)
    assert ok3 is False
    assert any("DISPATCH_ENGINE_REFUSED" in p for p in problems3)


# ---------------------------------------------------------------------------
# T6 -- diagnose prints the recorded origin (CC pres039 T5)
# ---------------------------------------------------------------------------
def test_t6_describe_park_prints_the_recorded_origin(tmp_path):
    eo = _eo()
    from presentation_job import diagnose

    state = {"schema_version": 1, "job_id": "pj_t6", "phases": [],
             "engine_origin": eo.engine_origin()}
    lines = diagnose.describe_park(state, tmp_path)
    assert any(ln.startswith("engine   : distributor=ONB") for ln in lines)

    del state["engine_origin"]
    assert diagnose.describe_park(state, tmp_path)[0] == (
        "engine   : origin NOT RECORDED (pre-PRES-039 run)")

# ---------------------------------------------------------------------------
# T8 -- Step 6: the digest census excludes PARITY-MANIFEST.json
# ---------------------------------------------------------------------------
def test_t8_digest_excludes_parity_manifest(tmp_path):
    eo = _eo()
    copy = _copy_top_level(tmp_path / "presentation_job")
    before = eo.package_digest(copy)
    (copy / "PARITY-MANIFEST.json").write_text(
        '{"canonical_commit": "deadbeef", "files": []}', encoding="utf-8")
    after = eo.package_digest(copy)
    assert after["digest"] == before["digest"]
    assert after["file_count"] == before["file_count"]
    assert all(f["name"] != "PARITY-MANIFEST.json" for f in after["files"])


# ---------------------------------------------------------------------------
# T9 -- Step 6: the survey list is retired; parity is inert on canonical
# ---------------------------------------------------------------------------
def test_t9_survey_list_retired_parity_inert_on_canonical():
    eo = _eo()
    assert not hasattr(eo, "KNOWN_MISSING_VS_CANONICAL")
    assert eo.PARITY_MANIFEST_NAME == "PARITY-MANIFEST.json"
    assert not (PACKAGE / "PARITY-MANIFEST.json").is_file()
    assert eo.parity_problems() == []
    assert eo.parity_problems(PACKAGE) == []


# ---------------------------------------------------------------------------
# T10 -- Step 6: parity assertion against a faithful manifest, then tamper
# ---------------------------------------------------------------------------
def _write_faithful_manifest(eo, pkg: Path) -> None:
    import hashlib
    entries = []
    for p in sorted(pkg.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts or p.suffix == ".pyc":
            continue
        entries.append({
            "path": p.relative_to(pkg).as_posix(),
            "bytes": p.stat().st_size,
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
        })
    manifest = {
        "canonical_repo": "trevorotts1/openclaw-onboarding",
        "canonical_commit": "0" * 40,
        "package_digest": eo.package_digest(pkg)["digest"],
        "files": entries,
    }
    (pkg / "PARITY-MANIFEST.json").write_text(
        json.dumps(manifest, indent=1), encoding="utf-8")


def test_t10_parity_assertion_faithful_then_tampered(tmp_path):
    eo = _eo()
    copy = tmp_path / "vendored" / "presentation_job"
    shutil.copytree(PACKAGE, copy,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    _write_faithful_manifest(eo, copy)
    assert eo.parity_problems(copy) == []

    code, report = eo.preflight(copy)
    assert code == 0
    assert report["parity_problems"] == []

    # Tamper a manifest-covered file OUTSIDE the digest census (nested
    # Markdown): the digest and the contract are untouched by it, so the
    # refusal must come from the parity branch itself.
    victim = next(p for p in sorted(copy.rglob("*.md")) if p.is_file())
    rel = victim.relative_to(copy).as_posix()
    with victim.open("ab") as fh:
        fh.write(b" ")
    problems = eo.parity_problems(copy)
    assert any(rel in p and "sha256" in p for p in problems)
    code, report = eo.preflight(copy)
    assert code == 7
    assert report["ok"] is False
    assert report["autofail"] == "AF-ENGINE-PARITY-DIVERGED"
    assert any(rel in p for p in report["parity_problems"])

    # An unlisted added file is named as well.
    (copy / "hand_edit.py").write_text("# hand edit\n", encoding="utf-8")
    problems = eo.parity_problems(copy)
    assert any("unlisted file present: hand_edit.py" in p for p in problems)
