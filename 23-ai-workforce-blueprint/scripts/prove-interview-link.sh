#!/usr/bin/env bash
# prove-interview-link.sh — the only accepted definition of "the link works".
# From THIS box, through the PUBLIC address, as a phone browser, with no
# Cloudflare credentials: (1) GET /interview, require OUR page, not an Access
# redirect; (2) GET a script the page loads; (3) mint and redeem a real ticket;
# (4) read the interview state with that session. Prints PASS or "FAILED step N".
# Records interviewLaunch.publicProof. Exit: 0 PASS; 1..4 failed step; 8 no start.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE=""
ORIGIN=""
TARGET=""
RECORD=1
while [ $# -gt 0 ]; do
  case "$1" in
    --state) STATE="${2:-}"; shift 2 ;;
    --origin) ORIGIN="${2:-}"; shift 2 ;;
    --target) TARGET="${2:-}"; shift 2 ;;
    --no-record) RECORD=0; shift ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; exit 8 ;;
  esac
done

PLATFORM_HELPER="$SCRIPT_DIR/../../platform/common.sh"
if [ ! -f "$PLATFORM_HELPER" ]; then PLATFORM_HELPER="$SCRIPT_DIR/../../../platform/common.sh"; fi
if [ -f "$PLATFORM_HELPER" ]; then
  # shellcheck source=/dev/null
  source "$PLATFORM_HELPER"
  oc_set_platform_paths >/dev/null 2>&1 || true
fi
if [ -z "$STATE" ]; then
  STATE="${OC_WORKSPACE_DEFAULT:-$HOME/.openclaw/workspace}/.workforce-build-state.json"
fi

HELPER="$SCRIPT_DIR/../../shared-utils/interview_invitation.py"
if [ ! -f "$HELPER" ]; then HELPER="$SCRIPT_DIR/../../../shared-utils/interview_invitation.py"; fi
if [ ! -f "$HELPER" ]; then
  echo "FAILED step 0: verified invitation helper missing" >&2
  exit 8
fi

python3 - "$HELPER" "$STATE" "$ORIGIN" "$TARGET" "$SCRIPT_DIR" "$RECORD" <<'PY'
import json, os, re, sys, time
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

helper_path, state_path, origin_arg, target_arg, script_dir, record_flag = sys.argv[1:7]
record_enabled = record_flag == '1'
sys.path.insert(0, str(Path(helper_path).resolve().parent))
import importlib.util
spec = importlib.util.spec_from_file_location('invitation', helper_path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

PHONE_UA = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) '
            'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1')

def fail(step, reason):
    # DEC8 row H8: step 0 ("cannot even start") used to BE the exit code, and
    # sys.exit(0) is success, so "FAILED step 0" exited 0 and every caller that
    # reads only the code saw a proof that never ran as a PASS. The header
    # already promises 1..4 for a failed step and 8 for "no start"; say it in
    # the code too. Steps 1..4 keep their own numbers.

    """Print the failed step and exit NON-ZERO, per this file's own contract.

    DEC8 WS17: every step number here used to BE the exit code, and step 0 is
    the "cannot even start" case (no public origin, missing identity). `sys.exit(0)`
    is success, so `FAILED step 0` exited 0 and every caller that reads the code
    — send-interview-link.sh, the installer's startability gate, CI — read a
    proof that never ran as a PASS. The header already says 1..4 for a failed
    step and 8 for "no start"; this makes the code say it. Steps 1..4 keep their
    own numbers, so "FAILED step 3" is still exit 3.
    """
    print('FAILED step %d: %s' % (step, reason))
    sys.exit(step if 1 <= step <= 4 else 8)

def read_state():
    try:
        value = json.loads(Path(state_path).read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}

state = read_state()
try:
    env = m.load_service_environment(state, dict(os.environ))
except m.Pending as exc:
    fail(0, str(exc))
# The proof never carries a Cloudflare service credential (LINK-7).
for key in ('CF_ACCESS_CLIENT_ID', 'CF_ACCESS_CLIENT_SECRET'):
    env.pop(key, None)

def http(url, method='GET', data=None, cookie='', want_headers=None):
    import subprocess, tempfile
    argv = ['curl', '--disable', '--silent', '--show-error', '--max-time', '15',
            '--max-redirs', '0', '--proto', '=https,http', '-A', PHONE_UA,
            '-H', 'Accept: text/html,application/xhtml+xml', '-H', 'Sec-Fetch-Mode: navigate']
    body_file = tempfile.NamedTemporaryFile(delete=False)
    head_file = tempfile.NamedTemporaryFile(delete=False)
    body_file.close(); head_file.close()
    argv += ['-o', body_file.name, '-D', head_file.name, '-w', '%{http_code}']
    if cookie:
        argv += ['-H', 'Cookie: ' + cookie]
    if method == 'POST':
        argv += ['-X', 'POST', '--header', 'Content-Type: application/json', '--data', data or '']
    argv.append(url)
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, '', '', type(exc).__name__
    body = Path(body_file.name).read_bytes()
    headers = Path(head_file.name).read_text(errors='replace')
    for path in (body_file.name, head_file.name):
        try:
            os.unlink(path)
        except OSError:
            pass
    if result.returncode:
        return None, body, headers, 'transport failed'
    return result.stdout.strip()[-3:], body, headers, ''

