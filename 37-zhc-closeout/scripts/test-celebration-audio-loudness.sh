#!/usr/bin/env bash
# test-celebration-audio-loudness.sh -- ORDER 4 (C): celebration videos are sent at
# normal phone loudness (~-16 LUFS), never the ~-40 dB mean the H3 render came back with.
#
# Offline: real ffmpeg builds real signals, no network, no credits.
# T1  a quiet video (~-40 LUFS) is lifted into the -16 band; picture stream is copied
# T2  an already-in-band video is left byte-for-byte untouched (idempotent)
# T3  a silent track is reported AUDIO_SILENT and left untouched
# T4  a video with no audio stream is reported AUDIO_NO_TRACK
# T5  --check exits 3 out of band, 0 in band, and writes nothing
# T6  the failure path keeps the original: a non-media file is never half-rewritten
# T7  wiring: generate-celebration-video.sh, send-telegram-celebration.sh and
#     upload-ghl-media.sh each call the normalizer on the celebration MP4
#
# EXIT 0 = all PASS, 1 = any FAIL.

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TARGET="$REPO/37-zhc-closeout/scripts/normalize-celebration-audio.sh"

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf 'PASS %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf 'FAIL %s\n' "$1"; }

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  echo "FAIL ffmpeg/ffprobe not installed -- this suite measures real signals"; exit 1
fi
[[ -f "$TARGET" ]] || { echo "FAIL normalizer missing: $TARGET"; exit 1; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/zhc-loudness.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

# file_sha <file> -- portable digest (ubuntu CI has sha256sum, macOS has shasum).
file_sha() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'
  else shasum -a 256 "$1" | awk '{print $1}'; fi
}

# lufs_of <file> -- integrated loudness via ebur128 (independent of the tool's own meter).
lufs_of() {
  ffmpeg -hide_banner -nostats -i "$1" -af ebur128 -f null - </dev/null 2>"$WORK/eb.log"
  grep -oE 'I:[[:space:]]*-?[0-9.]+ LUFS' "$WORK/eb.log" | tail -1 | grep -oE '\-?[0-9.]+'
}
in_band() { awk -v v="$1" 'BEGIN{exit !(v+0>= -17.5 && v+0<= -14.5)}'; }

# video_stream_sha <file> -- digest of the packetized video stream only. Proves the
# picture was copied, not re-encoded, without depending on the md5 muxer.
video_stream_sha() {
  ffmpeg -hide_banner -loglevel error -i "$1" -map 0:v -c copy -f streamhash -hash sha256 - </dev/null 2>/dev/null | awk -F, '{print $NF}' | tr -d ' '
}

# ENC: libx264 when the ffmpeg build has it (macOS/CI runners), else the built-in
# mpeg4 encoder. Either way the fixture is a real H.264/MPEG-4 MP4 the tool can read.
if ffmpeg -hide_banner -encoders 2>/dev/null | grep -q libx264; then VENC=libx264; else VENC=mpeg4; fi

# build_quiet <out> [gain] -- 8 s of a 440 Hz tone at the SAME level a -40 dB render had.
build_video() {  # <out> <audio_filter_or_none> <map_audio: yes|no>
  local out="$1" filt="$2" want_audio="$3"
  if [[ "$want_audio" == "no" ]]; then
    ffmpeg -hide_banner -loglevel error -y -f lavfi -i "color=c=black:s=64x64:d=8:r=10" \
      -c:v "$VENC" -pix_fmt yuv420p "$out" </dev/null
    return
  fi
  ffmpeg -hide_banner -loglevel error -y -f lavfi -i "color=c=black:s=64x64:d=8:r=10" \
    -f lavfi -i "sine=frequency=440:duration=8:sample_rate=48000" \
    -af "$filt" -c:v "$VENC" -pix_fmt yuv420p -c:a aac -b:a 128k -shortest "$out" </dev/null
}

# T1 -- a video whose mean loudness is near -40 LUFS is lifted into band.
QUIET="$WORK/quiet.mp4"
build_video "$QUIET" "volume=-34dB" yes
q_before="$(lufs_of "$QUIET")"
if [[ -n "$q_before" ]] && awk -v v="$q_before" 'BEGIN{exit !(v+0 < -30)}'; then
  pass "T1 fixture really is quiet (${q_before} LUFS before)"
else
  fail "T1 fixture is not quiet (measured '${q_before:-unmeasured}') -- the test would prove nothing"
fi
v_hash_before=$(video_stream_sha "$QUIET")
out=$(bash "$TARGET" "$QUIET" 2>&1); rc=$?
q_after="$(lufs_of "$QUIET")"
[[ "$rc" -eq 0 ]] && pass "T1 normalizer exits 0 on a quiet video" || fail "T1 normalizer exited $rc: $out"
printf '%s' "$out" | grep -q '^AUDIO_NORMALIZED' && pass "T1 prints AUDIO_NORMALIZED with before -> after" \
  || fail "T1 did not print AUDIO_NORMALIZED: $out"
if in_band "$q_after"; then pass "T1 after is ${q_after} LUFS (inside -17.5..-14.5)"
else fail "T1 after is '${q_after:-unmeasured}' LUFS, outside the band"; fi
v_hash_after=$(video_stream_sha "$QUIET")
[[ -n "$v_hash_before" && "$v_hash_before" == "$v_hash_after" ]] \
  && pass "T1 picture stream is copied, not re-encoded (same video stream hash)" \
  || fail "T1 picture stream changed ('$v_hash_before' vs '$v_hash_after')"
