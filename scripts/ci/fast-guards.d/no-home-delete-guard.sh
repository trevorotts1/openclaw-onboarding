#!/usr/bin/env bash
# no-home-delete-guard: cleanup never deletes active work.
#
# On 2026-12-07 at 12:29 PM Eastern an agent ran `rm -rf "$HOME"` and wiped
# the operator home folder (audit part-07 row 34, part-08 row 38; LOST-WORK-AUDIT).
# The operator Mac now has a PreToolUse hook that blocks that command there
# (Q10, delivered). This guard is the repository half: every box runs the tests
# and scripts shipped from this repo, so a tracked file that recursively deletes
# the whole home folder would run on a client's box with no hook at all.
#
# N28 (qc-static.yml, .githooks/pre-commit gate 3) only blocks a recursive `rm`
# aimed at OpenClaw install paths (~/.openclaw, ~/clawd, /data/.openclaw).
# `rm -rf "$HOME"`, `rm -rf ~` and `find "$HOME" -delete` all pass N28 today;
# so does `trap 'rm -rf "$HOME"' EXIT`, which deletes the REAL home whenever the
# mktemp that meant to replace it failed or never ran.
#
# PASS  = no tracked shell/python file recursively deletes a whole home folder.
# Legal = deleting a folder the script itself created (a mktemp -d held in its
#         own variable), or a subfolder of home (a lane, a scratch dir).
#
# Usage: bash scripts/ci/fast-guards.d/no-home-delete-guard.sh [--selftest]
set -euo pipefail
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"

python3 -I - "$@" <<'PY'
import os, re, subprocess, sys

HOME_VAR = r'(?:\$\{HOME\}|\$HOME|~)'
WHOLE_HOME = re.compile(
    r'^(?:' + HOME_VAR + r')/?$'                  # the home folder itself (any trailing slash)
    r'|^(?:' + HOME_VAR + r')/(?:\*|\.\*)$'       # ~/* or ~/.* every entry in it
    r'|^/(?:' + 'Users' + r'/[^/]+|root|home/[^/]+)/?$'      # typed out literally
    r'|^/' + 'Users' + r'/[^/]+/(?:\*|\.\*)$'
)
BARE_GLOB = re.compile(r'^(?:\*|\.\*)$')
REC_FLAG = re.compile(r'^--recursive$|^-[A-Za-z]*[rR][A-Za-z]*$')
SHELLS = {'bash', 'sh', 'zsh', 'dash', 'ksh'}
FIND_HOME = re.compile(
    r'(?:' + HOME_VAR + r'|/' + 'Users' + r'/[^/\s"\']+|/root|/home/[^/\s"\']+)(?:\s|$)')
MAX_DEPTH = 4

def decomment(line):
    """Drop an unquoted '#' and everything after it; keep quoted text intact."""
    out, quote = [], None
    for i, ch in enumerate(line):
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in '"\'':
            quote = ch
            out.append(ch)
            continue
        if ch == '#' and (i == 0 or line[i - 1].isspace()):
            break
        out.append(ch)
    return ''.join(out)

