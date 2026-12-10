#!/usr/bin/env python3
"""Run the folded fast CI guards in one job (CIO002).

Each guard in fast-guards.json keeps the event/branch/paths filter its own
workflow used to have; the filter is applied here against the git diff, so a
guard runs exactly when its old workflow would have been triggered.
  --list [event]  print the guards selected for the file list on stdin
  --job <name>    run only the tests whose suite belongs to that parallel job (see JOBS)
  --base <sha>    with --list: the base commit used to find new or changed test entries
  --shard i/n     run only the guards whose index (guard names sorted) modulo n equals i
  -h, --help      print this help and exit without running any guard
  (default)       detect the diff from the GitHub event env, run selected guards
Between guards the workspace is reset (git checkout -- . and git clean) ONLY in CI (CI=true and
GITHUB_WORKSPACE set). A local run never resets or cleans anything, so uncommitted and untracked
work is safe. To run one guard locally use: bash scripts/ci/fast-guards.d/<name>.sh
To run the whole fold locally, do it in a throwaway copy of the repo with CI=true GITHUB_WORKSPACE=<copy>.
Guards that need the pull request range read FG_BASE_SHA / FG_HEAD_SHA / FG_PR_LABELS from the environment
(set below from the GitHub event; for a push they are the before/after commits and no labels).
Exit 1 if any selected guard fails. Prints "<guard>: PASS|FAIL|SKIP" per guard, then one line per suite:
"suite <name>: PASS|FAIL|SKIP (<n> tests, <m> failed)" (n = tests of that suite in this run, selected or not).
Every test belongs to a named suite ("suite" key of its entry); the suites are grouped into five parallel
jobs in JOBS. A new protection is a new test inside an existing suite (see fast-guards.d/README.md).
"""
import glob, json, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
# changing the runner or its workflow re-runs every test. Changing the list (fast-guards.json, fast-guards.d/*)
# runs only the tests whose entry is new or changed, or whose own script changed (see selected()).
RUN_ALL = re.compile(r'^(\.github/workflows/fast-guards\.yml|scripts/ci/fast_guards\.py)$')
LIST_FILE = re.compile(r'^scripts/ci/(fast-guards\.json|fast-guards\.d/.*\.json)$')

# The suites, grouped into the five parallel jobs of .github/workflows/fast-guards.yml.
# A suite name that is not listed here fails load(). No new suite or job without Trevor's approval.
JOBS = {
    'box-safety': ['core', 'deletion-and-backups', 'secrets-and-credentials', 'shell-scripts', 'unsorted'],
    'updater-installer': ['updater', 'installer-and-pins'],
    'command-center-workforce': ['command-center', 'workforce-consolidation', 'workforce-build'],
    'agent-runtime': ['cron-browser-hooks', 'memory-and-embeddings', 'rescue-rangers'],
    'skills': ['skill-44-ghl-operator', 'node-skills', 'skill-75-drama-factory'],
}
SUITES = [s for suites in JOBS.values() for s in suites]


def glob_re(p):
    out, i = '', 0
    while i < len(p):
        if p.startswith('**/', i): out += '(?:.*/)?'; i += 3
        elif p.startswith('**', i): out += '.*'; i += 2
        elif p[i] == '*': out += '[^/]*'; i += 1
        elif p[i] == '?': out += '[^/]'; i += 1
        else: out += re.escape(p[i]); i += 1
    return re.compile('^' + out + '$')


def branch_ok(patterns, name):
    return patterns is None or any(glob_re(p).match(name) for p in patterns)


def selected(g, event, base_ref, files, changed=()):
    """True when guard g's old workflow would have fired for this event, or when its own script
    changed, or when its entry is new or differs from the base revision (names in `changed`)."""
    if event == 'workflow_dispatch' or files is None:
        return True
    ev = g['events'].get(event)
    if ev is None:
        return False
    if event == 'pull_request' and not branch_ok(ev['branches'], base_ref):
        return False
    if ev['paths'] is None:
        return True
    if any(RUN_ALL.match(f) for f in files):
        return True
    if g['script'] in files or g['name'] in changed:
        return True
    rx = [glob_re(p) for p in ev['paths']]
    return any(r.match(f) for f in files for r in rx)


