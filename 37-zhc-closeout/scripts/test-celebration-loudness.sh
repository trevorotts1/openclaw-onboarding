#!/usr/bin/env bash
# test-celebration-loudness.sh
#
# DEC9 order 4 proof (offline, no credits, no network): every celebration video is
# normalized to normal phone loudness (EBU R128, -16 LUFS) before it is sent.
#
#   L1  a -40 dBFS video is lifted into the -18..-14 LUFS band
#   L2  the video stream is untouched (stream copy: identical video-stream md5)
#   L3  idempotence: a second call reports in-band and rewrites no bytes
#   L4  a video with a silent track is not amplified into hiss
#   L5  a video with no audio stream is left alone
#   L6  the three send/upload entry points all source the shared loudness lib
#
# EXIT 0 = all PASS, 1 = any FAIL.
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
LIB="$REPO/37-zhc-closeout/scripts/lib-celebration-loudness.sh"

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf 'PASS %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf 'FAIL %s\n' "$1"; }

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  # CI sets ZHC_LOUDNESS_TEST_REQUIRE_FFMPEG=1: a skip there would be a false
  # green (nothing proven), so it is a hard red instead.
  if [[ "${ZHC_LOUDNESS_TEST_REQUIRE_FFMPEG:-0}" == "1" ]]; then
    echo "FAIL: ffmpeg/ffprobe missing and ZHC_LOUDNESS_TEST_REQUIRE_FFMPEG=1 (cannot prove normalization)"
    exit 1
  fi
  echo "SKIP: ffmpeg/ffprobe not installed (cannot build or measure fixtures)"
  exit 0
