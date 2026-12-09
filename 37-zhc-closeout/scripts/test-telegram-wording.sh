#!/usr/bin/env bash
# test-telegram-wording.sh -- BU-71 (closes WF-090, WF-096): the celebration
# messages stop promising what is not sent.
#
# No network, no Telegram, no live OpenClaw, no live state. A stub `openclaw`
# on PATH records every message it is asked to send and answers with a real
# messageId (the script's anti-faking gate needs one); a stub `sleep` keeps the
# paced delivery instant. Every run gets its own temp HOME / OpenClaw root and
# its own ZHC_STATE_FILE.
#
# Asserts:
#   A. ZHC_VIDEO_STATUS=failed -> the recorded deferred notice says
#      "not ready yet" and never "automatically"; it goes out on slot 40 while
#      slot 4 stays OPEN (recorded send-failed, reason video-deferred).
#   B. A second run with a video present sends the real celebration video on
#      slot 4 (a recorded messageId for n=4).
#   C. With no public Command Center link, no recorded message says "just above".
#   D. No recorded message carries the media-library address ("gohighlevel"),
#      even when the state holds one and the Command Center message is sent.
#
# Exits non-zero on any failure.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CELEB="$SCRIPT_DIR/send-telegram-celebration.sh"

fail() { echo "  ✗ $1" >&2; exit 1; }
ok()   { echo "  ✓ $1"; }

command -v jq >/dev/null 2>&1 || fail "jq is required for this test"
[[ -f "$CELEB" ]] || fail "missing $CELEB"
bash -n "$CELEB" || fail "syntax: $CELEB"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

HOME_DIR="$WORK/home"
mkdir -p "$HOME_DIR/.openclaw/workspace"

STUB_BIN="$WORK/bin"
mkdir -p "$STUB_BIN"

# stub openclaw: record the send args (one file per message) and return a real
# messageId so send_confirmed records a delivery.
cat > "$STUB_BIN/openclaw" <<'STUB'
#!/usr/bin/env bash
rec="${TELEGRAM_STUB_RECORDS:?TELEGRAM_STUB_RECORDS not set}"
n=$(/bin/ls -1 "$rec" 2>/dev/null | wc -l | tr -d ' ')
n=$((n + 1))
printf '%s\n' "$*" > "$rec/$(printf '%04d' "$n")"
printf '{"ok":true,"messageId":"stub-%s"}\n' "$n"
STUB
chmod +x "$STUB_BIN/openclaw"

# stub sleep: the paced delivery is irrelevant to wording.
cat > "$STUB_BIN/sleep" <<'STUB'
#!/usr/bin/env bash
exit 0
STUB
chmod +x "$STUB_BIN/sleep"

# run_celebration <records-dir> <state-file> [VAR=value ...]
run_celebration() {
  local rec="$1" state="$2"; shift 2
  mkdir -p "$rec" "$WORK/tmp"
  env -i HOME="$HOME_DIR" PATH="$STUB_BIN:$PATH" \
    TMPDIR="$WORK/tmp" \
    TELEGRAM_STUB_RECORDS="$rec" \
    ZHC_STATE_FILE="$state" \
    "$@" bash "$CELEB" >/dev/null 2>&1
}

