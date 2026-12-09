#!/usr/bin/env bash
# test-celebration-audio-loudness.sh
#
# ORDER 4 (decision C, 2026-12-08) proof, offline: no kie.ai call, no credit,
# no network. The real H3 celebration video had sound but it was too quiet
# (mean -40.0 dB, max -27.3 dB, AAC stereo 32 kHz, 8.000 s). This pins the step
# that masters every celebration video to about -16 LUFS BEFORE it is sent.
#
# What it asserts:
#   A. an 8 s sample at about -40 LUFS normalizes to -16 +/- 1 LU and stays 8.000 s
#   B. an already-normal file is left BYTE-IDENTICAL (no second encode)
#   C. a missing ffmpeg is a clear error, never a silent pass
#   D. the audio stream survives: still ACC (AAC) stereo at the same sample rate
#   E. the two callers run the gate (generation and the send path), and the
#      failure path never silently ships: generator refuses to place, sender
#      refuses to send
#
# Fails on main (no normalizer, no call sites). Passes on the branch.
#
# EXIT 0 = all PASS, 1 = any FAIL.

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NORM="$REPO/37-zhc-closeout/scripts/normalize-celebration-audio.sh"
GEN="$REPO/37-zhc-closeout/scripts/generate-celebration-video.sh"
SEND="$REPO/37-zhc-closeout/scripts/send-telegram-celebration.sh"

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf 'PASS %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf 'FAIL %s\n' "$1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/order4-audio.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

need() { command -v "$1" >/dev/null 2>&1; }
for t in ffmpeg ffprobe jq python3; do
  need "$t" || { echo "FATAL: $t is required for this test"; exit 2; }
done

# ---- fixtures ------------------------------------------------------------
# quiet.mp4: 8.000 s, AAC stereo 32 kHz, program loudness about -40 LUFS.
make_quiet() {
  ffmpeg -hide_banner -nostats -loglevel error -y \
    -f lavfi -i "testsrc2=size=320x180:rate=24:duration=8" \
    -f lavfi -i "anoisesrc=color=pink:amplitude=0.5:sample_rate=32000:duration=8" \
    -af "volume=-40dB" \
    -c:v libx264 -preset ultrafast -pix_fmt yuv420p \
    -c:a aac -b:a 128k -ac 2 -ar 32000 -shortest -movflags +faststart "$1" \
    </dev/null >/dev/null 2>&1
}
# normal_master(): first normalize the quiet fixture -> a known in-band master.
LUFS() { python3 -B "$REPO/37-zhc-closeout/scripts/loudness.py" measure "$1" 2>/dev/null | jq -r '.integrated_lufs // empty'; }
STATUS() { python3 -B "$REPO/37-zhc-closeout/scripts/loudness.py" measure "$1" 2>/dev/null | jq -r '.status // empty'; }
DUR() { ffprobe -v error -show_entries format=duration -of csv=p=0 "$1" 2>/dev/null; }
ACODEC() { ffprobe -v error -select_streams a:0 -show_entries stream=codec_name -of csv=p=0 "$1" 2>/dev/null; }
ACHANNELS() { ffprobe -v error -select_streams a:0 -show_entries stream=channels -of csv=p=0 "$1" 2>/dev/null; }
ARATE() { ffprobe -v error -select_streams a:0 -show_entries stream=sample_rate -of csv=p=0 "$1" 2>/dev/null; }
SHA() { shasum -a 256 "$1" 2>/dev/null | awk '{print $1}'; }

QUIET="$WORK/quiet.mp4"
if ! make_quiet "$QUIET"; then
  echo "FATAL: could not build the quiet fixture (ffmpeg lavfi)"; exit 2
fi
SRC_LUFS="$(LUFS "$QUIET")"
if [[ -z "$SRC_LUFS" ]] || awk -v l="$SRC_LUFS" 'BEGIN{exit !(l > -30)}'; then
  echo "FATAL: the quiet fixture did not measure quiet (${SRC_LUFS:-unmeasured})"; exit 2
fi
pass "fixture is quiet: ${SRC_LUFS} LUFS (about -40 expected)"

QUIET_SHA_BEFORE="$(SHA "$QUIET")"
QUIET_DUR_BEFORE="$(DUR "$QUIET")"
SRC_RATE="$(ARATE "$QUIET")"
SRC_CH="$(ACHANNELS "$QUIET")"

# ---- A. -40 -> -16 +/- 1 LU, still 8.000 s -------------------------------
OUT="$WORK/normalized-copy.mp4"; cp "$QUIET" "$OUT"
RECEIPT="$(bash "$NORM" "$OUT" 2>&1)"; rc=$?
[[ "$rc" -eq 0 ]] && pass "A1: normalizer exits 0" || fail "A1: normalizer rc=$rc ($RECEIPT)"
grep -q '^status=normalized' <<<"$RECEIPT" && pass "A2: receipt says normalized ($RECEIPT)" \
  || fail "A2: receipt does not say normalized ($RECEIPT)"
