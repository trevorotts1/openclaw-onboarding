#!/bin/sh
# mac-app-check.sh — after a gateway restart, is the OpenClaw Mac app's dashboard window alive, or stuck
# on openclaw.ai's public login page?
#
# ORDER P3 (Dec 8, audit P10#28): "Boxes are never left broken; the Mac app is checked after any gateway
# restart." The app broke twice on Dec 8. The check existed only inside fleet rolls, so any other restart
# (update-skills.sh, oc-atomic-upgrade.sh, the 12h cycler, the watchdog) left a stuck window unseen.
#
# THE RULE (same rule as the WS24-b candidate in PR 4216, unchanged):
#   BAD   after the restart time the gateway log holds "[ws] closed before connect ... code=4008
#         reason=native authorization unavailable": the app's dashboard window was refused native
#         authorization and is showing openclaw.ai's public page ("Conversation unavailable / Log in").
#   GOOD  a later "[ws] client connected ... client=openclaw-macos ... mode=ui ... role=operator ...
#         build=<real build id>" proves the window came back. The app's own native client is logged
#         build=legacy and proves nothing about the window; neither does a node connection or the CLI.
#   UNREAD the log is missing, too large to read back to the restart, or the restart time cannot be read.
#
# This tool reads the log ONLY. It never sees the window (the WS24-b candidate for the operator box adds a
# silent window capture). So it prints "window: not checked (log rule only)" and no caller may report a
# full pass from it alone; it can prove STUCK and it can prove "no refusal since the restart".
#
# Output: the first line is exactly one of APP OK / APP STUCK / APP UNREAD. Exit 0 / 1 / 2.
# Never prints a token, key, chat id or setting value; only times, counts and paths.
#
# Usage: mac-app-check.sh [--since <when>] [--since-epoch <unix-seconds>] [--log <path>]
#   --since <when>        YYYY-MM-DDTHH:MM:SS (local), HH:MM:SS (today, local), or -90s | -5m | -2h
#                         (omitted = the newest "[gateway] starting..." line, else "[gateway] ready")
#   --since-epoch <n>     the same, as a unix epoch the caller captured BEFORE it restarted the gateway
#   --log <path>          gateway log (default $MAC_APP_CHECK_LOG, then ~/Library/Logs/openclaw/gateway.log)
set -u

LOG="${MAC_APP_CHECK_LOG:-$HOME/Library/Logs/openclaw/gateway.log}"
SINCE=""
SINCE_EPOCH=""

usage() {
  sed -n '2,32p' "$0" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
  case "$1" in
    --since)       SINCE="${2:-}"; shift 2 ;;
    --since=*)     SINCE="${1#*=}"; shift ;;
    --since-epoch) SINCE_EPOCH="${2:-}"; shift 2 ;;
    --since-epoch=*) SINCE_EPOCH="${1#*=}"; shift ;;
    --log)         LOG="${2:-}"; shift 2 ;;
    --log=*)       LOG="${1#*=}"; shift ;;
    -h|--help)     usage; exit 0 ;;
    *) echo "mac-app-check: unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

SCAN="$(/usr/bin/env python3 - "$LOG" "$SINCE" "$SINCE_EPOCH" <<'PY' 2>&1
import calendar, datetime, os, re, sys, time
from zoneinfo import ZoneInfo

LOG, SINCE, SINCE_EPOCH = sys.argv[1], sys.argv[2] or "", sys.argv[3] or ""
MAX = 16 * 1024 * 1024
TS = re.compile(r"^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)\s")
EAST = ZoneInfo("America/New_York")

def ts(line):
    m = TS.match(line)
    if not m:
        return None
    g = [int(x) for x in m.groups()[:6]]
    t = calendar.timegm((g[0], g[1], g[2], g[3], g[4], g[5], 0, 0, 0))
    z = m.group(7)
    if z != "Z":
        off = int(z[1:3]) * 3600 + int(z[4:6]) * 60
        t = t - off if z[0] == "+" else t + off
    return t

def eastern(t):
    if t is None:
        return "-"
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).astimezone(EAST).strftime("%I:%M:%S %p Eastern").lstrip("0")

def utc(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t is not None else ""

def parse_when(s):
    s = (s or "").strip()
    m = re.match(r"^-(\d+)([smh])$", s)
    if m:
        return time.time() - int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)], ""
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return time.mktime(time.strptime(s, fmt)), ""
        except ValueError:
            pass
    try:
        t = time.strptime(s, "%H:%M:%S")
    except ValueError:
        return None, "the restart time could not be read (%r)" % s
    d = time.localtime()
    return time.mktime((d.tm_year, d.tm_mon, d.tm_mday, t.tm_hour, t.tm_min, t.tm_sec, 0, 0, -1)), ""

def out(**kv):
    order = ["state", "why", "since", "since_local", "since_src", "count", "last_4008", "last_4008_local",
             "ok_after", "ok_last", "ok_last_local", "app_version", "log_bytes"]
    for k in order:
        if k in kv:
            print("%s=%s" % (k, kv[k]))
    sys.exit(0)

