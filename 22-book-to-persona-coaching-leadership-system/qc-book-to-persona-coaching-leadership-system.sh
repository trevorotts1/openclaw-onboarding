#!/usr/bin/env bash
# Skill 22 — Book-to-Persona Coaching Leadership System — Install QC
# v10.12.0: dropped erroneous Skill 31 assert; added real INSTALL.md dependency checks.
# QC runs in a DIFFERENT sub-agent than the installer (N5).
set -u
PASS=0; FAIL=0; WARN=0
SKILL_DIR="$(dirname "$0")"
LIB="$SKILL_DIR/../lib-shared.sh"; [ -f "$LIB" ] && source "$LIB"
if ! command -v resolve_platform_paths >/dev/null 2>&1; then
  resolve_platform_paths() { export SECRETS_ENV="$HOME/.openclaw/secrets/.env" WORKSPACE="$HOME/.openclaw/workspace" SKILLS_DIR_DEFAULT="$HOME/.openclaw/skills"; }
fi
resolve_platform_paths
red(){ printf "\033[31m%s\033[0m\n" "$1"; }; green(){ printf "\033[32m%s\033[0m\n" "$1"; }; yellow(){ printf "\033[33m%s\033[0m\n" "$1"; }
assert(){ if eval "$2" >/dev/null 2>&1; then green "  ✓ PASS — $1"; PASS=$((PASS+1)); else red "  ✗ FAIL — $1"; FAIL=$((FAIL+1)); fi; }
warn_only(){ if eval "$2" >/dev/null 2>&1; then green "  ✓ PASS — $1"; PASS=$((PASS+1)); else yellow "  ⚠ WARN — $1"; WARN=$((WARN+1)); fi; }

if [ -f "$SECRETS_ENV" ]; then set +u; set -a; . "$SECRETS_ENV" 2>/dev/null || true; set +a; set -u; fi
: "${GEMINI_API_KEY:=}"; : "${GOOGLE_API_KEY:=}"; : "${OPENAI_API_KEY:=}"
: "${OLLAMA_CLOUD_API_KEY:=}"; : "${OPENROUTER_API_KEY:=}"

# Skill 22's own interpreter environment. The updater and install.sh keep
# <root>/.venv-skill22 built on the canonical python (oc_skill_venv) and
# rebuild it when python3 moves. When it exists it IS the skill's interpreter;
# otherwise the python3 on PATH is, exactly as before.
S22_ROOT="${OC_ROOT:-${OPENCLAW_ROOT:-${OC_CONFIG:-$HOME/.openclaw}}}"
if [ ! -d "$S22_ROOT" ] && [ -d "/data/.openclaw" ]; then S22_ROOT="/data/.openclaw"; fi
S22_VENV="$S22_ROOT/.venv-skill22"
S22_PY="python3"; S22_PY_SRC="python3 on PATH"
if [ -x "$S22_VENV/bin/python" ] && "$S22_VENV/bin/python" -c 'import sys' >/dev/null 2>&1; then
  S22_PY="$S22_VENV/bin/python"; S22_PY_SRC="Skill 22 venv ($S22_VENV)"
fi

# Explicit missing-dependency diagnostics: name the package, the interpreter
# that was probed and the one command that repairs it.
pkg_assert(){   # pkg_assert <display> <import name>
  if "$S22_PY" -c "import $2" >/dev/null 2>&1; then
    green "  ✓ PASS — $1 package importable ($S22_PY)"; PASS=$((PASS+1))
  else
    red "  ✗ FAIL — $1 package MISSING from interpreter $S22_PY ($S22_PY_SRC). Fix: bash ~/.openclaw/skills/shared-utils/oc-python.sh skill-venv $S22_VENV && $S22_VENV/bin/python -m pip install $1"; FAIL=$((FAIL+1))
  fi
}
pkg_warn(){   # pkg_warn <display> <import name> <why optional>
  if "$S22_PY" -c "import $2" >/dev/null 2>&1; then
    green "  ✓ PASS — $1 package importable ($S22_PY)"; PASS=$((PASS+1))
  else
    yellow "  ⚠ WARN — $1 package MISSING from interpreter $S22_PY ($S22_PY_SRC) ($3)"; WARN=$((WARN+1))
  fi
}

echo ""
echo "═══ Skill 22 — Book-to-Persona Coaching Leadership — Install QC ═══"
echo ""

echo "--- Structural (Skill 22 present) ---"
S22="$SKILLS_DIR_DEFAULT/22-book-to-persona-coaching-leadership-system"
assert "Skill 22 folder present"                        "[ -d \"$S22\" ]"
assert "INSTRUCTIONS.md present (TYP read-order req)"   "[ -f \"$S22/INSTRUCTIONS.md\" ]"
assert "pipeline/orchestrator.py present"               "[ -f \"$S22/pipeline/orchestrator.py\" ]"
assert "extraction-agent-prompt.md present"             "[ -f \"$S22/agent-prompts/extraction-agent-prompt.md\" ]"
assert "analysis-agent-prompt.md present"               "[ -f \"$S22/agent-prompts/analysis-agent-prompt.md\" ]"
assert "synthesis-agent-prompt.md present"              "[ -f \"$S22/agent-prompts/synthesis-agent-prompt.md\" ]"
assert "playbook-appendix-prompt.md present (Phase 3b)" "[ -f \"$S22/agent-prompts/playbook-appendix-prompt.md\" ]"
assert "orchestrator wires Phase 3b appendix"           "grep -q 'run_playbook_appendix' \"$S22/pipeline/orchestrator.py\""
assert "orchestrator enforces appendix floor"           "grep -q '_validate_appendix' \"$S22/pipeline/orchestrator.py\""