N_LUFS="$(LUFS "$OUT")"; N_STATUS="$(STATUS "$OUT")"
[[ "$N_STATUS" == "measured" ]] && pass "A3: master is measurable (unmeasured is not a pass)" \
  || fail "A3: master unmeasured after mastering"
if [[ -n "$N_LUFS" ]] && awk -v l="$N_LUFS" 'BEGIN{exit !(l >= -17 && l <= -15)}'; then
  pass "A4: master lands in -16 +/- 1 LU (measured ${N_LUFS})"
else
  fail "A4: master ${N_LUFS:-unmeasured} outside -16 +/- 1"
fi
N_DUR="$(DUR "$OUT")"
if [[ -n "$N_DUR" ]] && awk -v d="$N_DUR" 'BEGIN{exit !(d >= 7.95 && d <= 8.05)}'; then
  pass "A5: duration stays 8.000 s (measured ${N_DUR})"
else
  fail "A5: duration moved to ${N_DUR:-unread}"
fi

# ---- D. stream survives: AAC stereo, same sample rate --------------------
[[ "$(ACODEC "$OUT")" == "aac" ]] && pass "D1: audio stream is AAC" || fail "D1: audio codec is $(ACODEC "$OUT")"
[[ "$(ACHANNELS "$OUT")" == "$SRC_CH" ]] && pass "D2: channel count kept (${SRC_CH})" \
  || fail "D2: channels changed ${SRC_CH} -> $(ACHANNELS "$OUT")"
[[ "$(ARATE "$OUT")" == "$SRC_RATE" ]] && pass "D3: sample rate kept (${SRC_RATE})" \
  || fail "D3: sample rate changed ${SRC_RATE} -> $(ARATE "$OUT")"

# ---- B. already-normal file is untouched (no second encode) --------------
NORMAL="$WORK/already-normal.mp4"; cp "$OUT" "$NORMAL"
NORMAL_SHA_BEFORE="$(SHA "$NORMAL")"
RECEIPT2="$(bash "$NORM" "$NORMAL" 2>&1)"; rc2=$?
[[ "$rc2" -eq 0 ]] && pass "B1: second pass exits 0" || fail "B1: second pass rc=$rc2 ($RECEIPT2)"
grep -q '^status=already-normal' <<<"$RECEIPT2" && pass "B2: second pass says already-normal" \
  || fail "B2: second pass did not say already-normal ($RECEIPT2)"
[[ "$(SHA "$NORMAL")" == "$NORMAL_SHA_BEFORE" ]] && pass "B3: file is BYTE-IDENTICAL (no re-encode)" \
  || fail "B3: file changed on an already-normal pass"

# ---- C. missing ffmpeg is a clear error ----------------------------------
# A PATH with no ffmpeg/ffprobe: python3/jq only.
EMPTY_BIN="$WORK/empty-bin"; mkdir -p "$EMPTY_BIN"
# bash and dirname are needed to RUN the script under a stripped PATH; every
# other tool it uses is linked EXCEPT ffmpeg/ffprobe, which is the point.
BASH_ABS="$(command -v bash)"
for t in bash dirname mv python3 jq shasum awk grep sed mktemp rm tr cat; do
  p="$(command -v "$t" 2>/dev/null)" && ln -sf "$p" "$EMPTY_BIN/$t"
done
NORM_COPY="$WORK/normalize-celebration-audio.sh"
LOUD_COPY="$WORK/loudness.py"
cp "$NORM" "$NORM_COPY"; cp "$REPO/37-zhc-closeout/scripts/loudness.py" "$LOUD_COPY"
MISS="$WORK/missing-ffmpeg.mp4"; cp "$QUIET" "$MISS"
MISS_SHA_BEFORE="$(SHA "$MISS")"
RECEIPT3="$(PATH="$EMPTY_BIN" "$BASH_ABS" "$NORM_COPY" "$MISS" 2>&1)"; rc3=$?
[[ "$rc3" -ne 0 ]] && pass "C1: missing ffmpeg exits non-zero (rc=$rc3)" \
  || fail "C1: missing ffmpeg exited 0 -- a silent pass"
grep -q 'ffmpeg' <<<"$RECEIPT3" && pass "C2: the receipt names ffmpeg ($RECEIPT3)" \
  || fail "C2: receipt does not name the cause ($RECEIPT3)"
grep -q '^status=already-normal\|^status=normalized' <<<"$RECEIPT3" \
  && fail "C3: missing ffmpeg claimed a normal file" || pass "C3: missing ffmpeg never claims normal"
[[ "$(SHA "$MISS")" == "$MISS_SHA_BEFORE" ]] && pass "C4: source untouched on tool failure" \
  || fail "C4: source changed on a failed run"

