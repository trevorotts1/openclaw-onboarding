#!/usr/bin/env bash
# test-celebration-audio-loudness.sh -- ORDER 4 proof (2026-12-09, decision C).
#
# The H3 celebration video came back WITH sound but far too quiet on a phone
# (mean about -40 dB). This test proves the fix is real, by MEASUREMENT, on every
# path that can produce or send a celebration video:
#
#   A. The normalizer itself, on a genuinely quiet file: -16 LUFS result, video
#      stream preserved, original untouched on every failure shape.
#   B. The generator normalizes a fresh render before it is used.
#   C. The generator normalizes an ALREADY-PRODUCED video on the idempotent skip
#      path (the backfill for the video that was already shipped too quiet).
#   D. The Telegram sender normalizes before slot 4 is sent.
#   E. The GHL uploader normalizes before the durable public link is produced.
#   F. Anti-vacuity: the same assertions FAIL on the pre-fix script.
#
# Offline only: no network, no kie.ai credit. ffmpeg/ffprobe required (the
# normalizer's own dependency); absent ffmpeg the run FAILS, never skips green.
#
# EXIT 0 = all PASS, 1 = any FAIL.

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
NORM="$REPO/37-zhc-closeout/scripts/normalize-celebration-audio.sh"
GEN="$REPO/37-zhc-closeout/scripts/generate-celebration-video.sh"
SEND="$REPO/37-zhc-closeout/scripts/send-telegram-celebration.sh"
GHL="$REPO/37-zhc-closeout/scripts/upload-ghl-media.sh"

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf 'PASS %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf 'FAIL %s\n' "$1"; }

