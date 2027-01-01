#!/usr/bin/env bash
# tests/unit/skill22-47-python-moved.test.sh
# -----------------------------------------------------------------------------
# "Skills 22 and 47 fail when python3 moves" — the two QC scripts after the fix.
#
# Hermetic: fixtures in a tempdir; the fake interpreters answer the exact probes
# the QC scripts run; no package is installed and the box is not touched.
#
# Skill 22 (qc-book-to-persona-coaching-leadership-system.sh):
#   S22-A  a Skill 22 venv whose packages import -> checks PASS in the venv
#          interpreter even though the python3 on PATH has none of them
#   S22-B  one package missing from the venv -> FAIL names the package, the
#          interpreter probed and the repair command (exit 1)
#   S22-C  the venv pin no longer matches the box python3 (python3 moved) ->
#          a WARN says "python3 moved since the venv was built"
# Skill 47 (qc-movie-producer.sh):
#   S47-A  clone present, no interpreter can import yaml -> the budget check
#          FAILS with "yaml missing", never with "budget.mode: cap" (the old
#          misleading label)
#   S47-B  the clone .venv can import yaml while python3 cannot -> the budget
#          check PASSES through the clone .venv interpreter
#   S47-C  pre-install (no clone): the check is a PRE note that says yaml missing
# -----------------------------------------------------------------------------
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BASH_BIN="$(command -v bash)"
REAL_PY3="$(command -v python3)"
PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); echo "  PASS: $*"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL: $*"; }
has() { printf '%s\n' "$1" | grep -qF -- "$2"; }
hasnt() { ! printf '%s\n' "$1" | grep -qF -- "$2"; }

T="$(mktemp -d)"; T="$(cd -P "$T" && pwd)"
trap 'rm -rf "$T"' EXIT

# =============================================================================
# Skill 22
# =============================================================================
H22="$T/home22"
S22="$H22/.openclaw/skills/22-book-to-persona-coaching-leadership-system"
S22_VENV="$H22/.openclaw/.venv-skill22"
mkdir -p "$S22/pipeline" "$S22/agent-prompts" "$S22/agent-prompts" \
         "$S22_VENV/bin" "$H22/.openclaw/workspace/data/coaching-personas" "$T/bin22"
cp "$REPO/22-book-to-persona-coaching-leadership-system/qc-book-to-persona-coaching-leadership-system.sh" "$S22/"
printf 'INSTRUCTIONS\n' > "$S22/INSTRUCTIONS.md"
printf 'def run_playbook_appendix(): pass\ndef _validate_appendix(): pass\n' > "$S22/pipeline/orchestrator.py"
for p in extraction analysis synthesis; do
  printf 'prompt\n' > "$S22/agent-prompts/$p-agent-prompt.md"
done
printf 'prompt\n' > "$S22/agent-prompts/playbook-appendix-prompt.md"
printf '{}\n' > "$S22/persona-categories.json"

# Skill 22 interpreter stub: imports the modules listed in the venv's installed.txt.
cat > "$S22_VENV/bin/python" <<'EOS'
#!/usr/bin/env bash
code=""; prev=""
for a in "$@"; do [ "$prev" = "-c" ] && code="$a"; prev="$a"; done
case "$code" in
  "import sys"*) exit 0 ;;
  import\ *)
    mod="${code#import }"
    grep -qx "$mod" "$(dirname "$0")/../installed.txt" 2>/dev/null && exit 0
    exit 1 ;;
esac
exit 1
EOS
chmod +x "$S22_VENV/bin/python"
printf '%s\n' pdfplumber pypdf ebooklib aiohttp bs4 mobi lxml numpy google.genai openai > "$S22_VENV/installed.txt"
printf '3.13\n' > "$T/bin22/python3.version"

# PATH python3 stub (what a moved python3 looks like: none of the packages import).
cat > "$T/bin22/python3" <<'EOS'
#!/usr/bin/env bash
case "$*" in
  *'sys.version_info[:2]'*) cat "$(dirname "$0")/python3.version" 2>/dev/null || echo "3.13"; exit 0 ;;
esac
exit 1
EOS
chmod +x "$T/bin22/python3"
printf '#!/bin/sh\necho "ebook-convert 9.9"\n' > "$T/bin22/ebook-convert"
chmod +x "$T/bin22/ebook-convert"

run22() {
  env -i HOME="$H22" PATH="$T/bin22:/usr/bin:/bin:/usr/sbin" TMPDIR="$T" \
    GEMINI_API_KEY=fixture-placeholder-not-a-key \
    "$BASH_BIN" "$S22/qc-book-to-persona-coaching-leadership-system.sh" 2>&1
}

echo "=== skill22-47-python-moved.test.sh ==="

# ---- S22-A: packages import in the Skill 22 venv ---------------------------
rc=0; out="$(run22)" || rc=$?
if [ "$rc" -eq 0 ] && has "$out" "interpreter: $S22_VENV/bin/python" \
   && has "$out" "PASS — pdfplumber package importable ($S22_VENV/bin/python)" \
   && hasnt "$out" "MISSING from interpreter"; then
  ok "S22-A Skill 22 checks run in the Skill 22 venv and PASS (PATH python3 imports nothing)"
