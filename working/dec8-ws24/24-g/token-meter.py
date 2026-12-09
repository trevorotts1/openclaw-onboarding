#!/usr/bin/env python3
# control/token-meter.py - READ-ONLY token meter for the DEC6 job (section 9B.5 of the build document).
# Reads the Claude Code transcripts of this job's sessions and, read-only, 9Router's usage table.
# Writes nothing. Prints about 12 lines. Exit 0 = measured; exit 2 = could not measure (UNDETERMINED).
# R11 (Dec 8 2026): when the ledger shows units built in a window and the meter finds 0 build rows,
# that window is UNDETERMINED and the exit is 2 - "build 0" is never printed as a fact.
import json, os, sys, glob, re, sqlite3
from datetime import datetime, timezone, timedelta
JOB = sys.argv[1]
C = os.path.join(JOB, 'control')
ROOT = os.environ.get('TOKEN_METER_TRANSCRIPTS') or os.path.expanduser('~/.claude/projects/-Users-blackceomacmini')  # ~/.claude-nine/projects links here; the env var exists only so a test can point it at a fixture
CAPS = {'checker': 25, 'referee': 25, 'build': 60, 'fix': 60, 'merge': 60}
def et(epoch):  # US Eastern, 12-hour (December: UTC minus 5)
    return (datetime.fromtimestamp(epoch, timezone.utc) - timedelta(hours=5)).strftime('%-I:%M %p')
def mtime(p):
    try: return os.path.getmtime(p)
    except OSError: return None
def ledger_built_in_window(since):
    """Units the ledger puts at handed or merged (nothing earlier than built) with a stamp at or
    after `since`. A stamp with no date (hand_at '11:11') is skipped, never guessed; an unreadable
    ledger is no evidence either way and returns []. Read-only."""
    try: L = json.load(open(os.path.join(C, 'ledger.json')))
    except Exception: return []
    hits = set()
    for k, v in (L.get('units') or {}).items():
        if v.get('state') not in ('handed', 'merged'): continue
        for raw in ((v.get('handin') or {}).get('at'), v.get('hand_at')):
            if not raw: continue
            try: ts = datetime.strptime(raw, '%I:%M %p Eastern, %B %d %Y').replace(tzinfo=timezone.utc).timestamp() + 5 * 3600  # December: Eastern is UTC-5, as et() reads it
            except Exception: continue
            if ts >= since: hits.add(k)
    return sorted(hits)
windows = [(n, mtime(os.path.join(C, f))) for n, f in
           (('since the cache order', 'ORDER-CACHE-20261206.md'), ('since job start', 'JOB-START'))]
windows = [(n, t) for n, t in windows if t]
if not windows: print('TOKENS: UNDETERMINED - no control/ORDER-CACHE-20261206.md or control/JOB-START'); sys.exit(2)
owner, sessions = None, set()
try: owner = json.load(open(os.path.join(C, 'OWNER.json')))['owner_session']; sessions.add(owner)
except Exception: pass
try: sessions |= {r['session'] for r in json.load(open(os.path.join(C, 'runs.json'))).get('runs', []) if r.get('session')}
except Exception: pass
if not sessions: print('TOKENS: UNDETERMINED - no session in OWNER.json or runs.json'); sys.exit(2)
def role(label, main):
    if main: return 'supervisor'
    d = re.sub(r'^\[[^\]]*\]\s*', '', label or '').lower()
    head = re.split(r'[:\-]', d, maxsplit=1)[0]
    if 'fix' in d.split(':')[0]: return 'fix'
    if head in ('qc', 'check', 'recheck', 're', 'audit', 'verify', 'judge', 'ticket', 'reticket'): return 'checker'
    if head == 'referee': return 'referee'
    if head in ('build', 'rebuild', 'resume'): return 'build'
    if head in ('pregreen', 'repregreen', 'handin', 'rehandin', 'join', 'pr', 'restore', 'resolve', 'mark', 'label'): return 'merge'
    return 'other'
earliest = min(t for _, t in windows)
files, seen = [], set()
for sid in sessions:
    cand = [(os.path.join(ROOT, sid + '.jsonl'), None)]
    cand += [(f, f[:-6] + '.meta.json') for f in glob.glob(os.path.join(ROOT, sid, 'subagents', '**', '*.jsonl'), recursive=True)
             if os.path.basename(f) != 'journal.jsonl']
    for f, mf in cand:
        rp = os.path.realpath(f)
        if rp in seen or not os.path.exists(f) or (mtime(f) or 0) < earliest: continue
        seen.add(rp); files.append((f, mf, sid))
