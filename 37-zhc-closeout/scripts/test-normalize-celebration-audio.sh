#!/usr/bin/env bash
# test-normalize-celebration-audio.sh
#
# ORDER (Trevor, Dec 9 2026, decision C) proof:
#   1. The H3 celebration video's audio is normalized to normal phone loudness
#      (~-16 LUFS) BEFORE it is sent -- on three paths: generation, the sender's
#      msg-4 slot, and run-closeout's delivery gate (which covers --redeliver).
#   2. The normalizer actually moves a quiet file to target, measured with
#      ffmpeg's own loudnorm, not asserted.
#   3. Idempotent: a second run leaves the file BYTE-IDENTICAL (no re-encode).
#   4. Fail-open: no audio stream / missing file -> exit 0, file untouched.
#   5. The picture is never re-encoded (stream copy).
#
# Offline. Real ffmpeg + generated fixtures; no network, no client, no credits.
# EXIT 0 = all PASS, 1 = any FAIL.

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPTS="$REPO/37-zhc-closeout/scripts"
GEN="$SCRIPTS/generate-celebration-video.sh"
SEND="$SCRIPTS/send-telegram-celebration.sh"
RUN="$SCRIPTS/run-closeout.sh"
NORM="$SCRIPTS/normalize-celebration-audio.sh"

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf 'PASS %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf 'FAIL %s\n' "$1"; }

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  fail "ffmpeg/ffprobe required for this test"
  printf '%s\n' "--- $PASS passed, $FAIL failed"; exit 1
fi

WORK="$(mktemp -d "${TMPDIR:-/tmp}/zhc-audio-norm.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

# Portable SHA-256 (macOS shasum / Linux sha256sum).
sha() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi; }

# ---- 1. static wiring: the normalizer is invoked on all three send paths ----
grep -q "normalize-celebration-audio.sh" "$GEN" \
  && pass "generation path invokes the normalizer" \
  || fail "generate-celebration-video.sh does not invoke the normalizer"
grep -q "normalize-celebration-audio.sh" "$SEND" \
  && pass "sender (msg 4) invokes the normalizer" \
  || fail "send-telegram-celebration.sh does not invoke the normalizer in msg 4"
grep -q "normalize-celebration-audio.sh" "$RUN" \
  && pass "run-closeout delivery gate invokes the normalizer (--redeliver covered)" \
  || fail "run-closeout.sh _zhc_stage_send does not invoke the normalizer"

# The generation call must come BEFORE the state write that hands the file to
# the upload/send steps.
gen_norm_line=$(grep -n "normalize-celebration-audio.sh" "$GEN" | head -1 | cut -d: -f1)
gen_state_line=$(grep -n 'state_set "\.celebrationVideoUrl' "$GEN" | head -1 | cut -d: -f1)
if [[ -n "$gen_norm_line" && -n "$gen_state_line" && "$gen_norm_line" -lt "$gen_state_line" ]]; then
  pass "generation normalizes BEFORE celebrationVideoUrl/localPath is published"
else
  fail "generation normalizes after the state write (norm=$gen_norm_line state=$gen_state_line)"
fi

# The sender's normalize call must come BEFORE send_video in msg 4.
send_norm_line=$(grep -n "normalize-celebration-audio.sh" "$SEND" | head -1 | cut -d: -f1)
send_video_line=$(grep -n 'send_video 4 ' "$SEND" | head -1 | cut -d: -f1)
if [[ -n "$send_norm_line" && -n "$send_video_line" && "$send_norm_line" -lt "$send_video_line" ]]; then
  pass "sender normalizes BEFORE send_video 4"
else
  fail "sender normalizes after send_video 4 (norm=$send_norm_line send=$send_video_line)"
fi

# ---- 2. functional: a quiet clip is brought to -16 LUFS ----
QUIET="$WORK/quiet.mp4"
# 8s of 440 Hz tone at about -40 dBFS (the measured H3 case), with video.
ffmpeg -hide_banner -loglevel error -y \
  -f lavfi -i "color=c=black:s=320x180:d=8:r=24" \
  -f lavfi -i "sine=frequency=440:duration=8" \
  -filter_complex "[1:a]volume=-40dB[a]" -map 0:v -map "[a]" \
  -c:v libx264 -preset ultrafast -pix_fmt yuv420p -c:a aac -b:a 128k "$QUIET" 2>/dev/null \
  || { fail "could not generate the quiet fixture with ffmpeg"; printf '%s\n' "--- $PASS passed, $FAIL failed"; exit 1; }

