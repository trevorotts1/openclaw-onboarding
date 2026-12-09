#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_reconcile_orphan_shared_utils.py -- U006 + DEC9 N6 (WS20-c) coverage.

Proves shared-utils/reconcile-orphan-shared-utils.py makes canonical DELETIONS
reach the additive-merge shared-utils/ tree, without ever deleting in place, and
(DEC9 / order N6) without ever touching a file canonical did not ship.

DEC9 change under test: "no source counterpart" alone is no longer enough to
quarantine. A file is quarantined ONLY when its relative path AND its bytes both
match shared-utils/_retired-shared-utils.json (generated from canonical history
by gen-retired-shared-utils-ledger.py). Everything else is KEPT:
  - a file with a source counterpart                       -> untouched
  - a dest file whose rel path is in no ledger entry       -> box-authored, kept
  - a ledger path whose bytes are NOT a recorded sha       -> CONFLICT, kept, rc 4

Tests:
 1. AC#3 zero false positives: a CLEAN tree reports no orphans (rc 0).
 2. N6-1 an UNMODIFIED retired shipped file is quarantined by --apply and listed.
 3. N6-2 a MODIFIED retired shipped file is left and reported CONFLICT (rc 4).
 4. N6-3 a box-authored file (no ledger entry) is never moved nor reported.
 5. AC#2 dry-run reports what --apply would quarantine and moves nothing.
 6. AC#3 drift of a still-shipped file is not an orphan.
 7. Restore round-trip: --restore puts the quarantined file back.
 8. Edge: a symlinked ledger candidate is reported (rc 4), never moved.
 9. Edge: a missing --src tree is fatal (rc 2), nothing touched.
10. N6-4 --apply with no ledger is fatal (rc 2) and touches nothing.
11. N6-5 the committed ledger really names rescue-supervise.py (order N6) with
    the sha the Mac's copy would carry, and the generator reproduces it.

Run: python3 -m pytest shared-utils/test_reconcile_orphan_shared_utils.py
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
TOOL = HERE / "reconcile-orphan-shared-utils.py"
LEDGER = HERE / "_retired-shared-utils.json"
GEN = HERE / "gen-retired-shared-utils-ledger.py"
SCHEMA = "openclaw/retired-shared-utils@1"


def run_tool(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True, text=True, timeout=60,
    )


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_ledger(path: Path, retired: dict) -> Path:
    path.write_text(json.dumps({"schema": SCHEMA, "retired": retired}), encoding="utf-8")
    return path