rows, read_ok = {}, 0
for f, mf, sid in files:
    meta = {}
    if mf:
        try: meta = json.load(open(mf))
        except Exception: pass
    r = role(meta.get('description', '?'), mf is None)
    label = 'supervisor ' + sid[:8] if mf is None else meta.get('description', '?')
    try: fh = open(f, errors='replace')
    except OSError as e: print('TOKENS: could not read %s (%s)' % (f, type(e).__name__)); continue
    read_ok += 1
    for line in fh:
        try: d = json.loads(line)
        except Exception: continue
        if d.get('type') != 'assistant' or (mf is None and d.get('isSidechain')): continue
        m = d.get('message') or {}; u = m.get('usage') or {}
        if not u or m.get('model') == '<synthetic>': continue
        try: ts = datetime.strptime(d['timestamp'][:19], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc).timestamp()
        except Exception: continue
        rec = (ts, r, f, label, (u.get('input_tokens') or 0) + (u.get('cache_creation_input_tokens') or 0),
               u.get('cache_read_input_tokens') or 0, sid)
        rows[(f, m.get('id') or d.get('uuid'))] = rec  # one row per model request (the last copy wins)
if read_ok == 0: print('TOKENS: UNDETERMINED - 0 transcript files read for sessions ' + ','.join(sorted(s[:8] for s in sessions))); sys.exit(2)
M = lambda x: '%.1fM' % (x / 1e6)
rc = 0
for name, since in windows:
    agg = {}
    for ts, r, f, label, fresh, cached, sid in rows.values():
        if ts >= since: a = agg.setdefault(r, [0, 0]); a[0] += fresh; a[1] += cached
    tot = lambda r: sum(agg.get(r, [0, 0]))
    print('TOKENS %s (%s Eastern), input fresh+cached: %s' % (name, et(since), ' | '.join(
        '%s %s (%d%% cached)' % (r, M(sum(agg[r])), round(100 * agg[r][1] / max(sum(agg[r]), 1)))
        for r in ('build', 'checker', 'fix', 'referee', 'merge', 'supervisor', 'other') if r in agg) or 'none yet'))
    qc, b = tot('checker') + tot('fix') + tot('referee'), tot('build')
    built = ledger_built_in_window(since) if not b else []
    if built:  # R11: the ledger says work was built here; 0 build rows means the meter cannot see it
        print('QC+fix vs build %s: UNDETERMINED - the ledger shows %d unit(s) built in this window (%s) but the meter found 0 build rows; this is not a zero'
              % (name, len(built), ', '.join(built)))
        rc = 2
    else:
        line = 'QC+fix vs build %s: %s' % (name, ('%.2f to 1' % (qc / b)) if b else 'n/a (no build rows and no ledger unit in this window)')
        print(('ALERT: QC plus fix used more tokens than the build - ' + line) if (qc > b) else line)
    per = {}
    for ts, r, f, label, fresh, cached, sid in rows.values():
        if ts >= since and r in CAPS: a = per.setdefault(f, [r, label, 0, 0, 0]); a[2] += 1; a[3] += fresh + cached; a[4] = max(a[4], ts)
    over = sorted((v for v in per.values() if v[2] > CAPS[v[0]]), key=lambda v: -v[3])
    print('Turn caps %s (checker and referee 25, build, fix and merge 60): %d agents over' % (name, len(over)))
    if name == windows[0][0]:
        for r, label, n, t, last in over[:5]: print('  OVER %s: %d turns, %s, last turn %s Eastern' % (label, n, M(t), et(last)))
own = [v for v in rows.values() if v[1] == 'supervisor' and v[6] == owner]
if own:
    last = max(own, key=lambda v: v[0])
    print('Supervisor context now: %dk tokens (one-line note to Trevor at each 250k step, 9B.3 C9)' % ((last[4] + last[5]) // 1000))
since = windows[0][1]
try:  # 9Router: read-only; never select the apiKey column; it has no route or session column
    con = sqlite3.connect('file:' + os.path.expanduser('~/.9router/db/data.sqlite') + '?mode=ro', uri=True)
    fam = {}
    for model, p, c in con.execute("select model, sum(promptTokens), sum(coalesce(json_extract(tokens,'$.cached_tokens'),0)) "
                                   "from usageHistory where timestamp >= ? and status = 'ok' group by model",
                                   (datetime.fromtimestamp(since, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S'),)):
        k = 'deepseek models' if 'deepseek' in model.lower() else ('glm, muse and mimo models' if re.search(r'glm|muse|mimo', model.lower()) else 'other models')
        a = fam.setdefault(k, [0, 0]); a[0] += p or 0; a[1] += c or 0
    con.close()
    print('9Router %s (whole Mac, all sessions, read-only): %s' % (windows[0][0], ' | '.join(
        '%s %s (%d%% cached)' % (k, M(v[0]), round(100 * v[1] / max(v[0], 1))) for k, v in sorted(fam.items())) or 'no rows'))
except Exception as e:
    print('9Router: UNDETERMINED - usage table not readable read-only (%s)' % type(e).__name__)
print('Measured from %d transcript files, %d model requests; sessions %s' % (read_ok, len(rows), ','.join(sorted(s[:8] for s in sessions))))
sys.exit(rc)