def load():
    # existing entries stay in fast-guards.json (moving them would conflict with every open fix);
    # new guards go one-per-file in fast-guards.d/*.json instead of appending to the shared list.
    guards = json.load(open(os.path.join(HERE, 'fast-guards.json')))
    for path in sorted(glob.glob(os.path.join(HERE, 'fast-guards.d', '*.json'))):
        guards.append(json.load(open(path)))
    seen = {}
    for g in guards:
        name = g['name']
        if name in seen:
            raise SystemExit(f'fast-guards: duplicate guard name {name!r} in {seen[name]} and another guard file; guard names must be unique')
        seen[name] = 'fast-guards.json'
        if 'suite' not in g:
            print(f'::warning::fast-guards: {name} has no suite; treated as suite "unsorted"', file=sys.stderr, flush=True)
            g['suite'] = 'unsorted'
        if g['suite'] not in SUITES:
            raise SystemExit(f'fast-guards: {name!r} names suite {g["suite"]!r}, which is not in JOBS; suites are {SUITES}')
    referenced = {os.path.normpath(g['script']) for g in guards}
    for path in sorted(glob.glob(os.path.join(HERE, 'fast-guards.d', '*.sh'))):
        rel = os.path.normpath(os.path.join('scripts', 'ci', 'fast-guards.d', os.path.basename(path)))
        if rel not in referenced:
            raise SystemExit(f'fast-guards: {rel} is not referenced by any entry; every script in fast-guards.d must belong to one test')
    return guards


def job_of(suite):
    return next(j for j, suites in JOBS.items() if suite in suites)


def base_entries(base):
    """name -> entry as it was at commit `base`, or None when that revision cannot be read."""
    def show(path):
        r = subprocess.run(['git', 'show', f'{base}:{path}'], capture_output=True, text=True)
        return json.loads(r.stdout) if r.returncode == 0 else None
    try:
        out = {}
        lst = show('scripts/ci/fast-guards.json')
        if lst is None:
            return None
        for g in lst:
            out[g['name']] = g
        r = subprocess.run(['git', 'ls-tree', '--name-only', base, 'scripts/ci/fast-guards.d/'], capture_output=True, text=True)
        if r.returncode != 0:
            return None
        for p in r.stdout.split():
            if p.endswith('.json'):
                g = show(p)
                if g is None:
                    return None
                out[g['name']] = g
        return out
    except (ValueError, KeyError, OSError):
        return None


def changed_entries(guards, base, files):
    """Names of entries that are new or differ from the base revision. Empty unless the list itself changed.
    If the base cannot be read, every entry counts as changed."""
    if not files or not any(LIST_FILE.match(f) for f in files):
        return set()
    old = base_entries(base) if base else None
    if old is None:
        return {g['name'] for g in guards}
    return {g['name'] for g in guards if old.get(g['name']) != {k: v for k, v in g.items() if k != 'suite' or 'suite' in old.get(g['name'], {})}}


def git_files(a, b, dots):
    r = subprocess.run(['git', 'diff', '--name-only', a + dots + b], capture_output=True, text=True)
    return [l for l in r.stdout.split('\n') if l] if r.returncode == 0 else None  # None = unknown, run all


def detect():
    """(event, base branch, changed files or None, base commit or '')."""
    ev = os.environ.get('GITHUB_EVENT_NAME', 'workflow_dispatch')
    if ev == 'pull_request':
        e = json.load(open(os.environ['GITHUB_EVENT_PATH']))['pull_request']
        return ev, os.environ.get('GITHUB_BASE_REF', ''), git_files(e['base']['sha'], e['head']['sha'], '...'), e['base']['sha']
    if ev == 'push':
        before = json.load(open(os.environ['GITHUB_EVENT_PATH'])).get('before', '')
        if set(before) <= {'0'}:
            return ev, '', None, ''
        return ev, '', git_files(before, os.environ['GITHUB_SHA'], '..'), before
    return ev, '', None, ''


