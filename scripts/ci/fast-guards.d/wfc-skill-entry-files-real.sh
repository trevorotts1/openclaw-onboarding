#!/usr/bin/env bash
# F-10 (I-15): no numbered skill's entry files are symlinks.
#
# The department move left Skill 42's SKILL.md, INSTALL.md and skill-version.txt
# as symlinks at the skill root pointing into department-groups/. OpenClaw lists
# a skill by reading its SKILL.md at the root, and the installer copies the
# numbered skill folder item by item, so an entry file that is a link is a
# skill that may not list and may not read. F-10 swapped the direction: the real
# file lives at <NN>-skill/, and only SOP content (not the entry files) is
# mirrored into the department tree.
#
# Fails when SKILL.md, INSTALL.md or skill-version.txt under any [0-9][0-9]-*
# skill directory is a symbolic link, or when the file exists as a link that
# does not resolve.
set -uo pipefail
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"

fail=0
checked=0
for dir in [0-9][0-9]-*/; do
  [ -d "$dir" ] || continue
  case "$(basename "$dir")" in *ARCHIVED*) continue ;; esac
  for name in SKILL.md INSTALL.md skill-version.txt; do
    path="$dir$name"
    [ -e "$path" ] || [ -L "$path" ] || continue
    checked=$((checked + 1))
    if [ -L "$path" ]; then
      echo "FAIL entry file is a symlink: $path -> $(readlink "$path")"
      fail=1
      continue
    fi
    if [ ! -f "$path" ]; then
      echo "FAIL entry file is not a regular file: $path"
      fail=1
    fi
  done
done

echo "wfc-skill-entry-files-real: checked=$checked symlinked=$fail"
[ "$fail" -eq 0 ] && echo "PASS every numbered skill's SKILL.md, INSTALL.md and skill-version.txt is a real file"
exit "$fail"
