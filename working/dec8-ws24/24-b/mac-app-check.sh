#!/bin/bash
# mac-app-check.sh — is the OpenClaw Mac app showing its own page, or stuck on the public login page?
#
# WS24-b CANDIDATE (Dec 8 build, Addendum Part C). NOT installed. Would install to ~/.claude/tools/mac-app-check.sh.
#
# Why it exists (status row P3, audit P10#28): the Mac app broke twice on Dec 8. The only place that checked it was
# inside a fleet roll. This is a stand-alone check for AFTER ANY gateway restart.
#
# The rule is the same one the in-flight roll check uses (lanes/WS9/candidate/bfr-roll.py APPLOG_SRC), unchanged:
#   BAD   after the restart time the gateway log holds "[ws] closed before connect ... code=4008
#         reason=native authorization unavailable": the app's dashboard window was refused native authorization and
#         is showing openclaw.ai's public page ("Conversation unavailable / Log in").
#   GOOD  a later "[ws] client connected ... client=openclaw-macos ... mode=ui role=operator ... build=<real build id>"
#         proves the window came back. build=legacy is the app's OWN native client, not the window: it proves nothing.
#   UNREAD the log is missing or too large to read back to the restart, the restart time cannot be read, or (default
#         mode) the window was not seen. The log alone cannot see a stuck window: on Dec 8 the app sat on
#         "could not connect" with the log quiet, so an unseen window is never a pass.
#
# Modes:
#   default      the log rule AND one silent window capture; a clean log with no window seen is UNREAD.
#   --log-only   the log rule alone. It can prove APP STUCK; it proves APP OK from the log and says on its own line
#                "window: NOT CHECKED (--log-only)". Use it for the restart path only where no screen is available.
#
# The upstream fix (openclaw/openclaw PR 197197) ships in OpenClaw 2026.12.6-beta.3 and is NOT in stable 2026.12.5.
# This script never assumes the fix is present: it reports the version the app actually connected with.
#
# Output: the first line is exactly one of  APP OK / APP STUCK / APP UNREAD . Exit 0 / 1 / 2.
# The capture never activates the app; a PERSON must look at the image path it prints.
#
# ponytail: the capture cannot read the image, so a capture is evidence for a human, not a verdict. The verdict is
#   the log rule plus "the window was seen". Upgrade path if a pixel check is ever wanted: reuse bfr-roll.py's
#   review step over the same PNG.

set -u

LOG="${MAC_APP_CHECK_LOG:-$HOME/Library/Logs/openclaw/gateway.log}"
SINCE="${MAC_APP_CHECK_SINCE:-}"
UNTIL="${MAC_APP_CHECK_UNTIL:-}"
CAPTURE_DIR="${MAC_APP_CHECK_CAPTURE_DIR:-}"
APP_OWNER="${MAC_APP_CHECK_OWNER:-OpenClaw}"
NO_CAPTURE=0

usage() {
  cat <<'U'
mac-app-check.sh — after a gateway restart: is the OpenClaw Mac app OK, stuck on the public login page, or unread?

  mac-app-check.sh [--since <when>] [--log <path>] [--capture-dir <dir>] [--app <owner>] [--no-capture]

  --since <when>     the restart time to check from:
                       (omitted)             the newest "[gateway] starting..." line in the log
                       YYYY-MM-DDTHH:MM:SS   local time (the log carries a local offset, so this is exact)
                       HH:MM:SS              today, local
                       -90s | -5m | -2h      that long before now
  --until <when>     stop reading at this time (same forms). Use it to judge one restart window up to the next
                     restart instead of up to the end of the log. Omitted = end of the log.
  --log <path>       gateway log (default $MAC_APP_CHECK_LOG, then ~/Library/Logs/openclaw/gateway.log)
  --capture-dir <d>  where the one silent window capture is written (default $MAC_APP_CHECK_CAPTURE_DIR, then
                     $TMPDIR/mac-app-check). With no folder at all, the capture is skipped and that is UNREAD.
  --app <owner>      the app's window owner name (default OpenClaw)
  --log-only         the log rule alone (label says "window: not checked"); never a full pass on its own
  --no-capture       alias of --log-only, kept so an old caller keeps working
  -h | --help        this text

Exit: 0 APP OK, 1 APP STUCK, 2 APP UNREAD.
U
}

