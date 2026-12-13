#!/usr/bin/env bash
# tests/unit/wfc-install-over-old-pin.test.sh — F-16 (Fable fix plan 2026-12-05).
#
# Defect. The installer ships whole trees that carry RELATIVE SYMBOLIC LINKS at
# every pre-move SOP path, and two of its copy paths lose them:
#
#   1. `cp -R` preserves a source link only when NOTHING occupies the name in
#      the destination. On a box still holding the pre-move layout the name is a
#      REAL folder, and BSD cp fails outright:
#          cp: unlink: <dst>/<name>: Operation not permitted
#      The link is never created and the old SOP path stays a stale real copy.
#      (Measured on darwin: `cp -R linkdir dst/` with a real dst/linkdir -> rc 1.)
#
#   2. `zipfile.extractall` writes every entry as a REGULAR FILE, so a git
#      symlink (mode 120000) lands as a small text file holding its target path.
#      The box then ships a text stand-in where an SOP must open.
#
# What this test does
#   A. START-PIN LEG — materialises commit 1fdaa68d (the pre-move layout: skill
#      42 and universal-sops are real files, 1 link total) into a temp HOME as
#      skills, then applies the branch's install overlay for every skill/tree the
#      installer copies. Requires exit 0 and every `path_before` in the baseline
#      control/SOP-MAP.csv to OPEN. The pre-F-16 script must FAIL this.
#   B. ZIP LEG — with `unzip` and `ditto` hidden from PATH, runs the installer's
#      python extraction fallback on the GitHub archive and requires 1,762 links
#      and 0 text-file stand-ins. The pre-F-16 fallback must FAIL this.
#   C. HASH LEG — skill-content-hash.sh default output is byte-identical to the
#      pre-F-16 script (so no box stamp can read as drift), and --hash-version 2
#      sees a repointed link that v1 cannot.
#
# Fixtures live under a mktemp dir; no real ~/.openclaw is touched.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
W="$(mktemp -d "${TMPDIR:-/tmp}/wfc-f16-XXXXXX")"
trap 'rm -rf "$W"' EXIT
FAIL=0
ok()  { echo "  PASS: $1"; }
bad() { echo "  FAIL: $1" >&2; FAIL=1; }

PIN=1fdaa68d
ZIP_URL="https://github.com/trevorotts1/openclaw-onboarding/archive/refs/heads/main.zip"
SOP_MAP="$(cd "$REPO/.." && pwd)/control/SOP-MAP.csv"
# RV-01: a local run may keep the frozen map beside the clone; CI keeps only the
# committed baseline (I-26..I-28). Read control/ first, then the committed .gz.
SOP_MAP_GZ="$REPO/23-ai-workforce-blueprint/department-groups/_baseline/SOP-MAP.csv.gz"
sop_map() {  # emit the baseline CSV rows on stdout; 1 when neither source is readable
  if [ -f "$SOP_MAP" ]; then cat "$SOP_MAP"
  elif [ -f "$SOP_MAP_GZ" ]; then gzip -dc "$SOP_MAP_GZ"
  else return 1
  fi
}

# ── the installer functions under test, lifted verbatim out of install.sh ────
extract_fn() {  # extract_fn <file> <function-name>
  awk -v fn="$2" '
    index($0, fn "() {") == 1 { inside=1; depth=0; seen=0 }
    inside {
      print
      depth += gsub(/\{/, "{"); depth -= gsub(/\}/, "}")
      seen=1
      if (seen && depth == 0) exit
    }' "$1"
}

extract_fn "$REPO/install.sh" _oc_prepare_overlay_links > "$W/prepare.sh"
extract_fn "$REPO/install.sh" _extract_zip > "$W/extract.sh"
if ! grep -q '^_oc_prepare_overlay_links() {' "$W/prepare.sh"; then
  bad "_oc_prepare_overlay_links() is not in install.sh (the F-16 overlay guard)"
fi
if ! grep -q '^_extract_zip() {' "$W/extract.sh"; then
  bad "_extract_zip() is not in install.sh"
fi
# shellcheck disable=SC1090
. "$W/prepare.sh" 2>/dev/null || true
warn() { printf '  warn: %s\n' "$*" >&2; }

# ═══ A. START-PIN LEG ═══════════════════════════════════════════════════════
echo "== A. install the branch over start pin $PIN =="
if ! git -C "$REPO" cat-file -e "${PIN}^{commit}" 2>/dev/null; then
  echo "  SKIP: pin $PIN is not in this clone (shallow?) — start-pin leg not run"