dur=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$QUIET" 2>/dev/null)
awk -v d="$dur" 'BEGIN{exit !(d+0 >= 7.5 && d+0 <= 8.5)}' \
  && pass "T1 duration preserved (${dur}s)" || fail "T1 duration changed: ${dur}s"

# T2 -- idempotent: second run leaves the now-normal file byte-for-byte alone.
sum_before=$(file_sha "$QUIET")
out=$(bash "$TARGET" "$QUIET" 2>&1); rc=$?
sum_after=$(file_sha "$QUIET")
[[ "$rc" -eq 0 && "$sum_before" == "$sum_after" ]] \
  && pass "T2 in-band file untouched by a second run (AUDIO_LOUDNESS_OK)" \
  || fail "T2 second run rewrote or failed (rc=$rc, same=$([[ "$sum_before" == "$sum_after" ]] && echo yes || echo no)): $out"
printf '%s' "$out" | grep -q '^AUDIO_LOUDNESS_OK' && pass "T2 prints AUDIO_LOUDNESS_OK when already in band" \
  || fail "T2 did not print AUDIO_LOUDNESS_OK: $out"

# T3 -- digital silence: reported, untouched (loudnorm would divide by nothing).
SIL="$WORK/silent.mp4"
ffmpeg -hide_banner -loglevel error -y -f lavfi -i "color=c=black:s=64x64:d=4:r=10" \
  -f lavfi -i "anullsrc=r=48000:cl=mono" -c:v "$VENC" -pix_fmt yuv420p \
  -c:a aac -b:a 96k -shortest "$SIL" </dev/null
sil_sum=$(file_sha "$SIL")
out=$(bash "$TARGET" "$SIL" 2>&1); rc=$?
sil_sum2=$(file_sha "$SIL")
[[ "$rc" -eq 0 ]] && printf '%s' "$out" | grep -q '^AUDIO_SILENT' \
  && pass "T3 silent track reported AUDIO_SILENT, exit 0" || fail "T3 silent track: rc=$rc out=$out"
[[ "$sil_sum" == "$sil_sum2" ]] && pass "T3 silent file left byte-for-byte untouched" \
  || fail "T3 silent file was rewritten"

# T4 -- no audio stream at all.
NOA="$WORK/noaudio.mp4"
build_video "$NOA" "" no
out=$(bash "$TARGET" "$NOA" 2>&1); rc=$?
[[ "$rc" -eq 0 ]] && printf '%s' "$out" | grep -q '^AUDIO_NO_TRACK' \
  && pass "T4 video without audio reported AUDIO_NO_TRACK" || fail "T4 no-audio: rc=$rc out=$out"

# T5 -- --check mode: never writes; exit 3 out of band, 0 in band.
Q2="$WORK/quiet2.mp4"; build_video "$Q2" "volume=-34dB" yes
q2_sum=$(file_sha "$Q2")
out=$(bash "$TARGET" --check "$Q2" 2>&1); rc=$?
q2_sum2=$(file_sha "$Q2")
[[ "$rc" -eq 3 ]] && pass "T5 --check exits 3 on an out-of-band video" || fail "T5 --check out-of-band exit $rc: $out"
[[ "$q2_sum" == "$q2_sum2" ]] && pass "T5 --check wrote nothing" || fail "T5 --check rewrote the file"
out=$(bash "$TARGET" --check "$QUIET" 2>&1); rc=$?
[[ "$rc" -eq 0 ]] && pass "T5 --check exits 0 on an in-band video" || fail "T5 --check in-band exit $rc: $out"

# T6 -- the failure path keeps the original: a non-media file is never replaced.
JUNK="$WORK/junk.mp4"; printf 'not a video at all' > "$JUNK"
junk_sum=$(file_sha "$JUNK")
out=$(bash "$TARGET" "$JUNK" 2>&1); rc=$?
junk_sum2=$(file_sha "$JUNK")
[[ "$junk_sum" == "$junk_sum2" ]] && pass "T6 unreadable input kept byte-for-byte" \
  || fail "T6 unreadable input was modified"
printf '%s' "$out" | grep -q '^AUDIO_' && pass "T6 failure is reported with an AUDIO_ word" \
  || fail "T6 failure printed no AUDIO_ word: $out"

# T7 -- every send path calls the normalizer on the celebration MP4.
gen="$REPO/37-zhc-closeout/scripts/generate-celebration-video.sh"
snd="$REPO/37-zhc-closeout/scripts/send-telegram-celebration.sh"
ghl="$REPO/37-zhc-closeout/scripts/upload-ghl-media.sh"
grep -q 'normalize-celebration-audio.sh' "$gen" \
  && pass "T7 generate-celebration-video.sh normalizes before anything is sent" \
  || fail "T7 generate-celebration-video.sh does not call the normalizer"
grep -q 'normalize-celebration-audio.sh' "$snd" \
  && pass "T7 send-telegram-celebration.sh normalizes at slot 4 (covers --redeliver)" \
  || fail "T7 send-telegram-celebration.sh does not call the normalizer"
grep -q 'normalize-celebration-audio.sh' "$ghl" \
  && pass "T7 upload-ghl-media.sh normalizes the durable GHL copy" \
  || fail "T7 upload-ghl-media.sh does not call the normalizer"

echo
echo "PASS=$PASS FAIL=$FAIL"
[[ "$FAIL" -eq 0 ]] && { echo "ALL TESTS PASSED"; exit 0; } || { echo "SOME TESTS FAILED"; exit 1; }
