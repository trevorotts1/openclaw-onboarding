#!/usr/bin/env bash
# normalize-celebration-audio.sh <video-path> [target-LUFS]
#
# ORDER (Trevor, Dec 9 2026, decision C): the H3 celebration video has sound but
# it is too quiet (mean about -40 dB). Every celebration video's audio is brought
# to normal phone loudness -- about -16 LUFS -- BEFORE it is sent.
#
# Two-pass ffmpeg loudnorm: the first pass MEASURES the file, the second applies
# the measured gain (linear=true) so the result lands on the target instead of
# drifting the way single-pass dynamic mode does on short clips.
#
# The picture is never re-encoded (-c:v copy); only audio is re-encoded (AAC 192k).
# The file is replaced atomically in its own directory.
#
# Idempotent: a file already within ZHC_CELEBRATION_LOUDNESS_TOLERANCE_LU (2 LU)
# of the target is left byte-for-byte untouched, so a re-send or --redeliver
# never re-encodes it.
#
# Fail-open by design: a video that cannot be normalized still exists and is
# still sendable; this script exits 0 and prints WHY on stderr, and it never
# claims success it did not measure. It exits 1 ONLY when the re-encode failed
# and the original was preserved unchanged (caller logs a WARN).
#
# Status lines on stdout (one line, machine-readable):
#   STATUS=already|normalized|skipped-no-audio|skipped-silence|skipped-no-ffmpeg|skipped-no-file|failed
#   BEFORE_LUFS=<n|unknown>  AFTER_LUFS=<n|unknown>  PATH=<file>
#
# Env overrides:
#   ZHC_CELEBRATION_LOUDNESS_LUFS        default -16  (normal phone loudness)
#   ZHC_CELEBRATION_LOUDNESS_TOLERANCE_LU default 2
#   ZHC_CELEBRATION_LOUDNESS_TP          default -1.5 (true-peak ceiling)
#   ZHC_CELEBRATION_LOUDNESS_LRA         default 11
set -u

FILE="${1:-}"
TARGET="${2:-${ZHC_CELEBRATION_LOUDNESS_LUFS:--16}}"
TOL="${ZHC_CELEBRATION_LOUDNESS_TOLERANCE_LU:-2}"
TP="${ZHC_CELEBRATION_LOUDNESS_TP:--1.5}"
LRA="${ZHC_CELEBRATION_LOUDNESS_LRA:-11}"

say() { printf '[normalize-celebration-audio] %s\n' "$*" >&2; }
emit() {  # <status> <before> <after>
  printf 'STATUS=%s BEFORE_LUFS=%s AFTER_LUFS=%s PATH=%s TARGET_LUFS=%s\n' "$1" "${2:-unknown}" "${3:-unknown}" "${FILE:-}" "$TARGET"
}

if [[ -z "$FILE" || ! -s "$FILE" ]]; then
  say "no video file to normalize ('${FILE:-<empty>}') -- nothing changed"
  emit skipped-no-file
  exit 0
fi
if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  say "ffmpeg/ffprobe not installed -- cannot normalize; video left unchanged (too quiet if this is the H3 render)"
  emit skipped-no-ffmpeg
  exit 0
fi

# ---- is there an audio stream at all? ----
if [[ -z "$(ffprobe -v error -select_streams a:0 -show_entries stream=index -of csv=p=0 "$FILE" 2>/dev/null)" ]]; then
  say "no audio stream in $FILE -- nothing to normalize"
  emit skipped-no-audio
  exit 0
fi

# loudnorm JSON key reader: "input_i" : "-40.00"
json_val() { printf '%s' "$1" | sed -n "s/.*\"$2\"[[:space:]]*:[[:space:]]*\"\([^\"]*\)\".*/\1/p" | tail -1; }
is_num() { [[ "$1" =~ ^-?[0-9]+(\.[0-9]+)?$ ]]; }

# ---- pass 1: measure ----
M1=$(ffmpeg -hide_banner -nostats -i "$FILE" -map 0:a:0 \
      -af "loudnorm=I=${TARGET}:TP=${TP}:LRA=${LRA}:print_format=json" -f null - 2>&1)
IN_I=$(json_val "$M1" input_i)
IN_TP=$(json_val "$M1" input_tp)
IN_LRA=$(json_val "$M1" input_lra)
IN_THRESH=$(json_val "$M1" input_thresh)
OFFSET=$(json_val "$M1" target_offset)
BEFORE="${IN_I:-unknown}"

