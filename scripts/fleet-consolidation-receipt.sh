#!/usr/bin/env bash
# fleet-consolidation-receipt.sh — section 17 step 3 per-box before/after receipt (row F-02, F-07).
#
# READ ONLY. Prints SHA-256 hashes, counts and booleans. It NEVER prints file
# contents, model settings, environment values or credentials.
#
#   scripts/fleet-consolidation-receipt.sh --workspace <path> > before.txt
#   ... roll the box (the department migration) ...
#   scripts/fleet-consolidation-receipt.sh --workspace <path> > after.txt
#   scripts/fleet-consolidation-receipt.sh --compare before.txt after.txt   # exit 0 = match
#   scripts/fleet-consolidation-receipt.sh --workspace <path> --precheck <sha> > receipt.txt
#   scripts/fleet-consolidation-receipt.sh --done <box-root> [--slug NAME]      # the stop condition
#
# Covered, in section 17 step 3 order:
#   1. list + SHA-256 of every file under <workspace>/zero-human-company/<company>/departments/,
#      at its CANONICAL path: a leading ten-department container segment is dropped,
#      using the F-02 rule (only when the folder really is a department container)
#   2. .workforce-build-state.json interviewComplete + completion digest
#   3. SHA-256 of openclaw.json and the environment stores
#   4. CC counts: non-archived workspaces, sops, sop_embeddings (SQLite opened read-only)
#   5. real on-disk section: real top-level folders, old-path links, dangling links,
#      layout flat|ten, departments_shown counted from the box (never from the shipped JSON)
#   6. board: specialty reachability, custom departments
#
# --compare requires the after receipt to be layout ten with zero dangling links.
# --precheck <sha> makes one `gh api repos/<repo>/commits/<sha>/check-runs` call and
# exits non-zero unless wfc-consolidation-guard, wfc-consolidation-e2e and fast-guards
# are success on that exact commit; the commit is written into the receipt.
# --done is the roll's stop condition (ROW P2): it runs scripts/box-done.py against
# the box and exits 0 only when the box's own converter proves CONSOLIDATED (or the
# interview never completed). Today's roll called a 70-agent box "updated"; this
# makes "the update finished" unable to stand in for "the box is consolidated".
# B5: DONE additionally requires the consolidation proof verdict CONSOLIDATED
# and updater rc 0, both bound to the CURRENT roll (--roll-id / --roll-dir).
# Proof/updater inputs come from --proof-output / --updater-receipt, else
# FCR_BD_PROOF_OUTPUT / FCR_BD_UPDATER_RECEIPT, else the per-roll box defaults
# (state-snapshots/consolidation-proof-<roll>.txt and
# fleet-refresh/bfr/status-<roll>). A stale, paused, unfinished or missing
# input is NOT DONE.
#
# Optional env overrides (paths only; no values are read or printed):
#   FCR_WORKSPACE  FCR_STATE  FCR_CONFIG  FCR_ENV_FILES  FCR_CC_DB  FCR_GROUPS
#   FCR_LAYOUT  FCR_MIGRATE  FCR_REPO  FCR_GH
# FCR_ENV_FILES is a colon-separated list of env-store paths.
#
# POSIX sh/bash + python3 standard library only. No writes to the box.

set -u
LC_ALL=C
export LC_ALL

PROG=$(basename "$0")
SELF_DIR=$(cd "$(dirname "$0")" && pwd)
# Blueprint resolution (C4): try, in order, <root>/23-ai-workforce-blueprint,
# <root>/skills/23-ai-workforce-blueprint, <root>/onboarding/23-ai-workforce-blueprint,
# where <root> is this script's tree first, then the box root candidates.
# Docker /data boxes ship only the second and third layouts.
resolve_blueprint() {
  local cand
  for cand in \
    "$SELF_DIR/../23-ai-workforce-blueprint" \
    "$SELF_DIR/../skills/23-ai-workforce-blueprint" \
    "$SELF_DIR/../onboarding/23-ai-workforce-blueprint" \
    "/data/.openclaw/23-ai-workforce-blueprint" \
    "/data/.openclaw/skills/23-ai-workforce-blueprint" \
    "/data/.openclaw/onboarding/23-ai-workforce-blueprint" \
    "$HOME/.openclaw/23-ai-workforce-blueprint" \
    "$HOME/.openclaw/skills/23-ai-workforce-blueprint" \
    "$HOME/.openclaw/onboarding/23-ai-workforce-blueprint"; do
    [ -d "$cand" ] && { printf '%s\n' "$cand"; return 0; }
  done
  return 1
}
BLUEPRINT_DIR=$(resolve_blueprint || true)
[ -n "$BLUEPRINT_DIR" ] && printf '%s: blueprint: %s\n' "$PROG" "$BLUEPRINT_DIR" >&2
if [ -n "$BLUEPRINT_DIR" ]; then
  LAYOUT_PY="${FCR_LAYOUT:-$BLUEPRINT_DIR/scripts/department_layout.py}"
  MIGRATE_PY="${FCR_MIGRATE:-$BLUEPRINT_DIR/scripts/migrate-departments-to-ten.py}"
  CONVERT_PY="${FCR_CONVERT:-$BLUEPRINT_DIR/scripts/core-company-convert.py}"
