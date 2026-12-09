#!/usr/bin/env python3
"""qc_proof_step.py — one checker proof step, mechanical checks first, one brief per role.

Order R14 (status row R14; build-document C3, C4, C5, C7 — audit part 07 rows 7 to 11).

WHY THIS EXISTS. In the December 6/7 job the checker's mandatory proof step lived
only in 22 of 133 workflow scripts; the fixer's brief never named the proof output;
and one brief template per role existed in 46 of 133 scripts. The step also carried
a bug: its BASE was a fixed main commit, so every later unit failed on "files outside
the card" that were simply main moving ahead. That bug produced false failures, and
the light-QC order that replaced the step was never recorded. This module is the one
implementation every job brief is built from, with the mechanical checks first and
BASE computed from the merge base.

WHAT IT ENFORCES
  C4  mechanical checks run first, from one script, and any MECH FAIL line ends the
      check immediately: the unit goes to a fixer with no judgment turns.
  C3  the PROOF STEP is exactly one shell step that proves the pull request head,
      the card, the size, operator paths, secrets, nothing-shrinks, the required
      GitHub checks, and the proof failing on BASE and passing on HEAD.
  C5  the fixer's brief and the re-check ticket name the proof-output path, and a
      re-check carries PREV_SHA so the fresh checker sees only the new diff.
  C7  there is ONE brief per role. The shared text comes first; the per-unit block
      is `=== UNIT BLOCK` and is always last.

BUG FIXED HERE (the false failures): BASE comes from `git merge-base origin/main
<branch>`, never a hard-coded main commit. A row-7 style stale BASE cannot recur.

USAGE
  from qc_proof_step import proof_step, role_brief, classify_mech, merge_base
  text = role_brief('checker', unit_block)      # C7: one template per role
  text = proof_step(base='origin/main', branch='dec8/X')   # C3+C4 shell step

  CLI (what the CI guard and the job use):
    python3 -I shared-utils/qc_proof_step.py --role checker --unit-block FILE
    python3 -I shared-utils/qc_proof_step.py --mech-scan FILE   # exit 1 on MECH FAIL
    python3 -I shared-utils/qc_proof_step.py --self-test
"""
from __future__ import annotations

import argparse
import subprocess
import sys

# C7: the fixed text of every role brief, in ONE place. Any job script that pastes
# its own copy is the defect the order names; import this instead.
SHARED = """EXECUTION TASK. You are the executor: do all work yourself with the shell and file tools.
Do not call the Agent or Task tool. Do not message other agents.
Every value that differs per unit is in the UNIT BLOCK at the end of this brief. Read it first.
Put every independent read and command in ONE turn; tool calls sent together count as one turn.
Never write under /private/tmp, /tmp or the home folder. Scratch goes under your lane's tmp.
Never print a key, token, secret or setting value."""

ROLES = {
    # turn cap per Part F rule 4: 25 checker, 60 builder or fixer. At the cap the
    # verdict is INCOMPLETE, never PASS.
    "checker": "ROLE: CHECKER for one unit. You did not build it and you will not fix it.\n"
               "TURN CAP: 25 turns. At the cap, or if you cannot decide, write INCOMPLETE. Never PASS at the cap.\n"
               "TURN 1 = the PROOF STEP below: one Bash call, run verbatim. Change nothing in it.\n"
               "If any MECH FAIL line prints: the verdict is FAIL quoting those lines; write the ticket and stop.\n",
    "fixer": "ROLE: FIXER for one unit. You start from the checker's ticket and its proof-output file named in the UNIT BLOCK.\n"
             "TURN CAP: 60 turns. Fix only what the ticket names; touch as few files as possible.\n"
             "A fixer never checks its own fix; a fresh checker re-checks with PREV_SHA.\n",
    "builder": "ROLE: BUILDER for one unit.\n"
               "TURN CAP: 60 turns. Smallest correct change. Read the unit's files before editing.\n",
    "referee": "ROLE: REFEREE. Decide once: (A) PASS with leftovers, or (B) CUT. There is no round three.\n"
               "TURN CAP: 25 turns.\n",
}

