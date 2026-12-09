#!/usr/bin/env python3
"""fanout_run_record.py — a fan-out launch is recorded, or it did not happen.

Trevor's order (R29): "Fan out up to 10 workflows with 10 agents ... build all
the features in parallel", visible, deepseek-chain. The audit's gap is not that
the fan-out was written; it is that nothing could say whether a launch happened,
what it launched with, or what came back. A run that is not recorded reads
exactly like a run that never started — which is how 141 scripted builders got
reported as "in progress, nothing merged".

One JSON file per run, written in the same message that launches it
(ADDENDUM Part F rule 5). Before launch: every agent's prompt is in the record.
After: every agent's return is in the record. A record is COMPLETE only when
both sides are present for every named unit. Anything else is not a pass.

Usage:
  fanout_run_record.py open  --record <file> --workflow <name> --repo <owner/name>
                             --branch <branch> --models <m>[,<m>...]
                             --units <unit>[,<unit>...] --prompts <dir>
  fanout_run_record.py close --record <file> --results <file.json>
  fanout_run_record.py check --record <file> [--expect-units <n>] [--expect-max-agents <n>]

  check exits 0 only when the record is complete and within the agent cap;
  1 when it is short, silent or over the cap; 2 on a usage or read error.

Ledger files: a missing record is MISSING (never "no fan-out ran") — a negative
about a launch requires the launch site's own record, and this tool only ever
reports on the file it was given.
"""
import argparse
import json
import os
import sys

EXIT_PASS, EXIT_FAIL, EXIT_USAGE = 0, 1, 2
DEFAULT_MAX_AGENTS = 10


def _die(message):
    print('fanout-run-record: %s' % message, file=sys.stderr)
    return EXIT_USAGE


def _load(path):
    try:
        with open(path, encoding='utf-8') as handle:
            return json.load(handle)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise SystemExit(_die('%s: %s' % (path, exc)))


def _write(path, record):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
        handle.write('\n')
    os.replace(tmp, path)


def _split(value):
    return [part.strip() for part in value.split(',') if part.strip()]


def cmd_open(args):
    units = _split(args.units)
    if not units:
        return _die('--units names no unit')
    if len(set(units)) != len(units):
        return _die('--units names a unit twice; one builder per order, once')
    models = _split(args.models)
    if not models:
        return _die('--models names no model; deepseek-chain builders are the order')

    prompts = {}
    for unit in units:
        path = os.path.join(args.prompts, unit + '.txt')
        try:
            with open(path, encoding='utf-8') as handle:
                text = handle.read()
        except OSError as exc:
            return _die('%s: %s (every prompt is in the record before launch)' % (path, exc))
        if not text.strip():
            return _die('%s: empty prompt (a builder with no order builds nothing)' % path)
        prompts[unit] = text

    record = {
        'schema': 1,
        'workflow': args.workflow,
        'repo': args.repo,
        'branch': args.branch,
        'visible': bool(args.visible),
        'models': models,
        'state': 'launched',
        'units': units,
        'prompts': prompts,
        'results': {},
    }
    _write(args.record, record)
    print('fanout-run-record: opened %s units=%d models=%s visible=%s'
          % (args.record, len(units), ','.join(models), record['visible']))
    return EXIT_PASS


def cmd_close(args):
    record = _load(args.record)
    if record is None:
        return _die('%s: no record; close an opened run, never invent one' % args.record)
    try:
        with open(args.results, encoding='utf-8') as handle:
            results = json.load(handle)
    except (OSError, ValueError) as exc:
        return _die('%s: %s' % (args.results, exc))
    if not isinstance(results, dict):
        return _die('%s: results must be an object keyed by unit' % args.results)

    record['results'] = results
    missing = [unit for unit in record['units'] if unit not in results]
    record['state'] = 'complete' if not missing else 'short'
    _write(args.record, record)
    print('fanout-run-record: closed state=%s returned=%d/%d missing=%s'
          % (record['state'], len(results), len(record['units']),
             ','.join(missing) if missing else '-'))
    return EXIT_PASS if not missing else EXIT_FAIL


def cmd_check(args):
    record = _load(args.record)
    if record is None:
        print('fanout-run-record: MISSING %s (a launch with no record is not a launch)'
              % args.record)
        return EXIT_FAIL

    units = record.get('units') or []
    results = record.get('results') or {}
    prompts = record.get('prompts') or {}
    problems = []

    if record.get('state') != 'complete':
        problems.append('state=%s (not complete)' % record.get('state'))
    if not record.get('visible'):
        problems.append('visible=false (Trevor ordered visible workflows)')
    if not record.get('models'):
        problems.append('models empty')
    silent = [unit for unit in units if unit not in prompts or not str(prompts[unit]).strip()]
    if silent:
        problems.append('no prompt in the record for: ' + ','.join(silent))
    unreturned = [unit for unit in units if unit not in results]
    if unreturned:
        problems.append('no return for: ' + ','.join(unreturned))
    if args.expect_units is not None and len(units) != args.expect_units:
        problems.append('units=%d, expected %d' % (len(units), args.expect_units))
    if len(units) > args.expect_max_agents:
        problems.append('units=%d exceeds the max agents per workflow (%d)'
                        % (len(units), args.expect_max_agents))

    if problems:
        print('fanout-run-record: RESULT FAIL %s' % args.record)
        for problem in problems:
            print('  - %s' % problem)
        return EXIT_FAIL
    print('fanout-run-record: RESULT PASS %s units=%d returned=%d models=%s'
          % (args.record, len(units), len(results), ','.join(record['models'])))
    return EXIT_PASS


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)

    p_open = sub.add_parser('open')
    p_open.add_argument('--record', required=True)
    p_open.add_argument('--workflow', required=True)
    p_open.add_argument('--repo', required=True)
    p_open.add_argument('--branch', required=True)
    p_open.add_argument('--models', required=True)
    p_open.add_argument('--units', required=True)
    p_open.add_argument('--prompts', required=True)
    p_open.add_argument('--visible', action='store_true')
    p_open.set_defaults(func=cmd_open)

    p_close = sub.add_parser('close')
    p_close.add_argument('--record', required=True)
    p_close.add_argument('--results', required=True)
    p_close.set_defaults(func=cmd_close)

    p_check = sub.add_parser('check')
    p_check.add_argument('--record', required=True)
    p_check.add_argument('--expect-units', type=int, default=None)
    p_check.add_argument('--expect-max-agents', type=int, default=DEFAULT_MAX_AGENTS)
    p_check.set_defaults(func=cmd_check)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
