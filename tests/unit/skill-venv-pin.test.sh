#!/usr/bin/env bash
# tests/unit/skill-venv-pin.test.sh
# -----------------------------------------------------------------------------
# oc_skill_venv (platform/common.sh): the per-skill venv used by Skills 22 and
# 47 is PINNED to the box's canonical python ("<path> <major.minor>") and is
# rebuilt when python3 moves (a new path OR a new major.minor at the same
# path), so packages installed for the old interpreter can never silently stay
# behind. oc_venv (never re-points an existing venv) is unchanged.
#
# Hermetic: stub python executables only; nothing outside $TMP is touched and
# no packages are installed.
#
#   P1  build on python A -> pin written "A 3.13"
#   P2  same interpreter again -> no-op (venv untouched)
#   P3  python3 moves to a new path (B, 3.14) -> rebuilt on B, re-pinned
#   P4  same path, version bumped in place (3.14 -> 3.15) -> rebuilt, re-pinned
#   P5  venv from before the pin on the same version -> adopted, not rebuilt
#   P6  venv from before the pin on another version -> rebuilt
#   P7  rebuild fails -> the previous venv and pin are put back, exit non-zero
#   P8  pinned venv with a broken interpreter -> repaired
#   P9  shared-utils/oc-python.sh skill-venv <dir> front door works
#   P10 update-skills.sh oc_skill_python_env fills the whole package list into
#       the venv once, then is idempotent on the next roll
#   P11 a failed venv build is named and the roll continues (fail-soft)
# -----------------------------------------------------------------------------
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMMON="${ONE_PYTHON_COMMON:-$REPO/platform/common.sh}"
BASH_BIN="$(command -v bash)"
PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); echo "  PASS: $*"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL: $*"; }
has() { printf '%s\n' "$1" | grep -qF -- "$2"; }

T="$(mktemp -d)"; T="$(cd -P "$T" && pwd)"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/baseA" "$T/baseB" "$T/baseC" "$T/home" "$T/oc"

# Stub python: reports the identity stored next to it, answers the probe
# questions oc_venv / oc_skill_venv ask, and `-m venv <dir>` copies itself into
# the venv with an .ocvenv marker (so it answers `-m pip --version`).
mkpython() {   # mkpython <file> <version> [venv-fail-command]
  cat > "$1" <<EOS
#!/usr/bin/env bash
ver="\$(cat "\$(dirname "\$0")/.identity" 2>/dev/null || echo "$2")"
case "\$*" in
  *'sys.version_info[:2]'*) echo "\$ver"; exit 0 ;;
  *'import ensurepip'*) exit 0 ;;
  *'-m venv'*) ${3:-:}
    for d in "\$@"; do :; done
    mkdir -p "\$d/bin"; cp "\$0" "\$d/bin/python"; printf '%s\n' "\$ver" > "\$d/bin/.identity"; touch "\$d/bin/.ocvenv"; exit 0 ;;
  *'-m pip --version'*) [ -f "\$(dirname "\$0")/.ocvenv" ] && { echo 'pip 99.0'; exit 0; }; exit 1 ;;
  *'import sys'*) exit 0 ;;
esac
exit 0
EOS
  chmod +x "$1"; printf '%s\n' "$2" > "$(dirname "$1")/.identity"
}
mkpython "$T/baseA/python3" "3.13"
mkpython "$T/baseB/python3" "3.14"
mkpython "$T/baseC/python3" "3.16" "exit 1"
PYA="$T/baseA/python3"; PYB="$T/baseB/python3"; PYC="$T/baseC/python3"

run() {   # run <OC_PYTHON> <shell snippet>; runs under the updater's set -euo pipefail
  env -i HOME="$T/home" PATH="/usr/bin:/bin:/usr/sbin" OPENCLAW_ROOT="$T/oc" T="$T" \
    OC_PYTHON="$1" OC_UV="$T/no-such-uv" TMPDIR="$T" \
    "$BASH_BIN" -c 'set -euo pipefail; source "$1"; shift; eval "$1"' _ "$COMMON" "$2"
}

echo "=== skill-venv-pin.test.sh ==="

# ---- P1: fresh build + pin ---------------------------------------------------
rc=0; out="$(run "$PYA" 'oc_skill_venv "$T/v1"' 2>&1)" || rc=$?
[ "$rc" -eq 0 ] && [ -x "$T/v1/bin/python" ] && [ "$(cat "$T/v1/.oc-base-python" 2>/dev/null)" = "$PYA 3.13" ] \
  && ok "P1 venv built on python A and pinned '$PYA 3.13'" \
  || bad "P1 rc=$rc pin='$(cat "$T/v1/.oc-base-python" 2>/dev/null)' out=$out"

