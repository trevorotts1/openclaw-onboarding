#!/usr/bin/env bash
# WFC F-08: no directory symlinks under the role library.
#
# The department move left five folder-level aliases inside
# 23-ai-workforce-blueprint/templates/role-library (social-media and four
# _stage1_drafts specialty folders). File-level symlinks are the pattern every
# specialty folder uses; a folder-level link is one hop that os.walk (Python,
# default followlinks=False) does not descend, so the index silently loses
# whole folders. This guard keeps that shape from coming back.
#
# In scope: 23-ai-workforce-blueprint/templates/role-library only.
# Out of scope by design: 22-book-to-persona-coaching-leadership-system/personas,
# a folder link F-15/F-16 make its consumers follow. Flagging it here would
# fight those items.
set -euo pipefail
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"

LIB="23-ai-workforce-blueprint/templates/role-library"
if [ ! -d "$LIB" ]; then
  echo "::error::wfc-no-directory-symlinks: $LIB not found"
  exit 1
fi

# -type l: every symlink; -exec test -d: keep only links that resolve to a directory.
found=$(find "$LIB" -type l -exec test -d {} \; -print | sort)
count=$(printf '%s' "$found" | grep -c . || true)

if [ "$count" -ne 0 ]; then
  echo "::error::wfc-no-directory-symlinks: $count directory symlink(s) under $LIB"
  printf '%s\n' "$found" | sed 's/^/  DIR-LINK /'
  echo "Replace each with a real folder holding one relative symlink per entry."
  exit 1
fi

echo "OK: 0 directory symlinks under $LIB"
