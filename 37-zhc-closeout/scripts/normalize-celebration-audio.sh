#!/usr/bin/env bash
# normalize-celebration-audio.sh -- master a celebration video's soundtrack to
# normal phone loudness (default -16 LUFS integrated) BEFORE it is sent.
#
# ORDER 4, DECISION C (Trevor, 2026-12-08): the real H3 celebration video had
# sound but it was too quiet on a phone (mean -40.0 dB). This is the one gate
# that fixes it. It works on the bytes ALREADY on disk: no kie.ai call, no
# credit, no regeneration.
#
# Callers:
#   1. generate-celebration-video.sh, on the fresh render (the same bytes placed
#      as celebrationVideoLocalPath and later uploaded to GHL).
#   2. send-telegram-celebration.sh, on the local bytes right before slot 4 is
#      sent, so a video rendered before this fix (or a --redeliver of one) is
#      normalized too. Idempotent: a file already in band is not re-encoded.
#
# Verification is whole-program ebur128 (loudness.py). loudnorm's start-of-stream
# figure is not trusted for the verdict: on the offending clip it read about
# -9 LUFS while the program mean was -40 dB.
#
# Usage: normalize-celebration-audio.sh <video>
# Exit: 0 = the file is now in band OR was already in band (receipt on stdout)
#       1 = NOT in band; the receipt says why (unmeasured is NOT a pass)
#       2 = usage / missing tools
#
# Env: ZHC_AUDIO_TARGET_LUFS  default -16 (normal phone loudness)
set -u

TARGET="${ZHC_AUDIO_TARGET_LUFS:--16}"
# One source for the target: loudness.py's filter reads this same variable.
export ZHC_AUDIO_TARGET_LUFS="$TARGET"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOUDNESS_PY="$HERE/loudness.py"
# The ordered band is +/- 1 LU around the target.
BAND=1.0

usage() { echo "usage: $0 <video>" >&2; exit 2; }
[[ "$#" -eq 1 && -n "$1" ]] || usage
VIDEO="$1"
[[ -f "$VIDEO" && -s "$VIDEO" ]] || { echo "normalize-celebration-audio: missing or empty file: $VIDEO" >&2; exit 1; }
[[ -f "$LOUDNESS_PY" ]] || { echo "normalize-celebration-audio: helper missing: $LOUDNESS_PY" >&2; exit 2; }

receipt() {  # status=<s> reason=<r> [integrated_lufs=<x>] [mode=<m>]
  printf 'status=%s reason="%s" integrated_lufs=%s mode=%s target_lufs=%s file=%s\n' \
    "$1" "$2" "${3:-}" "${4:-}" "$TARGET" "$VIDEO"
}

in_band() {  # <lufs>
  awk -v l="$1" -v t="$TARGET" -v b="$BAND" 'BEGIN{exit !(l >= t-b && l <= t+b)}'
}

# A file with no audio stream has nothing to normalize; say so plainly (checked
# before measurement so the reason is the real one, not "no ebur128 summary").
if command -v ffprobe >/dev/null 2>&1; then
  ffprobe -v error -select_streams a -show_entries stream=index -of csv=p=0 "$VIDEO" 2>/dev/null | grep -q . || {
    receipt unnormalized "no audio stream in the video; nothing to normalize" ""
    exit 1
  }
fi

# Measure first: an "already normal" claim is never made blind.
MEASURE_JSON="$(python3 -B "$LOUDNESS_PY" measure "$VIDEO" 2>/dev/null)"
_rd() { printf '%s' "$MEASURE_JSON" | jq -r "$1 // empty" 2>/dev/null; }
MEASURED_LUFS="$(_rd '.integrated_lufs')"
MEASURE_STATUS="$(_rd '.status')"

if [[ "$MEASURE_STATUS" != "measured" || -z "$MEASURED_LUFS" ]]; then
  receipt unmeasured "$(_rd '.reason')"
  exit 1
fi
if in_band "$MEASURED_LUFS"; then
  receipt already-normal "inside the band; no re-encode" "$MEASURED_LUFS"
  exit 0
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  receipt unnormalized "ffmpeg not found" "$MEASURED_LUFS"
  exit 1
