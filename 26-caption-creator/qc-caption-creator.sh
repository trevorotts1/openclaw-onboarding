#!/usr/bin/env bash
# Skill 26 — Caption Creator — Install QC
set -u
PASS=0; FAIL=0; WARN=0
SKILL_DIR="$(dirname "$0")"
LIB="$SKILL_DIR/../lib-shared.sh"; [ -f "$LIB" ] && source "$LIB"
if ! command -v resolve_platform_paths >/dev/null 2>&1; then
  resolve_platform_paths() { export WORKSPACE="$HOME/clawd" SKILLS_DIR_DEFAULT="$HOME/.openclaw/skills"; }
fi
resolve_platform_paths
red(){ printf "\033[31m%s\033[0m\n" "$1"; }; green(){ printf "\033[32m%s\033[0m\n" "$1"; }; yellow(){ printf "\033[33m%s\033[0m\n" "$1"; }
assert(){ if eval "$2" >/dev/null 2>&1; then green "  ✓ PASS — $1"; PASS=$((PASS+1)); else red "  ✗ FAIL — $1"; FAIL=$((FAIL+1)); fi; }
warn_only(){ if eval "$2" >/dev/null 2>&1; then green "  ✓ PASS — $1"; PASS=$((PASS+1)); else yellow "  ⚠ WARN — $1"; WARN=$((WARN+1)); fi; }

echo ""
echo "═══ Skill 26 — Caption Creator — Install QC ═══"
echo ""
assert "Skill 26 folder present" "[ -d \"$SKILLS_DIR_DEFAULT/26-caption-creator\" ]"
# T0-59: both shell entry points now `source` Scripts/lib-caption-guard.sh for the
# shared transcript-content rule. An install missing it cannot run either script,
# so its presence is a hard requirement, not a nicety. Skills are installed by
# copying the whole directory (install.sh / update-skills.sh), so this file lands
# together with the scripts that source it — a box is never left holding one
# without the other.
assert "Transcript guard present (Scripts/lib-caption-guard.sh)" "[ -f \"$SKILLS_DIR_DEFAULT/26-caption-creator/Scripts/lib-caption-guard.sh\" ]"
assert "FFmpeg installed" "command -v ffmpeg"
# drawtext is needed only by the optional animated style (Scripts/animated_captions.py);
# the default caption path is subtitles/ASS burn-in. Homebrew ffmpeg ships without
# libfreetype, so gating the whole skill on drawtext failed healthy installs.
warn_only "FFmpeg supports drawtext filter (animated style only)" "ffmpeg -filters 2>&1 | grep -qE 'drawtext'"
warn_only "ffprobe available" "command -v ffprobe"
echo ""
echo "═══ Result: $PASS passed | $FAIL failed | $WARN warnings ═══"
[ $FAIL -gt 0 ] && { red "Skill 26 QC FAILED"; exit 1; } || { green "Skill 26 QC PASS"; exit 0; }
