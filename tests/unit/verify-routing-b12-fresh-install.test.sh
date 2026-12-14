#!/usr/bin/env bash
# B12: verify-routing.sh must not FATAL on a fresh install for gates whose
# subject does not exist yet.
#   G3b: ceo-routing-doctrine plugin is installed by install.sh/update-skills.sh
#        AFTER the first verify-routing run. Dist missing + plugin not enabled
#        in openclaw.json = NOT-YET-APPLICABLE, not FATAL. Plugin enabled but
#        dist missing/stale = FATAL (real defect on a mature box).
#   G6:  mission-control.db missing (Command Center not installed yet) or
#        present-but-unmigrated (no workspaces table) = NOT-YET-APPLICABLE.
#        The resolver must never hand back Path("")/"." (Path("").exists() is
#        True) — that produced "could not query mission-control.db: unable to
#        open database file" and apply-routing-fix "found at: ." on fresh boxes.
#        DB migrated but zero department rows stays FATAL (Layer 4 seeding
#        genuinely did not run).
set -uo pipefail
HERE="$(cd "$(dirname "$0")/../.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
[ -f /data/.openclaw/openclaw.json ] && { echo "SKIP: /data/.openclaw exists on this machine"; exit 0; }
mkdir -p "$T/.openclaw/workspace"
printf '{"agents":{"defaults":{"workspace":"%s/.openclaw/workspace"}}}\n' "$T" > "$T/.openclaw/openclaw.json"
printf '<!-- ROLE_DISCIPLINE_V1 -->\nCEO_ROUTING_NO_LOOPHOLES_V4_3\n' > "$T/.openclaw/workspace/AGENTS.md"
printf 'CEO_ORCHESTRATOR_RULE_V4_3\n' > "$T/.openclaw/workspace/SOUL.md"
DIST_DIR="$T/.openclaw/extensions/ceo-routing-doctrine/dist"
DB_DIR="$T/projects/command-center"
fail=0
vr() { HOME="$T" PATH="/usr/bin:/bin" bash "$HERE/scripts/verify-routing.sh" 2>&1; }
# NOT-YET-APPLICABLE outcomes print as INFO, so drop the "checking" INFO lines
# and take the first outcome line (PASS/FATAL/INFO) for the gate.
gate() { vr | grep -E "PASS|FATAL|INFO" | grep "$1:" | grep -v "INFO  $1: checking" | head -1; }
chk() { # chk <label> <gate-line> <must-contain> <must-not-contain>
  case "$2" in
    *"$3"*) case "$2" in *"$4"*) echo "FAIL: $1: [$2] must not contain [$4]"; fail=1;; *) echo "ok: $1";; esac ;;
    *) echo "FAIL: $1: [$2] lacks [$3]"; fail=1 ;;
  esac
}

# A: fresh box — no plugin dist, plugin not enabled, no CC db.
out="$(gate G3b)"; chk "A G3b fresh is NOT-YET-APPLICABLE" "$out" "NOT-YET-APPLICABLE" "FATAL"
out="$(gate G6)";  chk "A G6 fresh is NOT-YET-APPLICABLE" "$out" "NOT-YET-APPLICABLE" "FATAL"
case "$out" in *"could not query"*) echo "FAIL: A G6 still queries DB sentinel: $out"; fail=1;; *) echo "ok: A G6 no sentinel query";; esac

# B: plugin enabled in config but dist missing -> real FATAL.
python3 - "$T/.openclaw/openclaw.json" <<'PY'
import json, sys
p = sys.argv[1]; cfg = json.load(open(p))
cfg["plugins"] = {"entries": {"ceo-routing-doctrine": {"enabled": True}}}
json.dump(cfg, open(p, "w"))
PY
out="$(gate G3b)"; chk "B G3b enabled-but-no-dist is FATAL" "$out" "FATAL" "NOT-YET-APPLICABLE"

# C: dist present with (V4.3) heading -> PASS.
mkdir -p "$DIST_DIR"; printf '// CEO Routing Doctrine (V4.3)\n' > "$DIST_DIR/index.js"
out="$(gate G3b)"; chk "C G3b dist with heading PASS" "$out" "PASS" "FATAL"

# D: dist present, stale heading -> FATAL.
printf '// old doctrine (V4.2)\n' > "$DIST_DIR/index.js"
out="$(gate G3b)"; chk "D G3b stale dist is FATAL" "$out" "FATAL" "NOT-YET-APPLICABLE"

# E: DB present + migrated + one department row -> G6 PASS.
mkdir -p "$DB_DIR"
python3 - "$DB_DIR/mission-control.db" <<'PY'
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
c.execute("CREATE TABLE workspaces (id TEXT)")
c.execute("INSERT INTO workspaces VALUES ('sales')")
c.commit(); c.close()
PY
out="$(gate G6)"; chk "E G6 seeded DB PASS" "$out" "PASS" "FATAL"

# F: DB present but unmigrated (no workspaces table) -> NOT-YET-APPLICABLE.
python3 - "$DB_DIR/mission-control.db" <<'PY'
import os, sys
os.remove(sys.argv[1]); open(sys.argv[1], "w").close()
PY
out="$(gate G6)"; chk "F G6 unmigrated DB is NOT-YET-APPLICABLE" "$out" "NOT-YET-APPLICABLE" "FATAL"

# G: DB migrated, zero department rows -> FATAL (seeding genuinely missing).
python3 - "$DB_DIR/mission-control.db" <<'PY'
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
c.execute("CREATE TABLE workspaces (id TEXT)")
c.commit(); c.close()
PY
out="$(gate G6)"; chk "G G6 zero departments FATAL" "$out" "zero department" "NOT-YET-APPLICABLE"

exit $fail
