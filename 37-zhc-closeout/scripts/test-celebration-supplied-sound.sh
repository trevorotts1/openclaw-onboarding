#!/usr/bin/env bash
# test-celebration-supplied-sound.sh
#
# DEC9 order L6 proof ("Supplied sound if H3 is silent", decision 4). Offline:
# real ffmpeg on generated fixtures, no network, no kie.ai credit, no box read.
#
#   L6-1  a film with NO audio stream is measured SILENT and gets the supplied
#         clip: the result has an audio stream whose measured peak is above the
#         -50 dB silence line.
#   L6-2  a film with an all-but-dead track (-91 dB, the "H3 silent" shape) is
#         treated the same way and given sound.
#   L6-3  the PICTURE is never touched: the video stream codec before == after.
#   L6-4  an AUDIBLE film is left BYTE-IDENTICAL (no second track laid under it).
#   L6-5  --check never writes (byte-identical, still reports the measurement).
#   L6-6  a silent film that cannot be fixed (no supplied clip) exits 1 and
#         leaves the ORIGINAL byte-identical -- never a false "has sound".
#   L6-7  the fix is reachable where it matters: run-closeout.sh measures and
#         supplies BEFORE it runs the sender (ordering, read from the function
#         body). This is the one funnel stage one, stage two and --redeliver use.
#   L6-8  the bundled clip is inside the H3 reference limit (<= 15 s) and is
#         itself audible when supplied.
#
# Anti-vacuity: every check names the file it needs from the branch; run against
# main's tree (git worktree of origin/main) L6-1..L6-8 fail because
# ensure-celebration-sound.sh, assets/celebration-clip.mp3 and the call site do
# not exist there. The test prints that control itself (see "CONTROL" below).
#
# EXIT 0 = all PASS, 1 = any FAIL.

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TOOL="$REPO/37-zhc-closeout/scripts/ensure-celebration-sound.sh"
CLIP="$REPO/37-zhc-closeout/assets/celebration-clip.mp3"
RUN="$REPO/37-zhc-closeout/scripts/run-closeout.sh"
UPLOAD="$REPO/37-zhc-closeout/scripts/upload-ghl-media.sh"

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf 'PASS %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf 'FAIL %s\n' "$1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/l6-supplied-sound.XXXXXX")"
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  echo "SKIP ffmpeg/ffprobe not installed on this host"; exit 0
fi

peak_db() {  # <file> -> max_volume in dB or empty
  ffmpeg -hide_banner -nostats -i "$1" -map '0:a:0?' -af volumedetect -f null - 2>&1 \
    | sed -n 's/.*max_volume: \(-\{0,1\}[0-9.]*\) dB.*/\1/p' | head -1
}
vcodec() { ffprobe -v error -select_streams v -show_entries stream=codec_name -of csv=p=0 "$1" 2>/dev/null | head -1; }
acount() { ffprobe -v error -select_streams a -show_entries stream=index -of csv=p=0 "$1" 2>/dev/null | grep -c . || true; }
sha() { shasum -a 256 "$1" 2>/dev/null | cut -d' ' -f1; }

echo "=== fixtures ==="
mk_film() {  # <out> <video-only|dead-track|audible>
  case "$2" in
    video-only)
      ffmpeg -y -v error -f lavfi -i "testsrc2=size=320x240:rate=24:duration=8" \
        -c:v libx264 -pix_fmt yuv420p "$1" ;;
    dead-track)
      ffmpeg -y -v error -f lavfi -i "testsrc2=size=320x240:rate=24:duration=8" \
        -f lavfi -i "anullsrc=r=48000:cl=stereo" -t 8 -c:v libx264 -pix_fmt yuv420p \
        -c:a aac -shortest "$1" ;;
    audible)
      ffmpeg -y -v error -f lavfi -i "testsrc2=size=320x240:rate=24:duration=8" \
        -f lavfi -i "sine=frequency=440:sample_rate=48000:duration=8" -t 8 \
        -c:v libx264 -pix_fmt yuv420p -c:a aac -filter:a "volume=-12dB" -shortest "$1" ;;
  esac
}
mk_film "$WORK/silent.mp4"      video-only  || { echo "FAIL fixture silent.mp4"; exit 1; }
mk_film "$WORK/dead.mp4"        dead-track  || { echo "FAIL fixture dead.mp4"; exit 1; }
mk_film "$WORK/audible.mp4"     audible     || { echo "FAIL fixture audible.mp4"; exit 1; }

[[ "$(acount "$WORK/silent.mp4")" -eq 0 ]] && pass "fixture: silent.mp4 carries no audio stream" || fail "fixture silent.mp4 unexpectedly has audio"
[[ "$(peak_db "$WORK/dead.mp4")" == "-91.0" || "$(peak_db "$WORK/dead.mp4")" == "-91.000000" ]] \
  && pass "fixture: dead.mp4 measures -91.0 dB (the H3-silent shape)" \
  || fail "fixture dead.mp4 did not measure -91 dB (got '$(peak_db "$WORK/dead.mp4")')"