def shard_of(guards, spec):
    """Keep the guards whose position in the sorted name list modulo n equals i (spec 'i/n')."""
    i, n = (int(x) for x in spec.split('/'))
    assert n > 0 and 0 <= i < n, f'bad --shard {spec}'
    order = {name: k for k, name in enumerate(sorted(g['name'] for g in guards))}
    return [g for g in guards if order[g['name']] % n == i]


def event_env():
    """The pull request range and labels for guards that judge the diff (not in the old fold)."""
    ev = os.environ.get('GITHUB_EVENT_NAME', '')
    try:
        e = json.load(open(os.environ['GITHUB_EVENT_PATH']))
    except (KeyError, OSError, ValueError):
        return {}
    if ev == 'pull_request':
        pr = e.get('pull_request', {})
        return {'FG_BASE_SHA': pr.get('base', {}).get('sha', ''), 'FG_HEAD_SHA': pr.get('head', {}).get('sha', ''),
                'FG_PR_LABELS': ','.join(l.get('name', '') for l in pr.get('labels', []))}
    if ev == 'push':
        return {'FG_BASE_SHA': e.get('before', ''), 'FG_HEAD_SHA': os.environ.get('GITHUB_SHA', ''), 'FG_PR_LABELS': ''}
    return {}


FILE_RX = re.compile(r'(?<![\w./-])((?:[\w@+-]+/)*[\w@+.-]+\.(?:py|sh|bash|mjs|cjs|js|ts|json|md|yml|yaml|toml|txt))(?::\d+)?')
FAIL_RX = re.compile(r'FAIL|✗|::error|Traceback|Error|error:|MISSING|not found|mismatch', re.I)


def failing_file(lines, ws, script):
    """The repo file a failing guard names, so the merge engine can read the culprit directly.
    Looks at the guard's own output, newest failure lines first (an explicit ::error file= wins,
    then a path on a FAIL/Error line, then a Python traceback frame), and falls back to the guard script."""
    def ok(p):
        p = p.lstrip('./')
        return p if p and os.path.isfile(os.path.join(ws, p)) and not p.startswith('scripts/ci/fast-guards.d/') else None
    for l in reversed(lines):
        m = re.search(r'::error[^:]*\bfile=([^,:]+)', l)
        if m and ok(m.group(1)): return ok(m.group(1))
    for l in reversed(lines):
        m = re.search(r'File "([^"]+)", line \d+', l)
        if m:
            p = os.path.relpath(m.group(1), ws) if os.path.isabs(m.group(1)) else m.group(1)
            if ok(p) and not p.startswith('..'): return ok(p)
    for l in reversed(lines):
        if '::error::fast-guards' in l or not FAIL_RX.search(l): continue
        for m in FILE_RX.finditer(l):
            if ok(m.group(1)): return ok(m.group(1))
    return script


def in_ci():
    return os.environ.get('CI', '').lower() == 'true' and bool(os.environ.get('GITHUB_WORKSPACE'))


def reset_workspace(ws):
    """Isolate guards from each other. Destructive, so only ever in CI and never where .hygiene-keep exists."""
    if not in_ci():
        return False
    if os.path.exists(os.path.join(ws, '.hygiene-keep')):
        print(f'fast-guards: .hygiene-keep found in {ws}; NOT resetting the workspace', file=sys.stderr, flush=True)
        return False
    subprocess.run('git checkout -q -- . && git clean -fdxq', shell=True, cwd=ws)
    return True


