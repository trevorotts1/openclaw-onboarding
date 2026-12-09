#!/usr/bin/env python3
"""Guard: a ticket over its turn cap may never report PASS (dec8 order R12, audit P7#5).

Trevor's order: "Turn caps on every agent; a capped agent never reports PASS."
Part F rule 4: a reviewer ticket (checker, referee, join, qc, re-check) is capped at
25 turns; a builder ticket (builder, fixer, pre-green, hand-in) at 60. At the cap the
verdict word is INCOMPLETE, never PASS.

WHY THIS GATE EXISTS
--------------------
On December 6 and 7 the cap lived only in the briefs. Nothing read a ticket's
`turns` against its `verdict`, so: 232 agents ran over their cap, 0 of 183 tickets
said INCOMPLETE, and 4 PASS tickets were over the 25-turn cap
(PAIRED-MAIN-4151 189 turns, F8-999-ds 70, CORE-20-937 56, DONE-D-g3 30).
Text in a brief is not a cap; a reading of the artifact is.

THE LAW, for every JSON ticket that carries a `verdict`
  1. Its role resolves, in order, from: a `role` field; the `unit` prefix before
     ':' (e.g. `fix:...`, `qc:...`); a role keyword in the unit or file name;
     and if none matches, the strict review cap of 25 applies and the reason line
     says so (a misclassified builder is visible, never silent).
  2. A PASS verdict needs a numeric `turns`; without it the ticket cannot prove it
     ran within the cap and is a violation.
  3. `turns` >= the cap and a verdict that starts with PASS is a violation. The
     word at the cap is INCOMPLETE. A non-PASS verdict (INCOMPLETE, FAILED, ...)
     at or over the cap is correct and passes.

Usage:  python3 scripts/check-ticket-turn-caps.py --tickets DIR_OR_FILE [--tickets ...]
        python3 scripts/check-ticket-turn-caps.py --self-test
Exit:   0 pass, 1 violation, 2 usage/read error.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REVIEW_CAP = 25
BUILD_CAP = 60

REVIEW_ROLE_RE = re.compile(r"(^|[:/_.-])(qc|checker|check|review|recheck|re-check|referee|join|verify)([:/_.-]|$)", re.I)
# "ds" is a builder MODEL marker (deepseek-chain), never a role; the audit judged
# F8-999-ds at the review cap, so an ambiguous name falls to the strict cap.
BUILD_ROLE_RE = re.compile(r"(^|[:/_.-])(builder|build|fixer|fix|pregreen|pre-green|handin|hand-in)([:/_.-]|$)", re.I)


def resolve_role(doc, path_name):
    """Return (cap, role_word, basis). Role beats prefix beats keyword beats default."""
    role = doc.get("role")
    if isinstance(role, str) and role.strip():
        word = role.strip().lower()
        if REVIEW_ROLE_RE.search(word) or word in ("reviewer", "qc", "checker", "referee"):
            return REVIEW_CAP, word, "role field"
        if BUILD_ROLE_RE.search(word) or word in ("builder", "fixer"):
            return BUILD_CAP, word, "role field"
        return REVIEW_CAP, word, "role field (unknown role -> strict review cap)"
    unit = str(doc.get("unit") or "")
    if ":" in unit:
        prefix = unit.split(":", 1)[0].strip().lower()
        if prefix:
            if REVIEW_ROLE_RE.search(prefix):
                return REVIEW_CAP, prefix, "unit prefix"
            if BUILD_ROLE_RE.search(prefix):
                return BUILD_CAP, prefix, "unit prefix"
            return REVIEW_CAP, prefix, "unit prefix (unknown prefix -> strict review cap)"
    hay = unit + " " + path_name
    if REVIEW_ROLE_RE.search(hay):
        return REVIEW_CAP, "review-keyword", "keyword"
    if BUILD_ROLE_RE.search(hay):
        return BUILD_CAP, "build-keyword", "keyword"
    return REVIEW_CAP, "unclassified", "no role (strict review cap applies)"


def judge_ticket(doc, path_name):
    """Return (violations, reason_line). Judge only tickets that carry a verdict."""
    if not isinstance(doc, dict) or "verdict" not in doc:
        return [], None
    unit = doc.get("unit") or path_name
    verdict = str(doc.get("verdict") or "")
    is_pass = verdict.strip().upper().startswith("PASS")
    cap, role_word, basis = resolve_role(doc, path_name)
    turns = doc.get("turns")

    if turns is None and is_pass:
        return ["%s: PASS with no numeric turns; cannot prove it ran within the %d-turn cap"
                % (unit, cap)], "%s cap=%d role=%s (%s) turns=missing verdict=PASS VIOLATION" % (unit, cap, role_word, basis)
    try:
        turns_n = int(turns)
    except (TypeError, ValueError):
        if is_pass:
            return ["%s: PASS with a non-numeric turns=%r" % (unit, turns)], \
                   "%s cap=%d role=%s (%s) turns=%r verdict=PASS VIOLATION" % (unit, cap, role_word, basis, turns)
        return [], "%s cap=%d role=%s (%s) turns=%r verdict=non-PASS ok" % (unit, cap, role_word, basis, turns)

    if turns_n >= cap and is_pass:
        return ["%s: PASS at %d turns over the %d-turn %s cap; the word there is INCOMPLETE"
                % (unit, turns_n, cap, role_word)], \
               "%s cap=%d role=%s (%s) turns=%d verdict=PASS VIOLATION" % (unit, cap, role_word, basis, turns_n)
    state = "ok" if turns_n < cap else "ok (non-PASS)"
    return [], "%s cap=%d role=%s (%s) turns=%d verdict=%s %s" % (
        unit, cap, role_word, basis, turns_n, "PASS" if is_pass else "non-PASS", state)


def ticket_files(paths):
    out = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            out.extend(sorted(p.glob("*.json")))
        elif p.is_file():
            out.append(p)
        else:
            raise OSError("--tickets path not found: %s" % raw)
    return out


def self_test():
    cases = [
        ({"unit": "PAIRED-MAIN", "verdict": "PASS", "turns": 189}, True, "the real PAIRED-MAIN-4151 ticket"),
        ({"unit": "F8-999", "verdict": "PASS", "turns": 70}, True, "the real F8-999-ds ticket"),
        ({"unit": "CORE-20", "verdict": "PASS", "turns": 56}, True, "the real CORE-20-937 ticket"),
        ({"unit": "DONE-D", "verdict": "PASS", "turns": 30}, True, "the real DONE-D-g3 ticket"),
        ({"unit": "CORE-21", "verdict": "PASS", "turns": 24}, False, "24 turns is inside the review cap"),
        ({"unit": "CORE-22", "verdict": "INCOMPLETE", "turns": 25}, False, "the cap word"),
        ({"unit": "CORE-23", "verdict": "PASS", "turns": 25}, True, "exactly at the cap is still not PASS"),
        ({"unit": "build:U1", "verdict": "PASS", "turns": 59}, False, "builder role from the unit prefix"),
        ({"unit": "build:U2", "verdict": "PASS", "turns": 60}, True, "builder at its own cap"),
        ({"unit": "X1", "role": "fixer", "verdict": "PASS", "turns": 60}, True, "explicit role field"),
        ({"unit": "X2", "verdict": "PASS"}, True, "PASS with no turns cannot prove anything"),
        ({"unit": "X3", "verdict": "PASS-followup", "turns": 5}, False, "PASS-prefixed verdict inside the cap"),
    ]
    bad = 0
    for doc, want_violation, label in cases:
        v, _ = judge_ticket(doc, doc["unit"] + ".json")
        if bool(v) != want_violation:
            print("FAIL self-test: %s -> %r" % (label, v), file=sys.stderr)
            bad += 1
    if bad:
        return 1
    print("check-ticket-turn-caps --self-test: PASS (%d/%d)" % (len(cases), len(cases)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickets", action="append", default=[], metavar="DIR_OR_FILE")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    if not args.tickets:
        print("usage: check-ticket-turn-caps.py --tickets DIR_OR_FILE [--tickets ...] | --self-test",
              file=sys.stderr)
        return 2
    try:
        files = ticket_files(args.tickets)
    except OSError as exc:
        print("check-ticket-turn-caps: %s" % exc, file=sys.stderr)
        return 2
    judged = 0
    bad = []
    for f in files:
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print("check-ticket-turn-caps: cannot read %s: %s" % (f, exc), file=sys.stderr)
            return 2
        violations, line = judge_ticket(doc, f.name)
        if line is None:
            continue
        judged += 1
        print(line)
        bad.extend(violations)
    if bad:
        for line in bad:
            print("FAIL " + line, file=sys.stderr)
        print("check-ticket-turn-caps: FAIL (%d violations across %d judged tickets)" % (len(bad), judged),
              file=sys.stderr)
        return 1
    print("check-ticket-turn-caps: PASS (%d tickets judged, none over its cap while claiming PASS)" % judged)
    return 0


if __name__ == "__main__":
    sys.exit(main())
