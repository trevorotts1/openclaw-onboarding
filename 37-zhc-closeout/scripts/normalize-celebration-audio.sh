#!/usr/bin/env bash
# normalize-celebration-audio.sh -- bring a celebration video's audio to normal
# phone loudness before it is sent (ORDER 4, decision C, 2026-12-09).
#
# The H3 render came back with sound but a mean level around -40 dB (too quiet
# to hear on a phone at normal volume). This step masters the audio to
# -16 LUFS integrated (the "normal phone loudness" target), peak-capped at
# -1.5 dBTP, using the SAME two-pass EBU R128 loudnorm the podcast engine uses
# (58-podcast-production-engine/scripts/generate_podcast_audio.sh), then
# verifies the result with ebur128 before it can replace the original.
#
# Usage:
#   normalize-celebration-audio.sh <file.mp4>            # normalize in place
#   normalize-celebration-audio.sh <file.mp4> --check    # measure only, no write
#
# Env:
#   ZHC_CELEBRATION_LUFS_TARGET   default -16 (integrated LUFS)
#
# Exit codes:
#   0  the file's audio is at target (moved there now, or already inside the band)
#   0  the file has no audio stream (nothing to normalize)
#   1  normalization failed or the result could not be verified; the ORIGINAL
#      file is left untouched (caller decides whether to still send)
#   3  ffmpeg/ffprobe not installed; original untouched
#
# The video stream is COPIED (-c:v copy): no re-encode, no quality loss, fast.
# Idempotent by measurement, not by marker: an already-loud file is left alone.

set -uo pipefail

TARGET="${ZHC_CELEBRATION_LUFS_TARGET:--16}"
# Verify band: two-pass loudnorm normally lands within +/-0.5 LUFS of target;
# +/-1.5 covers the stderr without ever passing a file that is still too quiet.
VERIFY_LOW="-17.5"
VERIFY_HIGH="-14.5"
TP="-1.5"
LRA="11"

die()  { printf '[normalize-audio] ERROR %s\n' "$1" >&2; exit "${2:-1}"; }
warn() { printf '[normalize-audio] WARN %s\n' "$1" >&2; }
info() { printf '[normalize-audio] %s\n' "$1" >&2; }

FILE=""
CHECK=0
for a in "$@"; do
  case "$a" in
    --check) CHECK=1 ;;
    -h|--help) sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) FILE="$a" ;;
  esac
done

[[ -n "$FILE" ]] || die "usage: $0 <file> [--check]" 1
[[ -f "$FILE" && -s "$FILE" ]] || die "not a readable non-empty file: $FILE" 1

# Target sanity: must parse as a number inside a sane band.
python3 - "$TARGET" <<'PY' || die "ZHC_CELEBRATION_LUFS_TARGET '$TARGET' is not a number in -30..-5" 1
import sys
try:
    v = float(sys.argv[1])
except ValueError:
    sys.exit(1)
sys.exit(0 if -30 <= v <= -5 else 1)
PY

command -v ffmpeg  >/dev/null 2>&1 || { warn "ffmpeg not installed -- cannot normalize"; exit 3; }
command -v ffprobe >/dev/null 2>&1 || { warn "ffprobe not installed -- cannot normalize"; exit 3; }

# --- Does it have audio at all? -------------------------------------------------
# A probe failure is NOT "no audio": an unreadable file must be left untouched
# and reported, never silently passed as fine.
if ! ffprobe -v error -select_streams a:0 -show_entries stream=codec_type -of csv=p=0 "$FILE" >/dev/null 2>&1; then
  warn "ffprobe could not read $FILE -- leaving it unchanged"
  exit 1
fi
if [[ -z "$(ffprobe -v error -select_streams a:0 -show_entries stream=codec_type -of csv=p=0 "$FILE" 2>/dev/null)" ]]; then
  info "no audio stream in $FILE -- nothing to normalize"
  exit 0
fi

# --- Measure integrated loudness (the verifier for pre- and post-check) --------
measure_lufs() {  # <file> -> prints "-16.3" or "NA"
  local log
  log="$(mktemp "${TMPDIR:-/tmp}/zhc-loudness.XXXXXX")" || return 1
  if ! ffmpeg -hide_banner -nostats -i "$1" -map 0:a:0 -af ebur128 -f null - </dev/null 2>"$log"; then
    rm -f "$log"; printf 'NA'; return 1
  fi
  python3 - "$log" <<'PY'
import re, sys
raw = open(sys.argv[1], "r", encoding="utf-8", errors="replace").read()
m = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", raw)
print(m[-1] if m else "NA")
PY
  rm -f "$log"
}

