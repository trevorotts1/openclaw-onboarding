#!/usr/bin/env bash
# bash >= 4 required (mapfile); macOS ships 3.2 at /bin/bash.
if [ "${BASH_VERSINFO[0]:-0}" -lt 4 ] && [ -z "${_OC_BASH_REEXEC:-}" ]; then
  for _oc_b in /opt/homebrew/bin/bash /usr/local/bin/bash; do
    [ -x "$_oc_b" ] && _OC_BASH_REEXEC=1 exec "$_oc_b" "$0" "$@"
  done
  echo "FATAL: bash >= 4 required (macOS ships 3.2): brew install bash" >&2; exit 3
fi
# Copied from .github/workflows/qc-static.yml (read only), step "Skill 75 empty-home test suite (manual 02 B6)".
# Run as its own fold test so it runs only when Skill 75 changes (paths below), not on every pull request.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
( # step: Skill 75 empty-home test suite (manual 02 B6)
echo "--- step: Skill 75 empty-home test suite (manual 02 B6)"
set -e
fg_step='Skill 75 empty-home test suite (manual 02 B6)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill75-empty-home: step \"$fg_step\" failed (exit $fg_rc)"' EXIT

set -uo pipefail
# The static check itself (layer 2 of B6): FAIL on any 'Downloads',
# 'drama-song-factory-build' or path-like 'openclaw-onboarding/'
# string in a non-test file under the skill's scripts/core/.
# Non-test files only: test_*.py deliberately plant the needles at
# run time to prove the ban bites, so they are exempt by design —
# the same class of exemption the no-personal-data gates give to
# .md evidence docs that cite scan paths.
bash 75-drama-song-ad-factory/scripts/qc-operator-path-leak.sh || { echo "::error::qc-operator-path-leak.sh failed (rc=$?)"; exit 1; }
echo "✓ No operator/build-workspace path stored in skill 75 scripts/core (B6 static check)"
# Layer 1: real suites under an empty HOME, the exact per-file
# invocation each test docstring documents (self-maintaining: the
# loop re-discovers test_*.py, so the next wave's tests join
# without edits).
# numpy so the singing-detector suite really runs (it skips itself without it)
python3 -m pip install --quiet numpy opencv-python-headless pytest
# ffmpeg so the singing-detector suites can decode their mp3 fixtures;
# tesseract so the book-orientation suite (FU-U10) can read the cover title.
# One apt-get update for both.
pkgs=""
command -v ffmpeg >/dev/null || pkgs="$pkgs ffmpeg"
command -v tesseract >/dev/null || pkgs="$pkgs tesseract-ocr"
[ -z "$pkgs" ] || { sudo apt-get update -qq && sudo apt-get install -y -qq $pkgs; }
# Each file still runs alone: its own python3 process, its own fresh
# empty HOME, stdin </dev/null. Files run in parallel across the
# runner's cores; each file's output is buffered to its own log and
# printed in sorted order, so the log reads exactly like a serial run.
mapfile -t tests < <(find 75-drama-song-ad-factory/scripts/core -type f -name 'test_*.py' -not -path '*/__pycache__/*' | sort)
[ "${#tests[@]}" -gt 0 ] || { echo "✗ no skill 75 test files found"; exit 1; }
logs="$(mktemp -d)"
export logs
printf '%s\0' "${tests[@]}" | xargs -0 -n 1 -P "$(nproc)" bash -c '
  t="$1"; key="$(printf %s "$t" | tr / _)"
  empty_home="$(mktemp -d)"
  if [ -n "$(find "$empty_home" -mindepth 1 | head -1)" ]; then
    echo "mktemp -d returned a non-empty home: $empty_home" >"$logs/$key.out"
    echo 1 >"$logs/$key.rc"; exit 1
  fi
  rc=0
  HOME="$empty_home" python3 "$t" </dev/null >"$logs/$key.out" 2>&1 || rc=$?
  echo "$rc" >"$logs/$key.rc"
  rmdir --ignore-fail-on-non-empty -p "$empty_home" 2>/dev/null || true
  exit 0' _ || true   # a file with no recorded exit code is counted as failed below
failed=()
for t in "${tests[@]}"; do
  key="$(printf %s "$t" | tr / _)"
  echo "── $t"
  cat "$logs/$key.out" 2>/dev/null || true
  rc="$(cat "$logs/$key.rc" 2>/dev/null || echo missing)"
  if [ "$rc" != 0 ]; then
    echo "✗ empty-home FAIL: $t (exit $rc)"; failed+=("$t")
  fi
done
echo "Skill 75 empty-home: ${#tests[@]} files, $(( ${#tests[@]} - ${#failed[@]} )) passed, ${#failed[@]} failed"
if [ "${#failed[@]}" -gt 0 ]; then
  printf '✗ empty-home FAIL: %s\n' "${failed[@]}"
  exit 1
fi
echo "✓ Skill 75 scripts/core test suites pass with a fresh empty HOME"
)