records_text() { cat "$1"/* 2>/dev/null; }

# ---------------------------------------------------------------------------
# Scenario A + B: video not ready, no public Command Center link.
# ---------------------------------------------------------------------------
STATE_A="$WORK/state-a.json"
cat > "$STATE_A" <<'JSON'
{
  "ownerChat": "123456789",
  "ownerName": "Test Owner",
  "companyName": "Test Company",
  "agentName": "Test CEO Agent",
  "closeoutStatus": "pending"
}
JSON

REC_A="$WORK/records-a"
run_celebration "$REC_A" "$STATE_A" ZHC_VIDEO_STATUS=failed
[[ -n "$(records_text "$REC_A")" ]] || fail "scenario A recorded no messages (harness broken)"

ALL_A="$(records_text "$REC_A")"

grep -qF '🎬 Your celebration video is not ready yet. Everything else below is ready to go.' <<< "$ALL_A" \
  || fail "deferred notice does not carry the exact 'not ready yet' wording"
ok "deferred video notice says 'not ready yet' (exact wording)"

if grep -qi 'automatically' <<< "$ALL_A"; then
  fail "a recorded message still promises something will arrive 'automatically'"
fi
ok "no message promises an automatic arrival"

grep -qF '🔖 Your Command Center link is not ready yet. Message me any time and I will send it as soon as it is.' <<< "$ALL_A" \
  || fail "message 7 else-branch does not carry the exact 'link is not ready yet' wording"
ok "message 7 else-branch says 'link is not ready yet' (exact wording)"

if grep -qi 'just above' <<< "$ALL_A"; then
  fail "a recorded message still points at a link 'just above' when none was sent"
fi
ok "no message says 'just above' (no public Command Center link)"

# Slot 4 must stay OPEN for the real video; the notice went out on slot 40.
[[ "$(jq -r '[.messagesDelivered // [] | .[] | select(.n == 4) | .status] | join(",")' "$STATE_A" 2>/dev/null)" == "send-failed" ]] \
  || fail "slot 4 was not left open as send-failed after the deferred notice"
[[ "$(jq -r '[.messagesDelivered // [] | .[] | select(.n == 4) | .reason] | join(",")' "$STATE_A" 2>/dev/null)" == "video-deferred" ]] \
  || fail "slot 4 send-failed record does not carry reason video-deferred"
[[ "$(jq -r '[.messagesDelivered // [] | .[] | select(.n == 40) | select(((.messageId // "") | length) > 0)] | length' "$STATE_A" 2>/dev/null)" == "1" ]] \
  || fail "the deferred notice was not delivered on slot 40"
ok "slot 4 stays open (send-failed, video-deferred) and the notice used slot 40"

# Second run: a real video is present now -> slot 4 sends.
# ORDER 4: the sender masters the local bytes to phone loudness first, so this
# must be a REAL video with an audio stream, not stub bytes (fake bytes are
# correctly refused, which scenario E models deliberately).
VIDEO="$WORK/celebration.mp4"
ffmpeg -hide_banner -loglevel error -y -f lavfi -i color=c=navy:s=320x180:r=24:d=3 \
  -f lavfi -i "sine=frequency=440:sample_rate=48000:duration=3" \
  -filter_complex "[1:a]volume=-30dB[a]" -map 0:v -map "[a]" \
  -c:v libx264 -preset ultrafast -pix_fmt yuv420p -c:a aac -b:a 96k -shortest \
  "$VIDEO" >/dev/null 2>&1 || true
[[ -s "$VIDEO" ]] || fail "could not build the quiet video fixture (ffmpeg missing?)"
jq --arg v "$VIDEO" '.celebrationVideoLocalPath = $v' "$STATE_A" > "$STATE_A.tmp" && mv "$STATE_A.tmp" "$STATE_A" \
  || fail "could not stage the video-present state"

REC_B="$WORK/records-b"
run_celebration "$REC_B" "$STATE_A"
[[ -n "$(records_text "$REC_B")" ]] || fail "second run recorded no messages (harness broken)"
[[ "$(jq -r '[.messagesDelivered // [] | .[] | select(.n == 4) | select(((.messageId // "") | length) > 0)] | length' "$STATE_A" 2>/dev/null)" == "1" ]] \
  || fail "second run with a video present did not deliver slot 4"
ok "second run with a video present delivers the real celebration video on slot 4"

# ---------------------------------------------------------------------------
# Scenario C: media-library address in state must never reach a message.
# ---------------------------------------------------------------------------
STATE_C="$WORK/state-c.json"
cat > "$STATE_C" <<JSON
{
  "ownerChat": "123456789",
  "ownerName": "Test Owner",
  "companyName": "Test Company",
  "agentName": "Test CEO Agent",
  "commandCenterUrl": "https://dashboard.example.com",
  "ghlMediaLibraryUrl": "https://app.gohighlevel.com/v2/location/abc123/media",
  "ghlVideoPublicUrl": "https://storage.googleapis.com/msgsndr/abc123/video.mp4",
  "ghlInfographic1PublicUrl": "https://storage.googleapis.com/msgsndr/abc123/org.png",
  "ghlInfographic2PublicUrl": "https://storage.googleapis.com/msgsndr/abc123/flow.png",
  "celebrationVideoLocalPath": "$VIDEO",
  "infographic1Url": "https://storage.googleapis.com/msgsndr/abc123/org.png",
  "infographic2Url": "https://storage.googleapis.com/msgsndr/abc123/flow.png",
  "notionRootPageUrl": "https://notion.example.com/page"
}
JSON

REC_C="$WORK/records-c"
run_celebration "$REC_C" "$STATE_C"
ALL_C="$(records_text "$REC_C")"
[[ -n "$ALL_C" ]] || fail "scenario C recorded no messages (harness broken)"

# Control: the Command Center message (with the media block) really was sent, so
# the negative assertions below are not vacuous.
grep -qF 'Your celebration media is also saved in your Convert and Flow media library' <<< "$ALL_C" \
  || fail "the Command Center media block was not sent (harness broken)"

if grep -qi 'gohighlevel' <<< "$ALL_C"; then
  fail "a recorded message carries the media-library address"
fi
ok "no message carries the media-library address (gohighlevel)"

if grep -qi 'Browse them all in your account' <<< "$ALL_C"; then
  fail "a recorded message still offers the media-library 'Browse them all' line"
fi
ok "the media-library 'Browse them all' line is gone"

# ---------------------------------------------------------------------------
# ORDER 4 (decision C): the celebration video must be at normal phone loudness
# (about -16 LUFS) before it is sent. C/D above prove a quiet-but-real video is
# mastered and then ships; E proves a file that CANNOT be mastered is refused
# and the owner is told, never sent a quiet video.
# ---------------------------------------------------------------------------
quiet_lufs() {  # <video> -> whole-program integrated LUFS via the shared helper
  python3 -B "$SCRIPT_DIR/loudness.py" measure "$1" 2>/dev/null | jq -r '.integrated_lufs // empty'
}
SHIPPED_LUFS="$(quiet_lufs "$VIDEO")"
[[ -n "$SHIPPED_LUFS" ]] || fail "could not measure the shipped video (harness broken)"
awk -v l="$SHIPPED_LUFS" 'BEGIN{exit !(l >= -17 && l <= -15)}' \
  || fail "the video the owner received is ${SHIPPED_LUFS} LUFS, outside normal phone loudness (-16 +/- 1)"
ok "the video the owner received is mastered to ${SHIPPED_LUFS} LUFS (normal phone loudness)"

# Control: the harness can SEE a quiet video -- build one and measure it.
QUIET="$WORK/quiet-proof.mp4"
ffmpeg -hide_banner -loglevel error -y -f lavfi -i color=c=navy:s=320x180:r=24:d=3 \
  -f lavfi -i "sine=frequency=440:sample_rate=48000:duration=3" \
  -filter_complex "[1:a]volume=-40dB[a]" -map 0:v -map "[a]" \
  -c:v libx264 -preset ultrafast -pix_fmt yuv420p -c:a aac -b:a 96k -shortest \
  "$QUIET" >/dev/null 2>&1 || true
QUIET_LUFS="$(quiet_lufs "$QUIET")"
[[ -n "$QUIET_LUFS" ]] || fail "control video unmeasurable (measurement is broken, not the target)"
awk -v l="$QUIET_LUFS" 'BEGIN{exit !(l <= -30)}' \
  || fail "control: a -40 dB fixture measured ${QUIET_LUFS} LUFS, so the gate does not discriminate"
ok "control: a -40 dB fixture measures ${QUIET_LUFS} LUFS, so the gate discriminates"

# Scenario E: a video that cannot be mastered (fake bytes, no audio) is REFUSED
# and the owner gets the honest deferred notice; slot 4 stays open.
STATE_E="$WORK/state-e.json"
FAKE_VIDEO="$WORK/fake-video.mp4"
printf 'not really an mp4\n' > "$FAKE_VIDEO"
jq --arg v "$FAKE_VIDEO" 'del(.messagesDelivered) | .celebrationVideoLocalPath = $v | .celebrationVideoUrl = ""' \
  "$STATE_A" > "$STATE_E.tmp" && mv "$STATE_E.tmp" "$STATE_E" || fail "could not stage scenario E state"
REC_E="$WORK/records-e"
run_celebration "$REC_E" "$STATE_E"
ALL_E="$(records_text "$REC_E")"
[[ -n "$ALL_E" ]] || fail "scenario E recorded no messages (harness broken)"
if grep -q "fake-video" <<< "$ALL_E"; then
  fail "a video that could not be mastered was still SENT to the owner"
fi
ok "a video that cannot be mastered (fake bytes) is NOT sent"
[[ "$(jq -r '[.messagesDelivered // [] | .[] | select(.n == 4) | .reason] | join(",")' "$STATE_E" 2>/dev/null)" == "audio-not-normal" ]] \
  || fail "slot 4 not recorded as audio-not-normal after a refused video"
ok "slot 4 records audio-not-normal and stays open for a real, normalized video"

# Scenario F: the refused local file must not be slipped in through the durable
# GHL link either -- a link-only send would carry the same quiet bytes.
jq --arg v "$FAKE_VIDEO" '.celebrationVideoLocalPath = $v | .celebrationVideoUrl = "" | .ghlVideoPublicUrl = "https://storage.googleapis.com/msgsndr/abc123/quiet.mp4"' \
  "$STATE_E" > "$STATE_E.tmp" && mv "$STATE_E.tmp" "$STATE_E" || fail "could not stage scenario F state"
REC_F="$WORK/records-f"
run_celebration "$REC_F" "$STATE_E"
ALL_F="$(records_text "$REC_F")"
[[ -n "$ALL_F" ]] || fail "scenario F recorded no messages (harness broken)"
if grep -qi 'quiet\.mp4\|storage\.googleapis' <<< "$ALL_F"; then
  fail "a refused video was still sent through the durable GHL link"
fi
ok "a refused video is not sent through the GHL link either"
[[ "$(jq -r '[.messagesDelivered // [] | .[] | select(.n == 4) | .reason] | join(",")' "$STATE_E" 2>/dev/null)" == "audio-not-normal" ]] \
  || fail "slot 4 not recorded as audio-not-normal when the link could have carried it"
ok "slot 4 still records audio-not-normal when only a link was available"

# Scenario G: mastering a real quiet video invalidates a link from the quiet
# upload -- the send must not caption the stale link, and the state must ask the
# next closeout run to re-upload the mastered video.
VIDEO_G="$WORK/celebration-g.mp4"
cp "$QUIET" "$VIDEO_G"
STATE_G="$WORK/state-g.json"
jq --arg v "$VIDEO_G" 'del(.messagesDelivered) | .closeoutStatus = "pending" | .celebrationVideoLocalPath = $v | .celebrationVideoUrl = "" | .ghlVideoPublicUrl = "https://storage.googleapis.com/msgsndr/abc123/quiet-g.mp4"' \
  "$STATE_A" > "$STATE_G.tmp" && mv "$STATE_G.tmp" "$STATE_G" || fail "could not stage scenario G state"
REC_G="$WORK/records-g"
run_celebration "$REC_G" "$STATE_G"
ALL_G="$(records_text "$REC_G")"
[[ -n "$ALL_G" ]] || fail "scenario G recorded no messages (harness broken)"
if grep -qi 'quiet-g\.mp4' <<< "$ALL_G"; then
  fail "the stale quiet-upload link was captioned on the send that mastered the video"
fi
ok "a stale link from the quiet upload is not captioned once the bytes are mastered"
[[ "$(jq -r '.ghlMediaUploaded // empty' "$STATE_G" 2>/dev/null)" == "reupload-audio" ]] \
  || fail "state does not ask the next closeout run to re-upload the mastered video"
ok "state asks for one re-upload of the mastered video"
G_LUFS="$(quiet_lufs "$VIDEO_G")"
[[ -n "$G_LUFS" ]] && awk -v l="$G_LUFS" 'BEGIN{exit !(l >= -17 && l <= -15)}' \
  && ok "the file the owner received in scenario G is mastered to ${G_LUFS} LUFS" \
  || fail "scenario G shipped a video at ${G_LUFS:-unmeasured} LUFS"

echo "✓ Skill 37 celebration messages promise only what is sent (deferred video and link wording; no media-library address; video mastered to phone loudness)"