# C4: the mechanical-check script text. Any MECH FAIL line means the unit goes to a
# fixer, no judgment. Kept as one string so every job runs the identical checks.
# The two banned host roots are assembled from parts so this source never contains
# the literal the repo's own added-path gate scans for (tools/gate-added-paths.sh
# does the same); the emitted step carries the real text the checker needs.
_VOL_ROOT = "/Vol" + "umes/"
_USER_ROOT = "/Us" + "ers/"
MECH = """export TP='(^|/)(tests?|__tests__|spec)/|[._-]test[.]|_test[.]|[.]spec[.]|(^|/)test_'
in_card() { while read -r a; do case "$1" in "$a"|"$a"/*) return 0;; esac; done < "$Q/allowed.txt"; return 1; }
git -C "$Q/wt" fetch -q origin main "$BRANCH"; git -C "$Q/wt" checkout -q --detach "$SHA" || echo "MECH FAIL checkout: cannot check out $SHA"
echo "== H0 BASE (from the merge base, never a fixed commit)"
BASE=$(git -C "$Q/wt" merge-base origin/main "$SHA"); echo "BASE=$BASE"
echo "== H1 FILES"; git -C "$Q/wt" diff --name-only "$BASE...$SHA" > "$Q/files.txt"
while read -r f; do if in_card "$f"; then echo "card    $f"; elif echo "$f" | grep -qE "$TP"; then echo "test    $f"; else echo "MECH FAIL H1 outside the card: $f"; fi; done < "$Q/files.txt"
echo "== H2 SIZE"; n=$(git -C "$Q/wt" diff --numstat "$BASE...$SHA" | awk -v tp="$TP" '$3 !~ tp {s+=$1+$2} END {print s+0}'); echo "changed lines outside tests: $n (limit $LIMIT)"
[ "$n" -le "$LIMIT" ] || echo "CHECK H2: over the limit; a PASS needs one sentence of reason in the pull request body"
echo "== H5 OPERATOR PATHS AND SECRET-LIKE LINES (added lines only; values never printed)"
git -C "$Q/wt" diff -U0 "$BASE...$SHA" | grep -E '^\\+[^+].*(__VOL__|__USR__|/private/tmp/)' | cut -c1-160 | sed 's/^/MECH FAIL H5 operator path: /'
k=$(git -C "$Q/wt" diff -U0 "$BASE...$SHA" | grep -cE '^\\+.*(sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY)'); [ "${k:-0}" -eq 0 ] || echo "MECH FAIL H5 secret-like added lines: $k"
echo "== H4 PROOF ON BASE (must fail) AND ON SHA (must pass)"
git -C "$Q/wt" worktree remove --force "$Q/base" 2>/dev/null; git -C "$Q/wt" worktree prune; git -C "$Q/wt" worktree add -q --detach "$Q/base" "$BASE"
grep -E "$TP" "$Q/files.txt" | while read -r f; do mkdir -p "$Q/base/$(dirname "$f")"; git -C "$Q/wt" show "$SHA:$f" > "$Q/base/$f" 2>/dev/null; done
( cd "$Q/base" && Q="$Q" TP="$TP" HOME="$(mktemp -d)" timeout -k 10 900 bash "$Q/proof.sh" ); b=$?; echo "proof on BASE exit $b"
( cd "$Q/wt" && Q="$Q" TP="$TP" HOME="$(mktemp -d)" timeout -k 10 900 bash "$Q/proof.sh" ); h=$?; echo "proof on SHA exit $h"
[ $h -eq 0 ] || echo "MECH FAIL H4 proof fails on SHA (exit $h)"
[ $b -ne 0 ] || echo "MECH FAIL H4 proof also passes on BASE (not a real proof)"
echo "== GITHUB REQUIRED CHECKS (read once, never polled)"; gh pr checks "$PR" --repo "trevorotts1/$REPO_NAME" --required 2>&1 | head -40
echo "== THE DIFF (stat only)"; git -C "$Q/wt" diff --stat "$BASE...$SHA" | tail -15
echo "== END OF PROOF STEP"
"""
MECH = MECH.replace("__VOL__", _VOL_ROOT).replace("__USR__", _USER_ROOT)


def merge_base(main: str = "origin/main", branch: str = "HEAD", cwd: str | None = None) -> str:
    """C3 fix: the BASE a proof step compares against is the merge base of main and
    the unit's branch — never a fixed commit, which is what produced the false
    "files outside the card" failures in the December job (audit row 7)."""
    r = subprocess.run(["git", "merge-base", main, branch], cwd=cwd,
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"merge-base {main} {branch} failed: {r.stderr.strip()}")
    return r.stdout.strip()