# ---- P2: same interpreter is a no-op ----------------------------------------
touch "$T/v1/marker"
rc=0; out="$(run "$PYA" 'oc_skill_venv "$T/v1"' 2>&1)" || rc=$?
[ "$rc" -eq 0 ] && [ -f "$T/v1/marker" ] && ! printf '%s' "$out" | grep -q 'rebuilding' \
  && ok "P2 same interpreter: no-op, venv untouched" \
  || bad "P2 rc=$rc marker=$([ -f "$T/v1/marker" ] && echo kept || echo gone) out=$out"

# ---- P3: python3 moves to a new path (and version) --------------------------
rc=0; out="$(run "$PYB" 'oc_skill_venv "$T/v1"' 2>&1)" || rc=$?
[ "$rc" -eq 0 ] && [ ! -e "$T/v1/marker" ] && [ "$(cat "$T/v1/bin/.identity" 2>/dev/null)" = "3.14" ] \
  && [ "$(cat "$T/v1/.oc-base-python" 2>/dev/null)" = "$PYB 3.14" ] \
  && printf '%s' "$out" | grep -q 'rebuilding' \
  && ok "P3 python3 moved to a new path (3.14): venv rebuilt and re-pinned '$PYB 3.14'" \
  || bad "P3 rc=$rc id='$(cat "$T/v1/bin/.identity" 2>/dev/null)' pin='$(cat "$T/v1/.oc-base-python" 2>/dev/null)' out=$out"

# ---- P4: same path, version bumped in place (Homebrew upgrades python3) -----
printf '3.15\n' > "$T/baseB/.identity"
touch "$T/v1/marker"
rc=0; out="$(run "$PYB" 'oc_skill_venv "$T/v1"' 2>&1)" || rc=$?
[ "$rc" -eq 0 ] && [ ! -e "$T/v1/marker" ] && [ "$(cat "$T/v1/bin/.identity" 2>/dev/null)" = "3.15" ] \
  && [ "$(cat "$T/v1/.oc-base-python" 2>/dev/null)" = "$PYB 3.15" ] \
  && ok "P4 same path, version 3.14 -> 3.15: venv rebuilt and re-pinned" \
  || bad "P4 rc=$rc id='$(cat "$T/v1/bin/.identity" 2>/dev/null)' pin='$(cat "$T/v1/.oc-base-python" 2>/dev/null)' out=$out"

# ---- P5: a venv from before the pin, same version -> adopted ----------------
run "$PYA" 'oc_venv "$T/v2"' >/dev/null 2>&1
touch "$T/v2/marker"
rc=0; out="$(run "$PYA" 'oc_skill_venv "$T/v2"' 2>&1)" || rc=$?
[ "$rc" -eq 0 ] && [ -f "$T/v2/marker" ] && [ "$(cat "$T/v2/.oc-base-python" 2>/dev/null)" = "$PYA 3.13" ] \
  && ok "P5 pre-pin venv on the same version is adopted (not rebuilt) and pinned" \
  || bad "P5 rc=$rc pin='$(cat "$T/v2/.oc-base-python" 2>/dev/null)' out=$out"

# ---- P6: a venv from before the pin, other version -> rebuilt ---------------
rc=0; out="$(run "$PYB" 'oc_skill_venv "$T/v2"' 2>&1)" || rc=$?
[ "$rc" -eq 0 ] && [ ! -e "$T/v2/marker" ] && [ "$(cat "$T/v2/bin/.identity" 2>/dev/null)" = "3.15" ] \
  && [ "$(cat "$T/v2/.oc-base-python" 2>/dev/null)" = "$PYB 3.15" ] \
  && ok "P6 pre-pin venv on another version (3.13) is rebuilt on python B" \
  || bad "P6 rc=$rc id='$(cat "$T/v2/bin/.identity" 2>/dev/null)' out=$out"

# ---- P7: rebuild fails -> previous venv + pin restored ----------------------
rc=0; out="$(run "$PYC" 'oc_skill_venv "$T/v1"' 2>&1)" || rc=$?
[ "$rc" -ne 0 ] && [ -x "$T/v1/bin/python" ] && [ "$(cat "$T/v1/bin/.identity" 2>/dev/null)" = "3.15" ] \
  && [ "$(cat "$T/v1/.oc-base-python" 2>/dev/null)" = "$PYB 3.15" ] \
  && ok "P7 rebuild fails: old venv (3.15) and pin restored, exit non-zero" \
  || bad "P7 rc=$rc id='$(cat "$T/v1/bin/.identity" 2>/dev/null)' pin='$(cat "$T/v1/.oc-base-python" 2>/dev/null)' out=$out"

