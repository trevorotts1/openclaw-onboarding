#!/usr/bin/env bash
# E6: a failed skill installer or post-copy verify.sh must print its own output tail
# next to the FAILED line, so the cause is never lost.
set -u
cd "$(dirname "$0")/.." || exit 2
F=update-skills.sh
fail=0
chk() { if grep -qF -- "$2" "$F"; then echo "PASS $1"; else echo "FAIL $1"; fail=1; fi; }
chk "installer captures output to a per-skill file" '_inst_out="$(mktemp'
chk "installer prints cause tail on failure" 'Installer cause (last 12 lines of $SKILL_NAME installer output)'
chk "verify captures output to a per-skill file" '_vf_out="$(mktemp'
chk "verify prints cause tail on failure" '[verify] cause (last 12 lines of $SKILL_NAME verify.sh output)'
chk "full output still appended to the update log (installer)" 'cat "$_inst_out" >> "$LOG_FILE"'
bash -n "$F" && echo "PASS update-skills.sh parses" || { echo "FAIL parse"; fail=1; }
# functional: the tail/sed rendering used on failure
t="$(mktemp)"; printf 'a\nb\nboom: real cause\n' > "$t"
out="$(tail -n 12 "$t" | sed 's/^/        | /')"
case "$out" in *"| boom: real cause"*) echo "PASS cause line rendered";; *) echo "FAIL render"; fail=1;; esac
rm -f "$t"
exit $fail