fi
if ! python3 -B "$LOUDNESS_PY" ffmpeg-version-json 2>/dev/null | jq -e '.has_loudnorm == true' >/dev/null 2>&1; then
  receipt unnormalized "this ffmpeg has no loudnorm filter" "$MEASURED_LUFS"
  exit 1
fi

# Two-pass loudnorm in ONE command: pass 1 prints the measurement JSON that pass
# 2 consumes as measured_* (linear=true, no pumping). Video stream is copied;
# audio is re-encoded AAC at the SOURCE sample rate and channel layout so the
# phone hears the same stream, only louder. Written beside the source and moved
# over only after the master passes whole-program verification, so a killed run
# never leaves a half-written video in place.
WORK="$(mktemp -d "${TMPDIR:-/tmp}/zhc-audio-norm.XXXXXX")" || exit 1
trap 'rm -rf "$WORK"' EXIT
OUT="$WORK/normalized.mp4"
LN_LOG="$WORK/loudnorm.log"

# Keep the source's sample rate and channel layout (ACC stereo 32 kHz stays
# ACC stereo 32 kHz; see ORDER 4 test: stream survives, same rate).
A_RATE="$(ffprobe -v error -select_streams a:0 -show_entries stream=sample_rate -of csv=p=0 "$VIDEO" 2>/dev/null || true)"
A_LAYOUT="$(ffprobe -v error -select_streams a:0 -show_entries stream=channel_layout -of csv=p=0 "$VIDEO" 2>/dev/null || true)"
A_CHANNELS="$(ffprobe -v error -select_streams a:0 -show_entries stream=channels -of csv=p=0 "$VIDEO" 2>/dev/null || true)"
ACODEC_OPTS=(-c:a aac -b:a 192k -ar "${A_RATE:-32000}")
[[ "$A_CHANNELS" =~ ^[0-9]+$ ]] && ACODEC_OPTS+=(-ac "$A_CHANNELS")

ffmpeg -hide_banner -nostats -y -i "$VIDEO" \
  -af "loudnorm=I=${TARGET}:LRA=11:TP=-1.5:print_format=json" \
  -f null - </dev/null 2>"$LN_LOG" || {
    receipt unnormalized "loudnorm measurement pass failed; source untouched" "$MEASURED_LUFS"; exit 1; }

LN_FILTER="$(python3 -B "$LOUDNESS_PY" filter "$LN_LOG" 2>/dev/null)" || {
  receipt unnormalized "loudnorm measurement could not be parsed; source untouched" "$MEASURED_LUFS"; exit 1; }

if ! ffmpeg -hide_banner -nostats -loglevel error -y -i "$VIDEO" \
    -map 0:v:0 -map 0:a:0 -c:v copy -af "$LN_FILTER" "${ACODEC_OPTS[@]}" \
    -movflags +faststart "$OUT" </dev/null 2>"$WORK/encode.err"; then
  receipt unnormalized "loudnorm mastering pass failed; source untouched" "$MEASURED_LUFS"
  exit 1
fi
[[ -s "$OUT" ]] || { receipt unnormalized "mastering produced an empty file; source untouched" "$MEASURED_LUFS"; exit 1; }

# Measure the MASTER, not the source. Unmeasured is not a pass.
MASTER_JSON="$(python3 -B "$LOUDNESS_PY" measure "$OUT" 2>/dev/null)"
M_STATUS="$(printf '%s' "$MASTER_JSON" | jq -r '.status // empty' 2>/dev/null)"
M_LUFS="$(printf '%s' "$MASTER_JSON" | jq -r '.integrated_lufs // empty' 2>/dev/null)"
if [[ "$M_STATUS" != "measured" || -z "$M_LUFS" ]]; then
  receipt unnormalized "master unmeasurable after mastering; source untouched" "$MEASURED_LUFS"
  exit 1
fi
if ! in_band "$M_LUFS"; then
  receipt unnormalized "master ${M_LUFS} LUFS outside ${TARGET}+/-${BAND}; source untouched" "$MEASURED_LUFS"
  exit 1
fi

if ! mv -f "$OUT" "$VIDEO"; then
  receipt unnormalized "could not replace the source file with the master" "$MEASURED_LUFS"
  exit 1
fi
receipt normalized "mastered and verified" "$M_LUFS" "source ${MEASURED_LUFS} -> ${M_LUFS}"
exit 0