else
  LAYOUT_PY="${FCR_LAYOUT:-$SELF_DIR/../23-ai-workforce-blueprint/scripts/department_layout.py}"
  MIGRATE_PY="${FCR_MIGRATE:-$SELF_DIR/../23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py}"
  CONVERT_PY="${FCR_CONVERT:-$SELF_DIR/../23-ai-workforce-blueprint/scripts/core-company-convert.py}"
fi

usage() {
  cat <<'EOF'
usage: fleet-consolidation-receipt.sh --workspace <path> [--precheck <sha>]
       fleet-consolidation-receipt.sh --compare <before-receipt> <after-receipt>
       fleet-consolidation-receipt.sh --done <box-root> [--slug <name>]
           [--roll-id <id>|--roll-dir <dir>]
           [--proof-output <file>] [--updater-receipt <file>]

  --workspace <path>   box root holding zero-human-company/<company>/departments
                       (falls back to <path>/departments)
  --precheck <sha>     one gh api check-runs call for that exact commit; exit
                       non-zero unless wfc-consolidation-guard,
                       wfc-consolidation-e2e and fast-guards are success
  --compare A B        compare two saved receipts; exit 0 when they match and
                       the after receipt is layout ten with zero dangling links,
                       exit 1 otherwise (nothing is written)
  --done <box-root>    the roll's stop condition: scripts/box-done.py asks the
                       box's own converter; exit 0 only on DONE (consolidated
                       with proof CONSOLIDATED and updater rc 0, or the
                       interview never completed), 1 NOT DONE, 2 UNREAD.
                       An unconsolidated box can never be called done.
  --slug <name>        with --done: the name printed on the BOX-DONE line
  --roll-id <id>       with --done: current roll id the proof and updater
                       receipts must belong to (required for DONE on a
                       consolidated box; or pass --roll-dir)
  --roll-dir <dir>     with --done: current roll folder (basename = roll id)
  --proof-output <f>   with --done: saved consolidation-proof verify output
                       for the current roll (default: FCR_BD_PROOF_OUTPUT or
                       <root>/state-snapshots/consolidation-proof-<roll>.txt)
  --updater-receipt <f> with --done: roll job status / JSON receipt with rc
                       for the current roll (default: FCR_BD_UPDATER_RECEIPT
                       or <root>/fleet-refresh/bfr/status-<roll>)

  FCR_REPO overrides owner/repo for --precheck; FCR_GH overrides the gh command.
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
PRECHECK=""
DONE_ROOT=""
DONE_SLUG=""
DONE_PROOF=""
DONE_UPDATER=""
DONE_ROLL_ID=""
DONE_ROLL_DIR=""
A=""; B=""
while [ $# -gt 0 ]; do
  case "$1" in
    --workspace) [ $# -ge 2 ] || die "--workspace needs a path"; WS=$2; WS_EXPLICIT=1; shift 2 ;;
    --workspace=*) WS=${1#*=}; WS_EXPLICIT=1; shift ;;
    --precheck) [ $# -ge 2 ] || die "--precheck needs a commit sha"; PRECHECK=$2; shift 2 ;;
    --precheck=*) PRECHECK=${1#*=}; shift ;;
    --done) [ $# -ge 2 ] || die "--done needs a box root"; MODE=done; DONE_ROOT=$2; shift 2 ;;
    --done=*) MODE=done; DONE_ROOT=${1#*=}; shift ;;
    --slug) [ $# -ge 2 ] || die "--slug needs a name"; DONE_SLUG=$2; shift 2 ;;
    --slug=*) DONE_SLUG=${1#*=}; shift ;;
    --proof-output) [ $# -ge 2 ] || die "--proof-output needs a file"; DONE_PROOF=$2; shift 2 ;;
    --proof-output=*) DONE_PROOF=${1#*=}; shift ;;
    --updater-receipt) [ $# -ge 2 ] || die "--updater-receipt needs a file"; DONE_UPDATER=$2; shift 2 ;;
    --updater-receipt=*) DONE_UPDATER=${1#*=}; shift ;;
    --roll-id) [ $# -ge 2 ] || die "--roll-id needs an id"; DONE_ROLL_ID=$2; shift 2 ;;
    --roll-id=*) DONE_ROLL_ID=${1#*=}; shift ;;
    --roll-dir) [ $# -ge 2 ] || die "--roll-dir needs a dir"; DONE_ROLL_DIR=$2; shift 2 ;;
    --roll-dir=*) DONE_ROLL_DIR=${1#*=}; shift ;;
    --compare) [ $# -ge 3 ] || die "--compare needs two receipt files"; MODE=compare; A=$2; B=$3; shift 3 ;;
    -h|--help) usage; exit 0 ;;
    *) printf '%s: unknown argument: %s\n' "$PROG" "$1" >&2; usage >&2; exit 2 ;;
  esac