while [ $# -gt 0 ]; do
  case "$1" in
    --since)        SINCE="${2:-}"; shift 2 ;;
    --since=*)      SINCE="${1#*=}"; shift ;;
    --until)        UNTIL="${2:-}"; shift 2 ;;
    --until=*)      UNTIL="${1#*=}"; shift ;;
    --log)          LOG="${2:-}"; shift 2 ;;
    --log=*)        LOG="${1#*=}"; shift ;;
    --capture-dir)  CAPTURE_DIR="${2:-}"; shift 2 ;;
    --capture-dir=*) CAPTURE_DIR="${1#*=}"; shift ;;
    --app)          APP_OWNER="${2:-}"; shift 2 ;;
    --app=*)        APP_OWNER="${1#*=}"; shift ;;
  --no-capture|--log-only) NO_CAPTURE=1; shift ;;
    -h|--help)      usage; exit 0 ;;
    *) echo "mac-app-check: unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

[ -z "$CAPTURE_DIR" ] && [ -n "${TMPDIR:-}" ] && CAPTURE_DIR="$TMPDIR/mac-app-check"

# ---- the log rule ------------------------------------------------------------------------------------------------
SCAN="$(/usr/bin/env python3 - "$LOG" "$SINCE" "$UNTIL" <<'PY' 2>&1
import calendar, datetime, os, re, sys, time
from zoneinfo import ZoneInfo

LOG, SINCE, UNTIL = sys.argv[1], (sys.argv[2] or ""), (sys.argv[3] or "")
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
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).astimezone(EAST).strftime("%-I:%M:%S %p Eastern")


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

if SINCE:
    since, err = parse_when(SINCE)
    if since is None:
        out(state="unread", why=err)
    src = "--since %s" % SINCE
else:
    # The restart STARTS at "[gateway] starting..."; "[gateway] ready" comes ~1 minute later. On Dec 8 the app was
    # refused at 15:59:24, BEFORE the 16:00:08 ready line, so a "ready"-based default would miss the very breakage
    # this checks for. Default to the last "starting..." marker, and fall back to "ready" on an old log.
    starts = [t for t in (ts(l) for l in lines if "[gateway] starting..." in l) if t is not None]
    if starts:
        since, src = starts[-1], "the newest '[gateway] starting...' line"
    else:
        ready = [t for t in (ts(l) for l in lines if "[gateway] ready" in l) if t is not None]
        if not ready:
            out(state="unread", why="no '[gateway] starting...' or '[gateway] ready' line in the log, so the restart time is unknown; pass --since")
        since, src = ready[-1], "the newest '[gateway] ready' line (no 'starting...' line in the log)"

until = None
if UNTIL:
    until, err = parse_when(UNTIL)
    if until is None:
        out(state="unread", why=err)
    if until <= since:
        out(state="unread", why="--until %s is not after the restart time" % UNTIL)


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
    if t < since or (until is not None and t >= until):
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
  echo "window: not captured"
  exit 2
fi

COUNT="$(kv count)"; OK_AFTER="$(kv ok_after)"
SINCE_LOCAL="$(kv since_local)"; SRC="$(kv since_src)"
LAST4008="$(kv last_4008_local)"; OKLAST="$(kv ok_last_local)"
APPV="$(kv app_version)"; LOGB="$(kv log_bytes)"

# The fix's presence, read from the version the app actually connected with. Never assumed.
case "$APPV" in
  "")       FIXNOTE="cannot tell (no app connection seen since the restart)";;
  *beta*)   FIXNOTE="$APPV (pre-release): the 4008 fix ships in 2026.12.6-beta.3; this build must be at or above it";;
  2026.12.6|2026.12.7*|2026.12.8*|2026.12.9*|2026.1[3-9]*|2027*)
            FIXNOTE="$APPV (carries the 4008 fix from 2026.12.6-beta.3)";;
  *)        FIXNOTE="$APPV (stable): the 4008 fix ships in OpenClaw 2026.12.6-beta.3 and is NOT in stable 2026.12.5 — never assume it is present; here it is absent";;
esac

