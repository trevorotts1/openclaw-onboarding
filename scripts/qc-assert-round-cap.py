#!/usr/bin/env python3
"""qc-assert-round-cap.py — refuse a third quality-control round.

Trevor's rule (Addendum Part F rule 3, doc C11 / 10.0 rule 9 / 10.10):
one review, one fix round, then ONE referee decision, and "No round three".
Order R9's audit found the rule was prose only: one unit carried eight check
tickets and six round-three scripts existed. This gate makes it mechanical
over a project's QUALITY-CONTROL/tickets/:

  1. A ticket that RECORDS a round above --max-rounds (its `fixer-loop:` or
     `round:` value, first integer) fails: no round three exists.
  2. A ticket FILE named as a round-three artifact (-r3, -round3, -round-3)
     fails. A referee decision is a decision, never a third fix round, so it
     is not an exemption.

Usage:
  python3 scripts/qc-assert-round-cap.py [--tickets DIR] [--max-rounds N] [-v]

Exit: 0 clean (or nothing to audit), 1 a violation, 2 instrument error.
"""
import argparse
import re
import sys
from pathlib import Path

TICKET_SUFFIXES = {'.md', '.txt', '.json', '.yaml', '.yml'}
ROUND_ARTIFACT = re.compile(r'(?:^|[-_.])r3(?:[-_.]|$)|round[-_]?3(?:[-_.]|$)', re.I)
ROUND_FIELD = re.compile(
    r'^\s*[-*]?\s*\**(?:fixer-loop|round)\**\s*:\s*\**\s*([^\n]*)', re.I | re.M)
FIRST_INT = re.compile(r'\d+')


def recorded_round(text):
    """Highest round number the ticket records, or None."""
    rounds = [int(m.group(0)) for raw in ROUND_FIELD.findall(text)
              for m in [FIRST_INT.search(raw)] if m]
    return max(rounds) if rounds else None


def audits(tickets, max_rounds):
    """(violations, notes); each violation is (path, reason)."""
    root = Path(tickets)
    if not root.is_dir():
        return [], ['nothing to audit: %s is not a directory' % root]
    violations, notes = [], []
    for path in sorted(p for p in root.iterdir()
                       if p.is_file() and p.suffix.lower() in TICKET_SUFFIXES):
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
        except OSError as exc:
            raise RuntimeError('cannot read %s: %s' % (path, exc))
        rnd = recorded_round(text)
        if rnd is not None and rnd > max_rounds:
            violations.append((path, 'records round %d (max %d)' % (rnd, max_rounds)))
        if ROUND_ARTIFACT.search(path.stem):
            violations.append((path, 'is a round-three artifact file'))
        elif rnd is not None:
            notes.append('%s records round %d' % (path.name, rnd))
    return violations, notes


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--tickets', default='QUALITY-CONTROL/tickets')
    ap.add_argument('--max-rounds', type=int, default=2)
    ap.add_argument('-v', '--verbose', action='store_true')
    args = ap.parse_args(argv)
    if args.max_rounds < 1:
        print('INSTRUMENT_ERROR: --max-rounds must be >= 1', file=sys.stderr)
        return 2
    try:
        violations, notes = audits(args.tickets, args.max_rounds)
    except RuntimeError as exc:
        print('INSTRUMENT_ERROR: %s' % exc, file=sys.stderr)
        return 2
    for n in notes:
        # A round inside the cap is quiet unless asked; "nothing to audit" is
        # always said, so an empty result is never mistaken for a clean audit.
        if args.verbose or n.startswith('nothing to audit'):
            print('note: %s' % n)
    for path, reason in violations:
        print('ROUND-CAP FAIL: %s %s' % (path, reason), file=sys.stderr)
    if violations:
        print('ROUND CAP: %d violation(s) — one review, one fix round, then ONE referee'
              ' decision. No round three exists.' % len(violations), file=sys.stderr)
        return 1
    if args.verbose:
        print('ROUND CAP: clean (%s)' % args.tickets)
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
