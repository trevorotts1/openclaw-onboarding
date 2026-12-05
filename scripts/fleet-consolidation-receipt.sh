#!/usr/bin/env bash
# fleet-consolidation-receipt.sh — section 17 step 3 per-box before/after receipt (row F-02).
#
# READ ONLY. Prints SHA-256 hashes, counts and booleans. It NEVER prints file
# contents, model settings, environment values or credentials.
#
#   scripts/fleet-consolidation-receipt.sh --workspace <path> > before.txt
#   ... roll the box ...
#   scripts/fleet-consolidation-receipt.sh --workspace <path> > after.txt
#   scripts/fleet-consolidation-receipt.sh --compare before.txt after.txt   # exit 0 = match
#
# Covered, in section 17 step 3 order:
#   1. list + SHA-256 of every file under <workspace>/zero-human-company/<company>/departments/
#   2. .workforce-build-state.json interviewComplete + completion digest
#   3. SHA-256 of openclaw.json and the environment stores
#   4. CC counts: non-archived workspaces, sops, sop_embeddings (SQLite opened read-only)
#   5. board: departments shown, specialty reachability, custom departments
#
# Optional env overrides (paths only; no values are read or printed):
#   FCR_WORKSPACE  FCR_STATE  FCR_CONFIG  FCR_ENV_FILES  FCR_CC_DB  FCR_GROUPS
# FCR_ENV_FILES is a colon-separated list of env-store paths.
#
# POSIX sh/bash + python3 standard library only. No writes to the box.

set -u
LC_ALL=C
export LC_ALL

PROG=$(basename "$0")
SELF_DIR=$(cd "$(dirname "$0")" && pwd)
LAYOUT_PY="${FCR_LAYOUT:-$SELF_DIR/../23-ai-workforce-blueprint/scripts/department_layout.py}"

usage() {
  cat <<'EOF'
usage: fleet-consolidation-receipt.sh --workspace <path>
       fleet-consolidation-receipt.sh --compare <before-receipt> <after-receipt>

  --workspace <path>   box root holding zero-human-company/<company>/departments
                       (falls back to <path>/departments)
  --compare A B        byte-compare two saved receipts; exit 0 when they match,
                       exit 1 when they differ (nothing is written)
EOF
}

die() { printf '%s: %s\n' "$PROG" "$1" >&2; exit 2; }

hash_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    python3 -I - "$1" <<'PY'
import hashlib, sys
h = hashlib.sha256()
with open(sys.argv[1], "rb") as f:
    for b in iter(lambda: f.read(1 << 20), b""):
        h.update(b)
print(h.hexdigest())
PY
  fi
}

first_file() {
  for c in "$@"; do [ -n "$c" ] && [ -f "$c" ] && { printf '%s\n' "$c"; return 0; }; done
  return 1
}

first_dir() {
  for c in "$@"; do [ -n "$c" ] && [ -d "$c" ] && { printf '%s\n' "$c"; return 0; }; done
  return 1
}

# ---------- compare mode ----------
MODE=receipt
WS=${FCR_WORKSPACE:-}
WS_EXPLICIT=0
[ -n "$WS" ] && WS_EXPLICIT=1
A=""; B=""
while [ $# -gt 0 ]; do
  case "$1" in
    --workspace) [ $# -ge 2 ] || die "--workspace needs a path"; WS=$2; WS_EXPLICIT=1; shift 2 ;;
    --workspace=*) WS=${1#*=}; WS_EXPLICIT=1; shift ;;
    --compare) [ $# -ge 3 ] || die "--compare needs two receipt files"; MODE=compare; A=$2; B=$3; shift 3 ;;
    -h|--help) usage; exit 0 ;;
    *) printf '%s: unknown argument: %s\n' "$PROG" "$1" >&2; usage >&2; exit 2 ;;
  esac
done

if [ "$MODE" = compare ]; then
  [ -f "$A" ] || die "before receipt not found: $A"
  [ -f "$B" ] || die "after receipt not found: $B"
  rc=0
  if ! cmp -s <(sed '/^\[board\]$/,$d' "$A") <(sed '/^\[board\]$/,$d' "$B"); then
    printf 'DIFFER\n' >&2
    diff -u <(sed '/^\[board\]$/,$d' "$A") <(sed '/^\[board\]$/,$d' "$B") 2>/dev/null | head -n 40 >&2 || true
    rc=1
  fi
  if ! grep -qx 'departments_shown: 10' "$B" || ! grep -qx 'specialties_duplicated: 0' "$B"; then
    printf 'BOARD: the after receipt does not show ten departments with no duplicated specialty\n' >&2
    rc=1
  fi
  [ $rc -eq 0 ] && printf 'MATCH\n'
  exit $rc