# ---- E. the two callers run the gate; failure never silently ships -------
grep -q 'normalize-celebration-audio.sh' "$GEN" && pass "E1: generator calls the normalizer" \
  || fail "E1: generator never calls the normalizer"
# A failed master must NOT delete the paid render: that would buy a new render
# (kie.ai credit) on the next resume. It is kept under .unnormalized instead.
awk '/rm -f "\$LOCAL_MP4"/{found=1} END{exit !found}' "$GEN" \
  && fail "E2: generator deletes the paid render on a master failure (buys a new render)" \
  || pass "E2: generator never deletes the paid render on a master failure"
awk '/\$LOCAL_MP4\.unnormalized/{found=1} END{exit !found}' "$GEN" \
  && pass "E2b: a failed master keeps the paid render for the next resume's retry" \
  || fail "E2b: generator has no kept-render path"
awk '/retrying the master on the kept paid render/{found=1} END{exit !found}' "$GEN" \
  && pass "E2c: the kept render is re-mastered before any new paid submit" \
  || fail "E2c: nothing retries the kept render"
grep -q 'normalize-celebration-audio.sh' "$SEND" && pass "E3: send path calls the normalizer before slot 4" \
  || fail "E3: send path never normalizes"
awk '/audio-not-normal/{found=1} END{exit !found}' "$SEND" \
  && pass "E4: send path records audio-not-normal and refuses" \
  || fail "E4: send path has no refusal path"
# The old quiet-generated video already on disk is normalized on the idempotent
# skip branch too (a re-run of the generator on old bytes).
awk '/_normalize_celebration_audio "\$LOCAL_MP4" \|\| exit 1/{found=1} END{exit !found}' "$GEN" \
  && pass "E5: an already-produced old video is normalized on re-entry" \
  || fail "E5: idempotent skip branch does not normalize old bytes"
# The durable GHL link is what a phone plays: an upload made while the video was
# still quiet is re-done once the local bytes are mastered.
GHL="$REPO/37-zhc-closeout/scripts/upload-ghl-media.sh"
grep -q 'normalize-celebration-audio.sh' "$GHL" && pass "E6: the GHL upload re-masters an out-of-band uploaded video" \
  || fail "E6: a quiet video already uploaded to GHL is never re-uploaded"

# ---- F. the kept render is really retried: live run of the generator path ----
# With .unnormalized present and no .mp4, the generator must master those bytes
# and exit 0 WITHOUT submitting a paid job (no KIE key, no mock server needed:
# kie74_locate would fail and log an error, so the run proves the early path).
BOX2="$WORK/box2"; mkdir -p "$BOX2/.openclaw/workspace"
STATE2="$BOX2/.openclaw/workspace/.workforce-build-state.json"
jq -n --arg s "acme-fixture" '{companyName:"Acme Fixture",companySlug:$s}' > "$STATE2"
QUIET2="$BOX2/.openclaw/workspace/.zhc-celebration-video.acme-fixture.mp4.unnormalized"
cp "$QUIET" "$QUIET2"
KEPT_SHA_BEFORE="$(SHA "$QUIET2")"
rc6=0
env -i HOME="$BOX2" ZHC_STATE_FILE="$STATE2" ZHC_LOG_FILE="$BOX2/.openclaw/workspace/.zhc-closeout.log" \
  PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin" \
  TMPDIR="$WORK" \
  bash "$GEN" >"$WORK/f.out" 2>&1 || rc6=$?
PLACED="$BOX2/.openclaw/workspace/.zhc-celebration-video.acme-fixture.mp4"
[[ "$rc6" -eq 0 ]] && pass "F1: kept-render retry exits 0" || fail "F1: kept-render retry exited $rc6 ($(tail -3 "$WORK/f.out"))"
[[ -s "$PLACED" ]] && pass "F2: the kept render was mastered and placed" || fail "F2: no video placed from the kept render"
PL_SHASUM="$(SHA "$PLACED")"
[[ "$PL_SHASUM" != "$KEPT_SHA_BEFORE" ]] && pass "F3: the placed file is the mastered bytes (not the quiet original)" \
  || fail "F3: the quiet original was placed un-mastered"
PLAY_LUFS="$(LUFS "$PLACED")"
[[ -n "$PLAY_LUFS" ]] && awk -v l="$PLAY_LUFS" 'BEGIN{exit !(l >= -17 && l <= -15)}' \
  && pass "F4: the placed video measures in band (${PLAY_LUFS} LUFS)" \
  || fail "F4: the placed video measures ${PLAY_LUFS:-unmeasured}"

echo
echo "PASS=$PASS FAIL=$FAIL"
[[ "$FAIL" -eq 0 ]] && { echo "RESULT PASS"; exit 0; } || { echo "RESULT FAIL"; exit 1; }