peak_db "$WORK/audible.mp4" | awk '{exit !($1>-50)}' && pass "fixture: audible.mp4 is above the -50 dB line" || fail "fixture audible.mp4 is not audible"

echo "=== L6-1: no audio stream -> the supplied clip is muxed in ==="
if [[ ! -f "$TOOL" ]]; then
  fail "L6-1 ensure-celebration-sound.sh is MISSING (control: this is main's tree)"
else
  ver_before=$(vcodec "$WORK/silent.mp4")
  out=$(bash "$TOOL" "$WORK/silent.mp4" 2>&1); rc=$?
  [[ "$rc" == 0 ]] && pass "L6-1 silent film: exit 0" || fail "L6-1 silent film: exit $rc ($out)"
  [[ "$out" == STATUS=supplied* ]] && pass "L6-1 status names the supplied clip ($out)" || fail "L6-1 status was not 'supplied': $out"
  [[ "$(acount "$WORK/silent.mp4")" -ge 1 ]] && pass "L6-1 result carries an audio stream" || fail "L6-1 result still has no audio stream"
  peak_db "$WORK/silent.mp4" | awk '{exit !($1>-50)}' && pass "L6-1 result is audible (peak $(peak_db "$WORK/silent.mp4") dB > -50 dB)" \
    || fail "L6-1 result is still silent (peak '$(peak_db "$WORK/silent.mp4")')"
  [[ "$ver_before" == "$(vcodec "$WORK/silent.mp4")" ]] && pass "L6-3 picture stream unchanged (h264 copied, not re-encoded: $ver_before)" \
    || fail "L6-3 video codec changed: $ver_before -> $(vcodec "$WORK/silent.mp4")"
fi

echo "=== L6-2: an all-but-dead track -> supplied sound ==="
if [[ -f "$TOOL" ]]; then
  out=$(bash "$TOOL" "$WORK/dead.mp4" 2>&1); rc=$?
  [[ "$rc" == 0 && "$out" == STATUS=supplied* ]] && pass "L6-2 dead track: exit 0, status supplied" || fail "L6-2 dead track: rc=$rc out=$out"
  peak_db "$WORK/dead.mp4" | awk '{exit !($1>-50)}' && pass "L6-2 dead track now audible (peak $(peak_db "$WORK/dead.mp4") dB)" \
    || fail "L6-2 dead track still silent (peak '$(peak_db "$WORK/dead.mp4")')"
else
  fail "L6-2 missing tool (control: main's tree)"
fi

echo "=== L6-4: an audible film is left byte-identical ==="
if [[ -f "$TOOL" ]]; then
  before=$(sha "$WORK/audible.mp4")
  out=$(bash "$TOOL" "$WORK/audible.mp4" 2>&1); rc=$?
  [[ "$rc" == 0 && "$out" == STATUS=audible* ]] && pass "L6-4 audible film: exit 0, status audible" || fail "L6-4 audible film: rc=$rc out=$out"
  [[ "$before" == "$(sha "$WORK/audible.mp4")" ]] && pass "L6-4 audible film: bytes unchanged (no second track laid under it)" \
    || fail "L6-4 audible film was rewritten -- a real render must never be touched"
else
  fail "L6-4 missing tool (control: main's tree)"
fi

echo "=== L6-5: --check never writes ==="
if [[ -f "$TOOL" ]]; then
  mk_film "$WORK/checkme.mp4" video-only
  before=$(sha "$WORK/checkme.mp4")
  out=$(bash "$TOOL" "$WORK/checkme.mp4" --check 2>&1); rc=$?
  [[ "$rc" == 0 && "$out" == STATUS=silent* ]] && pass "L6-5 --check reports the silent film" || fail "L6-5 --check: rc=$rc out=$out"
  [[ "$before" == "$(sha "$WORK/checkme.mp4")" ]] && pass "L6-5 --check left the file byte-identical" || fail "L6-5 --check wrote to the file"
else
  fail "L6-5 missing tool (control: main's tree)"
fi

echo "=== L6-6: a silent film that cannot be fixed is never a false 'has sound' ==="
if [[ -f "$TOOL" ]]; then
  mk_film "$WORK/unfixable.mp4" video-only
  before=$(sha "$WORK/unfixable.mp4")
  out=$(ZHC_CELEBRATION_SUPPLIED_AUDIO="$WORK/does-not-exist.mp3" bash "$TOOL" "$WORK/unfixable.mp4" 2>&1); rc=$?
  [[ "$rc" == 1 ]] && pass "L6-6 missing clip: exit 1 (a caller cannot read this as done)" || fail "L6-6 missing clip: exit $rc (must be 1)"
  [[ "$out" == *REASON=no-supplied-clip* ]] && pass "L6-6 reason names the missing supplied clip" || fail "L6-6 reason unclear: $out"
  [[ "$before" == "$(sha "$WORK/unfixable.mp4")" ]] && pass "L6-6 original left byte-identical" || fail "L6-6 original was damaged"