def split_segments(text):
    """Split on | || && ; & newline, only outside quotes. Yields raw segment text."""
    segs, buf, quote, i = [], [], None, 0
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in '"\'':
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == '\\' and i + 1 < len(text):
            buf.append(text[i:i + 2])
            i += 2
            continue
        if ch in ';|&\n':
            if ch == '&' and i + 1 < len(text) and text[i + 1] == '>':
                buf.append(ch)
                i += 1
                continue
            segs.append(''.join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    segs.append(''.join(buf))
    return [s for s in (x.strip() for x in segs) if s]

def tokenize(seg):
    """Shell-ish tokens with quotes removed; $(...) and `...` kept as one token."""
    toks, buf, quote, depth, i = [], [], None, 0, 0
    while i < len(seg):
        ch = seg[i]
        if quote is None and depth == 0 and ch.isspace():
            if buf:
                toks.append(''.join(buf))
                buf = []
            i += 1
            continue
        if quote is None and seg.startswith('$(', i):
            depth += 1
            buf.append('$(')
            i += 2
            continue
        if quote is None and ch == '`':
            quote = '`'
            i += 1
            continue
        if quote == '`' and ch == '`':
            quote = None
            i += 1
            continue
        if quote is None and depth > 0 and ch == '(':
            depth += 1
        elif quote is None and depth > 0 and ch == ')':
            depth -= 1
        if quote is None and depth == 0 and ch in '"\'':
            quote = ch
            i += 1
            continue
        if quote is not None and ch == quote:
            quote = None
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        toks.append(''.join(buf))
    return toks

def home_operand(tok, depth):
    """True when this operand names a whole home folder (or runs a command that does)."""
    if WHOLE_HOME.match(tok):
        return True
    if tok.startswith('$(') and tok.endswith(')'):
        return blocked(tok[2:-1], depth + 1) is not None
    if tok.startswith('`') and tok.endswith('`') and len(tok) > 1:
        return blocked(tok[1:-1], depth + 1) is not None
    return False

def blocked(text, depth=0, cwd_home=False):
    """Why this command recursively deletes a whole home folder, or None.

    cwd_home carries 'this segment list already cd'd into the home folder', so
    `cd "$HOME" && rm -rf *` is caught across the && boundary.
    """
    if depth > MAX_DEPTH:
        return None
    for seg in split_segments(decomment(text)):
        toks = tokenize(seg)
        if not toks:
            continue
        cmd = os.path.basename(toks[0])
        if cmd in SHELLS and '-c' in toks:
            j = toks.index('-c')
            if j + 1 < len(toks):
                why = blocked(toks[j + 1], depth + 1)
                if why:
                    return why
        if cmd == 'eval':
            why = blocked(' '.join(toks[1:]), depth + 1)
            if why:
                return why
        if cmd == 'trap':
            for arg in toks[1:]:
                why = blocked(arg, depth + 1)
                if why:
                    return why
        if cmd in ('cd', 'pushd'):
            target = next((a for a in toks[1:] if not a.startswith('-')), '')
            cwd_home = bool(WHOLE_HOME.match(target))
            continue
        if cmd == 'find':
            rest = ' '.join(toks[1:])
            if FIND_HOME.search(rest) and re.search(r'(?:^|\s)(?:-delete|-exec\s+rm)\b', rest):
                return 'find on a home folder with -delete/-exec rm'
        if cmd != 'rm':
            continue
        rec, ops = False, []
        for a in toks[1:]:
            if a == '--':
                continue
            if a.startswith('-') and len(a) > 1:
                if REC_FLAG.match(a):
                    rec = True
                continue
            ops.append(a)
        if not rec:
            continue
        for op in ops:
            if home_operand(op, depth) or (cwd_home and BARE_GLOB.match(op)):
                return 'recursive rm of a whole home folder (%s)' % op
    return None

SELFTEST = [
    ('rm -rf "$HOME" 2>/dev/null', True),
    ('rm -rf ~', True),
    ('rm -rf ~/', True),
    ('rm -rf $HOME/', True),
    ('rm -rf "${HOME}"', True),
    ('rm -rf -- "$HOME"', True),
    ('rm --recursive "$HOME"', True),
    ('rm -r -f "$HOME"', True),
    ('rm -rf "/' + 'Users' + '/blackceomacmini/"', True),
    ('rm -rf /root', True),
    ('rm -rf /home/deploy', True),
    ('rm -rf "$HOME"/*', True),
    ('rm -rf ~/*', True),
    ('bash -c \'rm -rf "$HOME"\'', True),
    ('sh -c "rm -rf $HOME"', True),
    ("trap 'rm -rf \"$HOME\"' EXIT", True),
    ("trap 'stop_fake; rm -rf \"$WORK\" \"$HOME\"' EXIT", True),
    ('eval "rm -rf $HOME"', True),
    ('find "$HOME" -maxdepth 1 -delete', True),
    ('find "$HOME" -maxdepth 2 -exec rm -rf {} +', True),
    ('cd "$HOME" && rm -rf *', True),
    ('rm -rf "$(mktemp -d)"', False),
    ('rm -rf "$TESTROOT"', False),
    ('rm -rf "$WORK" "$HOME_SB"', False),
    ('rm -rf "$H/.claude"', False),
    ('rm' + ' -rf ' + '~' + '/.openclaw/lanes/ROW-A3', False),
    ('rm -rf "$LANE/tmp"', False),
    ('rm -f "$HOME/.openclaw/version"', False),
    ('# rm -rf "$HOME" (a comment is not a command)', False),
    ('echo "rm -rf $HOME"', False),
    ('printf "%s" "rm -rf $HOME"', False),
    ('rm -f "$H/999-setup"; rm -rf "$H/.claude"   # $HOME is gone, the volume is not', False),
    ("trap 'rm -rf \"$WORK\"' EXIT", False),
]

if '--selftest' in sys.argv:
    bad = 0
    for line, must in SELFTEST:
        got = blocked(line) is not None
        if got != must:
            print('SELFTEST FAIL must_block=%s got=%s: %s' % (must, got, line))
            bad = 1
    print('SELFTEST %s (%d cases)' % ('PASS' if not bad else 'FAIL', len(SELFTEST)))
    sys.exit(bad)

files_globs = ['*.sh', '*.bash', '*.zsh', '*.command', '*.py']
# Prefilter in git's own C code (fast, and it skips binary files): only lines
# that carry a recursive flag or a find-delete can ever block. Parsing a whole
# tree line by line in Python took 134 s on the portable drive; this is ~14 s.
# No \b or \s here: git grep -E is POSIX ERE and silently matches nothing on them.
cand = subprocess.run(
    ['git', 'grep', '-n', '-I', '-E',
     '-e', r'(^|[^A-Za-z0-9_])rm[[:space:]][^|;&]*-[A-Za-z]*[rR][A-Za-z]*',
     '-e', r'--recursive', '-e', r'-delete([^A-Za-z0-9_]|$)',
     '-e', r'-exec[[:space:]]+rm([[:space:]]|$)',
     '--'] + files_globs, capture_output=True, text=True)
candidates = {}
for line in cand.stdout.splitlines():
    f, _, rest = line.partition(':')
    n, _, text = rest.partition(':')
    candidates.setdefault(f, []).append((n, text))

hits = []
for f, entries in candidates.items():
    for n, text in entries:
        reason = blocked(text)
        if reason:
            hits.append('%s:%s: %s -- %s' % (f, n, reason, text.strip()[:120]))
scanned = len({f for f in subprocess.run(
    ['git', 'ls-files', '-z', '--'] + files_globs,
    capture_output=True).stdout.decode().split('\0') if f})
if hits:
    print('no-home-delete: %d tracked line(s) would recursively delete a home folder' % len(hits))
    for h in hits:
        print('  ' + h)
    print('Delete only a folder the script itself created (mktemp -d), by that variable, and refuse when it is empty.')
    sys.exit(1)
print('no-home-delete: PASS (%d files scanned, %d candidate lines, 0 whole-home deletes)'
      % (scanned, sum(len(v) for v in candidates.values())))
PY