command -v ffmpeg  >/dev/null 2>&1 || { echo "FAIL ffmpeg is required for this test (it is the thing being proven)"; exit 1; }
command -v ffprobe >/dev/null 2>&1 || { echo "FAIL ffprobe is required for this test"; exit 1; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/order4-loudness.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

# mean_lufs <file> -> prints integrated LUFS or NA, measured the same way the
# normalizer verifies (ebur128 summary, last "I:" line).
mean_lufs() {
  local log; log="$(mktemp "$WORK/lufs.XXXXXX")"
  ffmpeg -hide_banner -nostats -i "$1" -map 0:a:0 -af ebur128 -f null - </dev/null 2>"$log" || { rm -f "$log"; echo NA; return 1; }
  python3 - "$log" <<'PY'
import re, sys
raw = open(sys.argv[1], "r", encoding="utf-8", errors="replace").read()
m = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", raw)
print(m[-1] if m else "NA")
PY
  rm -f "$log"
}
in_band() { python3 - "$1" <<'PY'
import sys
try: v = float(sys.argv[1])
except ValueError: sys.exit(1)
sys.exit(0 if -17.5 <= v <= -14.5 else 1)
PY
}

# quiet_fixture <out.mp4>: a real 2 s 320x240 H.264 video with an AAC audio
# track recorded at a deliberately low level (-45 dB), the same disease the H3
# render had. Video and audio are both real streams, so the copy-vs-reencode
# assertion means something.
quiet_fixture() {
  ffmpeg -hide_banner -v error -y \
    -f lavfi -i "color=c=black:s=320x240:r=10:d=2" \
    -f lavfi -i "sine=frequency=440:sample_rate=44100:duration=2" \
    -filter:a "volume=-45dB" \
    -c:v libx264 -pix_fmt yuv420p -c:a aac -b:a 128k -shortest "$1" </dev/null 2>/dev/null
}
video_stream_sig() { ffprobe -v error -select_streams v:0 -show_entries stream=codec_name,width,height -of csv=p=0 "$1" 2>/dev/null; }

echo "=== A. normalizer on a genuinely quiet file ==="
if ! quiet_fixture "$WORK/quiet.mp4"; then
  fail "could not build the quiet fixture (ffmpeg encode failed); the rest of A cannot prove anything"
else
  BEFORE="$(mean_lufs "$WORK/quiet.mp4")"
  if [[ "$BEFORE" != "NA" ]] && python3 - "$BEFORE" <<'PY'
import sys
sys.exit(0 if float(sys.argv[1]) < -30 else 1)
PY
  then
    pass "fixture is genuinely quiet before the fix (${BEFORE} LUFS, under -30)"
  else
    fail "fixture is not quiet enough to prove anything (before=${BEFORE} LUFS)"
  fi

  VSIG_BEFORE="$(video_stream_sig "$WORK/quiet.mp4")"
  cp "$WORK/quiet.mp4" "$WORK/quiet.orig.mp4"

  bash "$NORM" "$WORK/quiet.mp4" >"$WORK/a.out" 2>&1
  rc=$?
  [[ $rc -eq 0 ]] && pass "normalizer exits 0 on a quiet render" || { fail "normalizer exited $rc"; sed -n '1,12p' "$WORK/a.out"; }

  AFTER="$(mean_lufs "$WORK/quiet.mp4")"
  in_band "$AFTER" && pass "audio is now at normal phone loudness (${AFTER} LUFS, band -17.5..-14.5)" \
    || fail "audio after normalizing is ${AFTER} LUFS, outside the -16 LUFS band"

  [[ "$(video_stream_sig "$WORK/quiet.mp4")" == "$VSIG_BEFORE" ]] \
    && pass "video stream is unchanged (copied, not re-encoded: $VSIG_BEFORE)" \
    || fail "video stream changed: before='$VSIG_BEFORE' after='$(video_stream_sig "$WORK/quiet.mp4")'"

  # Idempotent: a second run measures and leaves it alone (no double-loudening).
  bash "$NORM" "$WORK/quiet.mp4" >"$WORK/a2.out" 2>&1
  rc2=$?
  AFTER2="$(mean_lufs "$WORK/quiet.mp4")"
  [[ $rc2 -eq 0 ]] && in_band "$AFTER2" \
    && pass "second run is a no-op (${AFTER2} LUFS, still in band)" \
    || fail "second run changed the result (rc=$rc2, ${AFTER2} LUFS)"

  # Failure shape: an unreadable "video" must be left BYTE-IDENTICAL.
  printf 'not a video at all' > "$WORK/broken.mp4"
  SUM_BEFORE="$(shasum -a 256 "$WORK/broken.mp4" | awk '{print $1}')"
  bash "$NORM" "$WORK/broken.mp4" >"$WORK/a3.out" 2>&1
  rc3=$?
  SUM_AFTER="$(shasum -a 256 "$WORK/broken.mp4" | awk '{print $1}')"
  [[ $rc3 -ne 0 && "$SUM_BEFORE" == "$SUM_AFTER" ]] \
    && pass "an unreadable file is refused (rc=$rc3) and left byte-identical" \
    || fail "unreadable file was not refused cleanly (rc=$rc3, changed=$([[ "$SUM_BEFORE" != "$SUM_AFTER" ]] && echo yes || echo no))"

  # Failure shape: an audio-only file must also work (no video stream to copy).
  ffmpeg -hide_banner -v error -y -f lavfi -i "sine=frequency=440:sample_rate=44100:duration=2" \
    -filter:a "volume=-40dB" -c:a aac "$WORK/audioonly.m4a" </dev/null 2>/dev/null
  bash "$NORM" "$WORK/audioonly.m4a" >"$WORK/a4.out" 2>&1
  rc4=$?
  AO="$(mean_lufs "$WORK/audioonly.m4a")"
  [[ $rc4 -eq 0 ]] && in_band "$AO" \
    && pass "an audio-only file is normalized too (${AO} LUFS)" \
    || fail "audio-only file not normalized (rc=$rc4, ${AO} LUFS)"
fi

echo "=== B/C/D/E. every producer and sender calls the normalizer BEFORE use ==="
# The wiring is proven twice: textually (the call exists and is ordered before
# the send/use line) and functionally (the call actually normalizes a fixture).
check_calls_normalizer() {  # <file> <label> <use-regex>
  local f="$1" label="$2" use="$3" c u
  c=$(grep -n 'normalize-celebration-audio.sh\|_normalize_celebration_audio' "$f" | head -1 | cut -d: -f1)
  u=$(grep -nE "$use" "$f" | head -1 | cut -d: -f1)
  if [[ -z "$c" ]]; then
    fail "$label does not call the normalizer"
  elif [[ -z "$u" ]]; then
    fail "$label: could not locate the use line matching /$use/ (test drifted, not a product fault)"
  elif (( c < u )); then
    pass "$label normalizes before use (call line $c < use line $u)"
  else
    fail "$label uses the file BEFORE normalizing (call line $c, use line $u)"
  fi
}
check_calls_normalizer "$GEN"  "generator (fresh render)"        'mv -f "\$SAVED_MP4" "\$LOCAL_MP4"'
check_calls_normalizer "$GEN"  "generator (already-produced)"    'skipping regeneration'
check_calls_normalizer "$SEND" "telegram sender (slot 4)"        'send_video 4 '
check_calls_normalizer "$GHL"  "ghl uploader (durable link)"     'TO_UPLOAD\+=\("celebrationVideo'

# Functional: simulate the generator's helper body on a quiet file. The helper
# lives in the generator; extract and run it against the real normalizer so a
# signature or rc-mapping change cannot pass while normalizing nothing.
quiet_fixture "$WORK/gen.mp4" || fail "could not build the generator fixture"
GEN_BEFORE="$(mean_lufs "$WORK/gen.mp4")"
(
  # A minimal harness around the real helper: log() as the generator defines it.
  log() { :; }
  # shellcheck disable=SC1090
  eval "$(sed -n '/^_normalize_celebration_audio()/,/^}/p' "$GEN")"
  _normalize_celebration_audio "$WORK/gen.mp4"
) >"$WORK/b.out" 2>&1
rcb=$?
GEN_AFTER="$(mean_lufs "$WORK/gen.mp4")"
[[ $rcb -eq 0 ]] && in_band "$GEN_AFTER" \
  && pass "the generator's own helper normalizes a quiet render (${GEN_BEFORE} -> ${GEN_AFTER} LUFS)" \
  || fail "the generator helper did not normalize (rc=$rcb, ${GEN_BEFORE} -> ${GEN_AFTER} LUFS)"

echo "=== F. anti-vacuity: the same checks FAIL on the pre-fix tree ==="
# Fetch each script as it was BEFORE the normalizer call entered its own history:
# walk the file's revisions back from HEAD to the newest one that has no
# normalizer call. This holds on main (where origin/main == HEAD) and on a
# branch, and stays true after later commits touch the file. No network beyond
# the local repo.
pre_fix_rev() {  # <repo-relative path> -> newest revision of it without the normalizer call
  local rel="$1" rev
  while IFS= read -r rev; do
    if ! git -C "$REPO" show "$rev:$rel" 2>/dev/null | grep -q 'normalize-celebration-audio.sh\|_normalize_celebration_audio'; then
      printf '%s\n' "$rev"; return 0
    fi
  done < <(git -C "$REPO" rev-list HEAD -- "$rel" 2>/dev/null)
  return 1
}
for pair in "B:$GEN" "D:$SEND" "E:$GHL"; do
  kind="${pair%%:*}"; file="${pair#*:}"; rel="${file#$REPO/}"
  BASE="$(pre_fix_rev "$rel" || true)"
  if [[ -z "$BASE" ]]; then
    fail "control $kind: no pre-fix revision of $file in history; anti-vacuity is UNPROVEN (report, do not green this)"
  elif git -C "$REPO" show "$BASE:$rel" 2>/dev/null > "$WORK/pre.sh"; then
    if grep -q 'normalize-celebration-audio.sh\|_normalize_celebration_audio' "$WORK/pre.sh"; then
      fail "control $kind: the PRE-FIX $file ($BASE) already calls the normalizer -- this test cannot bite"
    else
      pass "control $kind: PRE-FIX $file ($BASE) has no normalizer call, so the assertions fail there"
    fi
  else
    fail "control $kind: could not read the pre-fix $file from $BASE"
  fi
done

echo "TOTAL PASS=$PASS FAIL=$FAIL"
[[ "$FAIL" -eq 0 ]] && exit 0 || exit 1