done

if [ "$MODE" = done ]; then
  [ -z "$PRECHECK" ] || die "--precheck cannot be combined with --done"
  [ "$WS_EXPLICIT" = 0 ] || die "--workspace cannot be combined with --done"
  BD="$SELF_DIR/box-done.py"
  [ -f "$BD" ] || die "box-done.py not found beside this script: $BD"
  # box-done.py reads FCR_BD_CONVERT; point it at the resolved blueprint so a
  # /data-layout box does not fail UNREAD on the converter path.
  export FCR_BD_CONVERT="${FCR_BD_CONVERT:-$CONVERT_PY}"
  set -- --root "$DONE_ROOT"
  [ -n "$DONE_SLUG" ] && set -- "$@" --slug "$DONE_SLUG"
  [ -n "$DONE_ROLL_ID" ] && set -- "$@" --roll-id "$DONE_ROLL_ID"
  [ -n "$DONE_ROLL_DIR" ] && set -- "$@" --roll-dir "$DONE_ROLL_DIR"
  [ -n "$DONE_PROOF" ] && set -- "$@" --proof-output "$DONE_PROOF"
  [ -n "$DONE_UPDATER" ] && set -- "$@" --updater-receipt "$DONE_UPDATER"
  python3 -I "$BD" "$@"
  exit $?
fi

if [ "$MODE" = compare ]; then
  [ -z "$PRECHECK" ] || die "--precheck cannot be combined with --compare"
  [ -f "$A" ] || die "before receipt not found: $A"
  [ -f "$B" ] || die "after receipt not found: $B"
  rc=0
  # The on-disk section and the board are measured, not sealed: the migration is
  # exactly the change from flat to ten, and normal work rewrites the board. They
  # are gated below instead of byte-compared.
  if ! cmp -s <(sed '/^\[disk\]$/,$d' "$A") <(sed '/^\[disk\]$/,$d' "$B"); then
    printf 'DIFFER\n' >&2
    diff -u <(sed '/^\[disk\]$/,$d' "$A") <(sed '/^\[disk\]$/,$d' "$B") 2>/dev/null | head -n 40 >&2 || true
    rc=1
  fi
  if ! grep -qx 'layout: ten' "$B"; then
    printf 'DISK: the after receipt is not the ten-department layout\n' >&2
    rc=1
  fi
  if ! grep -qx 'dangling_links: 0' "$B"; then
    printf 'DISK: the after receipt has dangling old-path links\n' >&2
    rc=1
  fi
  if ! grep -qx 'specialties_duplicated: 0' "$B"; then
    printf 'BOARD: the after receipt duplicates a specialty\n' >&2
    rc=1
  fi
  [ $rc -eq 0 ] && printf 'MATCH\n'
  exit $rc
fi

# ---------- precheck gate (F-07) ----------
if [ -n "$PRECHECK" ]; then
  REPO=${FCR_REPO:-}
  if [ -z "$REPO" ]; then
    _url=$(git -C "$SELF_DIR" config --get remote.origin.url 2>/dev/null || true)
    REPO=$(printf '%s' "$_url" | sed -e 's#^git@github.com:##' -e 's#^https://github.com/##' -e 's#\.git$##')
  fi
  [ -n "$REPO" ] || die "--precheck needs FCR_REPO or a GitHub origin remote"
  GH=${FCR_GH:-gh}
  _runs=$(mktemp "${TMPDIR:-/tmp}/fcr-checks.XXXXXX") || die "cannot create a temp file"
  trap 'rm -f "$_runs"' EXIT INT TERM
  if ! "$GH" api "repos/$REPO/commits/$PRECHECK/check-runs?per_page=100" > "$_runs" 2>/dev/null; then
    printf 'PRECHECK FAIL: gh api repos/%s/commits/%s/check-runs failed\n' "$REPO" "$PRECHECK" >&2
    exit 1
  fi
  if ! python3 -I - "$_runs" <<'PY'