echo ""
echo "--- Runtime: Python + required packages (INSTALL.md hard prereqs) ---"
echo "    interpreter: $S22_PY ($S22_PY_SRC)"
# A stale pin means python3 moved since the venv was built. Say so: the updater
# rebuilds the venv on the new interpreter, and a bare "package missing" would
# hide that cause.
if [ -f "$S22_VENV/.oc-base-python" ]; then
  IFS= read -r _s22_pin < "$S22_VENV/.oc-base-python" || _s22_pin=""
  _s22_now=""
  if declare -F oc_python >/dev/null 2>&1; then _s22_now="$(oc_python 2>/dev/null || true)"; fi
  [ -n "$_s22_now" ] || _s22_now="$(command -v python3 2>/dev/null || true)"
  _s22_nowver="$("${_s22_now:-false}" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
  if [ "$_s22_pin" != "$_s22_now $_s22_nowver" ]; then
    yellow "  ⚠ WARN — Skill 22 venv pin is '${_s22_pin:-<none>}' but the box python3 is now ${_s22_now:-<none>} ${_s22_nowver:-?} — python3 moved since the venv was built; rebuild: bash ~/.openclaw/skills/shared-utils/oc-python.sh skill-venv $S22_VENV"; WARN=$((WARN+1))
  fi
fi
assert "Python 3.8+ installed"                          "\"$S22_PY\" -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3,8) else 1)'"
pkg_assert "pdfplumber"  "pdfplumber"
pkg_assert "pypdf"       "pypdf"
pkg_warn   "ebooklib"    "ebooklib"    "optional accelerator; Calibre fallback covers EPUB"
pkg_assert "aiohttp"     "aiohttp"
pkg_assert "beautifulsoup4" "bs4"
pkg_warn   "mobi"        "mobi"        "optional accelerator; Calibre fallback covers MOBI"
pkg_assert "lxml"        "lxml"
pkg_assert "numpy"       "numpy"
pkg_warn   "google-genai" "google.genai" "Gemini path"
pkg_warn   "openai"      "openai"      "OpenAI fallback per N18"

echo ""
echo "--- Runtime: Calibre ebook-convert (N26) ---"
assert "Calibre 'ebook-convert' binary on PATH or known location" \
  "command -v ebook-convert >/dev/null 2>&1 \
   || [ -x /opt/homebrew/bin/ebook-convert ] \
   || [ -x /usr/local/bin/ebook-convert ] \
   || [ -x /Applications/calibre.app/Contents/MacOS/ebook-convert ] \
   || [ -x /usr/bin/ebook-convert ] \
   || [ -x /snap/bin/ebook-convert ] \
   || [ -x /opt/calibre/ebook-convert ]"

echo ""
echo "--- Runtime: API keys / model providers (N1, N18) ---"
assert "Embedding key present (GEMINI_API_KEY or GOOGLE_API_KEY or OPENAI_API_KEY)" \
  "[ -n \"$GEMINI_API_KEY\" ] || [ -n \"$GOOGLE_API_KEY\" ] || [ -n \"$OPENAI_API_KEY\" ]"
warn_only "Ollama Cloud key present (Phase 1/2 primary)" "[ -n \"$OLLAMA_CLOUD_API_KEY\" ]"
warn_only "OpenRouter key present (Phase 1/2/3 fallback)" "[ -n \"$OPENROUTER_API_KEY\" ]"

echo ""
echo "--- Pipeline outputs (warn if not yet produced) ---"
# PRD 2.7: canonical path = workspace/data/coaching-personas/; skill-folder is seed only.
warn_only "coaching-personas folder exists (canonical)"  "[ -d \"$WORKSPACE/data/coaching-personas\" ]"
warn_only "persona-categories.json present (canonical)"  "[ -f \"$WORKSPACE/data/coaching-personas/persona-categories.json\" ] || [ -f \"$SKILLS_DIR_DEFAULT/22-book-to-persona-coaching-leadership-system/persona-categories.json\" ]"
warn_only "PERSONA-ROUTER.md present"                   "find $HOME/Downloads ~/Downloads \"$WORKSPACE\" -maxdepth 5 -name 'PERSONA-ROUTER.md' 2>/dev/null | head -1 | grep -q ."

echo ""
echo "═══ Result: $PASS passed | $FAIL failed | $WARN warnings ═══"
[ $FAIL -gt 0 ] && { red "Skill 22 QC FAILED"; exit 1; } || { green "Skill 22 QC PASS"; exit 0; }
