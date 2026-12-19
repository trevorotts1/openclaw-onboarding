#!/usr/bin/env bash
# Dec 19 fix 1: the CORE_UPDATES "re-merging payload" step must prove ~/Downloads
# lists within 10 seconds before it reads or writes it, stop cleanly with the
# plain stuck-helper message when it does not, and run the merge bounded.
# The probe block is EXTRACTED VERBATIM from update-skills.sh (markers: its own
# first and last lines); if it is missing this test FAILS.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
US="$ROOT/update-skills.sh"
PASS=0; FAIL=0
ok(){ printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad(){ printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }

BLOCK="$(awk '/# DOWNLOADS PROBE \(Fable 2026-12-19\)/{f=1} f{print} f&&/^    esac$/{exit}' "$US")"
[ -n "$BLOCK" ] && ok "probe block present in update-skills.sh" || { bad "probe block missing"; echo "=== $PASS passed, $FAIL failed ==="; exit 1; }

H="$(mktemp -d)"; trap 'rm -rf "$H"' EXIT
run_case(){ # $1 = stub rc, $2 = stub stderr text
  HOME="$H" STUB_RC="$1" STUB_ERR="$2" bash -c '
    oc_bounded_run(){ printf "%s" "$STUB_ERR" >&2; return "$STUB_RC"; }
    f(){ local SKILL_FOLDER=36-x CU_MASTER_FILES_DIR="$HOME/Downloads/openclaw-master-files"
'"$BLOCK"'
      echo PROCEED; }
    f' 2>&1
}
OUT="$(run_case 124 "")"
case "$OUT" in *PROCEED*) bad "hang (rc 124) still proceeded" ;; *"macOS permission helper is stuck: ~/Downloads did not answer within 10 seconds. Check the Mac log for 'watchdog expired for approval entry'; restarting the stuck helper (sandboxd) or the Mac clears it. Nothing was changed."*) ok "hang stops with the plain message" ;; *) bad "hang output: $OUT" ;; esac
OUT="$(run_case 1 "ls: x: Interrupted system call")"
case "$OUT" in *PROCEED*) bad "EINTR still proceeded" ;; *"sandboxd"*) ok "refused folder stops with the plain message" ;; *) bad "EINTR output: $OUT" ;; esac
OUT="$(run_case 0 "")"
case "$OUT" in *PROCEED*) ok "control: listable folder proceeds" ;; *) bad "control output: $OUT" ;; esac
OUT="$(run_case 1 "ls: x: No such file or directory")"
case "$OUT" in *PROCEED*) ok "control: missing folder (fresh box) proceeds" ;; *) bad "missing-folder output: $OUT" ;; esac

# a refusal is probed once per run; the next skill stops at once without a second 10s probe
OUT="$(HOME="$H" bash -c '
    oc_bounded_run(){ echo x >> "$HOME/probes"; return 124; }
    f(){ local SKILL_FOLDER=36-x CU_MASTER_FILES_DIR="$HOME/Downloads/openclaw-master-files"
'"$BLOCK"'
      echo PROCEED; }
    f; f; echo "probes=$(wc -l < "$HOME/probes" | tr -d " ")"' 2>&1)"
case "$OUT" in *PROCEED*) bad "second skill proceeded after a refusal" ;; *"probes=1"*) ok "refusal probed once per run, later skills stop at once" ;; *) bad "repeat-probe output: $OUT" ;; esac

# order: probe before the dangling-pointer reads; merge runs bounded
P="$(grep -n 'DOWNLOADS PROBE (Fable 2026-12-19)' "$US" | head -1 | cut -d: -f1)"
D="$(grep -n 'DANGLING-POINTER leg (canary6 skill 36)' "$US" | head -1 | cut -d: -f1)"
[ -n "$P" ] && [ -n "$D" ] && [ "$P" -lt "$D" ] && ok "probe comes before the first read of the folder" || bad "probe order p=$P d=$D"
grep -q '_cu_run python3 - ' "$US" && ok "merge python runs through the bounded _cu_run" || bad "merge python not bounded"
bash -n "$US" && ok "update-skills.sh parses" || bad "syntax"
echo "=== $PASS passed, $FAIL failed ==="; [ "$FAIL" -eq 0 ]