fi
[[ -f "$LIB" ]] || { echo "FAIL: $LIB missing"; exit 1; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/zhc-loudness.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

# shellcheck source=/dev/null
source "$LIB"

_md5() { md5 -q "$1" 2>/dev/null || md5sum "$1" | awk '{print $1}'; }
_vmd5() { ffmpeg -v error -i "$1" -map 0:v:0 -c copy -f md5 - 2>/dev/null; }
_lufs() { ffmpeg -hide_banner -nostats -i "$1" -map 0:a:0 -vn \
  -af loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json -f null - 2>&1 \
  | sed -n '/^{/,/^}/p' | jq -r '.input_i // empty' 2>/dev/null; }

# Quiet fixture: 3s testsrc picture + a 0.01-amplitude sine (about -40 dBFS).
QUIET="$WORK/quiet.mp4"
ffmpeg -v error -y \
  -f lavfi -i "testsrc=size=320x240:rate=24:duration=3" \
  -f lavfi -i "sine=frequency=440:duration=3" \
  -filter:a "volume=0.02" \
  -c:v mpeg4 -pix_fmt yuv420p -c:a aac -b:a 128k -shortest "$QUIET" >/dev/null 2>&1 \
  || { echo "FAIL: could not build the quiet fixture"; exit 1; }

BEFORE_LEVEL="$(_lufs "$QUIET")"
BEFORE_VMD5="$(_vmd5 "$QUIET")"

# ---- L1 + L2: normalization lifts loudness, video bytes preserved -----------
normalize_celebration_loudness "$QUIET"
AFTER_LEVEL="$(_lufs "$QUIET")"
AFTER_VMD5="$(_vmd5 "$QUIET")"
if [[ "$ZHC_LOUDNESS_RESULT" == "normalized" ]]; then
  pass "L1a quiet video was normalized (result=$ZHC_LOUDNESS_RESULT)"
else
  fail "L1a expected result=normalized, got '${ZHC_LOUDNESS_RESULT:-<empty>}' (before=${BEFORE_LEVEL:-?} after=${AFTER_LEVEL:-?} LUFS)"
fi
if awk -v a="$AFTER_LEVEL" 'BEGIN{exit !(a>=-18 && a<=-14)}'; then
  pass "L1b program loudness landed in the -18..-14 band (${BEFORE_LEVEL:-?} -> ${AFTER_LEVEL:-?} LUFS)"
else
  fail "L1b program loudness '${AFTER_LEVEL:-?}' LUFS is outside -18..-14 (before '${BEFORE_LEVEL:-?}')"
fi
if [[ -n "$BEFORE_VMD5" && "$BEFORE_VMD5" == "$AFTER_VMD5" ]]; then
  pass "L2 video stream bytes identical after normalization (stream copy: $AFTER_VMD5)"
else
  fail "L2 video stream changed: before=$BEFORE_VMD5 after=$AFTER_VMD5"
fi

# ---- L3: idempotence -------------------------------------------------------
SUM1="$(_md5 "$QUIET")"
normalize_celebration_loudness "$QUIET"
SUM2="$(_md5 "$QUIET")"
if [[ "$ZHC_LOUDNESS_RESULT" == "in-band" && "$SUM1" == "$SUM2" ]]; then
  pass "L3 second call is a no-op (in-band, file bytes unchanged)"
else
  fail "L3 second call: result='${ZHC_LOUDNESS_RESULT:-<empty>}' bytes_equal=$([[ "$SUM1" == "$SUM2" ]] && echo yes || echo no)"
fi

# ---- L4: a genuinely silent track is not amplified -------------------------
SILENT="$WORK/silent.mp4"
ffmpeg -v error -y \
  -f lavfi -i "testsrc=size=160x120:rate=24:duration=2" \
  -f lavfi -i "anullsrc=r=48000:cl=stereo" -t 2 \
  -c:v mpeg4 -pix_fmt yuv420p -c:a aac -shortest "$SILENT" >/dev/null 2>&1 \
  || { echo "FAIL: could not build the silent fixture"; exit 1; }
SIL_SUM1="$(_md5 "$SILENT")"
normalize_celebration_loudness "$SILENT"
SIL_SUM2="$(_md5 "$SILENT")"
if [[ "$ZHC_LOUDNESS_RESULT" == "silent" && "$SIL_SUM1" == "$SIL_SUM2" ]]; then
  pass "L4 silent track left untouched (result=silent, no amplification)"
else
  fail "L4 silent track: result='${ZHC_LOUDNESS_RESULT:-<empty>}' bytes_equal=$([[ "$SIL_SUM1" == "$SIL_SUM2" ]] && echo yes || echo no)"
fi

# ---- L5: no audio stream ----------------------------------------------------
MUTE="$WORK/noaudio.mp4"
ffmpeg -v error -y -f lavfi -i "testsrc=size=160x120:rate=24:duration=2" \
  -c:v mpeg4 -pix_fmt yuv420p "$MUTE" >/dev/null 2>&1 \
  || { echo "FAIL: could not build the no-audio fixture"; exit 1; }
MUTE_SUM1="$(_md5 "$MUTE")"
normalize_celebration_loudness "$MUTE"
MUTE_SUM2="$(_md5 "$MUTE")"
if [[ "$ZHC_LOUDNESS_RESULT" == "no-audio" && "$MUTE_SUM1" == "$MUTE_SUM2" ]]; then
  pass "L5 video with no audio stream left alone (result=no-audio)"
else
  fail "L5 no-audio video: result='${ZHC_LOUDNESS_RESULT:-<empty>}' bytes_equal=$([[ "$MUTE_SUM1" == "$MUTE_SUM2" ]] && echo yes || echo no)"
fi

# ---- L6: every send/upload path sources the loudness lib -------------------
for f in generate-celebration-video.sh send-telegram-celebration.sh upload-ghl-media.sh; do
  target="$REPO/37-zhc-closeout/scripts/$f"
  if grep -q 'lib-celebration-loudness.sh' "$target" && grep -q 'normalize_celebration_loudness' "$target"; then
    pass "L6 $f sources the loudness lib and calls normalize_celebration_loudness"
  else
    fail "L6 $f does not wire the loudness lib"
  fi
done

echo
echo "PASS=$PASS FAIL=$FAIL"
[[ "$FAIL" -eq 0 ]] || exit 1
exit 0