# ---- P8: pinned venv with a broken interpreter -> repaired ------------------
rm -f "$T/v1/bin/python"
rc=0; out="$(run "$PYB" 'oc_skill_venv "$T/v1"' 2>&1)" || rc=$?
[ "$rc" -eq 0 ] && [ -x "$T/v1/bin/python" ] && [ "$(cat "$T/v1/bin/.identity" 2>/dev/null)" = "3.15" ] \
  && ok "P8 pinned venv with a broken interpreter is repaired in place" \
  || bad "P8 rc=$rc out=$out"

# ---- P9: shared-utils/oc-python.sh skill-venv front door --------------------
rc=0; out="$(env -i HOME="$T/home" PATH="/usr/bin:/bin:/usr/sbin" OPENCLAW_ROOT="$T/oc" T="$T" \
  OC_PYTHON="$PYA" OC_UV="$T/no-such-uv" TMPDIR="$T" \
  "$BASH_BIN" "$REPO/shared-utils/oc-python.sh" skill-venv "$T/v9" 2>&1)" || rc=$?
[ "$rc" -eq 0 ] && [ -x "$T/v9/bin/python" ] && [ "$(cat "$T/v9/.oc-base-python" 2>/dev/null)" = "$PYA 3.13" ] \
  && ok "P9 oc-python.sh skill-venv builds and pins the venv" \
  || bad "P9 rc=$rc pin='$(cat "$T/v9/.oc-base-python" 2>/dev/null)' out=$out"

# ---- P10/P11: the updater converge oc_skill_python_env (update-skills.sh) ---
# Extracted verbatim from update-skills.sh so the function the roll runs is
# what is exercised: it fills the skill venv with the whole package list (only
# what is missing) and never fails the roll.
awk '/^  oc_skill_python_env\(\) \{/{f=1} f{print} f&&/^  \}$/{exit}' "$REPO/update-skills.sh" > "$T/oc_skill_python_env.sh"
OCR="$T/ocr"; mkdir -p "$OCR/.venv-skill22/bin"
cat > "$OCR/.venv-skill22/bin/python" <<EOS
#!/usr/bin/env bash
code=""; prev=""
for a in "\$@"; do [ "\$prev" = "-c" ] && code="\$a"; prev="\$a"; done
case "\$code" in
  import\ *) mod="\${code#import }"; grep -qx "\$mod" "$T/ocr/installed" 2>/dev/null && exit 0; exit 1 ;;
esac
case "\$*" in
  *"-m pip install"*) echo "\$*" >> "$T/ocr/pipcalls"
    for a in "\$@"; do case "\$a" in
      -*) ;;
      google-genai) echo google.genai >> "$T/ocr/installed" ;;
      beautifulsoup4) echo bs4 >> "$T/ocr/installed" ;;
      *) echo "\$a" >> "$T/ocr/installed" ;;
    esac; done
    exit 0 ;;
esac
exit 0
EOS
chmod +x "$OCR/.venv-skill22/bin/python"
: > "$OCR/pipcalls"; : > "$OCR/installed"

upd() {   # upd <oc_skill_venv body> ...
  run "$PYA" "LOG_FILE=\"\$T/log\"; source \"\$T/oc_skill_python_env.sh\"
    oc_python_root() { echo \"\$T/ocr\"; }
    oc_python() { echo \"\$T/ocr/.venv-skill22/bin/python\"; }
    oc_skill_venv() { $1; }
    oc_skill_python_env 22-book-to-persona-coaching-leadership-system"
}

rc=0; out="$(upd 'return 0' 2>&1)" || rc=$?
if [ "$rc" -eq 0 ] && has "$out" "installing missing packages into $OCR/.venv-skill22: google-genai numpy pdfplumber pypdf ebooklib aiohttp beautifulsoup4 mobi lxml" \
   && has "$out" "9/9 packages importable"; then
  ok "P10 updater converge fills the whole Skill 22 venv (9 packages) on the first roll"
else
  bad "P10 rc=$rc out=$(printf '%s' "$out" | head -3)"
fi
rc=0; out="$(upd 'return 0' 2>&1)" || rc=$?
if [ "$rc" -eq 0 ] && has "$out" "9/9 packages importable" && [ "$(wc -l < "$OCR/pipcalls" | tr -d ' ')" = "1" ]; then
  ok "P10b second roll: everything importable, nothing installed again (idempotent)"
else
  bad "P10b rc=$rc pipcalls=$(wc -l < "$OCR/pipcalls" | tr -d ' ') out=$(printf '%s' "$out" | head -3)"
fi
rc=0; out="$(upd 'return 1' 2>&1)" || rc=$?
if [ "$rc" -eq 0 ] && has "$out" "could not build $OCR/.venv-skill22 on the canonical python"; then
  ok "P11 a failed venv build is named and the roll continues (fail-soft, rc 0)"
else
  bad "P11 rc=$rc out=$(printf '%s' "$out" | head -3)"
fi

echo
echo "skill-venv-pin: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