fi

# ---------- resolve paths ----------
if [ -z "$WS" ]; then
  WS=$(first_dir "$HOME/Downloads/openclaw-master-files" /data/openclaw-master-files "$HOME/.openclaw" || true)
  [ -n "$WS" ] || WS=$HOME/.openclaw
fi
[ -d "$WS" ] || die "workspace not found: $WS"
# A workspace passed explicitly is measured on its own; $HOME defaults apply only
# when the tool resolves the box root itself.
HOME_OK=0
[ "$WS_EXPLICIT" = 0 ] && HOME_OK=1

DEPTS_LIST=()
if [ -d "$WS/zero-human-company" ]; then
  for d in "$WS"/zero-human-company/*/departments; do
    [ -d "$d" ] && DEPTS_LIST+=("$d")
  done
fi
if [ ${#DEPTS_LIST[@]} -eq 0 ] && [ -d "$WS/departments" ]; then
  DEPTS_LIST=("$WS/departments")
fi

STATE=$(first_file "${FCR_STATE:-}" \
  "$WS/.workforce-build-state.json" \
  "$WS/workspace/.workforce-build-state.json" \
  $( [ "$HOME_OK" = 1 ] && printf '%s\n' "$HOME/.openclaw/workspace/.workforce-build-state.json" ) || true)

CONFIG=$(first_file "${FCR_CONFIG:-}" \
  "$WS/openclaw.json" \
  "$WS/.openclaw/openclaw.json" \
  $( [ "$HOME_OK" = 1 ] && printf '%s\n' "$HOME/.openclaw/openclaw.json" ) || true)

ENV_FILES=()
if [ -n "${FCR_ENV_FILES:-}" ]; then
  _oldifs=$IFS; IFS=:
  for p in $FCR_ENV_FILES; do [ -n "$p" ] && ENV_FILES+=("$p"); done
  IFS=$_oldifs
else
  for p in "$WS/.env" "$WS/.openclaw/.env" "$WS/.openclaw/secrets/.env"; do
    [ -f "$p" ] && ENV_FILES+=("$p")
  done
  if [ "$HOME_OK" = 1 ]; then
    for p in "$HOME/.openclaw/.env" "$HOME/.openclaw/secrets/.env"; do
      [ -f "$p" ] && ENV_FILES+=("$p")
    done
  fi
fi
# dedupe, preserve deterministic order (bash 3.2 safe)
if [ ${#ENV_FILES[@]} -gt 0 ]; then
  _dedup=()
  for p in "${ENV_FILES[@]}"; do
    _seen=0
    if [ ${#_dedup[@]} -gt 0 ]; then
      for q in "${_dedup[@]}"; do
        [ "$p" = "$q" ] && { _seen=1; break; }
      done
    fi
    [ $_seen -eq 0 ] && _dedup+=("$p")
  done
  ENV_FILES=("${_dedup[@]}")
fi

CC_DB=$(first_file "${FCR_CC_DB:-}" "${DATABASE_PATH:-}" \
  "$WS/command-center.db" \
  "$WS/mission-control.db" \
  "$WS/data/mission-control.db" \
  $( [ "$HOME_OK" = 1 ] && printf '%s\n' "$HOME/blackceo-command-center/mission-control.db" ) \
  $( [ "$HOME_OK" = 1 ] && printf '%s\n' "$HOME/blackceo-command-center/data/mission-control.db" ) \
  $( [ "$HOME_OK" = 1 ] && printf '%s\n' "$HOME/.openclaw/command-center/mission-control.db" ) || true)

GROUPS_PATH=$(first_file "${FCR_GROUPS:-}" \
  "$WS/skills/23-ai-workforce-blueprint/department-groups.json" \
  "$WS/.openclaw/skills/23-ai-workforce-blueprint/department-groups.json" \
  "$WS/23-ai-workforce-blueprint/department-groups.json" \
  $( [ "$HOME_OK" = 1 ] && printf '%s\n' "$HOME/.openclaw/skills/23-ai-workforce-blueprint/department-groups.json" ) || true)
if [ -z "$GROUPS_PATH" ]; then
  GROUPS_PATH=$(first_dir "${FCR_GROUPS:-}" \
    "$WS/skills/23-ai-workforce-blueprint/department-groups.d" \
    "$WS/.openclaw/skills/23-ai-workforce-blueprint/department-groups.d" \
    "$WS/23-ai-workforce-blueprint/department-groups.d" \
    $( [ "$HOME_OK" = 1 ] && printf '%s\n' "$HOME/.openclaw/skills/23-ai-workforce-blueprint/department-groups.d" ) || true)
fi

# ---------- emit ----------
printf 'FLEET-CONSOLIDATION-RECEIPT v1\n'
printf 'workspace: %s\n' "$WS"

# 1. departments: file list + hash, then count and a digest over the listing
if [ ${#DEPTS_LIST[@]} -eq 0 ]; then
  printf '\n[departments] ABSENT\n'
else
  for root in "${DEPTS_LIST[@]}"; do
    label=$(basename "$(dirname "$root")")
    [ "$root" = "$WS/departments" ] && label="workspace"
    printf '\n[departments] %s\n' "$label"
    # Same exclusions as workforce_completion.py (DEPT_RUNTIME_DIRS and
    # RUNTIME_FILE_NAMES): runtime folders and the agents' own memory and
    # instruction files are rewritten by normal work and by every roll, so
    # hashing them makes a live box report a false mismatch. Keep these two
    # lists identical to the completion proof; test_fleet_consolidation_receipt.py
    # asserts that they are.
    EXCLUDE_DIRS="memory conversational-logs logs artifacts runs scripts intake fish-audio release-matrix contract"
    EXCLUDE_FILES="MEMORY.md HEARTBEAT.md AGENTS.md TOOLS.md USER.md persona-matrix.md dept-default-models.json"
    python3 -I - "$root" "$EXCLUDE_DIRS" "$EXCLUDE_FILES" <<'PY'
import hashlib, os, sys
root = sys.argv[1]
ex_dirs = set(sys.argv[2].split())
ex_files = set(sys.argv[3].split())
rows = []
for dirpath, dirnames, filenames in os.walk(root):
    dirnames.sort()
    for name in sorted(filenames):
        p = os.path.join(dirpath, name)
        if os.path.islink(p) or not os.path.isfile(p):
            continue
        rel = os.path.relpath(p, root).replace(os.sep, "/")
        parts = rel.split("/")
        # parts[0] is the department; parts[1] is the subfolder (completion proof
        # skips runtime subfolders at the same depth).
        if len(parts) > 2 and parts[1].lower() in ex_dirs:
            continue
        if name in ex_files:
            continue
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        rows.append((rel, h.hexdigest()))
rows.sort()
dig = hashlib.sha256()
for rel, hexd in rows:
    line = "%s  %s\n" % (hexd, rel)
    sys.stdout.write(line)
    dig.update(line.encode())
print("count: %d" % len(rows))
print("listing_digest: %s" % dig.hexdigest())
PY
  done
fi

# 2. workforce build state: interviewComplete + completion digest (hash only)
if [ -z "$STATE" ]; then
  printf '\n[state] ABSENT\n'
else
  printf '\n[state] %s\n' "$STATE"
  python3 -I - "$STATE" <<'PY'
import json, sys
p = sys.argv[1]
try:
    with open(p, encoding="utf-8") as f:
        data = json.load(f)
except Exception:
    print("interviewComplete: unreadable")
    print("completion_digest: absent")
    sys.exit(0)
ic = data.get("interviewComplete") if isinstance(data, dict) else None
print("interviewComplete: " + ("true" if ic is True else "false" if ic is False else "absent"))
bav = data.get("buildArtifactVerification") if isinstance(data, dict) else None
digest = bav.get("digest") if isinstance(bav, dict) else None
print("completion_digest: " + (digest if isinstance(digest, str) and digest else "absent"))
PY
fi

# 3. openclaw.json and env stores: SHA-256 only, values never read or printed
if [ -z "$CONFIG" ]; then
  printf '\n[config] ABSENT\n'
else
  printf '\n[config] %s\n' "$CONFIG"
  printf 'openclaw_json_sha256: %s\n' "$(hash_file "$CONFIG")"
fi

if [ ${#ENV_FILES[@]} -eq 0 ]; then
  printf '\n[env] ABSENT\n'
else
  for p in "${ENV_FILES[@]}"; do
    printf '\n[env] %s\n' "$p"
    printf 'env_store_sha256: %s\n' "$(hash_file "$p")"
  done
fi

# 4. CC counts from a read-only SQLite connection
if [ -z "$CC_DB" ]; then
  printf '\n[cc] ABSENT\n'
  printf 'workspaces_non_archived: absent\nsops: absent\nsop_embeddings: absent\n'
else
  printf '\n[cc] %s\n' "$CC_DB"
  python3 -I - "$CC_DB" <<'PY'
import sqlite3, sys
p = sys.argv[1]
queries = [
    ("workspaces_non_archived", "SELECT count(*) FROM workspaces WHERE archived_at IS NULL"),
    ("sops", "SELECT count(*) FROM sops"),
    ("sop_embeddings", "SELECT count(*) FROM sop_embeddings"),
]
try:
    con = sqlite3.connect("file:%s?mode=ro" % p, uri=True)
except Exception:
    for key, _ in queries:
        print("%s: absent" % key)
    sys.exit(0)
try:
    con.execute("SELECT 1")
    for key, sql in queries:
        try:
            print("%s: %s" % (key, con.execute(sql).fetchone()[0]))
        except Exception:
            print("%s: absent" % key)
finally:
    con.close()
PY
fi

# 5. board: ten departments, specialty reachability, custom departments
printf '\n[board]\n'
if [ -z "$GROUPS_PATH" ]; then
  printf 'department_groups: ABSENT\n'
  printf 'departments_shown: absent\nspecialties_reachable: absent\nspecialties_duplicated: absent\n'
  printf 'custom_departments: unknown\n'
else
  printf 'department_groups: %s\n' "$GROUPS_PATH"
  deptarg=""
  [ ${#DEPTS_LIST[@]} -gt 0 ] && deptarg=${DEPTS_LIST[0]}
  python3 -I - "$GROUPS_PATH" "$deptarg" "$LAYOUT_PY" <<'PY'
import json, os, sys
from collections import Counter

src, dept_root, layout_py = sys.argv[1], sys.argv[2], (sys.argv[3] if len(sys.argv) > 3 else "")

items = []
if os.path.isdir(src):
    for name in sorted(os.listdir(src)):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(src, name), encoding="utf-8") as f:
                obj = json.load(f)
        except Exception:
            continue
        if isinstance(obj, dict):
            items.append(obj)
        elif isinstance(obj, list):
            items.extend(x for x in obj if isinstance(x, dict))
else:
    try:
        with open(src, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = None
    if isinstance(data, dict):
        for key in ("departments", "groups"):
            if isinstance(data.get(key), list):
                items = [x for x in data[key] if isinstance(x, dict)]
                break
            if isinstance(data.get(key), dict):
                items = [x for x in data[key].values() if isinstance(x, dict)]
                break
        else:
            items = [v for v in data.values() if isinstance(v, dict)]
    elif isinstance(data, list):
        items = [x for x in data if isinstance(x, dict)]

ids = []
specialties = []
shipped = set()
for it in items:
    gid = it.get("id") or it.get("department") or it.get("slug")
    if gid:
        ids.append(gid)
    for key in ("specialties", "industry", "library_only", "compatibility"):
        val = it.get(key) or []
        if isinstance(val, dict):
            val = list(val.keys())
        for x in val:
            if isinstance(x, str):
                shipped.add(x)
            elif isinstance(x, dict):
                v = x.get("id") or x.get("slug") or x.get("name")
                if v:
                    shipped.add(v)
    sp = it.get("specialties") or []
    if isinstance(sp, dict):
        sp = list(sp.keys())
    for s in sp:
        if isinstance(s, str):
            specialties.append(s)
        elif isinstance(s, dict):
            v = s.get("id") or s.get("slug") or s.get("name")
            if v:
                specialties.append(v)

uniq = set(specialties)
dupes = [k for k, v in Counter(specialties).items() if v > 1]
print("departments_shown: %d" % len(ids))
print("specialties_reachable: %d" % len(uniq))
print("specialties_duplicated: %d" % len(dupes))
if dept_root and os.path.isdir(dept_root):
    # One reader for every layout: specialties, not department containers, so
    # an old flat box and a migrated box report the same custom departments.
    specs = []
    if layout_py and os.path.isfile(layout_py):
        try:
            sys.path.insert(0, os.path.dirname(layout_py))
            from department_layout import iter_specialties
            specs = sorted(s for _d, s, _r in iter_specialties(dept_root))
        except Exception:
            specs = []
    if not specs:
        specs = sorted(d for d in os.listdir(dept_root)
                       if os.path.isdir(os.path.join(dept_root, d)))
    custom = [d for d in specs if d not in ids and d not in shipped]
    extra = (" (" + ", ".join(custom) + ")") if custom else ""
    print("custom_departments: %d%s" % (len(custom), extra))
else:
    print("custom_departments: unknown")
PY
fi