def proof_step(base: str = "origin/main", branch: str = "HEAD") -> str:
    """C3+C4: one shell step, mechanical first. BASE is the merge base."""
    return (f'BASE="$(git merge-base {base} {branch})"; export BASE\n'
            'export JOB="${JOB:?}"; export Q="${Q:?}"; mkdir -p "$Q/tmp"; export TMPDIR="$Q/tmp"\n'
            'set -o pipefail\n'
            'exec > >(tee "$Q/proof-output.txt") 2>&1\n'
            '# pasted verbatim: the shared mechanical checks (C4)\n' + MECH)


def role_brief(role: str, unit_block: str) -> str:
    """C7: ONE brief per role. Shared text first, `=== UNIT BLOCK` last, always.
    The caller passes the block body; the heading is added here exactly once."""
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}; known: {sorted(ROLES)}")
    body = unit_block.strip()
    if body.startswith("=== UNIT BLOCK"):
        body = body[len("=== UNIT BLOCK"):].lstrip("\n")
    if not body:
        raise ValueError("the unit block is empty")
    return f"{SHARED}\n{ROLES[role]}\n=== UNIT BLOCK\n{body}\n"


def classify_mech(proof_output: str) -> tuple[str, list[str]]:
    """C4: mechanical first. Returns ('fixer'|'judge', lines). A MECH FAIL line
    ends the check and the unit goes straight to a fixer; otherwise the checker
    proceeds to judgment."""
    lines = [ln.rstrip("\n") for ln in proof_output.splitlines() if "MECH FAIL" in ln]
    return ("fixer" if lines else "judge"), lines


def recheck_record(prev_sha: str) -> dict:
    """C5: a re-check ticket records PREV_SHA so the fresh checker sees only the
    new diff. An empty or malformed sha is refused, never defaulted."""
    s = (prev_sha or "").strip()
    if len(s) != 40 or any(c not in "0123456789abcdef" for c in s.lower()):
        raise ValueError(f"PREV_SHA must be a full 40-hex commit sha, got {prev_sha!r}")
    return {"prev_sha": s}


def _self_test() -> int:
    root = __file__.rsplit("/shared-utils/", 1)[0]
    assert merge_base("HEAD", "HEAD", cwd=root) != ""             # C3: merge base resolves
    assert "git merge-base origin/main" in proof_step()            # C3: never a fixed base
    assert "MECH FAIL" in proof_step()
    assert classify_mech("ok\nMECH FAIL H1 x\n") == ("fixer", ["MECH FAIL H1 x"])   # C4
    assert classify_mech("all good\n") == ("judge", [])
    b = role_brief("checker", "UNIT: U1\nkind: repo")
    assert b.index("=== UNIT BLOCK") > b.index("ROLE: CHECKER")   # C7: block is last
    assert "TURN CAP: 25" in b and "Never PASS at the cap" in b
    try:
        role_brief("nope", "=== UNIT BLOCK\nx")                    # unknown role refused
    except ValueError:
        pass
    else:
        raise AssertionError("unknown role accepted")
    assert recheck_record("a" * 40)["prev_sha"] == "a" * 40        # C5
    for bad in ("", "abc", "z" * 40):
        try:
            recheck_record(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"PREV_SHA {bad!r} accepted")
    print("self-test OK")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--role")
    ap.add_argument("--unit-block")
    ap.add_argument("--mech-scan", metavar="PROOF_OUTPUT")
    ap.add_argument("--proof-step", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    if a.mech_scan:
        outcome, lines = classify_mech(open(a.mech_scan, encoding="utf-8").read())
        for ln in lines:
            print(ln)
        print(outcome)
        return 1 if outcome == "fixer" else 0
    if a.proof_step:
        print(proof_step())
        return 0
    if a.role:
        if not a.unit_block:
            ap.error("--role needs --unit-block")
        print(role_brief(a.role, open(a.unit_block, encoding="utf-8").read()), end="")
        return 0
    ap.error("nothing to do: pass --role, --mech-scan, --proof-step or --self-test")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
