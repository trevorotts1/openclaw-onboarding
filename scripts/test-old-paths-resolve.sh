#!/usr/bin/env bash
# F-12 (I-11): prove every baseline old path still resolves to its SOP.
#
# Walks all 2,667 onboarding rows of the committed baseline
# 23-ai-workforce-blueprint/department-groups/_baseline/SOP-MAP.csv.gz, opens
# each path_before, and compares sha256 with the baseline hash, or a change
# listed in SOP-CHANGES.csv.gz, or a strictly proven promoted alias in a change fragment, or the live bytes of the row's path_after when
# the old path resolves to that exact file. A deleted link, a retargeted link
# or a missing MOVE-MAP (which leaves the old path dangling) fails.
#
# Read-only. bash 3.2 safe. Usage: bash scripts/test-old-paths-resolve.sh
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
PY=python3

"$PY" -I -B - "$ROOT" <<'PY'
import csv
import gzip
import hashlib
import json
import os
import sys

root = sys.argv[1]
sys.path.insert(0, os.path.join(root, "scripts"))
from wfc_alias_evidence import promoted_alias_is_proven
baseline = os.path.join(root, "23-ai-workforce-blueprint", "department-groups", "_baseline")
EXPECTED_ROWS = 2664
fatal = []


def open_gz(path):
    if not os.path.isfile(path):
        fatal.append("baseline file missing: %s" % os.path.relpath(path, root))
        return []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


rows = [r for r in open_gz(os.path.join(baseline, "SOP-MAP.csv.gz"))
        if r.get("key", "").startswith("onboarding:")]
changes = open_gz(os.path.join(baseline, "SOP-CHANGES.csv.gz"))

allowed = {}
for r in changes:
    allowed.setdefault(r["path"], set()).update((r["old_sha256"], r["new_sha256"]))

# Ordered deletions (SOP-CHANGES.d fragments, new_sha256=DELETED): a baseline
# row whose file was deliberately removed is exempt from the resolve walk.
# The hash must match the baseline row, so only the recorded bytes may vanish;
# an unrecorded deletion still fails as MISSING below.
deleted_rows = {}
fragment_rows = []
_frag_dir = os.path.join(baseline, "SOP-CHANGES.d")
if os.path.isdir(_frag_dir):
    for _name in sorted(os.listdir(_frag_dir)):
        if not _name.endswith(".csv"):
            continue
        with open(os.path.join(_frag_dir, _name), encoding="utf-8", newline="") as _fh:
            _reader = csv.DictReader(_fh)
            if _reader.fieldnames != ["key", "path", "old_sha256", "new_sha256", "ledger_row", "reason"]:
                fatal.append("invalid change fragment header: %s" % _name)
                continue
            for _r in _reader:
                fragment_rows.append(_r)
                if (_r.get("new_sha256") or "").strip() == "DELETED" and (_r.get("ledger_row") or "").strip():
                    _path = (_r.get("path") or "").strip()
                    deleted_rows.setdefault(_path, set()).add((_r.get("old_sha256") or "").strip())
                    if _path.startswith("sha256:"):
                        deleted_rows.setdefault(_path[7:], set()).add((_r.get("old_sha256") or "").strip())

_deleted_count = sum(1 for r in rows
                     if r.get("sha256", "") in deleted_rows.get(r.get("path_before", ""), ())
                     or r.get("sha256", "") in deleted_rows.get(r.get("path_after", ""), ()))
if len(rows) - _deleted_count != EXPECTED_ROWS:
    fatal.append("baseline onboarding rows: expected %d live rows, found %d (%d total, %d listed deletions)"
                 % (EXPECTED_ROWS, len(rows) - _deleted_count, len(rows), _deleted_count))

# Every baseline old path must be declared by a MOVE-MAP (F-12: deleting a
# MOVE-MAP must fail, not quietly shrink the alias table).
dg = os.path.join(root, "23-ai-workforce-blueprint", "department-groups")
declared = {}
archived = {}
move_maps = 0
if os.path.isdir(dg):
    for name in sorted(os.listdir(dg)):
        mm = os.path.join(dg, name, "MOVE-MAP.json")
        if not os.path.isfile(mm):
            continue
        move_maps += 1
        with open(mm, encoding="utf-8") as fh:
            contract = json.load(fh)
            declared.update(contract.get("aliases") or {})
            archived.update(contract.get("archived_as") or {})
if move_maps != 10:
    fatal.append("MOVE-MAP files: expected 10, found %d" % move_maps)
def _is_listed_deletion(r):
    for p in (r.get("path_before", ""), r.get("path_after", "")):
        if r.get("sha256", "") in deleted_rows.get(p, ()):
            return True
        if hashlib.sha256(p.encode()).hexdigest() in deleted_rows and r.get("sha256", "") in deleted_rows[hashlib.sha256(p.encode()).hexdigest()]:
            return True
    return False


undeclared = [r["path_before"] for r in rows
              if r["path_before"] not in declared and not _is_listed_deletion(r)]
if undeclared:
    fatal.append("baseline old paths not declared by any MOVE-MAP: %d" % len(undeclared))
    for old in undeclared[:10]:
        fatal.append("UNDECLARED %s" % old)

baseline_by_after = {}
for r in rows:
    baseline_by_after.setdefault(r.get("path_after", ""), []).append(r)

baseline_ok = listed_ok = live_ok = 0
failures = []
for r in rows:
    old = r["path_before"]
    op_old = os.path.join(root, old)
    if not os.path.isfile(op_old):
        if _is_listed_deletion(r):
            listed_ok += 1
            continue
        failures.append("MISSING %s" % old)
        continue
    digest = sha256(op_old)
    if digest == r["sha256"]:
        baseline_ok += 1
        continue
    if digest in allowed.get(old, ()) or digest in allowed.get(r.get("path_after", ""), ()):
        listed_ok += 1
        continue
    if promoted_alias_is_proven(root, r, declared, archived, baseline_by_after, fragment_rows):
        listed_ok += 1
        continue
    op_new = os.path.join(root, r.get("path_after", ""))
    if (os.path.isfile(op_new)
            and os.path.realpath(op_old) == os.path.realpath(op_new)
            and digest == sha256(op_new)):
        live_ok += 1
        continue
    failures.append("CHANGED %s (baseline %s, now %s)" % (old, r["sha256"][:12], digest[:12]))

print("old_paths=%d baseline=%d listed_change=%d live_target=%d failed=%d"
      % (len(rows), baseline_ok, listed_ok, live_ok, len(failures)))
for line in fatal + failures[:40]:
    print(line)
if len(failures) > 40:
    print("... %d more failures" % (len(failures) - 40))
sys.exit(0 if not fatal and not failures else 1)
PY
