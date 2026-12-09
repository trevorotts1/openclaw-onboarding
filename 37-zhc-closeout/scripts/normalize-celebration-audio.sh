#!/usr/bin/env bash
# normalize-celebration-audio.sh -- make a celebration MP4 sound like a normal phone video.
#
# ORDER (Trevor, Dec 9 2026, ORDER 4 decision C): the H3 celebration video had sound
# but measured about -40 dB mean -- far too quiet to hear on a phone. Every
# celebration video is normalized to about -16 LUFS integrated BEFORE it is sent,
# with true peak held at -1.5 dBTP so the loudnorm gain never clips.
#
# Usage:
#   normalize-celebration-audio.sh <file.mp4>          # normalize in place (idempotent)
#   normalize-celebration-audio.sh --check <file.mp4>  # measure only; exit 3 when out of band
#
# Words on stdout (one line each, never a false "normalized"):
#   AUDIO_NORMALIZED <before> -> <after> lufs   -- rewritten and verified in band
#   AUDIO_LOUDNESS_OK <x> lufs                  -- already in band, nothing written
#   AUDIO_SILENT <x> lufs                       -- no measurable speech/music; left untouched
#   AUDIO_NO_TRACK                              -- the file carries no audio stream
#   AUDIO_SKIPPED_NO_FFMPEG                     -- ffmpeg not installed; left untouched
#   AUDIO_NORMALIZE_FAILED <why>                -- original kept byte-for-byte
#
# Exit: 0 success / nothing to do / tool absent; 3 --check found out-of-band;
#       4 a normalization was attempted and failed (original untouched).
#
# Video is stream-copied -- picture quality is never re-encoded. Only the audio is
# re-encoded (AAC 192k). Target band: -16 LUFS +- 1.5 (the verify band of Skill 58).

set -u

TARGET_I="-16"
TARGET_TP="-1.5"
TARGET_LRA="11"
BAND_LOW="-17.5"
BAND_HIGH="-14.5"

MODE="apply"
if [[ "${1:-}" == "--check" ]]; then MODE="check"; shift; fi
FILE="${1:-}"
if [[ -z "$FILE" || ! -f "$FILE" ]]; then
  echo "AUDIO_NORMALIZE_FAILED missing file: ${FILE:-<none>}" >&2
  exit 4
fi

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  echo "AUDIO_SKIPPED_NO_FFMPEG"
  exit 0
fi

WORKDIR="$(mktemp -d "${TMPDIR:-/tmp}/zhc-loudnorm.XXXXXX")" || exit 4
trap 'rm -rf "$WORKDIR"' EXIT

# measure_i <file> -> prints the integrated loudness (LUFS) or "" on failure.
measure_i() {
  local f="$1" log="$WORKDIR/measure.log"
  ffmpeg -hide_banner -nostats -i "$f" \
    -af "loudnorm=I=${TARGET_I}:LRA=${TARGET_LRA}:TP=${TARGET_TP}:print_format=json" \
    -f null - </dev/null 2>"$log" || return 1
  python3 - "$log" <<'PY'
import json, re, sys
raw = open(sys.argv[1], "r", encoding="utf-8", errors="replace").read()
m = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", raw, re.DOTALL)
if not m:
    sys.exit(1)
d = json.loads(m[-1])
print(d.get("input_i", ""))
PY
}

# in_band <value> -> 0 when low <= value <= high.
in_band() {
  awk -v v="$1" -v lo="$BAND_LOW" -v hi="$BAND_HIGH" 'BEGIN{exit !(v+0>=lo+0 && v+0<=hi+0)}'
}

has_audio="$(ffprobe -v error -select_streams a -show_entries stream=codec_type -of csv=p=0 "$FILE" 2>/dev/null | head -1)"
if [[ -z "$has_audio" ]]; then
  echo "AUDIO_NO_TRACK"
  exit 0
fi

before="$(measure_i "$FILE")" || { echo "AUDIO_NORMALIZE_FAILED could not measure $FILE"; exit 4; }

# Digital silence / unmeasurable: nothing to lift, and loudnorm's second pass
# divides by the measured threshold. Leave the file byte-for-byte unchanged.
# -70 LUFS is far below any real speech or music; an AAC-encoded silent track
# measures near -70..-90 rather than a literal -inf, so the floor covers both.
case "$before" in
  ""|-inf|inf)
    echo "AUDIO_SILENT ${before:-unmeasured} lufs"
    exit 0 ;;
esac
if awk -v v="$before" 'BEGIN{exit !(v+0 < -70)}'; then
  echo "AUDIO_SILENT ${before} lufs"
  exit 0
fi

if in_band "$before"; then
  if [[ "$MODE" == "check" ]]; then echo "AUDIO_LOUDNESS_OK ${before} lufs"; exit 0; fi
  echo "AUDIO_LOUDNESS_OK ${before} lufs"
  exit 0
fi
if [[ "$MODE" == "check" ]]; then
  echo "AUDIO_OUT_OF_BAND ${before} lufs (band ${BAND_LOW}..${BAND_HIGH})"
  exit 3
fi

# Two-pass loudnorm: measure (already done), then apply measured values linearly.
LN_FILTER="$(python3 - "$WORKDIR/measure.log" "$TARGET_I" "$TARGET_TP" "$TARGET_LRA" <<'PY'
import json, re, sys
raw = open(sys.argv[1], "r", encoding="utf-8", errors="replace").read()
m = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", raw, re.DOTALL)
d = json.loads(m[-1])
print("loudnorm=I=%s:LRA=%s:TP=%s:measured_I=%s:measured_LRA=%s:measured_TP=%s:"
      "measured_thresh=%s:offset=%s:linear=true:print_format=summary"
      % (sys.argv[2], sys.argv[4], sys.argv[3], d["input_i"], d["input_lra"],
         d["input_tp"], d["input_thresh"], d["target_offset"]))
PY
)" || { echo "AUDIO_NORMALIZE_FAILED could not build the loudnorm filter"; exit 4; }

out="$(dirname "$FILE")/.$(basename "$FILE").loudnorm.$$.mp4"
trap 'rm -rf "$WORKDIR" "$out"' EXIT
if ! ffmpeg -hide_banner -loglevel error -y -i "$FILE" \
    -c:v copy -af "$LN_FILTER" -c:a aac -b:a 192k -movflags +faststart \
    "$out" </dev/null; then
  echo "AUDIO_NORMALIZE_FAILED ffmpeg loudnorm pass failed"
  exit 4
fi

after="$(measure_i "$out")" || after=""
if [[ -z "$after" ]] || ! in_band "$after"; then
  echo "AUDIO_NORMALIZE_FAILED result measured '${after:-unmeasured}' lufs, outside ${BAND_LOW}..${BAND_HIGH}; original kept"
  exit 4
fi

# Replace only after the new file is proven in band. Same folder -> atomic rename.
if ! mv -f "$out" "$FILE"; then
  echo "AUDIO_NORMALIZE_FAILED could not replace $FILE"
  exit 4
fi
echo "AUDIO_NORMALIZED ${before} -> ${after} lufs"
exit 0