import json, sys
GATES = ("wfc-consolidation-guard", "wfc-consolidation-e2e", "fast-guards")
try:
    with open(sys.argv[1], encoding="utf-8") as f:
        data = json.load(f)
except Exception:
    print("PRECHECK FAIL: unreadable check-runs response", file=sys.stderr)
    sys.exit(1)
runs = data.get("check_runs") or []

def verdict(gate):
    seen = None
    for run in runs:
        name = (run.get("name") or "").strip()
        # Exact name, "<gate> / job", "workflow / <gate>", or the real
        # "<gate> (description)" form (fast-guards is "fast-guards (all folded
        # guards)"). A look-alike such as "fast-guards-other" never counts.
        if (name == gate or name.startswith(gate + " /")
                or name.startswith(gate + " ") or name.startswith(gate + " (")
                or name.endswith("/ " + gate)):
            conclusion = run.get("conclusion")
            if conclusion == "success":
                return "success"
            seen = conclusion or run.get("status") or "unknown"
    return seen

bad = ["%s=%s" % (gate, verdict(gate)) for gate in GATES if verdict(gate) != "success"]
if bad:
    print("PRECHECK FAIL: " + ", ".join(bad), file=sys.stderr)
    sys.exit(1)
print("PRECHECK PASS: %s" % ", ".join(GATES))
PY
  then
    exit 1
  fi
  rm -f "$_runs"
  trap - EXIT INT TERM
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
# F-07: when the tool resolves the box itself, use the migration's own resolver
# (one reader for every known tree location) before falling back to the glob.
if [ ${#DEPTS_LIST[@]} -eq 0 ] && [ "$WS_EXPLICIT" = 0 ] && [ -f "$MIGRATE_PY" ]; then
  _resolved=$(python3 -I "$MIGRATE_PY" --resolve --json 2>/dev/null || true)
  if [ -n "$_resolved" ]; then
    while IFS= read -r p; do
      [ -n "$p" ] && [ -d "$p" ] && DEPTS_LIST+=("$p")
    done <<EOF
$(printf '%s' "$_resolved" | python3 -I -c 'import json,sys
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)
for tree in data.get("trees") or []:
    print(tree.get("path") or "")')
EOF
  fi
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
  "$WS/onboarding/23-ai-workforce-blueprint/department-groups.json" \
  "$WS/.openclaw/skills/23-ai-workforce-blueprint/department-groups.json" \
  "$WS/.openclaw/onboarding/23-ai-workforce-blueprint/department-groups.json" \
  "$WS/23-ai-workforce-blueprint/department-groups.json" \
  $( [ "$HOME_OK" = 1 ] && printf '%s\n' "$HOME/.openclaw/skills/23-ai-workforce-blueprint/department-groups.json" \
     "$HOME/.openclaw/onboarding/23-ai-workforce-blueprint/department-groups.json" ) || true)
if [ -z "$GROUPS_PATH" ] && [ -n "$BLUEPRINT_DIR" ]; then
  GROUPS_PATH=$(first_file "${FCR_GROUPS:-}" "$BLUEPRINT_DIR/department-groups.json" || true)
fi
if [ -z "$GROUPS_PATH" ]; then
  GROUPS_PATH=$(first_dir "${FCR_GROUPS:-}" \
    "$WS/skills/23-ai-workforce-blueprint/department-groups.d" \
    "$WS/onboarding/23-ai-workforce-blueprint/department-groups.d" \
    "$WS/.openclaw/skills/23-ai-workforce-blueprint/department-groups.d" \
    "$WS/.openclaw/onboarding/23-ai-workforce-blueprint/department-groups.d" \
    "$WS/23-ai-workforce-blueprint/department-groups.d" \
    $( [ "$HOME_OK" = 1 ] && printf '%s\n' "$HOME/.openclaw/skills/23-ai-workforce-blueprint/department-groups.d" \
       "$HOME/.openclaw/onboarding/23-ai-workforce-blueprint/department-groups.d" ) || true)
fi
if [ -z "$GROUPS_PATH" ] && [ -n "$BLUEPRINT_DIR" ]; then
  GROUPS_PATH=$(first_dir "${FCR_GROUPS:-}" "$BLUEPRINT_DIR/department-groups.d" || true)
fi

# ---------- emit ----------
printf 'FLEET-CONSOLIDATION-RECEIPT v1\n'
printf 'workspace: %s\n' "$WS"
[ -n "$PRECHECK" ] && printf 'commit: %s\n' "$PRECHECK"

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
    python3 -I - "$root" "$EXCLUDE_DIRS" "$EXCLUDE_FILES" "$LAYOUT_PY" <<'PY'
import hashlib, os, sys
root, ex_dirs_s, ex_files_s, layout_py = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
ex_dirs = set(ex_dirs_s.split())
ex_files = set(ex_files_s.split())

ids = set()
container = None
if layout_py and os.path.isfile(layout_py):
    try:
        sys.path.insert(0, os.path.dirname(layout_py))
        import department_layout as dl
        ids = set(dl.department_ids())
        container = dl.is_department_container
    except Exception:
        ids = set()
        container = None

def is_container(path):
    if container is not None:
        try:
            return container(path)
        except Exception:
            return False
    return os.path.isfile(os.path.join(path, ".department-container"))

rows = []
for dirpath, dirnames, filenames in os.walk(root):
    dirnames.sort()
    for name in sorted(filenames):
        p = os.path.join(dirpath, name)
        if os.path.islink(p) or not os.path.isfile(p):
            continue
        rel = os.path.relpath(p, root).replace(os.sep, "/")
        parts = rel.split("/")
        # F-02 canonical path: drop a leading department CONTAINER segment only.
        # A client folder that merely shares a department's name keeps its parts.
        if parts and parts[0] in ids and is_container(os.path.join(root, parts[0])):
            parts = parts[1:]
        if not parts:
            continue
        # The container marker is layout metadata, never an artifact.
        if name == ".department-container":
            continue
        # Runtime folders are skipped at their canonical depth (the completion
        # proof's rule), so a flat tree and a regrouped tree hash the same.
        if len(parts) > 2 and parts[1].lower() in ex_dirs:
            continue
        if name in ex_files:
            continue
        canon = "/".join(parts)
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        rows.append((canon, h.hexdigest()))
rows.sort()
dig = hashlib.sha256()
for canon, hexd in rows:
    line = "%s  %s\n" % (hexd, canon)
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

# 5. real on-disk section (F-07): what the tree actually is, counted on this box
printf '\n[disk]\n'
if [ ${#DEPTS_LIST[@]} -eq 0 ]; then
  printf 'real_top_level_folders: absent\nold_path_links: absent\ndangling_links: absent\n'
  printf 'layout: absent\ndepartments_shown: absent\n'
else
  python3 -I - "$LAYOUT_PY" "${DEPTS_LIST[@]}" <<'PY'
import os, sys
from pathlib import Path
layout_py = sys.argv[1]
roots = [p for p in sys.argv[2:] if p]
dl = None
ids = set()
try:
    sys.path.insert(0, os.path.dirname(layout_py))
    import department_layout as dl
    ids = set(dl.department_ids())
except Exception:
    dl = None
    ids = set()

total_real = total_links = total_dangling = 0
layouts = []
shown = None
for index, root in enumerate(roots):
    try:
        entries = list(os.scandir(root))
    except OSError:
        continue
    real = [e for e in entries if e.is_dir(follow_symlinks=False)]
    links = [e for e in entries if e.is_symlink()]
    total_real += len(real)
    total_links += len(links)
    total_dangling += sum(1 for e in links if not os.path.exists(e.path))
    layout = "flat"
    if dl is not None and ids:
        containers = [e for e in real if e.name in ids and dl.is_department_container(e.path)]
        if containers:
            outside = False
            counted = 0
            try:
                for department, _specialty, real_path in dl.iter_specialties(root):
                    if department == "custom":
                        continue
                    counted += 1
                    if Path(real_path).parent == Path(root):
                        outside = True
            except Exception:
                outside = True
            layout = "ten" if counted and not outside else "flat"
    layouts.append(layout)
    if index == 0 and dl is not None:
        try:
            seen = set()
            for department, _specialty, _real in dl.iter_specialties(root):
                if department != "custom" and (not ids or department in ids):
                    seen.add(department)
            shown = len(seen)
        except Exception:
            shown = None

print("real_top_level_folders: %d" % total_real)
print("old_path_links: %d" % total_links)
print("dangling_links: %d" % total_dangling)
print("layout: %s" % ("ten" if roots and layouts and all(x == "ten" for x in layouts) else "flat"))
print("departments_shown: %s" % ("absent" if shown is None else shown))
PY
fi

# 6. board: specialty reachability, custom departments
printf '\n[board]\n'
if [ -z "$GROUPS_PATH" ]; then
  printf 'department_groups: ABSENT\n'
  printf 'specialties_reachable: absent\nspecialties_duplicated: absent\n'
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
# departments_shown is counted from the box in the [disk] section, never here.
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
