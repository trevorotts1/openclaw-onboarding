#!/usr/bin/env bash
# ensure-celebration-sound.sh -- "Supplied sound if H3 is silent" (order L6, decision 4).
#
# The registry records `native_audio: false` for minimax-h3/text-to-video and
# minimax-h3/image-to-video (only the reference route takes audio in, and even
# that needs a clip supplied). ZHC_CELEBRATION_AUDIO_URL is empty by default, so
# any render that lands on a silent route produces a film with no sound track.
#
# This step MEASURES the produced MP4 and, only when it is silent, supplies the
# bundled celebration clip (or ZHC_CELEBRATION_AUDIO_URL, when the operator set
# one) by muxing it under the existing picture. The video stream is COPIED
# (-c:v copy); the picture is never re-encoded and never regenerated.
#
# "Silent" means, measured with ffmpeg itself (ffprobe's view alone is not
# enough: a text/image H3 render can carry an empty or all-but-dead track):
#   1. no audio stream at all, OR
#   2. an audio stream whose peak (volumedetect max_volume) is -50 dB or lower.
# Anything measurable above -50 dB is left alone -- an audible render never has
# a second track laid under it.
#
# Usage:
#   ensure-celebration-sound.sh <file.mp4> [--check]
#     --check   measure and report only; never writes
#
# Env:
#   ZHC_CELEBRATION_SUPPLIED_AUDIO  default: <this skill>/assets/celebration-clip.mp3
#                                   the clip to supply when the film is silent
#   ZHC_CELEBRATION_SILENCE_DB      default: -50 (peak at or below this = silent)
#
# Exit codes:
#   0  the film has audible sound (untouched) -- or the supplied clip was muxed in
#   0  no ffmpeg/ffprobe on this box: reported, nothing written (caller decides)
#   1  the film is silent and could NOT be given sound (the ORIGINAL file is
#      left byte-identical; the caller must not claim the video has sound)
#
# Never silent about a silent film: STATUS= is always printed.

set -u

FILE="${1:-}"; MODE="${2:-}"
[[ -n "$FILE" && -f "$FILE" ]] || { echo "STATUS=error REASON=missing-file"; exit 1; }

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLIP="${ZHC_CELEBRATION_SUPPLIED_AUDIO:-$SKILL_DIR/assets/celebration-clip.mp3}"
SILENCE_DB="${ZHC_CELEBRATION_SILENCE_DB:--50}"

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  echo "STATUS=skipped REASON=ffmpeg-missing"
  exit 0
fi

# _peak_db <file> -> prints the max_volume in dB (e.g. -91.0) on stdout, or
# nothing when there is no audio stream / the file cannot be decoded.
_peak_db() {
  ffmpeg -hide_banner -nostats -i "$1" -map '0:a:0?' -af volumedetect -f null - 2>&1 \
    | sed -n 's/.*max_volume: \(-\{0,1\}[0-9.]*\) dB.*/\1/p' | head -1
}

# _has_audio_stream <file> -> 0 when ffprobe sees at least one audio stream.
_has_audio_stream() {
  local n
  n=$(ffprobe -v error -select_streams a -show_entries stream=index -of csv=p=0 "$1" 2>/dev/null | grep -c . || true)
  [[ "${n:-0}" -gt 0 ]]
}

PEAK="$(_peak_db "$FILE")"
if _has_audio_stream "$FILE" && [[ -n "$PEAK" ]]; then
  if awk -v p="$PEAK" -v t="$SILENCE_DB" 'BEGIN{exit !(p>t)}'; then
    echo "STATUS=audible PEAK_DB=$PEAK"
    exit 0
  fi
fi

# Silent. ONE final STATUS line is printed for this call, never an intermediate
# "silent" followed by "supplied" -- a caller that greps STATUS must read the
# outcome, not a superseded measurement.
if [[ "$MODE" == "--check" ]]; then
  echo "STATUS=silent PEAK_DB=${PEAK:-none}"
  exit 0
fi

if [[ ! -s "$CLIP" ]]; then
  echo "STATUS=silent REASON=no-supplied-clip CLIP=$CLIP"
  exit 1
fi

# Mux the clip under the existing picture. Video is COPIED; the clip is looped
# so any film length is covered, then cut to the film with -shortest. The
# original bytes are kept until the mux verifies.
OUT="$(mktemp "${TMPDIR:-/tmp}/zhc-celebration-sound.XXXXXX.mp4")" || exit 1
trap 'rm -f "$OUT"' EXIT
if ! ffmpeg -y -v error -i "$FILE" -stream_loop -1 -i "$CLIP" \
     -map 0:v:0 -map 1:a:0 -c:v copy -c:a aac -b:a 128k -ar 48000 -ac 2 \
     -shortest -movflags +faststart "$OUT" >/dev/null 2>&1; then
  echo "STATUS=silent REASON=mux-failed PEAK_DB=none"
  exit 1
fi

NEWPEAK="$(_peak_db "$OUT")"
if ! _has_audio_stream "$OUT" || [[ -z "$NEWPEAK" ]] \
   || ! awk -v p="$NEWPEAK" -v t="$SILENCE_DB" 'BEGIN{exit !(p>t)}'; then
  echo "STATUS=silent REASON=mux-unverified PEAK_DB=${NEWPEAK:-none}"
  exit 1
fi

# Verify the picture survived untouched: same video stream count + codec.
OLD_V="$(ffprobe -v error -select_streams v -show_entries stream=codec_name -of csv=p=0 "$FILE" 2>/dev/null | head -1)"
NEW_V="$(ffprobe -v error -select_streams v -show_entries stream=codec_name -of csv=p=0 "$OUT"  2>/dev/null | head -1)"
if [[ -z "$NEW_V" || "$OLD_V" != "$NEW_V" ]]; then
  echo "STATUS=silent REASON=video-stream-changed OLD=${OLD_V:-none} NEW=${NEW_V:-none}"
  exit 1
fi

if ! mv -f "$OUT" "$FILE"; then
  echo "STATUS=silent REASON=replace-failed PEAK_DB=none"
  exit 1
fi
trap - EXIT
echo "STATUS=supplied PEAK_DB=$NEWPEAK CLIP=$(basename "$CLIP")"
exit 0