@pytest.fixture
def trees(tmp_path: Path):
    """A canonical src tree, a dest tree, and a ledger that retires one file.

    dest/retired_helper.py IS what canonical shipped at that path (bytes match
    the ledger's recorded sha), so it must be quarantined by --apply.
    dest/local_notes.py has no ledger entry: box-authored, must never move.
    """
    src = tmp_path / "src" / "shared-utils"
    dest = tmp_path / "dest" / "shared-utils"
    src.mkdir(parents=True)
    dest.mkdir(parents=True)
    (src / "helper.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
    (dest / "helper.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
    (dest / "retired_helper.py").write_text("# retired\n", encoding="utf-8")
    (dest / "local_notes.py").write_text("# the box wrote this\n", encoding="utf-8")
    ledger = write_ledger(tmp_path / "ledger.json",
                          {"retired_helper.py": [sha(dest / "retired_helper.py")]})
    return {"root": tmp_path, "src": src, "dest": dest, "ledger": ledger}


# ── 1. zero false positives on a clean tree ───────────────────────────────────
def test_clean_tree_no_orphans(tmp_path: Path):
    src = tmp_path / "src" / "shared-utils"
    dest = tmp_path / "dest" / "shared-utils"
    src.mkdir(parents=True)
    dest.mkdir(parents=True)
    for name in ("a.py", "b.sh"):
        (src / name).write_text("x", encoding="utf-8")
        (dest / name).write_text("x", encoding="utf-8")
    ledger = write_ledger(tmp_path / "ledger.json", {})

    r = run_tool("--src", str(src), "--dest", str(dest), "--ledger", str(ledger))
    assert r.returncode == 0, r.stderr
    assert "orphan=0" in r.stdout
    assert (dest / "a.py").exists() and (dest / "b.sh").exists()


# ── 2. N6-1 an UNMODIFIED retired shipped file is quarantined and listed ──────
def test_unmodified_retired_file_quarantined_and_listed(trees):
    qroot = trees["root"] / "quarantine"
    r = run_tool("--src", str(trees["src"]), "--dest", str(trees["dest"]),
                 "--ledger", str(trees["ledger"]),
                 "--quarantine-root", str(qroot), "--apply")
    assert r.returncode == 0, r.stderr
    assert "QUARANTINED" in r.stdout
    # named in the report AND gone from the live tree ...
    assert "retired_helper.py" in r.stdout
    assert not (trees["dest"] / "retired_helper.py").exists()
    # ... and it lives under a restorable batch with a manifest (never unlinked)
    batches = list((qroot / ".orphan-shared-utils-quarantine").glob("*"))
    assert len(batches) == 1
    manifest = json.loads((batches[0] / "manifest.json").read_text(encoding="utf-8"))
    assert any(item["rel"] == "retired_helper.py" for item in manifest["items"])
    # the box-authored file and the shipped file are untouched
    assert (trees["dest"] / "local_notes.py").exists()
    assert (trees["dest"] / "helper.py").exists()


# ── 3. N6-2 a MODIFIED retired file is left and reported CONFLICT ─────────────
def test_modified_retired_file_left_and_reported(trees):
    (trees["dest"] / "retired_helper.py").write_text("# the box edited this\n",
                                                     encoding="utf-8")
    qroot = trees["root"] / "quarantine"
    r = run_tool("--src", str(trees["src"]), "--dest", str(trees["dest"]),
                 "--ledger", str(trees["ledger"]),
                 "--quarantine-root", str(qroot), "--apply")
    assert r.returncode == 4, f"modified dead file must be rc 4: {r.stdout} {r.stderr}"
    assert "CONFLICT" in r.stderr
    # never moved, even under --apply
    assert (trees["dest"] / "retired_helper.py").exists()
    assert not (qroot / ".orphan-shared-utils-quarantine").exists()


# ── 4. N6-3 a box-authored file is never moved nor reported ───────────────────
def test_box_authored_file_never_moved(trees):
    r = run_tool("--src", str(trees["src"]), "--dest", str(trees["dest"]),
                 "--ledger", str(trees["ledger"]), "--apply")
    assert "local_notes.py" not in r.stdout
    assert "local_notes.py" not in r.stderr
    assert (trees["dest"] / "local_notes.py").exists()


# ── 5. dry-run reports and moves nothing ──────────────────────────────────────
def test_dry_run_reports_nothing_moved(trees):
    r = run_tool("--src", str(trees["src"]), "--dest", str(trees["dest"]),
                 "--ledger", str(trees["ledger"]))
    assert r.returncode == 10, f"expected dry-run rc 10: {r.stderr}"
    assert "WOULD QUARANTINE" in r.stdout
    assert (trees["dest"] / "retired_helper.py").exists()
    assert (trees["dest"] / "local_notes.py").exists()


# ── 6. drift of a still-shipped file is not an orphan ─────────────────────────
def test_drifted_but_present_is_not_orphan(trees):
    (trees["dest"] / "helper.py").write_text("def helper():\n    return 999\n",
                                              encoding="utf-8")
    (trees["dest"] / "retired_helper.py").unlink()
    r = run_tool("--src", str(trees["src"]), "--dest", str(trees["dest"]),
                 "--ledger", str(trees["ledger"]))
    assert r.returncode == 0, r.stdout
    assert "orphan=0" in r.stdout


# ── 7. restore round-trip ─────────────────────────────────────────────────────
def test_restore_round_trip(trees):
    qroot = trees["root"] / "quarantine"
    run_tool("--src", str(trees["src"]), "--dest", str(trees["dest"]),
             "--ledger", str(trees["ledger"]),
             "--quarantine-root", str(qroot), "--apply")
    assert not (trees["dest"] / "retired_helper.py").exists()
    batch = next((qroot / ".orphan-shared-utils-quarantine").glob("*"))
    r = run_tool("--restore", str(batch))
    assert r.returncode == 0, r.stderr
    assert "RESTORE_STATUS ok=1" in r.stdout
    assert (trees["dest"] / "retired_helper.py").exists()


# ── 8. a symlinked ledger candidate is reported, never moved ──────────────────
def test_symlink_ledger_candidate_reported_not_moved(trees):
    target = trees["root"] / "outside-target.py"
    target.write_text("# retired\n", encoding="utf-8")
    link = trees["dest"] / "retired_helper.py"
    link.unlink()
    os.symlink(target, link)
    r = run_tool("--src", str(trees["src"]), "--dest", str(trees["dest"]),
                 "--ledger", str(trees["ledger"]), "--apply")
    assert r.returncode == 4, f"symlink must be rc 4: {r.stdout} {r.stderr}"
    assert "UNREADABLE" in r.stderr
    assert link.is_symlink()


# ── 9. a missing --src tree is fatal, nothing touched ─────────────────────────
def test_missing_src_is_fatal(trees):
    missing = trees["root"] / "does-not-exist"
    r = run_tool("--src", str(missing), "--dest", str(trees["dest"]),
                 "--ledger", str(trees["ledger"]))
    assert r.returncode == 2, r.stderr
    assert "FATAL" in r.stderr
    assert (trees["dest"] / "retired_helper.py").exists()
    assert (trees["dest"] / "helper.py").exists()


# ── 10. N6-4 --apply with no ledger is fatal and touches nothing ──────────────
def test_apply_without_ledger_is_fatal(trees):
    # Copy the tool somewhere with NO ledger beside it and a --src that has none,
    # so path resolution has nothing to find: --apply must refuse.
    tool_copy = trees["root"] / "tools-noledger" / TOOL.name
    tool_copy.parent.mkdir()
    tool_copy.write_text(TOOL.read_text(encoding="utf-8"), encoding="utf-8")
    r = subprocess.run([sys.executable, str(tool_copy),
                        "--src", str(trees["src"]), "--dest", str(trees["dest"]),
                        "--apply"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 2, f"{r.returncode}: {r.stdout} {r.stderr}"
    assert "refusing to quarantine" in r.stderr
    assert (trees["dest"] / "retired_helper.py").exists()


def test_apply_with_broken_ledger_is_fatal(trees):
    # A broken ledger BESIDE the tool (the shipped one) must stop --apply.
    tool_copy = trees["root"] / "tools-badledger" / TOOL.name
    tool_copy.parent.mkdir()
    tool_copy.write_text(TOOL.read_text(encoding="utf-8"), encoding="utf-8")
    (tool_copy.parent / "_retired-shared-utils.json").write_text("{not json",
                                                                 encoding="utf-8")
    r = subprocess.run([sys.executable, str(tool_copy),
                        "--src", str(trees["src"]), "--dest", str(trees["dest"]),
                        "--apply"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 2, f"{r.returncode}: {r.stdout} {r.stderr}"
    assert "refusing to quarantine" in r.stderr
    assert (trees["dest"] / "retired_helper.py").exists()


# ── 11. N6-5 the committed ledger names rescue-supervise.py ───────────────────
def test_committed_ledger_names_rescue_supervise():
    data = json.loads(LEDGER.read_text(encoding="utf-8"))
    assert data["schema"] == SCHEMA
    assert "rescue-supervise.py" in data["retired"], (
        "order N6: the removed pick-up helper must be in the retired allowlist")
    assert data["retired"]["rescue-supervise.py"], "no content sha recorded"


def test_generator_reproduces_committed_ledger(tmp_path: Path):
    out = tmp_path / "regen.json"
    r = subprocess.run([sys.executable, str(GEN), "--out", str(out)],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    got = json.loads(out.read_text(encoding="utf-8"))
    have = json.loads(LEDGER.read_text(encoding="utf-8"))
    assert got["retired"] == have["retired"], (
        "ledger drifted from canonical history -- regenerate with " + GEN.name)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