capture_window() {   # prints: a PNG path | "not_seen: why" | "not checked (--log-only)"
  [ "$NO_CAPTURE" -eq 1 ] && { echo "not checked (--log-only)"; return; }
  [ -z "$CAPTURE_DIR" ] && { echo "not_seen: no capture folder was given and TMPDIR is unset"; return; }
  mkdir -p "$CAPTURE_DIR" 2>/dev/null || { echo "not_seen: the capture folder could not be made"; return; }
  local owner_json num out
  owner_json="$(printf '%s' "$APP_OWNER" | /usr/bin/env python3 -c 'import json,sys;print(json.dumps(sys.stdin.read()))')"
  num="$(/usr/bin/osascript -l JavaScript -e "var OWNER = $owner_json;" -e '
ObjC.import("CoreGraphics");
var o = $.kCGWindowListOptionOnScreenOnly | $.kCGWindowListExcludeDesktopElements;
var a = ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo(o, $.kCGNullWindowID)));
var best = null;
for (var i = 0; i < a.length; i++) {
  var w = a[i];
  if (w.kCGWindowOwnerName !== OWNER || w.kCGWindowLayer !== 0) continue;
  var b = w.kCGWindowBounds, s = b.Width * b.Height;
  if (s < 40000) continue;
  if (!best || s > best.s) best = {n: w.kCGWindowNumber, s: s};
}
best ? String(best.n) : "";' 2>/dev/null)"
  [ -z "$num" ] && { echo "not_seen: the OpenClaw app has no window on screen"; return; }
  out="$CAPTURE_DIR/window-$(date +%Y%m%dT%H%M%S).png"
  if /usr/sbin/screencapture -x -o -l "$num" "$out" 2>/dev/null && [ -s "$out" ]; then
    echo "$out"
  else
    echo "not_seen: the window capture produced no image"
  fi
}

CAP="$(capture_window)"
window_line() {
  case "$CAP" in
    not_seen:*) echo "window: $CAP  <- the window is the thing that breaks; the log alone cannot see it" ;;
    *)          echo "window: $CAP" ;;
  esac
}

if [ "$COUNT" != "0" ] && [ "$OK_AFTER" != "1" ]; then
  echo "APP STUCK"
  echo "reason: the app's dashboard window was refused (code=4008, native authorization unavailable) at $LAST4008, $COUNT time(s) since the restart, and no successful dashboard connection came after the last one."
  echo "restart: $SINCE_LOCAL ($SRC)"
  echo "app version: $FIXNOTE"
  echo "what fixes it: the person clicks \"Log in\" on that page (no password needed); nothing else brings the window back on this version."
  window_line
  case "$CAP" in
    not_seen:*|not\ checked*) ;;
    *) echo "note: LOOK at that image; a blank white window is unread, never a pass." ;;
  esac
  echo "log: $LOG ($LOGB bytes)"
  exit 1
fi

if [ "$COUNT" = "0" ]; then
  REASON="no refused dashboard connection (code=4008) in the gateway log since the restart at $SINCE_LOCAL"
else
  REASON="the dashboard window was refused (code=4008 at $LAST4008) and a successful dashboard connection came after it at $OKLAST"
fi

# The verdict comes from the log rule (the spec's rule). The capture is a second, human-read piece of evidence: a
# clean log with NO window seen is never reported as a full pass, because the window is exactly what breaks and the
# log cannot see it (Dec 8: the app sat on "could not connect" with the log quiet). --log-only reports the log rule
# alone and says plainly on its own line that the window was not checked.
if [ "$NO_CAPTURE" -eq 0 ]; then
  case "$CAP" in
    not_seen:*)
      echo "APP UNREAD"
      echo "reason: the log is clean ($REASON) but the window was not seen (${CAP#not_seen: }); the window is the thing that breaks, so the log alone is never a pass here"
      echo "restart: $SINCE_LOCAL ($SRC)"
      echo "app version: $FIXNOTE"
      echo "window: $CAP"
      echo "log: $LOG ($LOGB bytes)"
      exit 2
      ;;
  esac
fi

echo "APP OK"
echo "reason: $REASON"
echo "restart: $SINCE_LOCAL ($SRC)"
echo "app version: $FIXNOTE"
window_line
case "$CAP" in
  not_seen:*|not\ checked*) ;;
  *) echo "note: LOOK at that image. The local OpenClaw page is good; an openclaw.ai page ('Log in', 'Conversation unavailable') or a blank white window is red." ;;
esac
echo "log: $LOG ($LOGB bytes)"
exit 0
