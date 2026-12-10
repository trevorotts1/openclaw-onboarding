#!/usr/bin/env python3
"""Fix pull requests run only the required checks plus fast-guards.

Fails when:
  * a workflow that produces a required check (REQUIRED_WORKFLOWS) carries
    either branch gate (a required check must run on every pull request), or
  * any other workflow with a pull_request trigger has a job without the
    fix gate, or fast-guards lacks its always-run form.
Batch (batch/) pull requests run every job; pushes to main run everything.
Self-test: python3 scripts/ci/batch-required-only-check.py --self-test
"""
import glob, os, subprocess, sys

try:
    import yaml
except ModuleNotFoundError:  # folded-guards runner installs no third-party deps
    subprocess.run([sys.executable, '-m', 'pip', 'install', '--quiet',
                    '--disable-pip-version-check', 'pyyaml'], check=True)
    import yaml

REQUIRED_WORKFLOWS = {'ghl-mcp-supervised-guard.yml', 'qc-static.yml', 'version-consistency.yml'}
EXEMPT_WORKFLOWS = set()
NOT_NEEDLE = "!startsWith(github.head_ref, 'batch/')"
NEEDLE = "startsWith(github.head_ref, 'batch/') || github.event_name != 'pull_request'"
FAST_GUARD_NEEDLE = "github.event_name != 'pull_request' || github.event.pull_request.draft == false"

def triggers(d):
    on = d.get(True) or d.get('on') or {}
    return set(on) if isinstance(on, (dict, list)) else {on}

def check(docs):
    """docs: {basename: parsed yaml}. Returns a list of problems."""
    bad = []
    for name, d in sorted(docs.items()):
        jobs = d.get('jobs') or {}
        ifs = {j: str(v.get('if', '') if isinstance(v, dict) else '') for j, v in jobs.items()}
        if name in REQUIRED_WORKFLOWS:
            bad += [f'{name}:{j} is a required-check job and must NOT carry a branch gate' for j, s in ifs.items() if NOT_NEEDLE in s or NEEDLE in s]
        elif 'pull_request' in triggers(d) and name not in EXEMPT_WORKFLOWS:
            if name == 'fast-guards.yml':
                bad += [f'{name}:{j} lacks the always-run form (fix PRs keep fast-guards)' for j, s in ifs.items() if NOT_NEEDLE in s or NEEDLE in s or FAST_GUARD_NEEDLE not in s]
            else:
                bad += [f"{name}:{j} lacks `if: ${{{{ {NEEDLE} }}}}` (fix PRs run only the required checks plus fast-guards)" for j, s in ifs.items() if NOT_NEEDLE in s or NEEDLE not in s]
    return bad

def load():
    return {os.path.basename(f): yaml.safe_load(open(f)) for f in glob.glob('.github/workflows/*.yml')}

def main():
    if '--self-test' in sys.argv:
        ok = {'a.yml': {True: {'pull_request': None}, 'jobs': {'j': {'if': '${{ %s }}' % NEEDLE}}}}
        assert not check(ok)
        assert check({'a.yml': {True: {'pull_request': None}, 'jobs': {'j': {}}}}), 'missing gate must fail'
        assert check({'a.yml': {True: {'pull_request': None}, 'jobs': {'j': {'if': '${{ %s }}' % NOT_NEEDLE}}}}), 'old skip must fail'
        assert check({'qc-static.yml': {True: {'pull_request': None}, 'jobs': {'j': {'if': NEEDLE}}}}), 'required gate must fail'
        fg_ok = {'fast-guards.yml': {True: {'pull_request': None}, 'jobs': {'fast-guards': {'if': '${{ (%s) }}' % FAST_GUARD_NEEDLE}}}}
        assert not check(fg_ok), check(fg_ok)
        assert check({'fast-guards.yml': {True: {'pull_request': None}, 'jobs': {'fast-guards': {'if': '${{ %s }}' % NEEDLE}}}}), 'fast-guards gated must fail'
        print('self-test OK')
        return 0
    bad = check(load())
    for b in bad:
        print('FAIL', b)
    print('batch-required-only: %s' % ('FAIL' if bad else 'OK'))
    return 1 if bad else 0

if __name__ == '__main__':
    sys.exit(main())