read_lufs() {
  ffmpeg -hide_banner -nostats -i "$1" -map 0:a:0 \
    -af "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json" -f null - 2>&1 \
    | sed -n 's/.*"input_i"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | tail -1
}

BEFORE=$(read_lufs "$QUIET")
OUT="$(bash "$NORM" "$QUIET" 2>"$WORK/norm1.err")"; RC=$?
[[ "$RC" -eq 0 ]] && pass "normalizer exits 0 on a quiet video" || fail "normalizer exited $RC on a quiet video"
printf '%s' "$OUT" | grep -q '^STATUS=normalized' \
  && pass "status reports normalized ($(printf '%s' "$OUT" | cut -d' ' -f1))" \
  || fail "status did not report normalized: $OUT"
AFTER=$(read_lufs "$QUIET")
if [[ -n "$BEFORE" && -n "$AFTER" ]] && awk -v b="$BEFORE" -v a="$AFTER" 'BEGIN{exit !(a > b + 10)}'; then
  pass "audio got substantially louder (${BEFORE} -> ${AFTER} LUFS)"
else
  fail "audio did not get substantially louder (${BEFORE} -> ${AFTER} LUFS)"
fi
if [[ -n "$AFTER" ]] && awk -v a="$AFTER" -v t=-16 'BEGIN{d=a-t; if(d<0)d=-d; exit (d>2.5)}'; then
  fail "result ${AFTER} LUFS is outside -16 +/- 2.5 LUFS (the phone-loudness target)"
else
  pass "result ${AFTER} LUFS is within -16 +/- 2.5 LUFS"
fi

# ---- 3. picture not re-encoded ----
VCODEC=$(ffprobe -v error -select_streams v:0 -show_entries stream=codec_name -of csv=p=0 "$QUIET")
[[ "$VCODEC" == "h264" ]] && pass "video stream survives untouched (codec $VCODEC)" \
  || fail "video stream missing or changed after normalization (codec='$VCODEC')"

# ---- 4. idempotent: second run is a byte-identical no-op ----
SUM1=$(sha "$QUIET")
OUT2="$(bash "$NORM" "$QUIET" 2>"$WORK/norm2.err")"; RC2=$?
SUM2=$(sha "$QUIET")
[[ "$RC2" -eq 0 ]] && pass "second run exits 0" || fail "second run exited $RC2"
printf '%s' "$OUT2" | grep -q '^STATUS=already' \
  && pass "second run reports already-at-target" \
  || fail "second run did not report already-at-target: $OUT2"
[[ "$SUM1" == "$SUM2" ]] && pass "second run left the file byte-identical" \
  || fail "second run re-encoded a file that was already at target"

# ---- 5. fail-open: no audio, and missing file ----
SILENT="$WORK/silent.mp4"
ffmpeg -hide_banner -loglevel error -y -f lavfi -i "color=c=black:s=320x180:d=2:r=24" \
  -c:v libx264 -preset ultrafast -pix_fmt yuv420p "$SILENT" 2>/dev/null
SUM3A=$(sha "$SILENT")
OUT3="$(bash "$NORM" "$SILENT" 2>/dev/null)"; RC3=$?
SUM3B=$(sha "$SILENT")
[[ "$RC3" -eq 0 ]] && printf '%s' "$OUT3" | grep -q '^STATUS=skipped-no-audio' \
  && pass "no-audio video is skipped with exit 0" \
  || fail "no-audio video was not skipped cleanly (rc=$RC3 out=$OUT3)"
[[ "$SUM3A" == "$SUM3B" ]] \
  && pass "no-audio video is left untouched" || fail "no-audio video was modified"
OUT4="$(bash "$NORM" "$WORK/does-not-exist.mp4" 2>/dev/null)"; RC4=$?
[[ "$RC4" -eq 0 ]] && printf '%s' "$OUT4" | grep -q '^STATUS=skipped-no-file' \
  && pass "missing file is skipped with exit 0" \
  || fail "missing file was not skipped cleanly (rc=$RC4 out=$OUT4)"

printf '%s\n' "--- $PASS passed, $FAIL failed"
[[ "$FAIL" -eq 0 ]]