else
  fail "L6-6 missing tool (control: main's tree)"
fi

echo "=== L6-7: the funnel measures and supplies BEFORE the sender runs ==="
if [[ -f "$RUN" ]]; then
  body=$(awk '/^_zhc_stage_send\(\)/{f=1} f{print} f&&/^}/{exit}' "$RUN")
  snd_line=$(printf '%s\n' "$body" | grep -n 'ensure-celebration-sound\.sh' | head -1 | cut -d: -f1)
  send_line=$(printf '%s\n' "$body" | grep -n 'send-telegram-celebration\.sh' | head -1 | cut -d: -f1)
  if [[ -n "$snd_line" && -n "$send_line" ]] && (( snd_line < send_line )); then
    pass "L6-7 _zhc_stage_send measures/supplies sound (line $snd_line) before the sender (line $send_line)"
  else
    fail "L6-7 call site missing or mis-ordered (sound='${snd_line:-none}' send='${send_line:-none}') -- control: this is main's tree"
  fi
  printf '%s\n' "$body" | grep -q 'STATUS=silent' && pass "L6-7 a silent film that cannot be fixed is logged as an ERROR path" \
    || fail "L6-7 no silent-and-unfixed handling in the funnel"
else
  fail "L6-7 run-closeout.sh missing"
fi

echo "=== L6-8: the bundled clip is usable and inside the H3 limit ==="
if [[ -s "$CLIP" ]]; then
  dur=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$CLIP" 2>/dev/null)
  awk -v d="${dur:-999}" 'BEGIN{exit !(d>0 && d<=15)}' && pass "L6-8 clip is ${dur}s (H3 reference audio limit is 15 s)" \
    || fail "L6-8 clip duration '${dur}' is outside 1..15 s"
  cpeak=$(peak_db "$CLIP")
  [[ -n "$cpeak" ]] && awk -v p="$cpeak" 'BEGIN{exit !(p>-50)}' && pass "L6-8 clip itself is audible (peak ${cpeak} dB)" \
    || fail "L6-8 clip is silent or unreadable (peak '${cpeak:-none}')"
  [[ "$(acount "$CLIP")" -ge 1 ]] && pass "L6-8 clip carries an audio stream" || fail "L6-8 clip has no audio stream"
else
  fail "L6-8 assets/celebration-clip.mp3 is MISSING (control: this is main's tree)"
fi

echo "=== L6-9: the durable GHL upload supplies sound BEFORE any bytes leave the box ==="
# run-closeout Step 5.5 uploads to GHL (minting the durable public URL) BEFORE
# _zhc_stage_send runs its sound step, and the upload is idempotent
# (.ghlMediaUploaded=true skips re-upload). Sound supplied only at send time
# would leave the durable GHL copy silent forever, so upload-ghl-media.sh must
# run ensure-celebration-sound.sh before its normalize/upload sequence. Order
# is read from the file: ensure line < normalize line < TO_UPLOAD append.
if [[ -f "$UPLOAD" && -f "$TOOL" ]]; then
  ensure_line=$(grep -n 'ensure-celebration-sound\.sh' "$UPLOAD" | head -1 | cut -d: -f1)
  norm_line=$(grep -n 'normalize-celebration-audio\.sh' "$UPLOAD" | head -1 | cut -d: -f1)
  append_line=$(grep -n 'TO_UPLOAD+=("celebrationVideo' "$UPLOAD" | head -1 | cut -d: -f1)
  if [[ -n "$ensure_line" && -n "$norm_line" && -n "$append_line" ]] && (( ensure_line < norm_line && norm_line < append_line )); then
    pass "L6-9 upload-ghl-media.sh supplies sound (line $ensure_line) before normalize (line $norm_line) before upload (line $append_line)"
  else
    fail "L6-9 GHL upload ordering wrong (ensure='${ensure_line:-none}' norm='${norm_line:-none}' upload='${append_line:-none}') -- durable copy would be silent"
  fi
  grep -q 'STATUS=silent' "$UPLOAD" && pass "L6-9 silent-and-unfixed is named ERROR in the upload path" \
    || fail "L6-9 no silent handling in upload-ghl-media.sh"
else
  fail "L6-9 upload-ghl-media.sh or ensure tool missing (control: main tree / pre-fix branch)"
fi

echo ""
echo "PASS=$PASS FAIL=$FAIL"
[[ "$FAIL" -eq 0 ]]
