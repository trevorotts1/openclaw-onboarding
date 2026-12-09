#!/usr/bin/env bash
# celebration-audio-loudness-guard -- ORDER 4 (2026-12-09) stays wired.
#
# The celebration video shipped once with sound at about -40 dB: too quiet on a
# phone. The fix is a loudness step (-16 LUFS) that must run on EVERY path that
# can produce or send the video: the generator (fresh render and the
# already-produced skip), the Telegram sender, and the GHL upload that mints the
# durable public link. A step nothing checks is a comment, so this guard asserts
# the call is present and ORDERED BEFORE the use in each of those files, and that
# the normalizer still verifies its own output before replacing the original.
set -e
cd "${GITHUB_WORKSPACE:-$(cd "$(dirname "$0")/../../.." && pwd)}"

NORM="37-zhc-closeout/scripts/normalize-celebration-audio.sh"
GEN="37-zhc-closeout/scripts/generate-celebration-video.sh"
SEND="37-zhc-closeout/scripts/send-telegram-celebration.sh"
GHL="37-zhc-closeout/scripts/upload-ghl-media.sh"
TEST="37-zhc-closeout/scripts/test-celebration-audio-loudness.sh"

for f in "$NORM" "$GEN" "$SEND" "$GHL" "$TEST"; do
  [ -f "$f" ] || { echo "celebration-audio-loudness-guard: MISSING $f" >&2; exit 1; }
done

# 1. syntax: a parse error must never read as "no output = fine".
bash -n "$NORM"
bash -n "$GEN"
bash -n "$SEND"
bash -n "$GHL"
bash -n "$TEST"

# 2. the target is normal phone loudness (-16 LUFS), not a re-guess per script.
grep -q 'TARGET="${ZHC_CELEBRATION_LUFS_TARGET:--16}"' "$NORM" \
  || { echo "guard: normalizer target is no longer -16 LUFS" >&2; exit 1; }

# 3. the normalizer verifies with ebur128 BEFORE it replaces the original, and
#    refuses to replace when the result is outside the band.
grep -q 'ebur128' "$NORM" || { echo "guard: normalizer lost its ebur128 verifier" >&2; exit 1; }
grep -q 'outside ${VERIFY_LOW}..${VERIFY_HIGH}; original untouched' "$NORM" \
  || { echo "guard: normalizer no longer refuses an out-of-band result" >&2; exit 1; }
grep -q 'original untouched' "$NORM" \
  || { echo "guard: normalizer no longer states the original is left untouched on failure" >&2; exit 1; }

# 4. every producer/sender calls it BEFORE the use line (same rule the test proves).
check_order() {  # <file> <label> <use-ERE>
  local f="$1" label="$2" use="$3" c u
  c=$(grep -n 'normalize-celebration-audio.sh\|_normalize_celebration_audio' "$f" | head -1 | cut -d: -f1 || true)
  u=$(grep -nE "$use" "$f" | head -1 | cut -d: -f1 || true)
  [ -n "$c" ] || { echo "guard: $label no longer calls the normalizer" >&2; exit 1; }
  [ -n "$u" ] || { echo "guard: $label use line /$use/ not found (guard drifted)" >&2; exit 1; }
  [ "$c" -lt "$u" ] || { echo "guard: $label uses the file BEFORE normalizing ($c >= $u)" >&2; exit 1; }
}
check_order "$GEN"  "generator (fresh render)"      'mv -f "\$SAVED_MP4" "\$LOCAL_MP4"'
check_order "$GEN"  "generator (already-produced)"  'skipping regeneration'
check_order "$SEND" "telegram sender (slot 4)"      'send_video 4 '
check_order "$GHL"  "ghl uploader (durable link)"   'TO_UPLOAD\+=\("celebrationVideo'