else
  HOME_T="$W/home"; mkdir -p "$HOME_T/.openclaw/skills"
  OLD="$W/pin" ; mkdir -p "$OLD"
  # The pin's whole tree, so link targets resolve inside the fixture.
  git -C "$REPO" archive "$PIN" | tar -x -C "$OLD" 2>/dev/null \
    || bad "could not materialise pin $PIN"

  # The pre-move layout, straight from the pin: skill 42 and universal-sops are
  # real files there. That is exactly the blocker this fix clears.
  for t in 42-personal-assistant-library universal-sops \
           22-book-to-persona-coaching-leadership-system 23-ai-workforce-blueprint; do
    [ -d "$OLD/$t" ] || continue
    cp -R "$OLD/$t" "$HOME_T/.openclaw/skills/"
  done
  SK="$HOME_T/.openclaw/skills"
  before_links=$(find "$SK" -type l 2>/dev/null | wc -l | tr -d ' ')
  echo "  fixture: skills materialised at pin, links=$before_links (pre-move layout)"

  # Apply the BRANCH's installer copy path for each tree, exactly as install.sh
  # does it: per-item loop for numbered skills, wholesale for universal-sops.
  overlay_tree() {  # overlay_tree <toplevel>
    local t="$1" item bn
    if [ "$t" = "universal-sops" ]; then
      mkdir -p "$SK/universal-sops"
      _oc_prepare_overlay_links "$REPO/universal-sops" "$SK/universal-sops"
      cp -R "$REPO/universal-sops/." "$SK/universal-sops/"
      return
    fi
    mkdir -p "$SK/$t"
    for item in "$REPO/$t"/*; do
      bn="$(basename "$item")"
      case "$bn" in
        AGENTS.md|MEMORY.md|SOUL.md|USER.md|IDENTITY.md|HEARTBEAT.md|TOOLS.md) continue ;;
      esac
      _oc_prepare_overlay_links "$item" "$SK/$t/$bn"
      cp -R "$item" "$SK/$t/" 2>>"$W/cp.err" || warn "cp failed for $t/$bn"
    done
  }
  rc=0
  for t in 42-personal-assistant-library universal-sops \
           22-book-to-persona-coaching-leadership-system 23-ai-workforce-blueprint \
           72-motion-video-plus; do
    [ -d "$REPO/$t" ] || continue
    overlay_tree "$t" || rc=1
  done
  [ "$rc" -eq 0 ] && ok "install overlay over the start pin exit 0" \
                  || bad "install overlay over the start pin failed (see $W/cp.err)"

  # Every tracked link in the branch must be a link that OPENS after the overlay.
  repo_links="$(git -C "$REPO" ls-tree -r HEAD | awk '$1=="120000"{print $4}' \
     | grep -E '^(22-book-to-persona-coaching-leadership-system|23-ai-workforce-blueprint|42-personal-assistant-library|72-motion-video-plus|universal-sops)/' | wc -l | tr -d ' ')"
  preserved=0; opens=0
  while IFS= read -r rel; do
    d="$SK/$rel"
    [ -L "$d" ] && preserved=$((preserved+1))
    [ -e "$d" ] && opens=$((opens+1))
  done < <(git -C "$REPO" ls-tree -r HEAD | awk '$1=="120000"{print $4}')
  [ "$repo_links" -gt 1700 ] && ok "fixture sees the branch's moved SOP links ($repo_links tracked)" \
                             || bad "expected >1700 tracked moved links on the branch, saw $repo_links"
  [ "$preserved" -eq "$repo_links" ] && ok "every old SOP path is a symbolic link after the overlay ($preserved/$repo_links)" \
    || bad "$((repo_links-preserved)) old SOP path(s) are not links after the overlay"
  [ "$opens" -eq "$repo_links" ] && ok "every old SOP path opens after the overlay ($opens/$repo_links)" \
    || bad "$((repo_links-opens)) old SOP path(s) do not open after the overlay"

  # The proof the spec asks for, by name: every path_before in the baseline opens.
  if sop_map > "$W/sop-map.csv"; then
    n=0; bad_open=0
    while IFS= read -r pb; do
      n=$((n+1))
      [ -e "$SK/$pb" ] || { bad_open=$((bad_open+1)); [ "$bad_open" -le 3 ] && echo "    closed: $pb" >&2; }
    done < <(awk -F, 'NR>1{split($1,a,":"); if (a[1]=="onboarding") print $3}' "$W/sop-map.csv" | sort -u)
    [ "$bad_open" -eq 0 ] && [ "$n" -gt 0 ] && ok "every path_before in baseline SOP-MAP.csv opens ($n unique)" \
      || bad "$bad_open of $n baseline path_before do not open after the install"
  else
    bad "baseline SOP-MAP.csv unavailable (looked at $SOP_MAP and $SOP_MAP_GZ)"
  fi

  # FAIL-FIRST control: the pre-F-16 loop (no _oc_prepare_overlay_links) cannot
  # replace a real FOLDER with a link. The pin holds 22-.../personas as a real
  # folder; the branch makes it a directory link. Self-contained fixture: the
  # branch's 22 AND 23 trees, so every link target resolves inside the fixture
  # (nothing is written back into the repo).
  CTRL="$W/control"; mkdir -p "$CTRL"
  for t in 22-book-to-persona-coaching-leadership-system 23-ai-workforce-blueprint; do
    cp -R "$REPO/$t" "$CTRL/" 2>/dev/null
  done
  LINKREL="22-book-to-persona-coaching-leadership-system/personas"
  CTRL_LINK="$CTRL/$LINKREL"
  rm -rf "$CTRL_LINK"
  cp -R "$OLD/$LINKREL" "$CTRL_LINK"            # the pin's real folder, in place
  cp -R "$REPO/$LINKREL" "$CTRL/22-book-to-persona-coaching-leadership-system/" 2>/dev/null
  ctrl_rc=$?
  [ "$ctrl_rc" -ne 0 ] && [ -d "$CTRL_LINK" ] && [ ! -L "$CTRL_LINK" ] \
    && ok "negative control: pre-F-16 cp -R cannot replace the real folder with a link (rc=$ctrl_rc)" \
    || bad "negative control did NOT reproduce: cp -R rc=$ctrl_rc, is-dir=$([ -d "$CTRL_LINK" ] && echo yes || echo no)"

  # And the branch's own guard DOES replace it, and the resulting link opens.
  _oc_prepare_overlay_links "$REPO/$LINKREL" "$CTRL_LINK"
  cp -R "$REPO/$LINKREL" "$CTRL/22-book-to-persona-coaching-leadership-system/" 2>/dev/null
  if [ -L "$CTRL_LINK" ] && [ -e "$CTRL_LINK" ]; then
    ok "the F-16 guard then creates that directory link and it opens ($(readlink "$CTRL_LINK"))"
  else
    bad "the F-16 guard did not produce an opening directory link (is-link=$([ -L "$CTRL_LINK" ] && echo yes || echo no))"
  fi
fi

# ═══ B. ZIP LEG ════════════════════════════════════════════════════════════
echo "== B. python zip fallback recreates links =="
ZIP="$W/main.zip"
if [ ! -f "$ZIP" ]; then
  if command -v curl >/dev/null 2>&1 \
     && curl -fSL --max-time 180 "$ZIP_URL" -o "$ZIP" 2>/dev/null; then
    :
  fi
fi
if [ ! -s "$ZIP" ]; then
  echo "  SKIP: could not download $ZIP_URL (no network?) — zip leg not run"
else
  expected_links=$(python3 - "$ZIP" <<'PY'
import stat, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    print(sum(1 for i in z.infolist() if stat.S_ISLNK(i.external_attr >> 16)))
PY
)
  echo "  archive declares $expected_links symlink entries"
  # F-13: the count grows as links are added, so the test derives it from the
  # working tree's own git modes instead of a literal (was 1762 at F-16).
  # The zip is the main-branch archive above, so count main's links, not the
  # branch under test: a branch that deletes links legitimately differs.
  tree_links=$(git -C "$REPO" ls-tree -r origin/main 2>/dev/null | awk '$1 == "120000"' | wc -l | tr -d ' ')
  [ "$tree_links" -gt 0 ] || tree_links=$(git -C "$REPO" ls-files -s | awk '$1 == "120000"' | wc -l | tr -d ' ')
  [ "$expected_links" -eq "$tree_links" ] && ok "the archive carries $tree_links symlink entries (the tree's own count)" \
                                          || bad "archive declares $expected_links symlinks, tree has $tree_links"

  # Run _extract_zip with unzip and ditto unreachable, so only python remains.
  HIDDEN="$W/hidden"; mkdir -p "$HIDDEN"
  for t in unzip ditto; do
    printf '#!/bin/sh\nexit 127\n' > "$HIDDEN/$t"; chmod +x "$HIDDEN/$t"
  done
  DEST="$W/ziptest"; mkdir -p "$DEST"
  # shellcheck disable=SC1090
  ( OC_PLATFORM=linux; PATH="$HIDDEN:$PATH"; . "$W/extract.sh"; \
    _extract_zip "$ZIP" "$DEST" ) >"$W/zip.log" 2>&1
  zip_rc=$?
  [ "$zip_rc" -eq 0 ] && ok "python fallback extraction exit 0" \
                      || bad "python fallback extraction exit $zip_rc (see $W/zip.log)"

  got_links=$(find "$DEST" -type l 2>/dev/null | wc -l | tr -d ' ')
  [ "$got_links" -eq "$tree_links" ] && ok "python fallback yields $tree_links links" \
                                     || bad "python fallback yielded $got_links links, tree has $tree_links"

  # A stand-in is a regular file whose CONTENT is the relative path of a sibling
  # entry AND whose archive mode said 120000. Check by git mode, not by shape.
  stand_ins=$(python3 - "$ZIP" "$DEST" <<'PY'
import os, stat, sys, zipfile
zip_path, dest = sys.argv[1], sys.argv[2]
bad = 0
with zipfile.ZipFile(zip_path) as z:
    for info in z.infolist():
        if not stat.S_ISLNK(info.external_attr >> 16):
            continue
        out = os.path.join(dest, info.filename)
        if not os.path.islink(out):
            bad += 1
print(bad)
PY
)
  [ "$stand_ins" -eq 0 ] && ok "0 text-file stand-ins for link-mode (120000) entries" \
                         || bad "$stand_ins link-mode entries landed as regular files"

  # FAIL-FIRST: plain extractall reproduces the defect on the same archive.
  OLD_DEST="$W/zipold"; mkdir -p "$OLD_DEST"
  python3 - "$ZIP" "$OLD_DEST" <<'PY' 2>/dev/null
import os, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    z.extractall(sys.argv[2])
PY
  old_links=$(find "$OLD_DEST" -type l 2>/dev/null | wc -l | tr -d ' ')
  [ "$old_links" -eq 0 ] && ok "negative control: plain extractall yields 0 links (defect reproduced)" \
                         || bad "negative control did not reproduce: extractall produced $old_links links"
fi

# ═══ C. HASH LEG ═══════════════════════════════════════════════════════════
echo "== C. content hash: default unchanged, v2 sees links =="
OLD_HASH="$W/old-hash.sh"
git -C "$REPO" show "origin/main:scripts/skill-content-hash.sh" > "$OLD_HASH" 2>/dev/null
HASH_FIXTURE="$W/hashskills"; mkdir -p "$HASH_FIXTURE"
for t in 42-personal-assistant-library 22-book-to-persona-coaching-leadership-system; do
  [ -d "$REPO/$t" ] && cp -R "$REPO/$t" "$HASH_FIXTURE/"
done
if [ -s "$OLD_HASH" ]; then
  bash "$OLD_HASH" "$HASH_FIXTURE" 2>/dev/null | grep -v '^__HASH_VERSION__' > "$W/h-old.txt"
  bash "$REPO/scripts/skill-content-hash.sh" "$HASH_FIXTURE" > "$W/h-new.txt"
  if diff -q "$W/h-old.txt" "$W/h-new.txt" >/dev/null; then
    ok "default output is byte-identical to the pre-F-16 script (no box stamp can read as drift)"
  else
    bad "default output changed vs pre-F-16 — a pre-existing stamp would read as drift: $(diff "$W/h-old.txt" "$W/h-new.txt" | head -4 | tr '\n' ' ')"
  fi
  OLD42=$(awk -F'|' '$1=="42-personal-assistant-library"{print $2}' "$W/h-old.txt")
  # F-10 (merged to main) made Skill 42's three entry files real files, so the old
  # script now hashes them; before F-10 it saw only links and printed 'empty'.
  # Either is valid here; what must hold is that the old script printed a result.
  if [ "$OLD42" = "empty" ]; then ok "pre-F-16 hash of skill 42 is 'empty' (links only — the gap)"
  elif [ -n "$OLD42" ]; then ok "pre-F-16 hash of skill 42 is a content hash (F-10 real entry files)"
  else bad "pre-F-16 hash of skill 42 missing from old script output"; fi

  # v2 must change when a link is repointed, and v1 must NOT.
  cp -R "$HASH_FIXTURE" "$W/hashrepoint"
  # Deterministic victim: never CHANGELOG.md, whose target is the repoint target below
  # (repointing it to itself is a no-op, and raw `find` order differs per filesystem).
  victim=$(find "$W/hashrepoint/42-personal-assistant-library" -type l | LC_ALL=C sort | grep -v '/CHANGELOG\.md$' | head -1)
  if [ -n "$victim" ]; then
    old_target=$(readlink "$victim")
    rm "$victim"
    ln -s "../23-ai-workforce-blueprint/department-groups/personal-assistance/42-personal-assistant-library/CHANGELOG.md" "$victim" 2>/dev/null \
      || ln -s "$old_target" "$victim"
    v1a=$(bash "$REPO/scripts/skill-content-hash.sh" "$HASH_FIXTURE" | awk -F'|' '$1=="42-personal-assistant-library"{print $2}')
    v1b=$(bash "$REPO/scripts/skill-content-hash.sh" "$W/hashrepoint" | awk -F'|' '$1=="42-personal-assistant-library"{print $2}')
    v2a=$(bash "$REPO/scripts/skill-content-hash.sh" "$HASH_FIXTURE" --hash-version 2 | awk -F'|' '$1=="42-personal-assistant-library"{print $2}')
    v2b=$(bash "$REPO/scripts/skill-content-hash.sh" "$W/hashrepoint" --hash-version 2 | awk -F'|' '$1=="42-personal-assistant-library"{print $2}')
    [ "$v1a" = "$v1b" ] && ok "v1 cannot see a repointed link (as before)" \
                       || bad "v1 output changed on a repointed link — v1 is not the legacy algorithm"
    [ "$v2a" != "$v2b" ] && ok "v2 detects a repointed link" \
                        || bad "v2 did not detect a repointed link"
  else
    bad "no link found in the 42 fixture — cannot test link sensitivity"
  fi
  # The opt-in version line must be exactly one line and carry the version.
  OC_CONTENT_HASH_EMIT_VERSION=1 bash "$REPO/scripts/skill-content-hash.sh" "$HASH_FIXTURE" --hash-version 2 > "$W/h-v2.txt"
  nver=$(grep -c '^__HASH_VERSION__|2$' "$W/h-v2.txt")
  [ "$nver" -eq 1 ] && ok "__HASH_VERSION__ line emitted once when opted in" \
                    || bad "__HASH_VERSION__ line count is $nver when opted in"
  grep -q '^__TREE_SHA__|' "$W/h-v2.txt" && ok "__TREE_SHA__ remains the final line" \
                                         || bad "__TREE_SHA__ missing from opted-in output"
  bash "$REPO/scripts/skill-content-hash.sh" "$HASH_FIXTURE" > "$W/h-def.txt"
  grep -q '^__HASH_VERSION__' "$W/h-def.txt" && bad "default output emitted __HASH_VERSION__ (would be read as a skill)" \
                                             || ok "default output carries no extra line"
else
  bad "origin/main:scripts/skill-content-hash.sh unavailable — cannot prove default output is unchanged"
fi

# ── the four overlay sites must all be wired ───────────────────────────────
echo "== D. installer wiring =="
sites=$(grep -c '_oc_prepare_overlay_links "' "$REPO/install.sh")
[ "$sites" -ge 4 ] && ok "install.sh wires _oc_prepare_overlay_links at $sites overlay sites (spec names 4)" \
                   || bad "install.sh wires _oc_prepare_overlay_links at only $sites sites, spec names 4"
if grep -nE '^[[:space:]]*[^#]*cp -r ' "$REPO/install.sh" >/dev/null 2>&1; then
  bad "install.sh still runs cp -r (dereferences links on macOS)"
else
  ok "install.sh has no executable cp -r"
fi
grep -q 'os.symlink(target, out)' "$REPO/install.sh" \
  && ok "python fallback recreates links with os.symlink" \
  || bad "python fallback does not call os.symlink"
grep -q 'link stand-ins survived extraction' "$REPO/install.sh" \
  && ok "python fallback asserts zero link stand-ins" \
  || bad "python fallback has no stand-in assertion"

echo
[ "$FAIL" -eq 0 ] && { echo "ALL PASS"; exit 0; } || { echo "FAILURES"; exit 1; }