def main():
    if '-h' in sys.argv[1:] or '--help' in sys.argv[1:]:
        print(__doc__)
        return 0
    guards = all_guards = load()
    if '--job' in sys.argv:
        job = sys.argv[sys.argv.index('--job') + 1]
        if job not in JOBS:
            raise SystemExit(f'fast-guards: --job {job!r} is not one of {sorted(JOBS)}')
        guards = [g for g in guards if g.get('suite', 'unsorted') in JOBS[job]]
    if '--shard' in sys.argv:
        guards = shard_of(guards, sys.argv[sys.argv.index('--shard') + 1])
    if '--list' in sys.argv:
        i = sys.argv.index('--list')
        ev = sys.argv[i + 1] if len(sys.argv) > i + 1 else 'pull_request'
        files = [l.strip() for l in sys.stdin if l.strip()]
        changed = changed_entries(all_guards, sys.argv[sys.argv.index('--base') + 1] if '--base' in sys.argv else '', files)
        print('\n'.join(g['name'] for g in guards if selected(g, ev, 'main', files, changed)))
        return 0
    ev, base, files, base_sha = detect()
    changed = changed_entries(all_guards, base_sha, files)
    ws = os.environ.get('GITHUB_WORKSPACE', os.getcwd())
    if not in_ci():
        print('fast-guards: local run (not CI). The workspace will NOT be reset or cleaned between guards, so your '
              'uncommitted and untracked files are safe. Single guard: bash scripts/ci/fast-guards.d/<name>.sh', file=sys.stderr, flush=True)
    pyloc = os.environ.get('pythonLocation', '')
    path = os.environ['PATH']
    # A python311=false test runs on the runner's system python3. Strip every setup-python install, not only the
    # default one: the box-safety job also installs 3.9, and leaving its bin dir on PATH made python3 resolve to 3.9.
    pyroot = os.path.dirname(os.path.dirname(pyloc)) if pyloc else ''
    plain = ':'.join(p for p in path.split(':') if not (pyroot and p.startswith(pyroot + os.sep)))
    results = []
    for g in guards:
        if not selected(g, ev, base, files, changed):
            results.append((g['name'], 'SKIP')); print(f"{g['name']}: SKIP (paths/branch filter)", flush=True); continue
        print(f"::group::{g['name']}", flush=True)
        t = time.time()
        env = dict(os.environ, PATH=path if g['python311'] else plain, **event_env())
        proc = subprocess.Popen(['bash', os.path.join(ws, g['script'])], env=env, cwd=ws, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, errors='replace')
        tail = []
        for line in proc.stdout:
            sys.stdout.write(line); tail.append(line.rstrip('\n'))
            if len(tail) > 400: del tail[:200]
        rc = proc.wait()
        culprit = failing_file(tail, ws, g['script']) if rc else None
        reset_workspace(ws)  # isolate guards (CI only)
        print('::endgroup::', flush=True)
        res = 'PASS' if rc == 0 else 'FAIL'
        results.append((g['name'], res))
        print(f"{g['name']}: {res} ({time.time() - t:.0f}s)", flush=True)
        if rc:
            print(f"::error file={culprit},title=fast-guards {g['name']}::{g['name']} failed (was workflow {g['was']}); failing file: {culprit}", flush=True)
    print('\n=== fast-guards summary ===')
    for n, r in results:
        print(f'{r:5} {n}')
    suite_of = {g['name']: g.get('suite', 'unsorted') for g in guards}
    for suite in sorted({suite_of[n] for n, _ in results}):
        rs = [r for n, r in results if suite_of[n] == suite]
        verdict = 'FAIL' if 'FAIL' in rs else ('PASS' if 'PASS' in rs else 'SKIP')
        print(f'suite {suite}: {verdict} ({len(rs)} tests, {rs.count("FAIL")} failed)')
    bad = [n for n, r in results if r == 'FAIL']
    print(f"{sum(r == 'PASS' for _, r in results)} passed, {len(bad)} failed, {sum(r == 'SKIP' for _, r in results)} skipped")
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
