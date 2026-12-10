#!/usr/bin/env python3
"""Standing proof for the folded guards (scripts/ci/fast_guards.py).

  python3 scripts/ci/test_fast_guards_mapping.py [--base <git ref>]

Proves, on the tree you run it in:
  1. every entry names a script that exists and passes `bash -n`;
  2. every entry has a suite, and that suite is listed in JOBS (the five parallel jobs);
  3. every .sh in scripts/ci/fast-guards.d is referenced by exactly one entry;
  4. every workflow file parses (PyYAML);
  5. on request only: every entry that also exists in a base revision has an events block identical to
     the base's (the proof that a restructuring left every existing path filter untouched). The base is
     --base, else the environment variable FG_MAPPING_BASE. Without one, step 5 is reported as skipped,
     never as passed: an ordinary fix that wires its file into an existing test's filter is a legitimate
     edit, so QC static (which runs this file with no arguments) must not fail on it.

Exit 1 on any mismatch.
"""
import argparse, glob, json, os, subprocess, sys
import yaml
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fast_guards as fg

ROOT = subprocess.check_output(['git', 'rev-parse', '--show-toplevel'], text=True).strip()
os.chdir(ROOT)


def canon(x):
    return json.dumps(x, sort_keys=True, separators=(',', ':'))


def find_base(arg):
    if arg:
        return arg
    return os.environ.get('FG_MAPPING_BASE') or None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default=None)
    a = ap.parse_args()
    bad = 0
    for f in sorted(glob.glob('.github/workflows/*.yml')):
        try:
            yaml.safe_load(open(f))
        except yaml.YAMLError as e:
            print('FAIL workflow does not parse:', f, e); bad += 1
    guards = fg.load()           # fails hard on a duplicate name, an unknown suite, or an unreferenced script
    print(f'workflows={len(glob.glob(".github/workflows/*.yml"))} tests={len(guards)} suites={len({g["suite"] for g in guards})}')
    for g in guards:
        if g['suite'] not in fg.SUITES:
            print('FAIL suite not in JOBS:', g['name'], g['suite']); bad += 1
        if not os.path.isfile(g['script']):
            print('FAIL script missing:', g['script']); bad += 1
        elif subprocess.run(['bash', '-n', g['script']]).returncode:
            print('FAIL bash -n', g['script']); bad += 1
    refs = {}
    for g in guards:
        refs.setdefault(os.path.normpath(g['script']), []).append(g['name'])
    for p in sorted(glob.glob('scripts/ci/fast-guards.d/*.sh')):
        n = len(refs.get(os.path.normpath(p), []))
        if n != 1:
            print(f'FAIL {p} is referenced by {n} entries, want exactly 1'); bad += 1
    base = find_base(a.base)
    if base is None:
        print('skip: no --base given; filter-identity check not run')
    else:
        old = fg.base_entries(base)
        if old is None:
            print(f'FAIL cannot read the entries of base {base}'); bad += 1
        else:
            same = 0
            for g in guards:
                if g['name'] in old:
                    if canon(old[g['name']]['events']) != canon(g['events']):
                        print('FAIL path filter of an existing test was edited:', g['name']); bad += 1
                    else:
                        same += 1
            print(f'filter identity vs {base[:12]}: {same} existing tests have an identical events block, {len(guards) - same} are new')
    print('RESULT:', f'FAIL ({bad})' if bad else 'PASS')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
