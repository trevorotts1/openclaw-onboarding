#!/usr/bin/env bash
# bash >= 4 required (mapfile); macOS ships 3.2 at /bin/bash.
if [ "${BASH_VERSINFO[0]:-0}" -lt 4 ] && [ -z "${_OC_BASH_REEXEC:-}" ]; then
  for _oc_b in /opt/homebrew/bin/bash /usr/local/bin/bash; do
    [ -x "$_oc_b" ] && _OC_BASH_REEXEC=1 exec "$_oc_b" "$0" "$@"
  done
  echo "FATAL: bash >= 4 required (macOS ships 3.2): brew install bash" >&2; exit 3
fi
# Copied from .github/workflows/qc-static.yml (read only), step "Skill 75 pytest collection + run (no hidden failures)" without the part that waits for the other job.
# Run as its own fold test so it runs only when Skill 75 changes (paths below), not on every pull request.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
( # step: Skill 75 pytest collection + run (no hidden failures)
echo "--- step: Skill 75 pytest collection + run (no hidden failures)"
set -e
fg_step='Skill 75 pytest collection + run (no hidden failures)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill75-pytest-per-file: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
# What this test needs, installed here so the suite is self-sufficient.
python3 -m pip install --quiet pytest numpy opencv-python-headless
pkgs=""
command -v ffmpeg >/dev/null || pkgs="$pkgs ffmpeg"
command -v tesseract >/dev/null || pkgs="$pkgs tesseract-ocr"
[ -z "$pkgs" ] || { sudo apt-get update -qq && sudo apt-get install -y -qq $pkgs; }

set -uo pipefail
python3 -m pip install --quiet pytest
# U-GEN439: this --collect-only must be judged, not decorative.
# With no `-e` the next command used to swallow its exit code, so a
# genuinely broken collection (missing file, syntax error, import
# error -> pytest exit 2, or 3/4) left the step green. Exit 5 means
# "no items collected in the whole tree"; that is not a collection
# failure and empty files are judged by the per-file loop below
# (U-GEN435), so it is reported, not failed, here.
collect_log="$(mktemp)"
collect_rc=0
HOME="$(mktemp -d)" python3 -m pytest -q \
  75-drama-song-ad-factory/scripts \
  75-drama-song-ad-factory/package --collect-only >"$collect_log" 2>&1 || collect_rc=$?
cat "$collect_log"
if [ "$collect_rc" = 5 ]; then
  echo "· pytest --collect-only collected 0 items for 75-drama-song-ad-factory/scripts + package (exit 5)"
elif [ "$collect_rc" != 0 ]; then
  sed -n 's/^ERROR /  broken file: /p' "$collect_log"
  echo "✗ pytest --collect-only FAILED: 75-drama-song-ad-factory/scripts + package (exit $collect_rc)"
  exit 1
fi
# Both of pytest's default file patterns (test_*.py and *_test.py),
# the same set the whole-tree run collects. The package/ directory
# is a second root: its test_999_adapter.py suite lives there, not
# under scripts/, and no scripts/ loop can ever reach it.
mapfile -t tests < <(find 75-drama-song-ad-factory/scripts 75-drama-song-ad-factory/package -type f \( -name 'test_*.py' -o -name '*_test.py' \) -not -path '*/__pycache__/*' | sort)
[ "${#tests[@]}" -gt 0 ] || { echo "✗ no skill 75 test files found"; exit 1; }
logs="$(mktemp -d)"
export logs
printf '%s\0' "${tests[@]}" | xargs -0 -n 1 -P "$(nproc)" bash -c '
  t="$1"; key="$(printf %s "$t" | tr / _)"
  rc=0
  HOME="$(mktemp -d)" python3 -m pytest -q -o pythonpath="$(dirname "$t")" "$t" </dev/null >"$logs/$key.out" 2>&1 || rc=$?
  echo "$rc" >"$logs/$key.rc"' _ || true   # a file with no recorded exit code is counted as failed below
# 5 = "no tests collected". Tolerated ONLY for a path in the
# documented allowlist, because anywhere else it is exactly the
# defect this step exists to catch: a file named test_*.py that
# contributes nothing to pytest's count while the gate reports
# green. (Before U-GEN435, 5 was accepted for every file. It was
# added in 83121e15c when this run was split per-file, to keep
# parity with the one-process run that passed because OTHER files
# had items -- see the allowlist header and reports/U-GEN435.md.)
empty_allow=.github/skill75-pytest-empty-allowlist.txt
[ -f "$empty_allow" ] || { echo "✗ missing $empty_allow"; exit 1; }
collects_nothing_by_design() {
  while IFS= read -r p; do
    case "$p" in ''|'#'*) continue ;; esac
    [ "$p" = "$1" ] && return 0
  done < "$empty_allow"
  return 1
}
failed=()
for t in "${tests[@]}"; do
  key="$(printf %s "$t" | tr / _)"
  echo "── $t"
  cat "$logs/$key.out" 2>/dev/null || true
  rc="$(cat "$logs/$key.rc" 2>/dev/null || echo missing)"
  if [ "$rc" = 5 ]; then
    if collects_nothing_by_design "$t"; then
      echo "· pytest collected 0 items (allowlisted in $empty_allow): $t"
    else
      echo "✗ pytest collected NOTHING: $t (exit 5, not in $empty_allow)"; failed+=("$t")
    fi
  elif [ "$rc" != 0 ]; then
    echo "✗ pytest FAIL: $t (exit $rc)"; failed+=("$t")
  fi
done
echo "Skill 75 pytest: ${#tests[@]} files, $(( ${#tests[@]} - ${#failed[@]} )) passed, ${#failed[@]} failed"
if [ "${#failed[@]}" -gt 0 ]; then
  printf '✗ pytest FAIL: %s\n' "${failed[@]}"
  exit 1
fi
echo "✓ Skill 75 scripts/ + package/ per-file pytest green"
echo "✓ Skill 75 scripts/ pytest-collectable and green"
)
