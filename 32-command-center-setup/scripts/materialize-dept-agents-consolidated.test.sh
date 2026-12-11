#!/bin/bash
# materialize-dept-agents-consolidated.test.sh — CANARY C3 proof.
#
# Consolidated fixture (convert receipt retires dept-audio, journal marks
# dept-graphics deleted): materialize adds ZERO of them, heads (dept-creative-media)
# still register. Unconsolidated fixture (no receipt, no journal): behaviour
# unchanged — every folder registers. Guard: retired row passes as correct,
# custom missing row still fails.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
MAT="$REPO_ROOT/32-command-center-setup/scripts/materialize-dept-agents.sh"
GUARD="$REPO_ROOT/32-command-center-setup/scripts/guard-department-runtime-parity.py"
fail() { echo "[FAIL] $*" >&2; exit 1; }
pass() { echo "[PASS] $*"; }
bash -n "$MAT" || fail "bash -n materialize failed"
python3 -m py_compile "$GUARD" || fail "py_compile guard failed"
pass "syntax"

setup() {
  local tmp; tmp="$(mktemp -d)"
  mkdir -p "$tmp/.openclaw/workspace/departments/audio" \
           "$tmp/.openclaw/workspace/departments/graphics" \
           "$tmp/.openclaw/workspace/departments/creative-media" \
           "$tmp/.openclaw/state"
  for d in audio graphics creative-media; do echo x > "$tmp/.openclaw/workspace/departments/$d/role-definition.md"; done
  printf '{"interviewComplete": true, "companySlug": "c3box"}' > "$tmp/.openclaw/workspace/.workforce-build-state.json"
  printf '{"agents":{"entries":{"main":{"name":"CEO"}}}}' > "$tmp/.openclaw/openclaw.json"
  printf '%s' "$tmp"
}
set_receipt() { printf '{"retired":[{"id":"dept-audio","done":true}]}' > "$1/.openclaw/workspace/.core-company-convert.receipt.json"; }
set_journal() {
  python3 -c "
import sqlite3,sys
con=sqlite3.connect(sys.argv[1])
con.execute('CREATE TABLE agent_deletion_journal (agent_id TEXT)')
con.execute(\"INSERT INTO agent_deletion_journal VALUES ('dept-graphics')\")
con.commit(); con.close()
" "$1"
}
ids() { python3 -c "import json,sys; print(','.join(sorted(json.load(open(sys.argv[1])).get('agents',{}).get('entries',{}))))" "$1/.openclaw/openclaw.json"; }

T1="$(setup)"; set_receipt "$T1"; set_journal "$T1/.openclaw/state/openclaw.sqlite"
HOME="$T1" bash "$MAT" >/dev/null 2>&1 || fail "consolidated run nonzero"
case ",$(ids "$T1")," in *,dept-audio,*|*,dept-graphics,*) fail "consolidated fixture registered a retired/journal id: $(ids "$T1")";; esac
case ",$(ids "$T1")," in *,dept-creative-media,*) ;; *) fail "head dept-creative-media missing: $(ids "$T1")";; esac
pass "consolidated fixture: zero retired/journal agents added, head registered ($(ids "$T1"))"

T2="$(setup)"
HOME="$T2" bash "$MAT" >/dev/null 2>&1 || fail "unconsolidated run nonzero"
case ",$(ids "$T2")," in *,dept-audio,*,dept-graphics,*) ;; *) fail "unconsolidated behaviour changed: $(ids "$T2")";; esac
pass "unconsolidated fixture: behaviour unchanged ($(ids "$T2"))"

# Guard fixture: board rows audio (retired), creative-media (live head),
# custom-thing (no runtime, not retired -> must still fail).
G="$(mktemp -d)"; mkdir -p "$G/ws"
python3 -c "
import sqlite3,sys
con=sqlite3.connect(sys.argv[1])
con.execute('CREATE TABLE workspaces (id TEXT, name TEXT, slug TEXT)')
con.execute('CREATE TABLE agents (workspace_id TEXT, name TEXT, role TEXT)')
con.executemany('INSERT INTO workspaces VALUES (?,?,?)', [('audio','Audio','audio'),('cm','Creative Media','creative-media'),('ct','Custom Thing','custom-thing')])
con.commit(); con.close()
" "$G/db.sqlite"
printf '{"agents":{"entries":{"dept-creative-media":{}}}}' > "$G/openclaw.json"
printf '{"retired":[{"id":"dept-audio","done":true}]}' > "$G/receipt.json"
python3 "$GUARD" --db "$G/db.sqlite" --config "$G/openclaw.json" --receipt "$G/receipt.json" >/dev/null 2>&1 \
  && fail "guard passed with custom-thing missing (false green)" || true
OUT="$(python3 "$GUARD" --db "$G/db.sqlite" --config "$G/openclaw.json" --receipt "$G/receipt.json" 2>&1)" || true
echo "$OUT" | grep -q "Custom Thing" || fail "guard did not name custom-thing: $OUT"
echo "$OUT" | grep -q "Audio" && fail "guard still fails retired Audio row: $OUT" || true
sed -i.bak "s/'custom-thing')/'custom-thing')/" "$G/db.sqlite" 2>/dev/null || true
python3 -c "
import sqlite3,sys
con=sqlite3.connect(sys.argv[1]); con.execute(\"DELETE FROM workspaces WHERE slug='custom-thing'\"); con.commit(); con.close()
" "$G/db.sqlite"
python3 "$GUARD" --db "$G/db.sqlite" --config "$G/openclaw.json" --receipt "$G/receipt.json" >/dev/null 2>&1 \
  || fail "guard failed retired-only fixture"
pass "guard: retired row correct, non-retired missing row still fails"
echo "ALL PASS"
