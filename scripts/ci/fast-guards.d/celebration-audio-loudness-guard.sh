#!/usr/bin/env bash
# ORDER 4 (decision C, 2026-12-08): the celebration video must be at normal phone
# loudness (about -16 LUFS, whole-program) before it is sent. This guard pins the
# behavior with real generated media: quiet clip -> mastered; already normal ->
# untouched; unmeasurable / no-audio -> refused; both callers run the gate.
# Installs ffmpeg/ffprobe itself (cheap apt package; the guard measures real audio).
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
( # step: Install ffmpeg/ffprobe (the loudness gate measures real audio)
echo "--- step: Install ffmpeg/ffprobe"
set -e
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards celebration-audio-loudness-guard: step \"Install ffmpeg/ffprobe\" failed (exit $fg_rc)"' EXIT
sudo apt-get update -qq && sudo apt-get install -y -qq ffmpeg
ffmpeg -version | head -1
)
( # step: celebration audio loudness (ORDER 4)
echo "--- step: celebration audio loudness (ORDER 4)"
set -e
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards celebration-audio-loudness-guard: step \"celebration audio loudness (ORDER 4)\" failed (exit $fg_rc)"' EXIT
bash tests/unit/test-celebration-audio-loudness.sh
)
( # step: the send path refuses a quiet video through the GHL link too (ORDER 4)
echo "--- step: celebration wording + loudness refusal (ORDER 4)"
set -e
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards celebration-audio-loudness-guard: step \"celebration wording\" failed (exit $fg_rc)"' EXIT
bash 37-zhc-closeout/scripts/test-telegram-wording.sh
)
