#!/usr/bin/env bash
# WF-12 (Fable plan, SUP-1796414607): the installer must keep every old SOP path
# opened by the move, i.e. the RELATIVE SYMBOLIC LINK that sits at the old path.
#
# Why this exists. `cp -r` on BSD/macOS DEREFERENCES a symbolic link (macOS cp:
# -r follows, -R preserves), so install.sh's `cp -r "$ITEM"` turned each moved
# SOP's old path into a real copy: the link is gone, the bytes are duplicated,
# and a rollback or a later move no longer tracks. This test installs the
# link-bearing skill trees with the installer's own copy path into a scratch
# folder, then requires every tracked old SOP path to still be a link AND to
# open. The scratch folder is a mktemp fixture; no real ~/.openclaw is touched.
#
# Fail-first control: the same copy done with `cp -r` (the pre-fix flag) is
# checked on platforms where it dereferences, proving this test discriminates.
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
fail=0
ok(){ echo "PASS $1"; }
bad(){ echo "FAIL $1"; fail=1; }

# The trees that carry the moved-SOP links (see git ls-tree 120000).
TREES="22-book-to-persona-coaching-leadership-system 23-ai-workforce-blueprint 42-personal-assistant-library universal-sops 72-motion-video-plus"

# install_with FLAG <dest> : mirrors install.sh's real copy path
#   clean install.sh: item loop is `cp -R "$ITEM" "$SKILLS_DIR/$SKILL_NAME/"`.
#   FLAG=R reproduces the fixed installer; FLAG=r reproduces the pre-fix one.
install_with() {
  local flag="$1" dest="$2" name item bn toplevel
  mkdir -p "$dest/skills"
  for toplevel in $TREES; do
    [ -d "$REPO/$toplevel" ] || continue
    if [ "$toplevel" = "universal-sops" ]; then
      mkdir -p "$dest/skills/universal-sops"
      cp -"$flag" "$REPO/universal-sops/." "$dest/skills/universal-sops/" 2>/dev/null || true
      continue
    fi
    mkdir -p "$dest/skills/$toplevel"
    for item in "$REPO/$toplevel"/*; do
      bn="$(basename "$item")"
      case "$bn" in
        AGENTS.md|MEMORY.md|SOUL.md|USER.md|IDENTITY.md|HEARTBEAT.md|TOOLS.md) continue ;;
      esac
      cp -"$flag" "$item" "$dest/skills/$toplevel/" 2>/dev/null || true
    done
  done
}

# report_links <dest> : prints "<preserved> <opens> <total>" over tracked links
report_links() {
  local dest="$1" rel dst preserved=0 opens=0 total=0
  while IFS= read -r rel; do
    case "$rel" in
      "$TREES"/*|22-book-to-persona-coaching-leadership-system/*|23-ai-workforce-blueprint/*|42-personal-assistant-library/*|72-motion-video-plus/*|universal-sops/*) ;;
      *) continue ;;
    esac
    dst="$dest/skills/$rel"
    total=$((total+1))
    [ -L "$dst" ] && preserved=$((preserved+1))
    [ -e "$dst" ] && opens=$((opens+1))
  done < <(git -C "$REPO" ls-tree -r HEAD | awk '$1=="120000"{print $4}')
  printf '%s %s %s\n' "$preserved" "$opens" "$total"
}

links_total="$(git -C "$REPO" ls-tree -r HEAD | awk '$1=="120000"{print $4}' | grep -cE '^(22-book-to-persona-coaching-leadership-system|23-ai-workforce-blueprint|42-personal-assistant-library|72-motion-video-plus|universal-sops)/')"
[ "${links_total:-0}" -gt 1000 ] && ok "fixture sees the moved SOP links ($links_total tracked)" || bad "expected >1000 tracked moved links, saw ${links_total:-0}"

# ---- 1. the installer source copies with links preserved ----------------------
if grep -q 'cp -R "\$ITEM"' "$REPO/install.sh"; then
  ok "install.sh copies each skill item with cp -R (links preserved)"
else
  bad "install.sh no longer uses cp -R for the per-item skill copy"
fi
if grep -nE '^[[:space:]]*[^#]*cp -r ' "$REPO/install.sh" >/dev/null 2>&1; then
  bad "install.sh still runs cp -r (dereferences links on macOS): $(grep -nE '^[[:space:]]*[^#]*cp -r ' "$REPO/install.sh" | head -1)"
else
  ok "install.sh has no executable cp -r (only -R)"
fi
grep -q 'cp -R "$TEMP_EXTRACT/openclaw-onboarding-main/"\*' "$REPO/install.sh" \
  && ok "install.sh repository sweep is cp -R" \
  || bad "install.sh repository sweep is not cp -R"

# ---- 2. the real copy path keeps every old SOP path a link that opens --------
install_with R "$T/fixed"
read -r preserved opens total < <(report_links "$T/fixed")
[ "$total" = "$links_total" ] && ok "checked every tracked moved link ($total)" || bad "checked $total of $links_total links"
[ "$preserved" = "$total" ] && ok "every old SOP path is still a symbolic link after install ($preserved/$total)" || bad "$((total-preserved)) old SOP path(s) are no longer links"
[ "$opens" = "$total" ] && ok "every old SOP path opens after install ($opens/$total)" || bad "$((total-opens)) old SOP path(s) do not open"

# spot-check the four cross-skill old paths by name
for p in \
  "42-personal-assistant-library/CHANGELOG.md" \
  "universal-sops/CLIENT-WEBINAR-DECK-SOP.md" \
  "22-book-to-persona-coaching-leadership-system/personas" \
  "23-ai-workforce-blueprint/suggested-roles/README.md"; do
  if [ -L "$T/fixed/skills/$p" ] && [ -e "$T/fixed/skills/$p" ]; then
    ok "old path opens: $p"
  else
    bad "old path broken: $p"
  fi
done

# ---- 3. fail-first: cp -r dereferences on this platform ----------------------
mkdir -p "$T/probe/src/d"; echo x > "$T/probe/src/d/f"; ln -s d "$T/probe/src/link"
# Distinct names (macOS filesystems are case-insensitive).
cp -r "$T/probe/src/link" "$T/probe/deref-copy"
if [ -L "$T/probe/deref-copy" ]; then
  echo "SKIP cp -r negative control: this platform's cp -r preserves links (GNU); the fix is still required on macOS"
else
  cp -R "$T/probe/src/link" "$T/probe/preserved-copy"
  [ -L "$T/probe/preserved-copy" ] && ok "negative control: cp -r dereferences while cp -R preserves on this platform" || bad "cp -R failed to preserve a probe link"
fi

echo
[ "$fail" -eq 0 ] && { echo "ALL PASS"; exit 0; } || { echo "FAILURES"; exit 1; }
