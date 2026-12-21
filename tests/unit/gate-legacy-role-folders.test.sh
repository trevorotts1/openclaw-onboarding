#!/usr/bin/env bash
# tests/unit/gate-legacy-role-folders.test.sh
#
# Roll blockers 29 + 37 (Brandy Adamson, Aurelia Gardner, Christy Staples, Monique Tucker, Lyric):
# the front-door gate (library-gate-check.sh + general-task-check.sh) must not fail on non-role
# folders (doctor-archived, runtime runs/, converter merge copies, thin legacy flat devils-advocate
# files) or on a legacy flat role folder covered by its real <role>--<dept> twin. A REAL role with no
# how-to.md, and a real empty/placeholder file, must still fail.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
H="$HERE/../../scripts/health"
T="$(mktemp -d "${TMPDIR:-/tmp}/gate-legacy-roles.XXXXXX")"; trap 'rm -rf "$T"' EXIT
fails=0
ok()  { echo "ok   - $1"; }
bad() { echo "FAIL - $1"; fails=$((fails + 1)); }
body() { /usr/bin/python3 -c 'print("# Role playbook\n" + "Real authored guidance for this role, step by step.\n" * 90)'; }

build() {  # build <box> : general-task + sales departments, all real
  local b="$1" d
  mkdir -p "$b/departments"; echo '{"yearlyRevenueGoal":1}' > "$b/company-config.json"
  for d in general-task sales; do
    mkdir -p "$b/departments/$d/00-director-of-$d" "$b/departments/$d/01-specialist"
    body > "$b/departments/$d/00-director-of-$d/how-to.md"; body > "$b/departments/$d/01-specialist/how-to.md"
  done
}
gate() {  # gate <box> -> RC, OUT (library gate runs the general-task check too)
  OUT="$(bash "$H/library-gate-check.sh" --workspace "$1" --departments-dir "$1/departments" --company-config "$1/company-config.json" 2>&1)"; RC=$?
}
gt() { OUT="$(bash "$H/general-task-check.sh" --workspace "$1" --departments-dir "$1/departments" 2>&1)"; RC=$?; }
want() {  # want <label> <rc> [pattern-that-must-appear]
  if [ "$RC" = "$2" ] && { [ -z "${3:-}" ] || printf '%s' "$OUT" | /usr/bin/grep -q -E -- "$3"; }; then ok "$1"; else bad "$1 (rc=$RC want $2 /${3:-}/)"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi
}

B="$T/good"; build "$B"; gate "$B"; want "control: good box passes" 0 'RESULT: PASS'

# Brandy Adamson: legacy devils-advocate (IDENTITY/SOP/SOUL, no how-to.md) beside devils-advocate--general-task
B="$T/brandy"; build "$B"; G="$B/departments/general-task"
mkdir -p "$G/devils-advocate" "$G/devils-advocate--general-task"
for f in IDENTITY SOP SOUL; do echo "legacy" > "$G/devils-advocate/$f.md"; done
body > "$G/devils-advocate--general-task/how-to.md"
gt "$B"; want "general-task-check: legacy flat role covered by its --general-task twin" 0 'no-placeholders: PASS'
gate "$B"; want "library gate: same box passes" 0 'RESULT: PASS'
# real role missing how-to.md (no twin) must still fail
mkdir -p "$G/real-role-no-twin"; echo id > "$G/real-role-no-twin/IDENTITY.md"
gt "$B"; want "general-task-check: real role missing how-to.md still FAILs" 1 'real-role-no-twin/how-to.md \(missing\)'
# a twin with an EMPTY how-to.md does not cover the legacy folder
B="$T/emptytwin"; build "$B"; G="$B/departments/general-task"
mkdir -p "$G/foo" "$G/foo--general-task"; echo id > "$G/foo/IDENTITY.md"; : > "$G/foo--general-task/how-to.md"
gt "$B"; want "empty twin does not cover the legacy folder" 1 'foo/how-to.md \(missing\)'
# an ARCHIVED twin (skipped by the gate) does not cover the legacy folder either
B="$T/archtwin"; build "$B"; G="$B/departments/general-task"
mkdir -p "$G/bar" "$G/bar--general-task.doctor-archived.X1"; echo id > "$G/bar/IDENTITY.md"; body > "$G/bar--general-task.doctor-archived.X1/how-to.md"
gt "$B"; want "general-task-check: archived twin does not cover the legacy folder" 1 'bar/how-to.md \(missing\)'
C="$B/departments/sales"; mkdir -p "$C/baz" "$C/baz--sales.doctor-archived.X1"; echo id > "$C/baz/IDENTITY.md"; body > "$C/baz--sales.doctor-archived.X1/how-to.md"
gate "$B"; want "library gate: archived twin does not cover the legacy folder" 1 'baz/how-to.md \(missing how-to.md\)'