BEFORE="$(measure_lufs "$FILE")"
if [[ "$BEFORE" == "NA" ]]; then
  warn "could not measure integrated loudness of $FILE -- leaving it unchanged"
  exit 1
fi
info "current integrated loudness: ${BEFORE} LUFS (target ${TARGET}, band ${VERIFY_LOW}..${VERIFY_HIGH})"

in_band() { python3 - "$1" "$VERIFY_LOW" "$VERIFY_HIGH" <<'PY'
import sys
try:
    v = float(sys.argv[1])
except ValueError:
    sys.exit(1)
sys.exit(0 if float(sys.argv[2]) <= v <= float(sys.argv[3]) else 1)
PY
}

if in_band "$BEFORE"; then
  info "already at target (${BEFORE} LUFS) -- nothing to do"
  exit 0
fi
if [[ "$CHECK" == "1" ]]; then
  info "CHECK: would normalize ${FILE} from ${BEFORE} LUFS to ${TARGET} LUFS"
  exit 1
fi

# --- Two-pass loudnorm, video copied, result verified before it replaces ------
DIR="$(cd "$(dirname "$FILE")" && pwd)"
WORK_D="$(mktemp -d "${DIR}/.zhc-loudnorm.XXXXXX")" || die "cannot create temp dir next to $FILE"
TMP_OUT="$WORK_D/out.mp4"
cleanup() { rm -rf "$WORK_D" "${MEASURE_LOG:-}" 2>/dev/null; }
trap cleanup EXIT

# Video stream copied when present (never re-encoded); audio-only files still work.
HAS_VIDEO=0
[[ -n "$(ffprobe -v error -select_streams v:0 -show_entries stream=codec_type -of csv=p=0 "$FILE" 2>/dev/null)" ]] && HAS_VIDEO=1
if [[ "$HAS_VIDEO" == "1" ]]; then
  MAP_ARGS=(-map 0:v:0 -map 0:a:0 -c:v copy)
else
  MAP_ARGS=(-map 0:a:0)
fi

MEASURE_LOG="$(mktemp "${TMPDIR:-/tmp}/zhc-loudnorm-measure.XXXXXX")" || die "cannot create measurement log"
if ! ffmpeg -hide_banner -nostats -i "$FILE" -map 0:a:0 \
      -af "loudnorm=I=${TARGET}:LRA=${LRA}:TP=${TP}:print_format=json" \
      -f null - </dev/null 2>"$MEASURE_LOG"; then
  die "loudnorm measurement pass failed; original untouched"
fi

LN_FILTER="$(python3 - "$MEASURE_LOG" "$TARGET" "$LRA" "$TP" <<'PY'
import json, re, sys
raw = open(sys.argv[1], "r", encoding="utf-8", errors="replace").read()
target, lra, tp = sys.argv[2], sys.argv[3], sys.argv[4]
matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", raw, re.DOTALL)
if not matches:
    sys.stderr.write("could not locate loudnorm JSON in the measurement log\n")
    sys.exit(1)
d = json.loads(matches[-1])
print(
    "loudnorm=I=%s:LRA=%s:TP=%s:"
    "measured_I=%s:measured_LRA=%s:measured_TP=%s:measured_thresh=%s:"
    "offset=%s:linear=true"
    % (target, lra, tp, d["input_i"], d["input_lra"], d["input_tp"],
       d["input_thresh"], d["target_offset"])
)
PY
)" || die "failed to parse the loudnorm measurement; original untouched"

if ! ffmpeg -hide_banner -nostats -y -i "$FILE" "${MAP_ARGS[@]}" \
      -af "$LN_FILTER" -c:a aac -b:a 192k -movflags +faststart \
      "$TMP_OUT" </dev/null >/dev/null 2>&1; then
  die "loudnorm mastering pass failed; original untouched"
fi
[[ -s "$TMP_OUT" ]] || die "mastered output is empty; original untouched"

AFTER="$(measure_lufs "$TMP_OUT")"
if [[ "$AFTER" == "NA" ]]; then
  die "could not verify the mastered output (unmeasured); original untouched"
fi
if ! in_band "$AFTER"; then
  die "mastered output measured ${AFTER} LUFS, outside ${VERIFY_LOW}..${VERIFY_HIGH}; original untouched"
fi

# Same bytes guarantee for the video stream: the copy carries the same codec
# and duration. The audio was replaced by design.
if ! mv -f "$TMP_OUT" "$FILE"; then
  die "could not replace $FILE with the mastered copy; original untouched"
fi
info "normalized $FILE: ${BEFORE} -> ${AFTER} LUFS (video stream copied)"
exit 0