# ── origin ────────────────────────────────────────────────────────────────────
origin = origin_arg or os.environ.get('INTERVIEW_PROOF_ORIGIN', '')
explicit = bool(origin)
if not origin:
    for candidate in (state.get('commandCenterUrl'), env.get('CC_PUBLIC_URL'),
                      env.get('MC_TENANT_PUBLIC_URL'), env.get('OPENCLAW_DASHBOARD_URL')):
        if candidate:
            origin = candidate
            break
if not origin:
    fail(0, 'public origin not configured')
if explicit:
    # A caller-selected origin is honoured as given (stub servers in tests).
    parsed_origin = urlsplit(origin)
    if parsed_origin.scheme not in ('http', 'https') or not parsed_origin.hostname:
        fail(0, 'selected origin is not an http(s) address')
    origin = origin.rstrip('/')
    host = parsed_origin.hostname.lower()
else:
    try:
        origin, host = m.public_origin(origin)
    except m.Pending as exc:
        fail(0, str(exc))

# ── step 1: the page itself, through the public address ──────────────────────
status, body, headers, why = http(origin + '/interview')
if status != '200':
    location = ''
    match = re.search(r'^location:\s*(\S+)', headers, re.I | re.M)
    if match:
        location = match.group(1)
    reason = 'Cloudflare redirect to ' + urlsplit(location).hostname if location else (why or 'HTTP ' + str(status))
    fail(1, reason)
text = body.decode('utf-8', 'replace')
if 'cloudflareaccess.com' in headers.lower() or 'cf-mitigated' in headers.lower():
    fail(1, 'Cloudflare edge answered instead of the interview page')
if not any(marker in text for marker in ('__NEXT_DATA__', '/_next/', 'AI Workforce Interview', 'id="__next"')):
    fail(1, 'answer is not our interview page')

# ── step 2: a script the page loads ──────────────────────────────────────────
match = re.search(r'<script[^>]+src="([^"]+\.js[^"]*)"', text)
if not match:
    fail(2, 'page loads no script file')
script_url = match.group(1)
if script_url.startswith('/'):
    script_url = origin + script_url
status, script_body, script_headers, why = http(script_url)
if status != '200' or not script_body:
    fail(2, 'script ' + urlsplit(script_url).path + ' did not load (' + (why or 'HTTP ' + str(status)) + ')')

# ── step 3: mint a real ticket and redeem it ────────────────────────────────
try:
    identity = m.expected_identity(state, env)
except m.Pending as exc:
    fail(3, 'identity unavailable: ' + str(exc))
target = target_arg or state.get('ownerChat') or env.get('OPENCLAW_OWNER_CHAT_ID') or 'proof-recipient'
resolved = dict(identity, origin=origin, host=host)
try:
    url = m.issue_invitation(resolved, env, str(target))
except m.Pending as exc:
    fail(3, 'ticket could not be minted: ' + str(exc))
parsed = urlsplit(url)
params = parse_qs(parsed.query or parsed.fragment, keep_blank_values=True)
ticket = (params.get('enroll') or [''])[0]
if not ticket:
    fail(3, 'minted link carries no ticket')
status, body, headers, why = http(origin + '/api/auth/interview-session', 'POST',
                                  json.dumps({'ticket': ticket}), )
if status != '200':
    fail(3, 'ticket was not redeemed (' + (why or 'HTTP ' + str(status)) + ')')
cookie_match = re.search(r'^set-cookie:\s*(mc_tenant_session=[^;]+)', headers, re.I | re.M)
if not cookie_match:
    fail(3, 'redemption issued no session')

# ── step 4: read the interview state with that session ──────────────────────
status, body, headers, why = http(origin + '/api/interview/state', cookie=cookie_match.group(1))
if status != '200':
    fail(4, 'interview state did not answer (' + (why or 'HTTP ' + str(status)) + ')')
try:
    payload = json.loads(body)
except ValueError:
    payload = None
if not isinstance(payload, dict) or payload.get('ok') is not True:
    fail(4, 'interview state answer is not ours')

# ── record (best effort; never a reason to call a good link bad) ─────────────
# --no-record skips it: the sender runs this proof before every send, and a
# per-send write would break a promise the sender makes about the box state
# ("the state file is unchanged by a send"). The once-on-demand run still records.
if record_enabled:
    try:
        sys.path.insert(0, str(Path(script_dir).resolve()))
        import workforce_state
        stamp = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        def record(current):
            current.setdefault('interviewLaunch', {})['publicProof'] = {
                'status': 'pass', 'checkedAt': stamp, 'origin': origin,
                'steps': {'page': 'pass', 'script': 'pass', 'redeem': 'pass', 'state': 'pass'},
            }
        if Path(state_path).is_file():
            workforce_state.update(Path(state_path), record)
    except Exception:
        pass
print('PASS')
sys.exit(0)
PY
