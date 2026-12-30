#!/usr/bin/env bash
# Drama / microdrama routing guard (sections 67 and 68).
#
# A drama or microdrama request must never route to a mini-movie / MMCS system:
# the words belong to Skill 75 (drama-song-ad-factory) in its own description and
# route boundaries, the workforce routing map (skill-department-map.json), the
# video role SOPs, Skill 47 (movie-producer) and the native-skill-invocation
# doctrine. The test is RED on main 63e792c9447a and GREEN with the fix.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
(
echo "--- step: Drama / microdrama routing test"
set -e
fg_step='Drama / microdrama routing test'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards drama-microdrama-routing: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 tests/unit/drama-microdrama-routing.test.py
)