try:
    size = os.path.getsize(LOG)
    trunc = size > MAX
    with open(LOG, "rb") as f:
        if trunc:
            f.seek(size - MAX)
            f.readline()
        lines = f.read().decode("utf-8", "replace").splitlines()
except FileNotFoundError:
    out(state="unread", why="the gateway log is missing (%s)" % LOG)
except Exception as e:
    out(state="unread", why="the gateway log could not be read (%s)" % type(e).__name__)

if SINCE_EPOCH:
    try:
        since, src = float(SINCE_EPOCH), "--since-epoch %s" % SINCE_EPOCH
    except ValueError:
        out(state="unread", why="--since-epoch is not a number (%r)" % SINCE_EPOCH)
elif SINCE:
    since, err = parse_when(SINCE)
    if since is None:
        out(state="unread", why=err)
    src = "--since %s" % SINCE
else:
    # "[gateway] starting..." begins the restart; "[gateway] ready" comes ~1 minute later, so on Dec 8 the
    # 15:59:24 refusal came BEFORE the 16:00:08 ready line and a ready-based default would miss it.
    starts = [t for t in (ts(l) for l in lines if "[gateway] starting..." in l) if t is not None]
    if starts:
        since, src = starts[-1], "the newest '[gateway] starting...' line"
    else:
        ready = [t for t in (ts(l) for l in lines if "[gateway] ready" in l) if t is not None]
        if not ready:
            out(state="unread", why="no '[gateway] starting...' or '[gateway] ready' line in the log, so the restart time is unknown; pass --since")
        since, src = ready[-1], "the newest '[gateway] ready' line (no 'starting...' line in the log)"

first, n4008, last4008, ok_last, ok_after, appver = None, 0, None, None, False, ""
for i, line in enumerate(lines):
    t = ts(line)
    if t is None:
        continue
    if first is None:
        first = t
    if t >= since and " client=openclaw-macos " in line:
        vm = re.search(r" version=(\S+)", line)
        if vm:
            appver = vm.group(1)
    if t < since:
        continue
    if "[ws] closed before connect" in line and " code=4008 " in line and " reason=native authorization unavailable" in line:
        n4008 += 1
        last4008 = (t, i)
        ok_after = False
    elif "[ws] client connected" in line and " client=openclaw-macos " in line and " mode=ui " in line and " role=operator " in line:
        b = re.search(r" build=(\S+)", line)
        if b and b.group(1) != "legacy":
            ok_last = t
            if last4008 is not None and i > last4008[1]:
                ok_after = True

if trunc and (first is None or first > since):
    out(state="unread", why="the gateway log is too large to read back to the restart time")

out(state="ok", since=utc(since), since_local=eastern(since), since_src=src, count=n4008,
    last_4008=utc(last4008[0]) if last4008 else "", last_4008_local=eastern(last4008[0]) if last4008 else "-",
    ok_after=1 if ok_after else 0, ok_last=utc(ok_last), ok_last_local=eastern(ok_last),
    app_version=appver, log_bytes=size)
PY
)"
SCAN_RC=$?

kv() { printf '%s\n' "$SCAN" | sed -n "s/^$1=//p" | head -1; }

STATE="$(kv state)"
if [ "$SCAN_RC" -ne 0 ] || [ "$STATE" != "ok" ]; then
  WHY="$(kv why)"
  [ -n "$WHY" ] || WHY="the log check failed to run (exit $SCAN_RC)"
  echo "APP UNREAD"
  echo "reason: $WHY"
  echo "log: $LOG"
  exit 2
fi

COUNT="$(kv count)"; OK_AFTER="$(kv ok_after)"
SINCE_LOCAL="$(kv since_local)"; SRC="$(kv since_src)"
LAST4008="$(kv last_4008_local)"; OKLAST="$(kv ok_last_local)"
APPV="$(kv app_version)"; LOGB="$(kv log_bytes)"
[ -n "$APPV" ] || APPV="not seen since the restart"

if [ "$COUNT" != "0" ] && [ "$OK_AFTER" != "1" ]; then
  echo "APP STUCK"
  echo "reason: the app's dashboard window was refused (code=4008, native authorization unavailable) at $LAST4008, $COUNT time(s) since the restart, and no successful dashboard connection came after the last one."
  echo "restart: $SINCE_LOCAL ($SRC)"
  echo "app version: $APPV"
  echo "what fixes it: the person clicks \"Log in\" on that page (no password needed); nothing else brings the window back on this version."
  echo "window: not checked (log rule only)"
  echo "log: $LOG ($LOGB bytes)"
  exit 1
fi

if [ "$COUNT" = "0" ]; then
  REASON="no refused dashboard connection (code=4008) in the gateway log since the restart at $SINCE_LOCAL"
else
  REASON="the dashboard window was refused (code=4008 at $LAST4008) and a successful dashboard connection came after it at $OKLAST"
fi
echo "APP OK"
echo "reason: $REASON"
echo "restart: $SINCE_LOCAL ($SRC)"
echo "app version: $APPV"
echo "window: not checked (log rule only)"
echo "log: $LOG ($LOGB bytes)"
exit 0