# Donna Izzard: HEARTBEAT.md.doctor-archived.<id> inside general-task
B="$T/donna"; build "$B"; G="$B/departments/general-task"
mkdir -p "$G/HEARTBEAT.md.doctor-archived.KE5YqA"; printf '[PENDING - FILL FROM LIBRARY]\n' > "$G/HEARTBEAT.md.doctor-archived.KE5YqA/how-to.md"
gt "$B"; want "general-task-check: doctor-archived folder skipped" 0
gate "$B"; want "library gate: doctor-archived folder skipped" 0 'RESULT: PASS'

# Aurelia Gardner: runtime creative-media/presentations/runs with a scaffold IDENTITY.md
B="$T/aurelia"; build "$B"; C="$B/departments/creative-media"
mkdir -p "$C/00-director-of-creative-media" "$C/presentations/runs" "$C/presentations/01-deck-builder"
mkdir -p "$C/presentations/00-director-of-presentations"; body > "$C/presentations/00-director-of-presentations/how-to.md"
body > "$C/00-director-of-creative-media/how-to.md"; body > "$C/presentations/01-deck-builder/how-to.md"
echo "Generated 2026-09-17" > "$C/presentations/runs/IDENTITY.md"
gate "$B"; want "library gate: presentations/runs runtime folder skipped" 0 'RESULT: PASS'
# a real role beside it with no how-to.md still fails
mkdir -p "$C/presentations/02-real-role"; echo id > "$C/presentations/02-real-role/IDENTITY.md"
gate "$B"; want "library gate: real role missing how-to.md still FAILs" 1 '02-real-role/how-to.md \(missing how-to.md\)'

# Monique Tucker: converter merge copies *.from-<dept>-*.md in flat devils-advocate are skipped
B="$T/monique"; build "$B"; S="$B/departments/sales/devils-advocate"; mkdir -p "$S"; body > "$S/SOP.md"
for k in HEARTBEAT IDENTITY MEMORY SOUL; do echo "tiny" > "$S/$k.from-finance-legal-x.md"; done
gate "$B"; want "library gate: .from- merge copies in devils-advocate skipped" 0 'RESULT: PASS'
# a thin flat devils-advocate SOP with NO real devils-advocate role beside it still fails the floor
echo "Jun 2026 v12 stub, short but real" > "$S/SOP.md"
gate "$B"; want "library gate: thin devils-advocate SOP with no real twin still FAILs" 1 'devils-advocate/SOP.md \(thin'
# Christy Staples: the same thin stub beside a real devils-advocate-<specialty> role is a legacy duplicate
mkdir -p "$B/departments/sales/devils-advocate-sales"; body > "$B/departments/sales/devils-advocate-sales/how-to.md"
gate "$B"; want "library gate: thin legacy devils-advocate SOP beside a real twin passes" 0 'RESULT: PASS'
: > "$S/SOP.md"
gate "$B"; want "library gate: EMPTY devils-advocate SOP.md still FAILs" 1 'devils-advocate/SOP.md \(empty\)'
printf '[PENDING - FILL FROM LIBRARY]\n' > "$S/SOP.md"; echo "real" > "$S/DMAIC.md"; : > "$S/DMAIC.md"
gate "$B"; want "library gate: empty devils-advocate DMAIC file still FAILs" 1 'DMAIC.md \(empty\)'

# Lyric: graphics legacy flat role folders (no how-to.md) beside <role>--<dept> twins
B="$T/lyric"; build "$B"; C="$B/departments/creative-media"
mkdir -p "$C/00-director-of-creative-media" "$C/graphics/logo-designer" "$C/graphics/logo-designer--graphics"
mkdir -p "$C/graphics/00-director-of-graphics"; body > "$C/graphics/00-director-of-graphics/how-to.md"
body > "$C/00-director-of-creative-media/how-to.md"; echo id > "$C/graphics/logo-designer/IDENTITY.md"; body > "$C/graphics/logo-designer--graphics/how-to.md"
gate "$B"; want "library gate: graphics legacy flat role covered by twin" 0 'RESULT: PASS'

echo; [ "$fails" = 0 ] && echo "ALL PASS" || echo "$fails FAILED"; exit "$fails"
