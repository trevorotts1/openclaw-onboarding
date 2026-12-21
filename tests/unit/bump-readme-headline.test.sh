#!/usr/bin/env bash
# bump-version.sh step 13 must write the README banner headline from the target
# release's CHANGELOG title as a NEW row, never by renumbering or rewriting the
# previous release's row (the defect that put v28.0.23 words under v28.0.25),
# must be idempotent on re-run, and must leave the banner alone when the
# CHANGELOG entry does not exist yet. Runs the real bumper in a throwaway fixture.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
FIX="$(mktemp -d "${TMPDIR:-/tmp}/bump-readme-headline.XXXXXX")"
trap 'rm -rf "$FIX"' EXIT

FAILURES=0
ok()  { echo "  ok: $1"; }
bad() { echo "  FAIL: $1"; FAILURES=$((FAILURES + 1)); }

START="v1.0.0"; TARGET="v99.44.7"
OLD_ROW='> **v1.0.0 - Old release words.** See the CHANGELOG entry for each fix.'
NEW_ROW='> **v99.44.7 - New release words.** See the CHANGELOG entry for each fix.'

build_fixture() {
  rm -rf "$FIX"/* "$FIX"/.[!.]* 2>/dev/null || true
  mkdir -p "$FIX/scripts" "$FIX/23-ai-workforce-blueprint/templates/role-library"
  cp "$REPO_ROOT/scripts/bump-version.sh" "$REPO_ROOT/scripts/version-markers.json" \
     "$REPO_ROOT/scripts/check-readme-current-release.sh" "$FIX/scripts/"
  echo "$START" > "$FIX/version"
  printf '#!/usr/bin/env bash\nONBOARDING_VERSION="%s"\n' "$START" > "$FIX/install.sh"
  printf '#!/usr/bin/env bash\n#  %s\nONBOARDING_VERSION="%s"\n' "$START" "$START" > "$FIX/update-skills.sh"
  printf 'Update to **%s** now.\n' "$START" > "$FIX/DIRECT-TO-AGENT-UPDATE-MESSAGE.md"
  printf '{\n  "onboardingVersion": "%s",\n  "commandCenter": {"pinnedTag": "v7.0.0"}\n}\n' "$START" > "$FIX/cc-compat.json"
  printf '%s\n' "${START#v}" > "$FIX/23-ai-workforce-blueprint/skill-version.txt"
  printf -- '---\nname: blueprint\nversion: %s\n---\n' "${START#v}" > "$FIX/23-ai-workforce-blueprint/SKILL.md"
  printf '{\n  "version": "%s"\n}\n' "${START#v}" > "$FIX/23-ai-workforce-blueprint/templates/role-library/_index.json"
  cat > "$FIX/README.md" <<EOF
# Repo

> **Skill 75 v2.9.98 - not a release headline.**

$OLD_ROW
>
> **v0.9.0 - Older release.** Paired Command Center: **v7.0.0**.

Runs this repo at $START.

Current Version: $START

## Current release: $START
EOF
}

bump() { (cd "$FIX" && bash scripts/bump-version.sh "$TARGET") >"$FIX/bump.log" 2>&1; }
count() { grep -cF -- "$1" "$FIX/README.md"; }

echo "== 1. new release with its CHANGELOG entry: new row on top, old rows kept =="
build_fixture
printf '## [%s]  -  2026-01-02  -  New release words\n\n- x\n\n## [%s]  -  2026-01-01  -  Old release words\n' \
  "$TARGET" "$START" > "$FIX/CHANGELOG.md"
bump || { bad "bump exited non-zero"; sed 's/^/    /' "$FIX/bump.log"; }
[ "$(count "$OLD_ROW")" = 1 ] && ok "previous release row survives byte-identical" || bad "previous release row was rewritten or removed"
[ "$(count '> **v0.9.0 - Older release.**')" = 1 ] && ok "older row kept" || bad "older row lost"
[ "$(count "$NEW_ROW")" = 1 ] && ok "new release row written once" || bad "new release row missing"
first=$(grep -m1 -E '^> \*\*v[0-9]' "$FIX/README.md")
[ "$first" = "$NEW_ROW" ] && ok "new row is the first headline" || bad "first headline is: $first"
(cd "$FIX" && bash scripts/check-readme-current-release.sh) >"$FIX/check.log" 2>&1 \
  && ok "check-readme-current-release.sh passes" || { bad "check failed"; sed 's/^/    /' "$FIX/check.log"; }

echo "== 2. re-run for the same release is idempotent =="
before=$(shasum -a 256 "$FIX/README.md")
bump
[ "$(shasum -a 256 "$FIX/README.md")" = "$before" ] && ok "README unchanged on re-run" || { bad "re-run changed README"; head -12 "$FIX/README.md"; }

echo "== 3. no CHANGELOG entry yet: banner headline untouched =="
build_fixture
printf '## [%s]  -  2026-01-01  -  Old release words\n' "$START" > "$FIX/CHANGELOG.md"
bump
[ "$(count "$OLD_ROW")" = 1 ] && ok "old row not renumbered" || bad "old row renumbered over old words"
grep -q '^## Current release: v99.44.7' "$FIX/README.md" && ok "heading still rolled" || bad "heading not rolled"

echo ""
[ "$FAILURES" -eq 0 ] && echo "bump-readme-headline.test.sh: all passed" || echo "bump-readme-headline.test.sh: $FAILURES failed"
[ "$FAILURES" -eq 0 ]