if ! is_num "$IN_I"; then
  # "-inf" = digital silence on a short clip: there is no meaningful loudness to
  # raise; leaving it alone is correct and is reported as such.
  say "measured loudness for $FILE is '${IN_I:-unreadable}' -- not a numeric level; leaving the file unchanged"
  emit skipped-silence "$BEFORE" "$BEFORE"
  exit 0
fi

# ---- already at target? (idempotent; byte-identical no-op) ----
if awk -v a="$IN_I" -v t="$TARGET" -v tol="$TOL" 'BEGIN{d=a-t; if(d<0)d=-d; exit !(d<=tol)}'; then
  say "$FILE already measures ${IN_I} LUFS (target ${TARGET} +/- ${TOL}) -- no change"
  emit already "$BEFORE" "$BEFORE"
  exit 0
fi

# ---- pass 2: apply the measured gain, picture copied untouched ----
DIR="$(cd "$(dirname "$FILE")" && pwd)"
TMP_OUT="$(mktemp "$DIR/.zhc-audio-norm.XXXXXX")" || { say "mktemp failed in $DIR"; emit failed "$BEFORE"; exit 1; }
trap 'rm -f "${TMP_OUT:-}"' EXIT
# Keep the original file's mode (mktemp creates 0600; the video was readable).
# GNU stat first, BSD second; only a purely numeric result is ever applied.
_orig_mode="$(stat -c %a "$FILE" 2>/dev/null || true)"
[[ "$_orig_mode" =~ ^[0-7]+$ ]] || _orig_mode="$(stat -f %Lp "$FILE" 2>/dev/null || true)"
[[ "$_orig_mode" =~ ^[0-7]+$ ]] || _orig_mode=""

apply_filter="loudnorm=I=${TARGET}:TP=${TP}:LRA=${LRA}:print_format=summary"
# linear=true needs every measured value; fall back to dynamic when any is missing.
if is_num "$IN_I" && is_num "$IN_TP" && is_num "$IN_LRA" && is_num "$IN_THRESH" && is_num "$OFFSET"; then
  apply_filter="loudnorm=I=${TARGET}:TP=${TP}:LRA=${LRA}:measured_I=${IN_I}:measured_TP=${IN_TP}:measured_LRA=${IN_LRA}:measured_thresh=${IN_THRESH}:offset=${OFFSET}:linear=true:print_format=summary"
fi

if ! ffmpeg -hide_banner -nostats -y -i "$FILE" -map 0:v:0? -map 0:a:0 \
      -c:v copy -c:a aac -b:a 192k -ar 48000 \
      -af "$apply_filter" -f mp4 -movflags +faststart "$TMP_OUT" >>"${ZHC_AUDIO_NORM_LOG:-/dev/null}" 2>&1; then
  say "ffmpeg re-encode FAILED for $FILE -- original left unchanged"
  emit failed "$BEFORE" "$BEFORE"
  exit 1
fi
if [[ ! -s "$TMP_OUT" ]]; then
  say "ffmpeg produced an empty file for $FILE -- original left unchanged"
  emit failed "$BEFORE" "$BEFORE"
  exit 1
fi

mv -f "$TMP_OUT" "$FILE" || { say "could not replace $FILE"; emit failed "$BEFORE"; exit 1; }
[[ -n "$_orig_mode" ]] && chmod "$_orig_mode" "$FILE" 2>/dev/null || true
trap - EXIT

# ---- verify: measure what actually landed (never claim unmeasured success) ----
M2=$(ffmpeg -hide_banner -nostats -i "$FILE" -map 0:a:0 \
      -af "loudnorm=I=${TARGET}:TP=${TP}:LRA=${LRA}:print_format=json" -f null - 2>&1)
OUT_I=$(json_val "$M2" input_i)
AFTER="${OUT_I:-unknown}"

# The verify re-encode above would itself normalize on paper; we only read its
# reported input level, which is the real measured loudness of the new file.
if is_num "$OUT_I" && awk -v a="$OUT_I" -v t="$TARGET" -v tol="$TOL" 'BEGIN{d=a-t; if(d<0)d=-d; exit !(d>tol)}'; then
  say "WARN: after normalization $FILE measures ${OUT_I} LUFS, outside target ${TARGET} +/- ${TOL}"
fi

say "normalized $FILE: ${IN_I} LUFS -> ${OUT_I:-unknown} LUFS (target ${TARGET})"
emit normalized "$BEFORE" "$AFTER"
exit 0