else
  bad "S22-A rc=$rc out=$(printf '%s' "$out" | grep -E 'interpreter|pdfplumber|MISSING' | head -4)"
fi

# ---- S22-B: one package missing -> named, with interpreter + fix -----------
grep -vx pypdf "$S22_VENV/installed.txt" > "$S22_VENV/installed.tmp" && mv "$S22_VENV/installed.tmp" "$S22_VENV/installed.txt"
rc=0; out="$(run22)" || rc=$?
if [ "$rc" -ne 0 ] && has "$out" "pypdf package MISSING from interpreter $S22_VENV/bin/python" \
   && has "$out" "Fix: bash ~/.openclaw/skills/shared-utils/oc-python.sh skill-venv $S22_VENV"; then
  ok "S22-B missing pypdf: FAIL names the package, the interpreter probed and the fix"
else
  bad "S22-B rc=$rc out=$(printf '%s' "$out" | grep -E 'pypdf|MISSING' | head -4)"
fi
printf '%s\n' pdfplumber pypdf ebooklib aiohttp bs4 mobi lxml numpy google.genai openai > "$S22_VENV/installed.txt"

# ---- S22-C: python3 moved (pin no longer matches) ---------------------------
printf '/opt/homebrew/bin/python3 3.13\n' > "$S22_VENV/.oc-base-python"
printf '3.14\n' > "$T/bin22/python3.version"
rc=0; out="$(run22)" || rc=$?
if has "$out" "python3 moved since the venv was built"; then
  ok "S22-C stale venv pin: WARN says python3 moved since the venv was built"
else
  bad "S22-C rc=$rc out=$(printf '%s' "$out" | grep -E 'venv pin|moved' | head -3)"
fi
rm -f "$S22_VENV/.oc-base-python"
printf '3.13\n' > "$T/bin22/python3.version"

# =============================================================================
# Skill 47
# =============================================================================
H47="$T/home47"
CLONE47="$T/clone47"
ROOT47="$T/root47"
mkdir -p "$H47" "$CLONE47" "$ROOT47" "$T/bin47"
# python3 that looks like a moved python: it cannot import yaml (everything
# else is the real interpreter the QC's own python checks need).
cat > "$T/bin47/python3" <<EOS
#!/usr/bin/env bash
case "\$*" in *"import yaml"*) exit 1 ;; esac
exec "$REAL_PY3" "\$@"
EOS
chmod +x "$T/bin47/python3"
printf '#!/bin/sh\nexit 1\n' > "$T/bin47/npx"
chmod +x "$T/bin47/npx"

run47() {
  env -i HOME="$H47" PATH="$T/bin47:/usr/bin:/bin:/usr/sbin" TMPDIR="$T" \
    OPENCLAW_OPENMONTAGE_DIR="$CLONE47" OPENCLAW_ROOT="$ROOT47" \
    "$BASH_BIN" "$REPO/47-movie-producer/qc-movie-producer.sh" 2>&1
}

# ---- S47-A: clone present, PyYAML missing everywhere ------------------------
printf 'budget:\n  mode: cap\n' > "$CLONE47/config.yaml"
rc=0; out="$(run47)" || rc=$?
if [ "$rc" -ne 0 ] && has "$out" "FAIL -- config.yaml budget.mode check cannot run: yaml missing" \
   && hasnt "$out" "config.yaml has budget.mode: cap"; then
  ok "S47-A yaml missing: the budget check says 'yaml missing' and FAILs (not 'mode wrong')"
else
  bad "S47-A rc=$rc out=$(printf '%s' "$out" | grep -E 'yaml|budget' | head -5)"
fi

# ---- S47-B: the clone .venv can import yaml, PATH python3 cannot -----------
mkdir -p "$CLONE47/.venv/bin"
cat > "$CLONE47/.venv/bin/python" <<'EOS'
#!/usr/bin/env bash
code=""; prev=""
for a in "$@"; do [ "$prev" = "-c" ] && code="$a"; prev="$a"; done
case "$code" in import\ *) exit 0 ;; esac
exit 1
EOS
chmod +x "$CLONE47/.venv/bin/python"
rc=0; out="$(run47)" || rc=$?
if has "$out" "PASS -- config.yaml has budget.mode: cap" && hasnt "$out" "yaml missing"; then
  ok "S47-B yaml-capable clone .venv: budget check PASSES through it (python3 on PATH has no yaml)"
else
  bad "S47-B rc=$rc out=$(printf '%s' "$out" | grep -E 'yaml|budget' | head -5)"
fi

# ---- S47-C: pre-install (no clone) -> PRE note that says yaml missing -------
rm -rf "$CLONE47"
rc=0; out="$(run47)" || rc=$?
if has "$out" "PRE  -- config.yaml budget.mode check cannot run: yaml missing (pre-install"; then
  ok "S47-C pre-install: PRE note says yaml missing"
else
  bad "S47-C rc=$rc out=$(printf '%s' "$out" | grep -E 'yaml|budget' | head -5)"
fi

echo
echo "skill22-47-python-moved: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
