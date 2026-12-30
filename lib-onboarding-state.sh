#!/usr/bin/env bash
# ============================================================
# lib-onboarding-state.sh — Onboarding honesty state-machine + verification gate
# ------------------------------------------------------------
# history: v10.16.48 FIX 1 (ONBOARDING HONESTY) is the release that FIRST
#          introduced this library. It is a historical marker only. It is NOT
#          this library's current version and NOT the box's OpenClaw version;
#          read /version for that. A client agent read this line as "the lib is
#          v10.16.48" and reported a current box as years stale.
#
# WHY THIS EXISTS
#   install.sh copies skill files to disk and pastes 5-Phase/Wave PROSE into
#   AGENTS.md. The prose is never executed; the only thing that ever gated
#   "done" was "files on disk." A skill could be DOWNLOADED but never
#   registered/wired/QC'd, and the install would still send "✅ complete."
#   That is the "#1 concern": downloaded-but-reported-installed.
#
#   This library makes "installed" a VERIFIED claim, not a file-copy claim.
#   Every place that wants to say "done" must call the gate first.
#
# THE STATE FILE
#   $OC_CONFIG/.onboarding-state.json  (sibling of .install-resume.json)
#   {
#     "version": "v10.16.48",
#     "startedAt": "…Z",
#     "skills": {
#       "05-ghl-setup": {
#         "status": "pending|downloaded|wired|qc-passed|qc-failed|interview-pending",
#         "hasCoreUpdates": true,
#         "coreUpdatesSentinelPresent": false,
#         "hasQcScript": true,
#         "qcExit": null,
#         "registered": false,
#         "lastError": "",
#         "updatedAt": "…Z"
#       }, …
#     }
#   }
#
# STATUS LADDER (a skill only advances; the gate is what proves each rung):
#   pending      → seeded; nothing done yet
#   downloaded   → skill folder present on disk in $OC_SKILLS_DIR
#   wired        → CORE_UPDATES merged + shell installers run + (GHL) mcp set
#   qc-passed    → VERIFICATION GATE passes (see oc_gate_skill)
#   qc-failed    → gate ran but failed (needs resume)
#   interview-pending → legitimately parked awaiting owner input (Skill 22/23/etc.)
#
# DESIGN RULES
#   - Pure bash + python3 (already mandatory prereqs). jq optional.
#   - Idempotent: seeding never clobbers a higher status; safe to re-source.
#   - Never throws under `set -euo pipefail` (all writes are guarded).
#   - ARCHIVED skills (folder name ends with -ARCHIVED) are excluded.
# ============================================================

# Resolve OC_CONFIG / OC_SKILLS_DIR if the sourcing script didn't set them.
if [[ -n "${OPENCLAW_WORKSPACE_PATH:-}" && -n "${OPENCLAW_WORKSPACE_ROOT:-}" && "${OPENCLAW_WORKSPACE_PATH%/}" != "${OPENCLAW_WORKSPACE_ROOT%/}" ]]; then
  echo "Conflicting client workspace pins" >&2; return 1
fi
if [[ -n "${OPENCLAW_ROOT:-}" ]]; then
  # Single resolution point (K1): OC_ROOT is an alias the substeps read;
  # keep all three names on the given root and export them so python
  # substeps (migrate-departments-to-ten.py) honour the same root.
  OC_CONFIG="$OPENCLAW_ROOT"
  OC_ROOT="$OPENCLAW_ROOT"
elif [[ -z "${OC_CONFIG:-}" ]]; then
  _ONBOARDING_COMMON="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/platform/common.sh"
  [[ -f "$_ONBOARDING_COMMON" ]] || _ONBOARDING_COMMON="$(dirname "$_ONBOARDING_COMMON")/../../platform/common.sh"
  if [[ -f "$_ONBOARDING_COMMON" ]]; then
    # Resolve the root in a subshell: do not turn a derived default workspace
    # into an explicit pin before the shim reads its main-agent override.
    OC_CONFIG="$(source "$_ONBOARDING_COMMON" && oc_set_platform_paths && printf '%s' "$OC_ROOT")" || return 1
  else
    OC_CONFIG="${OC_ROOT:-$HOME/.openclaw}"
    if [[ -z "${OC_ROOT:-}" && "$(uname -s)" == Linux && -d /data/.openclaw ]]; then
      OC_CONFIG=/data/.openclaw
    fi
  fi
fi
case "$OC_CONFIG" in /*) ;; *) echo "Onboarding client root must be absolute" >&2; return 1 ;; esac
# K1: export the resolved root so every substep inherits the SAME root.
# _K1_PINNED remembers whether the CALLER pinned a root (OPENCLAW_ROOT or
# OC_ROOT set on entry, or OC_CONFIG given). The K3 containment below must
# fire only for an explicit pin: OC_ROOT assigned here from a bare OC_CONFIG
# default is not a pin, and treating it as one refuses legitimate explicit
# ONBOARDING_STATE_FILE callers (unit tests, resume scripts) whose state
# file legitimately lives beside the config dir tree.
if [[ -n "${OPENCLAW_ROOT:-}" || -n "${OC_ROOT:-}" || -n "${OC_CONFIG:-}" ]]; then _K1_PINNED=1; else _K1_PINNED=""; fi
OC_ROOT="${OC_ROOT:-$OC_CONFIG}"
export OC_CONFIG OC_ROOT OPENCLAW_ROOT
: "${OC_SKILLS_DIR:=$OC_CONFIG/skills}"
# K3: the state file lives in the workspace on every box this lib serves via
# the obs_* shim (OBS_STATE_FILE), but oc_* defaults it to <root>/.onboarding-
# state.json. Under a GIVEN pin whose bound home differs from $HOME, a
# pre-set ONBOARDING_STATE_FILE canonically inside the live $HOME must
# retarget to the copy equivalent or be refused, never followed live
# (mac3 seeded-live shape). A state file canonically OUTSIDE the live
# $HOME is external caller intent and is preserved verbatim, as is any
# state file on a live box (bound home == $HOME). Unpinned: unchanged.
if [[ -n "${_K1_PINNED:-}" && -n "${ONBOARDING_STATE_FILE:-}" ]]; then
  # Entry presence only: a re-source after the default below fires this
  # guard on the lib's own <root>/.onboarding-state.json -- external to
  # live $HOME under a foreign pin, so preserved; never a caller pin.
  _k3_given_root="${OPENCLAW_ROOT:-$OC_ROOT}"
  _k3_bound="$_k3_given_root"
  case "$_k3_given_root" in */.openclaw) _k3_bound="${_k3_given_root%/.openclaw}" ;; esac
  _k3_home_c="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$HOME" 2>/dev/null)" || _k3_home_c="$HOME"
  _k3_bound_c="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$_k3_bound" 2>/dev/null)" || _k3_bound_c="$_k3_bound"
  if [ "$_k3_bound_c" != "$_k3_home_c" ]; then
    if [[ -n "${ONBOARDING_STATE_FILE:-}" ]]; then
      _k3_state_c="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$ONBOARDING_STATE_FILE" 2>/dev/null)" || _k3_state_c="$ONBOARDING_STATE_FILE"
      case "$_k3_state_c" in
        "$_k3_home_c"|"$_k3_home_c"/*)
          _k3_state_dir="$(dirname "$ONBOARDING_STATE_FILE")"
          _k3_base="$(basename "$_k3_state_dir")"
          _k3_found=""
          for _k3_cand in "$_k3_given_root/$_k3_base" "$_k3_bound/$_k3_base" "$_k3_given_root/workspace" "$_k3_bound/.openclaw/workspace"; do
            [ -d "$_k3_cand" ] || continue
            _k3_cand_c="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$_k3_cand" 2>/dev/null)" || _k3_cand_c="$_k3_cand"
            case "$_k3_cand_c" in "$_k3_bound_c"|"$_k3_bound_c"/*) ;; *) continue ;; esac
            case "$_k3_cand_c" in "$_k3_home_c"|"$_k3_home_c"/*) continue ;; esac
            _k3_found="$_k3_cand"; break
          done
          if [ -n "$_k3_found" ]; then
            echo "  [workspace] pinned state retarget: $ONBOARDING_STATE_FILE -> $_k3_found/.onboarding-state.json (box root pin $_k3_given_root; bound home $_k3_bound differs from HOME $HOME)" >&2
            ONBOARDING_STATE_FILE="$_k3_found/.onboarding-state.json"
            export ONBOARDING_STATE_FILE
          else
            echo "  [workspace] pinned state file $ONBOARDING_STATE_FILE is outside bound home $_k3_bound with no copy equivalent under $_k3_given_root -- REFUSING to follow it (K3 pin containment)" >&2
            unset _k3_given_root _k3_bound _k3_home_c _k3_bound_c _k3_state_c _k3_state_dir _k3_base _k3_found _k3_cand
            return 1
          fi
          ;;
      esac
    fi
  fi
  unset _k3_given_root _k3_bound _k3_home_c _k3_bound_c _k3_state_c _k3_state_dir _k3_base _k3_found _k3_cand
fi
ONBOARDING_STATE_FILE="${ONBOARDING_STATE_FILE:-$OC_CONFIG/.onboarding-state.json}"

# Skills that are legitimately INTERVIEW-gated (owner input required) and must
# NOT be treated as a failure when they park in interview-pending.
ONBOARDING_INTERVIEW_SKILLS="${ONBOARDING_INTERVIEW_SKILLS:-22-book-to-persona-coaching-leadership-system 23-ai-workforce-blueprint 32-command-center-setup 35-social-media-planner}"

# ------------------------------------------------------------
# oc_state_now — UTC ISO8601 timestamp
# ------------------------------------------------------------
oc_state_now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# ------------------------------------------------------------
# oc_state_seed <src_skills_dir> [version]
#   Seed/refresh .onboarding-state.json. Every non-archived numbered skill in
#   <src_skills_dir> gets an entry at status=pending IF it has no entry yet.
#   Existing entries are PRESERVED (never downgraded) — idempotent.
#
#   Returns 0 when the state file was written. Returns 1 when it was NOT --
#   see the ABSENT-vs-BROKEN note on oc_state_mark_field, which applies here.
#
#   v20.0.91 FIX. The body ended `2>/dev/null || true`, so this returned 0
#   unconditionally: a seed into an unwritable directory reported success and
#   created nothing, and install.sh's `oc_state_seed ... && success` printed
#   "Onboarding state seeded" over an empty disk. A seed that did not seed must
#   say so. Writes are now atomic (tempfile + os.replace) like
#   oc_state_mark_field, so a mid-write failure cannot leave a truncated file
#   behind, and a PRESENT-but-corrupt state file is reported instead of being
#   silently reset to {} (which threw away every recorded status).
# ------------------------------------------------------------
oc_state_seed() {
  local src_dir="$1"
  local version="${2:-${ONBOARDING_VERSION:-unknown}}"
  local _state_dir _rc=0
  _state_dir="$(dirname "$ONBOARDING_STATE_FILE")"
  if ! mkdir -p "$_state_dir" 2>/dev/null; then
    printf 'oc_state_seed: cannot create state directory: %s\n' "$_state_dir" >&2
    return 1
  fi

  SRC_DIR="$src_dir" VERSION="$version" STATE_FILE="$ONBOARDING_STATE_FILE" \
  NOW="$(oc_state_now)" python3 - <<'PYEOF' || _rc=$?
import json, os, re, sys, tempfile

src    = os.environ["SRC_DIR"]
ver    = os.environ["VERSION"]
sf     = os.environ["STATE_FILE"]
now    = os.environ["NOW"]


def fail(msg):
    sys.stderr.write("oc_state_seed: %s\n" % msg)
    raise SystemExit(1)


# ABSENT state file -> NORMAL: this function OWNS creation.
# PRESENT but unreadable / not JSON -> CORRUPTION. The old code caught this with
# a bare `except Exception: state = {}`, which discarded every recorded status
# and re-seeded everything back to "pending" -- data loss disguised as a seed.
state = {}
if os.path.isfile(sf):
    try:
        with open(sf, encoding="utf-8") as fh:
            state = json.load(fh)
    except OSError as exc:
        fail("state file exists but cannot be read: %s: %s" % (sf, exc))
    except ValueError as exc:
        fail("state file is present but not valid JSON: %s: %s" % (sf, exc))
    if not isinstance(state, dict):
        fail("state file is present but its top level is %s, not a JSON object: %s"
             % (type(state).__name__, sf))

state["version"] = ver
state.setdefault("startedAt", now)
skills = state.setdefault("skills", {})
if not isinstance(skills, dict):
    fail('state file "skills" is %s, not a JSON object: %s'
         % (type(skills).__name__, sf))

# ROLLBACK COPIES ARE NOT SKILLS.
# A rollback rename beside the live skills ("02-x" -> "02-x.bak-20260901",
# ".rollback", ".orig") still starts with a digit and is still a directory, so
# the discovery loop below used to seed it as a skill. It ships no INSTALL.md
# that anyone will run and no qc-*.sh that can pass, so it sat at "pending"
# forever -- and because oc_state_summary / obs_gate_summary count the
# DENOMINATOR straight off this state file, one such folder held the gate at
# "N-1 of N" permanently and the resume cron never self-removed.
#
# SKIPPING at discovery is not enough on its own: an entry seeded by an EARLIER
# run is already in the file and nothing would ever take it back out. So purge
# matching entries too. This is the one deletion this seed performs, and it is
# deliberately narrow -- only names this regex matches, never a real skill.
# Mirrors _BACKUP_DIR_RE in 23-ai-workforce-blueprint/scripts/department-floor.py
# so "what is a rollback folder" has one answer across the repo.
_ROLLBACK_DIR_RE = re.compile(r"\.(bak|rollback|orig)(\b|[-_.]|$)", re.IGNORECASE)


def _is_rollback_dirname(name):
    return bool(_ROLLBACK_DIR_RE.search(name))


_purged = [k for k in list(skills) if _is_rollback_dirname(k)]
for _k in _purged:
    del skills[_k]
if _purged:
    sys.stderr.write(
        "oc_state_seed: purged %d rollback folder(s) from the gate denominator: %s\n"
        % (len(_purged), ", ".join(sorted(_purged))))

# A MISSING source dir is deliberately NOT fatal. oc_state_set seeds with
# $OC_SKILLS_DIR, whose default (/data/.openclaw/skills) does not exist on Mac
# boxes, and a gate may legitimately run before skills are copied. Failing here
# would newly break every healthy Mac box to catch a misconfiguration the stderr
# line already names. Seed what exists, say what did not, still persist.
if os.path.isdir(src):
    for name in sorted(os.listdir(src)):
        p = os.path.join(src, name)
        if not os.path.isdir(p): continue
        if not re.match(r"^\d", name): continue          # numbered skills only
        if name.endswith("-ARCHIVED"): continue          # skip archived
        if _is_rollback_dirname(name): continue          # skip rollback copies
        has_core = os.path.isfile(os.path.join(p, "CORE_UPDATES.md"))
        # any qc-*.sh shipped with the skill
        has_qc = any(f.startswith("qc-") and f.endswith(".sh") for f in os.listdir(p))
        e = skills.get(name)
        if e is None:
            skills[name] = {
                "status": "pending",
                "hasCoreUpdates": has_core,
                "coreUpdatesSentinelPresent": False,
                "hasQcScript": has_qc,
                "qcExit": None,
                "registered": False,
                "lastError": "",
                "updatedAt": now,
            }
        else:
            # refresh static facts but never downgrade status
            e["hasCoreUpdates"] = has_core
            e["hasQcScript"] = has_qc
else:
    sys.stderr.write(
        "oc_state_seed: source skills dir not found, zero skills discovered: %s\n" % src)

# Atomic replace -- never truncate the live file before the new content is safe.
target_dir = os.path.dirname(os.path.abspath(sf)) or "."
tmp_path = None
try:
    fd, tmp_path = tempfile.mkstemp(dir=target_dir, prefix=".onboarding-state.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, sf)
    tmp_path = None
except OSError as exc:
    fail("could not write state file %s: %s" % (sf, exc))
finally:
    if tmp_path and os.path.exists(tmp_path):
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

raise SystemExit(0)
PYEOF

  if [ "$_rc" -ne 0 ]; then
    printf 'oc_state_seed: FAILED (rc=%s) -- %s was NOT seeded\n' \
      "$_rc" "$ONBOARDING_STATE_FILE" >&2
    return 1
  fi
  if [ ! -f "$ONBOARDING_STATE_FILE" ]; then
    printf 'oc_state_seed: reported success but %s does not exist\n' \
      "$ONBOARDING_STATE_FILE" >&2
    return 1
  fi
  return 0
}

# ------------------------------------------------------------
# oc_state_set <skill_name> <status> [error]
#   Advance a skill's status. Refuses to DOWNGRADE qc-passed → lower unless the
#   new status is qc-failed (a re-run that regressed). Records timestamp.
# ------------------------------------------------------------
#   Returns 0 when the status was recorded, 1 when it was NOT.
#
#   v20.0.91 FIX. This ended `2>/dev/null || true` and so always returned 0.
#   The worst case was a REGRESSION write: oc_gate_skill calls
#   `oc_state_set <skill> qc-failed` when a gate fails, and if that write failed
#   (read-only state file, full disk, corrupt JSON) the stale `qc-passed` stayed
#   on disk, the caller was told everything was fine, and the box kept reporting
#   a skill as verified that had just failed its gate. A status write that did
#   not happen is now nonzero and explains itself on stderr.
oc_state_set() {
  # `st`, never `status`: `status` is a READ-ONLY special variable in zsh, and
  # the onboarding resume prompt sources this library from the agent's shell,
  # which is zsh on every Mac box. `local status=` there aborts the function
  # before it writes anything, so no skill could ever reach qc-passed.
  local skill="$1" st="$2" err="${3:-}"
  local _rc=0
  # ABSENT is normal on a fresh box -- oc_state_seed owns creation. A seed
  # FAILURE is not: without a state file there is nowhere to record this status,
  # so do not pretend the write succeeded.
  if [ ! -f "$ONBOARDING_STATE_FILE" ]; then
    oc_state_seed "$OC_SKILLS_DIR" || {
      printf 'oc_state_set: cannot seed %s -- refusing to report a %s=%s write that did not happen\n' \
        "$ONBOARDING_STATE_FILE" "$skill" "$st" >&2
      return 1
    }
  fi
  SKILL="$skill" STATUS="$st" ERR="$err" STATE_FILE="$ONBOARDING_STATE_FILE" \
  NOW="$(oc_state_now)" python3 - <<'PYEOF' || _rc=$?
import json, os, sys, tempfile
sf=os.environ["STATE_FILE"]; skill=os.environ["SKILL"]; st=os.environ["STATUS"]
err=os.environ["ERR"]; now=os.environ["NOW"]
order={"pending":0,"downloaded":1,"wired":2,"qc-failed":2,"interview-pending":2,"qc-passed":3}


def fail(msg):
    sys.stderr.write("oc_state_set: %s\n" % msg)
    raise SystemExit(1)


# The shell guaranteed the file exists. Unreadable / non-JSON is CORRUPTION, not
# absence: the old `except Exception: state={"skills":{}}` silently discarded
# every other skill's recorded status on the way to writing this one.
try:
    with open(sf, encoding="utf-8") as fh:
        state = json.load(fh)
except OSError as exc:
    fail("state file exists but cannot be read: %s: %s" % (sf, exc))
except ValueError as exc:
    fail("state file is present but not valid JSON: %s: %s" % (sf, exc))
if not isinstance(state, dict):
    fail("state file is present but its top level is %s, not a JSON object: %s"
         % (type(state).__name__, sf))

skills=state.setdefault("skills",{})
e=skills.setdefault(skill,{"status":"pending"})
cur=e.get("status","pending")
# Allow qc-failed to overwrite qc-passed (regression); otherwise never downgrade.
if st=="qc-failed" or order.get(st,0)>=order.get(cur,0):
    e["status"]=st
e["updatedAt"]=now
if err: e["lastError"]=err

target_dir = os.path.dirname(os.path.abspath(sf)) or "."
tmp_path = None
try:
    fd, tmp_path = tempfile.mkstemp(dir=target_dir, prefix=".onboarding-state.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, sf)
    tmp_path = None
except OSError as exc:
    fail("could not write state file %s: %s" % (sf, exc))
finally:
    if tmp_path and os.path.exists(tmp_path):
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

raise SystemExit(0)
PYEOF

  if [ "$_rc" -ne 0 ]; then
    printf 'oc_state_set: FAILED (rc=%s) -- %s=%s was NOT recorded in %s\n' \
      "$_rc" "$skill" "$st" "$ONBOARDING_STATE_FILE" >&2
    return 1
  fi
  return 0
}

# ------------------------------------------------------------
# oc_state_mark_field <skill> <field> <json_value>
#   Set an arbitrary field (registered/coreUpdatesSentinelPresent/qcExit).
#   json_value is raw JSON: true / false / 0 / "\"text\"" / null
#
#   Returns 0 when the field was recorded (or when there is legitimately
#   nothing to record). Returns 1 when the state file EXISTS but could not be
#   read, parsed or rewritten -- see the ABSENT-vs-CORRUPT note below.
#
#   v20.0.86 FIX. This function never worked. Its body carried
#   `except Exception: return` -- a `return` outside any function -- so python
#   raised SyntaxError at COMPILE time, before the first statement ran. The
#   field was therefore NEVER written on ANY path, including the healthy one,
#   and `2>/dev/null || true` on the call site hid the error and forced rc 0.
#   `bash -n` does not parse heredoc bodies, so nothing caught it.
#
#   The consequences were real, and in BOTH directions, because
#   oc_wave_goal_check reads exactly these fields back:
#     * coreUpdatesSentinelPresent stayed at its seeded `false` forever, so
#       check (c) reported a missing sentinel for every skill shipping
#       CORE_UPDATES.md -- a permanent FALSE FAILURE that no re-run could clear.
#     * qcExit stayed at its seeded `null` forever, so check (d)
#       (`qc_exit is not None and qc_exit != 0`) could never fire -- a
#       permanently DEAD check that let a nonzero qc script pass the wave gate.
#
#   ABSENT vs CORRUPT -- these are deliberately NOT the same thing:
#     * ABSENT state file  -> NORMAL. oc_state_seed owns creation, and a gate
#       may legitimately run before the seed on a fresh box. There is nothing to
#       record yet, so this returns 0 quietly. This is a documented tolerance,
#       not a swallowed failure.
#     * PRESENT but unreadable / not JSON / not writable -> a REAL failure. The
#       reason is printed to stderr and rc 1 is returned. There is no `|| true`
#       and no blanket `2>/dev/null`: if we cannot record what the gate found,
#       the caller MUST be able to see that.
# ------------------------------------------------------------
oc_state_mark_field() {
  local skill="$1" field="$2" val="$3"
  # ABSENT is normal -- nothing to record yet. See the note above.
  [ -f "$ONBOARDING_STATE_FILE" ] || return 0
  SKILL="$skill" FIELD="$field" VAL="$val" STATE_FILE="$ONBOARDING_STATE_FILE" \
  python3 - <<'PYEOF'
import json, os, sys, tempfile

sf    = os.environ["STATE_FILE"]
skill = os.environ["SKILL"]
field = os.environ["FIELD"]
raw   = os.environ["VAL"]


def fail(msg):
    sys.stderr.write("oc_state_mark_field: %s\n" % msg)
    raise SystemExit(1)


# The value is raw JSON (true / false / 0 / null / "text"). A bare string that
# is not valid JSON is stored verbatim -- that is the documented contract.
try:
    val = json.loads(raw)
except ValueError:
    val = raw

# The file exists (the shell checked). If it cannot be read or is not JSON,
# that is corruption, and corruption must be LOUD -- never treated as absence.
try:
    with open(sf, encoding="utf-8") as fh:
        state = json.load(fh)
except OSError as exc:
    fail("state file exists but cannot be read: %s: %s" % (sf, exc))
except ValueError as exc:
    fail("state file is present but not valid JSON: %s: %s" % (sf, exc))

if not isinstance(state, dict):
    fail("state file is present but its top level is %s, not a JSON object: %s"
         % (type(state).__name__, sf))

entry = state.setdefault("skills", {}).setdefault(skill, {"status": "pending"})
entry[field] = val

# Atomic replace. The old body opened the real file in "w" mode, which
# TRUNCATES before serialising -- an exception midway through json.dump would
# have left a half-written state file behind, i.e. turned a write failure into
# the corruption this function now refuses to ignore.
target_dir = os.path.dirname(os.path.abspath(sf)) or "."
tmp_path = None
try:
    fd, tmp_path = tempfile.mkstemp(dir=target_dir, prefix=".onboarding-state.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, sf)
    tmp_path = None
except OSError as exc:
    fail("could not write state file %s: %s" % (sf, exc))
finally:
    if tmp_path and os.path.exists(tmp_path):
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

raise SystemExit(0)
PYEOF
}

# ------------------------------------------------------------
# oc_skill_selection_status <skill_name> [expected_version] [expected_source]
#   [expected_source] is the file [expected_version] was read from; when that
#   file sits inside the selected tree the expectation is DISCARDED — the tree
#   cannot vouch for itself — and a PASS then discloses the skipped staleness
#   check instead of claiming a match.
#   SHARED SELECTION GATE (WG1). Verifies the skill the INTENDED OpenClaw agent
#   actually RESOLVES — not merely that a file, a folder or an install record
#   exists somewhere on disk. Tri-state:
#
#     exit 0  PASS    the resolver's own evidence (openclaw skills info
#                     Details: Source/Path for the intended agent) names the
#                     selected tree, and that tree is verified correct:
#                     runtime distribution present (declared built entry point
#                     exists and matches its recorded digest/size — a source-only
#                     or unrecorded copy is not proof), and artifact/version
#                     identity consistent across ALL carriers present (version
#                     file, skill-version.txt, SKILL.md frontmatter,
#                     manifest.json skill_version) — disagreement is a FAILURE,
#                     never a preference — and not older than expected_version.
#     exit 1  FAIL    resolver evidence proves the selection wrong (skill not
#                     found for the agent, selected tree missing, carriers
#                     disagree, selected tree older than expected_version,
#                     declared entry point missing or mismatched).
#     exit 2  BLOCKED selection CANNOT be established through the access
#                     actually available (no openclaw CLI, agent selection
#                     unresolved, no resolver Path evidence). NEVER success:
#                     an installation record, a fallback directory
#                     (~/.openclaw/skills, ~/.agents/skills, …) or a copy that
#                     merely exists is NOT proof of agent selection.
#
#   Prints one line "PASS|FAIL|BLOCKED <reason>" (BLOCKED lines never print
#   "registered" or "ok"). Sets:
#     OC_SKILL_STATUS  OC_SKILL_REASON  OC_SKILL_SELECTED_PATH
#     OC_SKILL_RESOLVED_SOURCE
#
#   v26 gate repair. The old oc_skill_registered counted ANY positive substring
#   ("ready|enabled|visible|installed|name:") in `openclaw skills info` as
#   success without ever reading WHICH tree the agent resolved, so an old copy
#   in a shadowing root (~/.agents/skills shadowing ~/.openclaw/skills) passed
#   the gate while the agent served the stale tree.
# ------------------------------------------------------------
oc_skill_selection_status() {
  local folder="$1" expected="${2:-${OC_SKILL_EXPECTED_VERSION:-}}" expected_src="${3:-}"
  OC_SKILL_STATUS=""; OC_SKILL_REASON=""; OC_SKILL_SELECTED_PATH=""; OC_SKILL_RESOLVED_SOURCE=""
  # FIND THE CLI BEFORE DECLARING IT ABSENT (same known-location scan as
  # obs_verify_skill in scripts/onboarding-state.sh): `command -v` proves only
  # that a NAME resolves on the CURRENT PATH, which under cron/launchd is not
  # the box. If no CLI can be found at all, selection cannot be established.
  local cli=""
  cli="$(command -v openclaw 2>/dev/null || true)"
  if [ -z "$cli" ]; then
    local _c
    for _c in "$HOME/.local/bin/openclaw" "$HOME/.npm-global/bin/openclaw" \
              /usr/local/bin/openclaw /opt/homebrew/bin/openclaw \
              /usr/bin/openclaw; do
      [ -x "$_c" ] && { cli="$_c"; break; }
    done
    unset _c
  fi
  if [ -z "$cli" ]; then
    OC_SKILL_STATUS=BLOCKED
    OC_SKILL_REASON="skill-selection-blocked:openclaw-cli-absent-selection-cannot-be-established"
    printf '%s %s\n' "$OC_SKILL_STATUS" "$OC_SKILL_REASON"
    return 2
  fi
  local reg_name
  # v16.2.13: `|| true` — awk exits non-zero (rc 2) when SKILL.md is absent
  # (2>/dev/null hides the message, NOT the code); this plain assignment (local
  # was a separate statement above) would otherwise throw under a caller's
  # `set -e` if this public helper is ever invoked bare. Empty is handled below.
  reg_name=$(awk -F': ' '/^name:/{gsub(/[[:space:]]/,"",$2);print $2;exit}' \
               "$OC_SKILLS_DIR/$folder/SKILL.md" 2>/dev/null || true)
  [ -z "$reg_name" ] && reg_name="$folder"
  # Multi-agent boxes need --agent (bare `skills info` reports not-visible and
  # the intended agent cannot be told apart). obs_default_agent comes from
  # scripts/onboarding-state.sh; absent when this lib is sourced alone, which
  # keeps single-agent behaviour unchanged.
  local _ag=""
  if command -v obs_default_agent >/dev/null 2>&1; then
    _ag="$(obs_default_agent)"
  fi
  local out rc=0
  out=$("$cli" skills info "$reg_name" ${_ag:+--agent "$_ag"} 2>&1) || rc=$?
  local res rrc=0
  res=$(OC_SKILL_INFO_OUT="$out" OC_SKILL_INFO_RC="$rc" OC_SKILL_FOLDER="$folder" \
        OC_SKILL_EXPECTED="$expected" OC_SKILL_EXPECTED_SRC="$expected_src" \
        OC_SKILL_REQUESTED="$folder" python3 - <<'PYEOF'
import hashlib, json, os, re, sys

out = os.environ.get("OC_SKILL_INFO_OUT", "")
try:
    cli_rc = int(os.environ.get("OC_SKILL_INFO_RC", "0"))
except ValueError:
    cli_rc = 1
expected = os.environ.get("OC_SKILL_EXPECTED", "").strip()
expected_src = os.environ.get("OC_SKILL_EXPECTED_SRC", "").strip()
requested = os.environ.get("OC_SKILL_REQUESTED", "").strip()


def emit(status, reason, path="", source="", code=1):
    print("\t".join([status, reason, path, source]))
    raise SystemExit(code)


def norm(v):
    v = v.strip().strip('"').strip("'").strip()
    return v[1:] if re.match(r"^[vV]\d", v) else v


def vkey(v):
    key = []
    for p in re.split(r"[.\-+_]", v):
        if not p:
            continue
        key.append((0, int(p), "") if p.isdigit() else (1, 0, p.lower()))
    return key


def cmp_ver(a, b):
    ka, kb = vkey(a), vkey(b)
    return (ka > kb) - (ka < kb)


# (1) RESOLUTION EVIDENCE — the product's own answer for the INTENDED agent.
if re.search(r"no explicit owner|multiple agents are configured|AgentSelectionRequiredError", out):
    emit("BLOCKED", "skill-selection-blocked:agent-selection-unresolved-selection-cannot-be-established", code=2)
m_src = re.search(r"^\s*Source:\s*(.+?)\s*$", out, re.M)
m_path = re.search(r"^\s*Path:\s*(.+?)\s*$", out, re.M)
if re.search(r"not found|unknown skill|no such skill", out, re.I) and not m_path:
    emit("FAIL", "not-registered:resolver-reports-skill-absent-for-intended-agent")
if not m_path:
    # Ready text without a resolver Path proves nothing about WHICH tree the
    # agent serves. Fallback roots and install records are not proof.
    emit("BLOCKED", "skill-selection-blocked:no-resolver-path-selection-cannot-be-established", code=2)

src = m_src.group(1) if m_src else ""
sel = os.path.expanduser(m_path.group(1))
sel_dir = os.path.dirname(sel)
if not os.path.isfile(sel):
    emit("FAIL", "selected-tree-missing:resolver-names-" + sel, sel, src)

# (1b) The resolver is the authority on WHICH tree, but a Path that names a
# different skill is not this skill: cross-check the selected tree's identity.
def norm_name(v):
    v = os.path.basename(str(v).strip()).lower()
    return re.sub(r"^\d+-", "", v)

names = {norm_name(sel_dir)}
_sk = os.path.join(sel_dir, "SKILL.md")
if os.path.isfile(_sk):
    try:
        _t = open(_sk, encoding="utf-8", errors="ignore").read()
    except OSError:
        _t = ""
    _m = re.match(r"^---\n(.*?)\n---", _t, re.S)
    if _m:
        _mn = re.search(r"^name:\s*[\"']?([^\"'\n]+?)[\"']?\s*$", _m.group(1), re.M)
        if _mn:
            # The declared name is authoritative: a matching directory name
            # must not rescue a tree whose SKILL.md says it is another skill.
            names = {norm_name(_mn.group(1))}
if requested and norm_name(requested) not in names:
    emit("FAIL",
         "selected-tree-name-mismatch:requested-%s-selected-%s" % (norm_name(requested), ",".join(sorted(names))),
         sel, src)

# (2) ARTIFACT/VERSION IDENTITY across every carrier PRESENT in the selected
# tree. Disagreement is a failure, not a preference.
carriers = {}
for n in ("version", "VERSION", "skill-version.txt"):
    p = os.path.join(sel_dir, n)
    if os.path.isfile(p):
        try:
            first = open(p, encoding="utf-8", errors="ignore").read().strip().splitlines()[0]
        except OSError:
            first = ""
        if first.strip():
            carriers["version-file:" + n] = norm(first)

sk = os.path.join(sel_dir, "SKILL.md")
if os.path.isfile(sk):
    try:
        txt = open(sk, encoding="utf-8", errors="ignore").read()
    except OSError:
        txt = ""
    m = re.match(r"^---\n(.*?)\n---", txt, re.S)
    if m:
        fm = m.group(1)
        mv = re.search(r"^version:\s*[\"']?([^\"'\n#]+?)[\"']?\s*$", fm, re.M)
        if not mv:
            mv = re.search(r"^\s+version:\s*[\"']?([^\"'\n#]+?)[\"']?\s*$", fm, re.M)
        if mv:
            carriers["SKILL.md"] = norm(mv.group(1))

manifest = None
mf = os.path.join(sel_dir, "manifest.json")
if os.path.isfile(mf):
    try:
        manifest = json.load(open(mf, encoding="utf-8"))
    except (OSError, ValueError):
        emit("FAIL", "manifest-unreadable:" + mf, sel, src)
    if isinstance(manifest, dict):
        v = manifest.get("skill_version") or (manifest.get("manifest") or {}).get("skill_version")
        if v:
            carriers["manifest.skill_version"] = norm(str(v))

vals = sorted(set(carriers.values()))
if len(vals) > 1:
    emit("FAIL",
         "version-carriers-disagree:" + ";".join("%s=%s" % kv for kv in sorted(carriers.items())),
         sel, src)

sel_ver = vals[0] if vals else ""
# (2a) A tree cannot vouch for itself: an expectation read from a file INSIDE
# the selected tree is that tree's own claim, not the shipped release (the
# ~/.openclaw/skills fallback lib reads exactly the verified tree's own
# skill-version.txt beside itself). Drop it, so an installed tree with no real
# source copy PASSES only WITH the staleness disclosure — never as a silently
# verified match of itself.
if expected and expected_src:
    try:
        if os.path.realpath(os.path.dirname(expected_src)) == os.path.realpath(sel_dir):
            expected = ""
    except OSError:
        pass
if expected:
    e = norm(expected)
    if not sel_ver:
        emit("FAIL", "no-version-evidence:cannot-confirm-shipped-artifact", sel, src)
    c = cmp_ver(sel_ver, e)
    if c < 0:
        emit("FAIL", "selected-version-older:%s<%s" % (sel_ver, e), sel, src)
    if c > 0:
        emit("FAIL", "selected-version-mismatch:%s!=%s" % (sel_ver, e), sel, src)

# (2b) RUNTIME DISTRIBUTION. A declared built entry point must be present in
# the selected tree and match its recorded identity (digest/size). An archive
# or executable merely EXISTING is not proof it is valid, and a source-only
# tree is not the built distribution.
entry = None
if isinstance(manifest, dict):
    re_entry = manifest.get("runtime_entry")
    if isinstance(re_entry, dict) and re_entry.get("path"):
        entry = re_entry
if entry is None:
    irec = os.path.join(sel_dir, "install-record.json")
    if os.path.isfile(irec):
        try:
            rec = json.load(open(irec, encoding="utf-8"))
        except (OSError, ValueError):
            rec = None
        if isinstance(rec, dict):
            e2 = rec.get("runtime_entry")
            if not isinstance(e2, dict) and rec.get("entry"):
                e2 = {"path": rec["entry"]}
            if isinstance(e2, dict) and e2.get("path"):
                entry = e2
if entry:
    rel = str(entry.get("path"))
    ap = os.path.join(sel_dir, rel)
    if not os.path.isfile(ap):
        emit("FAIL", "runtime-entry-missing:%s (tree is source-only or not built)" % rel, sel, src)
    if entry.get("bytes") not in (None, "") and os.path.getsize(ap) != int(entry["bytes"]):
        emit("FAIL", "runtime-entry-size-mismatch:%s" % rel, sel, src)
    if entry.get("sha256"):
        h = hashlib.sha256(open(ap, "rb").read()).hexdigest()
        if h.lower() != str(entry["sha256"]).lower():
            emit("FAIL", "runtime-entry-digest-mismatch:%s" % rel, sel, src)

# (2c) A tree that carries neither a version carrier nor a declared artifact
# identity has proved nothing; silence is not evidence.
if not vals and not entry:
    emit("FAIL", "no-identity-evidence:selected-tree-carries-no-version-carrier-and-no-declared-runtime-entry", sel, src)

emit("PASS", "selection-verified" + (":version=" + sel_ver if sel_ver else "") +
     ("" if expected else ":stale-check-not-possible-no-expected-version"), sel, src, code=0)
PYEOF
  ) || rrc=$?
  OC_SKILL_STATUS=$(printf '%s' "$res" | cut -f1)
  OC_SKILL_REASON=$(printf '%s' "$res" | cut -f2)
  OC_SKILL_SELECTED_PATH=$(printf '%s' "$res" | cut -f3)
  OC_SKILL_RESOLVED_SOURCE=$(printf '%s' "$res" | cut -f4)
  : "${OC_SKILL_STATUS:=BLOCKED}"
  : "${OC_SKILL_REASON:=skill-selection-blocked:verification-did-not-run}"
  printf '%s %s\n' "$OC_SKILL_STATUS" "$OC_SKILL_REASON"
  case "$OC_SKILL_STATUS" in
    PASS) return 0 ;;
    FAIL) return 1 ;;
    *)    return 2 ;;
  esac
}

# ------------------------------------------------------------
# oc_skill_registered <skill_name> [expected_version]
#   (a) of the GATE: boolean wrapper kept at its original name, signature and
#   0/1 contract for existing call sites. Returns 0 ONLY when
#   oc_skill_selection_status verifies the tree the intended OpenClaw agent
#   resolves (see above). FAIL and BLOCKED both return 1 — a selection that
#   cannot be established is never success. Silent on stdout (the tri-state
#   beside it is the details-bearing API).
# ------------------------------------------------------------
oc_skill_registered() {
  oc_skill_selection_status "$@" >/dev/null || return 1
  return 0
}

# ------------------------------------------------------------
# oc_core_sentinel_present <skill_name>
#   (b) of the GATE: if the skill ships CORE_UPDATES.md, confirm its first
#   labeled-section sentinel actually landed in a workspace core file. Mirrors
#   merge_core_updates' sentinel logic. Returns 0 if no CORE_UPDATES (nothing to
#   verify) OR the sentinel is present.
# ------------------------------------------------------------
oc_core_sentinel_present() {
  local folder="$1"
  local core="$OC_SKILLS_DIR/$folder/CORE_UPDATES.md"
  [ -f "$core" ] || return 0   # nothing to verify
  local ws="${OC_WORKSPACE_DEFAULT:-$OC_CONFIG/workspace}"
  CORE="$core" WS="$ws" FOLDER="$folder" python3 - <<'PYEOF' 2>/dev/null
import re, os, sys
core=open(os.environ["CORE"]).read()
ws=os.environ["WS"]
folder=os.environ["FOLDER"]
# The merger stamps <!-- skill:<folder>:core-update-applied --> unconditionally
# (update-skills.sh SENTINEL block). Accept that literal, or the exact payload
# heading line a section contributes: first non-directive line of the section
# body, skipping a wrapping fence opener. Prose instruction lines ("Search
# TOOLS.md first...", "Add only when...") are not payload and never appear in
# a wired box, so they must never be the sentinel (skill 85 canary6).
sentinels=["<!-- skill:%s:core-update-applied -->" % folder]
_want=False; _inf=False
for _ln in core.splitlines():
    _st=_ln.strip()
    _m=re.match(r'## (AGENTS|TOOLS|MEMORY|SOUL)\.md', _ln)
    if _m:
        _want=('NO UPDATE' not in _ln and 'OPTIONAL' not in _ln)
        _inf=False; continue
    if _want and _st.startswith('```'):
        if not _inf: _inf=True; continue
        _inf=False; _want=False; continue
    if _want and _inf and _st:
        sentinels.append(_st); _want=False; _inf=False
present=0
for fn in ("AGENTS.md","TOOLS.md","MEMORY.md","SOUL.md"):
    p=os.path.join(ws,fn)
    if not os.path.isfile(p): continue
    txt=open(p,errors="ignore").read()
    for sent in sentinels:
        if sent in txt: present+=1; break
sys.exit(0 if present>0 else 1)
PYEOF
}

# ------------------------------------------------------------
# oc_gate_skill <skill_name>
#   THE VERIFICATION GATE. A skill counts INSTALLED only if ALL apply:
#     (a) the skill the intended OpenClaw agent RESOLVES is verified correct
#         (oc_skill_selection_status: resolver path, runtime distribution,
#         version identity — selection that cannot be established is BLOCKED,
#         never success)
#     (b) its CORE_UPDATES sentinel is present in workspace files (if it has one)
#     (c) its qc-*.sh exits 0 (if it ships one)
#   Records registered / coreUpdatesSentinelPresent / qcExit and sets status to
#   qc-passed or qc-failed. Returns 0 on pass, 1 on fail.
#   Interview-pending skills are NOT auto-gated here — caller decides.
#
#   v20.0.86: oc_state_mark_field can now report a real state-write failure
#   (rc 1) instead of silently pretending to have recorded the result. Every
#   call below folds that into _sw_ok rather than leaving a bare failing
#   statement, for two reasons:
#     * this lib is sourced by scripts that run `set -euo pipefail`
#       (update-skills.sh), where a bare nonzero statement would ABORT the
#       caller mid-gate — a crash is not an acceptable substitute for a
#       swallowed failure;
#     * a gate whose findings cannot be recorded has not verified anything, so
#       it FAILS CLOSED with reason `state-write-failed` instead of passing.
# ------------------------------------------------------------
oc_gate_skill() {
  local folder="$1"
  local ok=1 reason=""
  local _sw_ok=1          # state-write health; 0 once any field failed to record

  # (a) registration — verified against the tree the INTENDED agent RESOLVES
  # (WG1): tri-state so a BLOCKED selection is recorded as blocked, never as a
  # bare "not-registered" and never as success. The shipment expectation is the
  # SOURCE copy beside this lib in a repo checkout (the install-time case);
  # when this lib runs from an installed tree there is no source copy, and the
  # reason says the staleness comparison could not be made. A copy of the
  # expectation that lives INSIDE the tree being verified (the
  # ~/.openclaw/skills fallback lib reads the tree's own skill-version.txt) is
  # passed along with its source and discarded by the verifier: a tree cannot
  # vouch for itself.
  local _sel_rc=0 _exp="" _exp_src=""
  local _libdir; _libdir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
  if [ -f "$_libdir/$folder/skill-version.txt" ]; then
    _exp_src="$_libdir/$folder/skill-version.txt"
    _exp="$(tr -d '[:space:]' < "$_exp_src" 2>/dev/null || true)"
    if [ -z "$_exp" ]; then
      # A source copy exists but its version cannot be read: that is not a
      # licence to skip the staleness comparison.
      OC_SKILL_STATUS=BLOCKED
      OC_SKILL_REASON=skill-selection-blocked:expected-version-unreadable
      _sel_rc=2
    fi
  fi
  if [ "$_sel_rc" -eq 0 ]; then
    oc_skill_selection_status "$folder" "$_exp" "$_exp_src" || _sel_rc=$?
  fi
  oc_state_mark_field "$folder" selectionStatus "\"${OC_SKILL_STATUS:-unknown}\"" || _sw_ok=0
  if [ "$_sel_rc" -eq 0 ]; then
    oc_state_mark_field "$folder" registered true || _sw_ok=0
  else
    oc_state_mark_field "$folder" registered false || _sw_ok=0
    ok=0; reason="${OC_SKILL_REASON:-not-registered}"
  fi

  # (b) CORE_UPDATES sentinel
  if oc_core_sentinel_present "$folder"; then
    oc_state_mark_field "$folder" coreUpdatesSentinelPresent true || _sw_ok=0
  else
    oc_state_mark_field "$folder" coreUpdatesSentinelPresent false || _sw_ok=0
    ok=0; reason="${reason:+$reason,}core-sentinel-missing"
  fi

  # (c) qc-*.sh exit 0 (only the skill's own qc script, run read-only)
  #
  # v19.0.1 fix: some skills (06-ghl-install-pages, 28-cinematic-forge,
  # 35-social-media-planner, 44-convert-and-flow-operator) ship MULTIPLE
  # qc-*.sh files — a canonical per-skill install-QC gate plus one or more
  # BUILT-ARTIFACT helper QC scripts that take a required positional argument
  # (evidence_root/slug/workflow-id) and are meant to be invoked by hand
  # AFTER a build, not by this gate. The canonical gate script is named after
  # the skill's SKILL.md `name:` field (e.g. folder 06-ghl-install-pages,
  # name ghl-install-pages -> qc-ghl-install-pages.sh), NOT the folder name
  # and NOT alphabetical order. Picking "first qc-*.sh alphabetically" landed
  # on qc-built-form.sh for 06 and qc-built-workflow.sh for 44 — both exit
  # non-zero with a bare usage error when run with no argument, which is what
  # tripped the "05/06 not verified" Wave-7 install advisory (05 was a
  # separate, since-fixed false-positive in the (a) registration check; this
  # is 06's qc-script:nonzero-exit half). Resolution order below: exact
  # folder-name match, then exact skill-name match, then the old alphabetical
  # fallback (unchanged) for skills that only ever shipped one qc-*.sh.
  local qc="" _qc_skill_name
  # v16.2.13: `|| true` — awk/ls exit non-zero on a missing file / no-match
  # glob; `|| true` keeps this a plain assignment under a caller's `set -e`.
  _qc_skill_name=$(awk -F': ' '/^name:/{gsub(/[[:space:]]/,"",$2);print $2;exit}' \
                      "$OC_SKILLS_DIR/$folder/SKILL.md" 2>/dev/null || true)
  if [ -x "$OC_SKILLS_DIR/$folder/qc-${folder}.sh" ]; then
    qc="$OC_SKILLS_DIR/$folder/qc-${folder}.sh"
  elif [ -n "$_qc_skill_name" ] && [ -x "$OC_SKILLS_DIR/$folder/qc-${_qc_skill_name}.sh" ]; then
    qc="$OC_SKILLS_DIR/$folder/qc-${_qc_skill_name}.sh"
  else
    # qc-built-*.sh are by-hand BUILT-ARTIFACT helpers (they need an argument):
    # skip them first (skill 44's gate is qc-convert-and-flow.sh).
    qc=$(ls "$OC_SKILLS_DIR/$folder"/qc-*.sh 2>/dev/null | grep -v '/qc-built-' | head -1 || true)
    [ -n "$qc" ] || qc=$(ls "$OC_SKILLS_DIR/$folder"/qc-*.sh 2>/dev/null | head -1 || true)
  fi
  if [ -n "$qc" ] && [ -f "$qc" ]; then
    local qc_rc=0
    # DEFECT FIX: some qc-*.sh gates (e.g. skill 38's content-version-aware
    # feature gates) assert a marker is present in the box's LIVE AGENTS.md,
    # not just in the shipped source script -- they resolve AGENTS_MD
    # themselves when unset, but their own default (the pointer-writer's
    # hardcoded platform path) can disagree with THIS box's actual configured
    # workspace. Hand them the SAME resolution this lib uses elsewhere
    # (oc_core_sentinel_present, above) unless the caller already set
    # AGENTS_MD, so the gate checks the file the wiring loop actually wrote.
    local _qc_ws="${OC_WORKSPACE_DEFAULT:-$OC_CONFIG/workspace}"
    AGENTS_MD="${AGENTS_MD:-$_qc_ws/AGENTS.md}" bash "$qc" >/dev/null 2>&1 || qc_rc=$?
    oc_state_mark_field "$folder" qcExit "$qc_rc" || _sw_ok=0
    if [ "$qc_rc" -ne 0 ]; then
      ok=0; reason="${reason:+$reason,}qc-exit-$qc_rc"
    fi
  elif case " ${OC_VERIFY_GATED_SKILLS:-} " in *" $folder "*) true ;; *) false ;; esac; then
    # The launch family (78-83) ships verify.sh, not qc-*.sh (CON-14). For those
    # skills verify.sh IS the install gate: exit 0 or the skill is qc-failed. A
    # listed skill with no verify.sh fails closed, never passes by absence.
    local vf="$OC_SKILLS_DIR/$folder/verify.sh" v_rc=0
    if [ -f "$vf" ]; then
      bash "$vf" >/dev/null 2>&1 || v_rc=$?
    else
      v_rc=127
    fi
    oc_state_mark_field "$folder" qcExit "$v_rc" || _sw_ok=0
    if [ "$v_rc" -ne 0 ]; then
      ok=0; reason="${reason:+$reason,}verify-exit-$v_rc"
    fi
  else
    oc_state_mark_field "$folder" qcExit "null" || _sw_ok=0
  fi

  # A gate that could not RECORD what it found has not verified anything.
  # Fail closed and name the reason rather than report a pass we cannot back up.
  if [ "$_sw_ok" -eq 0 ]; then
    ok=0; reason="${reason:+$reason,}state-write-failed"
  fi

  # v20.0.91: oc_state_set can now report a real write failure (rc 1). Fold it
  # in exactly as _sw_ok already folds oc_state_mark_field, and for the same two
  # reasons: this lib is sourced under `set -euo pipefail`, where a bare failing
  # statement would ABORT the caller mid-gate; and a gate whose verdict could not
  # be RECORDED has not verified anything, so it fails closed.
  if [ "$ok" -eq 1 ]; then
    if oc_state_set "$folder" qc-passed; then
      return 0
    fi
    printf 'oc_gate_skill: %s passed but qc-passed could not be recorded -- reporting FAIL\n' \
      "$folder" >&2
    return 1
  else
    oc_state_set "$folder" qc-failed "$reason" \
      || printf 'oc_gate_skill: %s FAILED (%s) and qc-failed could not be recorded either\n' \
           "$folder" "$reason" >&2
    return 1
  fi
}

# ------------------------------------------------------------
# oc_state_summary
#   Prints "verified/total  failed=<list>  interview-pending=<list>  pending=<list>"
#   and sets globals: OC_VERIFIED OC_TOTAL OC_FAILED_LIST OC_PENDING_LIST
#   OC_INTERVIEW_LIST. Used by the HONEST REPORTING CONTRACT.
# ------------------------------------------------------------
oc_state_summary() {
  [ -f "$ONBOARDING_STATE_FILE" ] || { OC_VERIFIED=0; OC_TOTAL=0; OC_FAILED_LIST=""; OC_PENDING_LIST=""; OC_INTERVIEW_LIST=""; return 0; }
  local out
  out=$(STATE_FILE="$ONBOARDING_STATE_FILE" python3 - <<'PYEOF' 2>/dev/null
import json, os
try: s=json.load(open(os.environ["STATE_FILE"]))
except Exception: print("0|0|||"); raise SystemExit
sk=s.get("skills",{})
verified=[k for k,v in sk.items() if v.get("status")=="qc-passed"]
failed=[k for k,v in sk.items() if v.get("status")=="qc-failed"]
interview=[k for k,v in sk.items() if v.get("status")=="interview-pending"]
pending=[k for k,v in sk.items() if v.get("status") in ("pending","downloaded","wired")]
print("%d|%d|%s|%s|%s"%(len(verified),len(sk),
      ",".join(sorted(failed)),",".join(sorted(pending)),",".join(sorted(interview))))
PYEOF
)
  OC_VERIFIED=$(printf '%s' "$out" | cut -d'|' -f1)
  OC_TOTAL=$(printf '%s' "$out" | cut -d'|' -f2)
  OC_FAILED_LIST=$(printf '%s' "$out" | cut -d'|' -f3)
  OC_PENDING_LIST=$(printf '%s' "$out" | cut -d'|' -f4)
  OC_INTERVIEW_LIST=$(printf '%s' "$out" | cut -d'|' -f5)
  : "${OC_VERIFIED:=0}" "${OC_TOTAL:=0}"
}

# ------------------------------------------------------------
# oc_onboarding_complete
#   THE COMPLETION GATE. Returns 0 ONLY when every tracked skill is qc-passed OR
#   interview-pending (a legitimate park). Returns 1 if anything is still
#   pending/downloaded/wired/qc-failed. This is what gates "✅ complete".
# ------------------------------------------------------------
oc_onboarding_complete() {
  oc_state_summary
  [ "${OC_TOTAL:-0}" -gt 0 ] || return 1
  [ -z "$OC_FAILED_LIST" ] && [ -z "$OC_PENDING_LIST" ] && return 0
  return 1
}

# ------------------------------------------------------------
# The shared pydeps contract (the 999 setup agent, the Command Center and
# 83-black-friday-launcher launcher_core/pydeps.py use the SAME names).
#   A Homebrew or Debian Python is "externally managed" (PEP 668): plain pip and
#   `pip --user` are refused and --break-system-packages is forbidden, but
#   `pip install --target <folder>` works. Packages the launch skills import live
#   in ONE versioned folder and every importer puts it on sys.path itself:
#     folder  <root>/pydeps/py<major>.<minor>/   (versioned: a Python upgrade
#             re-converges instead of loading wheels built for another ABI)
#     root    $OC_PYDEPS_DIR (the folder itself, as-is) -> $OPENCLAW_ROOT ->
#             /data/.openclaw when it exists (survives a Docker recreate) ->
#             $HOME/.openclaw
#     lookup  the folder, plus $HOME/.claude/pydeps/py<major>.<minor>/
#             (999 and claude-nine)
# ------------------------------------------------------------
oc_pydeps_dir() {   # oc_pydeps_dir <python>  -> the folder installs go to
  local _v _root
  _v="$("$1" -c 'import sys; print("py%d.%d" % sys.version_info[:2])' 2>/dev/null)" || return 1
  [ -n "$_v" ] || return 1
  if [ -n "${OC_PYDEPS_DIR:-}" ]; then printf '%s\n' "$OC_PYDEPS_DIR"; return 0; fi
  if [ -n "${OPENCLAW_ROOT:-}" ]; then _root="$OPENCLAW_ROOT"
  elif [ -d /data/.openclaw ]; then _root=/data/.openclaw
  else _root="${HOME:-}/.openclaw"; fi
  printf '%s/pydeps/%s\n' "$_root" "$_v"
}

oc_pydeps_lookup() {   # oc_pydeps_lookup <python>  -> every EXISTING pydeps folder, one per line
  local _d _v
  if [ -n "${OC_PYDEPS_DIR:-}" ]; then
    [ -d "$OC_PYDEPS_DIR" ] && printf '%s\n' "$OC_PYDEPS_DIR"
    return 0
  fi
  _d="$(oc_pydeps_dir "$1")" || return 0
  [ -d "$_d" ] && printf '%s\n' "$_d"
  _v="${_d##*/}"
  [ -d "${HOME:-}/.claude/pydeps/$_v" ] && printf '%s\n' "${HOME:-}/.claude/pydeps/$_v"
  return 0
}

# oc_pydeps_export <python>  (B17) -> echo the PYTHONPATH value the installer
# must publish so every python the agent or a verify script spawns can import
# the pydeps packages. The pydeps contract above covers importers that put the
# folder on sys.path themselves; skills 49 and 59 spawn bare python3
# subprocesses that do not, so on a fresh Mac (PEP 668: packages land only in
# <root>/pydeps/py<X.Y>/) their verify runs failed unless the caller exported
# PYTHONPATH by hand. Publishing the path in the box env (secrets/.env +
# openclaw.json env.vars, via _shared_write_env/_shared_write_ocjson when the
# caller has them) puts it where agents and verify scripts run. Value: the
# install folder first, then any existing PYTHONPATH entries, colon-joined,
# no trailing colon. Empty stdout when no folder exists yet.
oc_pydeps_export() {
  local _dir _prev="" _out=""
  _dir="$(oc_pydeps_dir "$1")" || return 1
  [ -d "$_dir" ] || return 0
  _prev="${PYTHONPATH:-}"
  if [ -n "$_prev" ]; then
    case ":$_prev:" in *":$_dir:"*) _out="$_prev" ;; *) _out="$_dir:$_prev" ;; esac
  else
    _out="$_dir"
  fi
  printf '%s\n' "$_out"
}

# ------------------------------------------------------------
# oc_ensure_jsonschema [--check|--apply]       (CON-13)
#   Skills 49, 71, 78-83, 44 and 38 import `jsonschema` (Skill 79's checkout
#   validator does it at module load, so every wrapper that loads it dies
#   without it). No installer provisioned it, so a box without it learned so at
#   `check`, after Skill 83 had already spent images. This is the ONE
#   implementation both install.sh and update-skills.sh call; the matching
#   check type for a PREREQS.json is `python_module` (check-skill-prereqs.sh).
#   The requirement string is read from 83-black-friday-launcher/PREREQS.json
#   (the entry carrying "pythonModule": "jsonschema"); the default below is only
#   for a bundle that lacks that file.
#   --check  report, never mutate (OPENCLAW_PREREQS_CHECK=1 is the same)
#   --apply  pip-install into the pydeps folder (above) when missing/too old,
#            then VERIFY with a real import, and write the readiness receipt
#            <root>/logs/launch-skills-readiness.json (READY or NOT_READY) so a
#            failed convergence is visible, not just a warning line. Content is
#            never rolled back over it.
#            The install is `pip install --target <folder> --upgrade`; there is
#            no --user and no --break-system-packages tier. If the interpreter
#            has no pip module the result is NOT_READY with one plain operator
#            line (Debian: apt-get install python3-pip); nothing is bootstrapped.
#   Returns 0 satisfied, 2 still missing/too old, 1 no python3 / bad argument.
#   The probe puts the existing pydeps folder(s) first on sys.path, as every
#   importer does. The first probe and the check after an install run the
#   interpreter isolated (-I -S), so only pydeps counts there: READY from them
#   means the skills find jsonschema with the interpreter's own site-packages
#   excluded (the presentation runner's moving-picture step runs that way).
#   jsonschema that is importable only outside pydeps (user site or system
#   site) is still reported OK "(outside pydeps; ...)" and stays READY, and the
#   install is still attempted when pip is available to fill pydeps. --check
#   uses the same rule, so a box that passes today still passes.
#   Interpreter: the ONE canonical python (oc_python, platform/common.sh;
#   v27.1.80). On a Linux box that is the image's /usr/bin/python3 -- the one the
#   gateway (the agent runtime) runs -- never the Homebrew python3 a `docker exec`
#   PATH lists first. On a Mac it is python3 from PATH, unchanged. The Black
#   Friday Launcher re-checks (and repairs) the import itself under
#   sys.executable before it builds anything
#   (83-black-friday-launcher launcher_core/dependencies.py).
# ------------------------------------------------------------
oc_ensure_jsonschema() {
  local _mode=apply _py _spec="jsonschema>=4.0" _f _s _why _out _self_dir _dir _where
  case "${1:-}" in
    --check|check)    _mode=check ;;
    --apply|apply|"") ;;
    *) echo "  jsonschema-prereq: unknown argument '$1' (use --check or --apply)" >&2; return 1 ;;
  esac
  [ "${OPENCLAW_PREREQS_CHECK:-0}" = "1" ] && _mode=check
  if ! declare -F oc_python >/dev/null 2>&1; then
    for _f in "$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/platform/common.sh" \
              "$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/../../platform/common.sh"; do
      # shellcheck source=/dev/null
      [ -f "$_f" ] && { source "$_f"; break; }
    done
  fi
  _py=""
  declare -F oc_python >/dev/null 2>&1 && _py="$(oc_python 2>/dev/null || true)"
  if [ -z "$_py" ]; then
    echo "  jsonschema-prereq: FAILED: no canonical python3 (one-python resolver: platform/common.sh oc_python); cannot check or install jsonschema" >&2
    return 1
  fi
  _dir="$(oc_pydeps_dir "$_py")" || { echo "  jsonschema-prereq: FAILED: $_py cannot report its version" >&2; return 1; }
  _self_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
  for _f in "${OC_SKILLS_DIR:-$OC_CONFIG/skills}/83-black-friday-launcher/PREREQS.json" \
            "${_self_dir:-.}/83-black-friday-launcher/PREREQS.json"; do
    [ -f "$_f" ] || continue
    _s="$("$_py" -c 'import json, sys
for p in json.load(open(sys.argv[1])).get("prerequisites", []):
    if p.get("pythonModule") == "jsonschema":
        print(p["requirement"]); break' "$_f" 2>/dev/null || true)"
    [ -n "$_s" ] && { _spec="$_s"; break; }
  done

  # A REAL import, never find_spec: jsonschema with its own dependency missing
  # passes find_spec and then fails at first use (L25-BF-40). Also enforces the
  # ">=X.Y" floor, since an old jsonschema imports fine. The existing pydeps
  # folder(s) go first on sys.path, as they do in every importer. Interpreter
  # flags may be passed; the first probe and the post-install probe pass -I -S.
  _oc_jsonschema_probe() {
    local _dirs=() _l
    while IFS= read -r _l; do [ -n "$_l" ] && _dirs+=("$_l"); done < <(oc_pydeps_lookup "$_py")
    "$_py" "$@" -c 'import re, sys
sys.path[:0] = [d for d in sys.argv[2:] if d not in sys.path]
need = re.match(r"^[A-Za-z0-9_.-]+\s*>=\s*(\d+)(?:\.(\d+))?", sys.argv[1])
need = (int(need.group(1)), int(need.group(2) or 0)) if need else (0, 0)
try:
    import jsonschema
    from importlib.metadata import version
    got = (tuple(int(x) for x in re.findall(r"\d+", version("jsonschema"))[:2]) + (0, 0))[:2]
except Exception as e:
    print("%s: %s" % (type(e).__name__, e)); sys.exit(1)
if got < need:
    print("installed %d.%d is older than the required %d.%d" % (got + need)); sys.exit(1)' "$_spec" "${_dirs[@]+"${_dirs[@]}"}" 2>&1
  }

  # Sets _why and _where in the caller. pydeps = importable from the pydeps
  # folder alone by an isolated interpreter; outside = plain import only (the
  # interpreter's own user or system site); missing = neither. _why is the
  # isolated probe's message.
  _oc_jsonschema_where() {
    if _why="$(_oc_jsonschema_probe -I -S)"; then _where=pydeps
    elif _oc_jsonschema_probe >/dev/null 2>&1; then _where=outside
    else _where=missing; fi
  }

  # The readiness receipt (apply mode only; --check never mutates). Same place and
  # shape as the presentation readiness receipt: <root>/logs/<name>.json.
  _oc_jsonschema_receipt() {   # _oc_jsonschema_receipt <READY|NOT_READY> <detail>
    local _rdir="${OC_CONFIG:-}/logs"
    [ "$_mode" = "apply" ] && [ -n "${OC_CONFIG:-}" ] || return 0
    mkdir -p "$_rdir" 2>/dev/null || return 0
    REC_STATUS="$1" REC_DETAIL="$2" REC_SPEC="$_spec" REC_PY="$_py" REC_DIR="$_dir" REC_OUT="$_rdir/launch-skills-readiness.json" \
    "$_py" - <<'RECEOF' 2>/dev/null || true
import datetime, json, os
status = os.environ["REC_STATUS"]
rec = {
    "schema": "launch-skills-readiness/1",
    "status": status,
    "ready": status == "READY",
    "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "interpreter": os.environ["REC_PY"],
    "requirement": os.environ["REC_SPEC"],
    "pydeps_dir": os.environ["REC_DIR"],
    "detail": os.environ["REC_DETAIL"],
    "affects": "Skills 49, 71, 78-83, 44 and 38 (the Black Friday Launcher and the page skills)",
    "note": "written by oc_ensure_jsonschema (lib-onboarding-state.sh). NOT_READY = the Python package is not importable; those skills fail until it is. Content was not rolled back; the next roll retries.",
}
out = os.environ["REC_OUT"]
with open(out + ".tmp", "w") as fh:
    json.dump(rec, fh, indent=2)
os.replace(out + ".tmp", out)
RECEOF
  }

  _oc_jsonschema_where
  if [ "$_where" = "pydeps" ]; then
    echo "  jsonschema-prereq: OK: $_spec importable in $_py"
    _oc_jsonschema_receipt READY "already importable"
    # B17: publish the pydeps folder for bare-python consumers (skills 49/59
    # verify + agent shell). Best-effort: the _shared_write_* helpers exist in
    # install.sh/update-skills.sh; a bare --check caller may not have them.
    if [ "$_mode" = "apply" ]; then
      local _pp; _pp="$(oc_pydeps_export "$_py" 2>/dev/null || true)"
      [ -n "$_pp" ] && export PYTHONPATH="$_pp"
      if [ -n "$_pp" ]; then
        command -v _shared_write_env >/dev/null 2>&1 && _shared_write_env "PYTHONPATH" "$_pp" || true
        command -v _shared_write_ocjson >/dev/null 2>&1 && _shared_write_ocjson "PYTHONPATH" "$_pp" || true
      fi
    fi
    return 0
  fi
  if [ "$_mode" = "check" ]; then
    if [ "$_where" = "outside" ]; then
      echo "  jsonschema-prereq: OK: $_spec importable in $_py (outside pydeps; not in $_dir)"
      return 0
    fi
    echo "  [prereq][83-black-friday-launcher][required] jsonschema :: $_spec NOT importable in $_py ($_why) :: $_py -m pip install --target \"$_dir\" \"$_spec\""
    return 2
  fi
  echo "  jsonschema-prereq: $_spec missing in $_py ($_why) -> installing into $_dir"
  if ! "$_py" -m pip --version >/dev/null 2>&1; then
    if [ "$_where" = "outside" ]; then
      echo "  jsonschema-prereq: OK: $_spec importable in $_py (outside pydeps; pip unavailable to fill pydeps)"
      _oc_jsonschema_receipt READY "importable outside pydeps; pip unavailable to fill pydeps"
      return 0
    fi
    _why="pip is not installed for $_py (Debian: apt-get install python3-pip), so $_spec cannot be installed"
    _oc_jsonschema_receipt NOT_READY "$_why"
    echo "  jsonschema-prereq: FAILED: $_why. Skills 49, 71, 78-83, 44 and 38 will fail until it is." >&2
    return 2
  fi
  # --target is the one install an externally-managed Python (PEP 668) accepts without a flag.
  mkdir -p "$_dir" 2>/dev/null || true
  _out="$("$_py" -m pip install --quiet --disable-pip-version-check --no-input --upgrade --target "$_dir" "$_spec" 2>&1)" || true
  _oc_jsonschema_where
  if [ "$_where" = "pydeps" ]; then
    echo "  jsonschema-prereq: OK: installed $_spec into $_dir and verified the import"
    _oc_jsonschema_receipt READY "installed into $_dir by oc_ensure_jsonschema"
    local _pp2; _pp2="$(oc_pydeps_export "$_py" 2>/dev/null || true)"
    [ -n "$_pp2" ] && export PYTHONPATH="$_pp2"
    if [ -n "$_pp2" ]; then
      command -v _shared_write_env >/dev/null 2>&1 && _shared_write_env "PYTHONPATH" "$_pp2" || true
      command -v _shared_write_ocjson >/dev/null 2>&1 && _shared_write_ocjson "PYTHONPATH" "$_pp2" || true
    fi
    return 0
  fi
  if [ "$_where" = "outside" ]; then
    echo "  jsonschema-prereq: OK: $_spec importable in $_py (outside pydeps; pydeps fill unavailable)"
    _oc_jsonschema_receipt READY "importable outside pydeps; pydeps fill unavailable"
    return 0
  fi
  _oc_jsonschema_receipt NOT_READY "$_spec still not importable in $_py after install into $_dir: $_why"
  echo "  jsonschema-prereq: FAILED: $_spec still not importable in $_py after install into $_dir ($_why). Skills 49, 71, 78-83, 44 and 38 will fail until: $_py -m pip install --target \"$_dir\" --upgrade \"$_spec\"" >&2
  printf '%s\n' "${_out:-}" | tail -n 5 | sed 's/^/    /' >&2
  return 2
}

# ============================================================
# PRD 2.13 — PER-WAVE GOAL STATE + CHEAP MACHINE-CHECKABLE GOALS
# ============================================================
# Wave goals are stored as a "waveGoals" object in the onboarding state file:
#   {
#     "waveGoals": {
#       "wave1": { "status": "pending|in-progress|passed|failed",
#                  "skills": ["01-teach-yourself-protocol","02-back-yourself-up-protocol"],
#                  "failStrikes": 0, "lastCheckedAt": "...", "passedAt": "..." },
#       "wave2": { ... },
#       "wave3": { ... },
#       "wave4": { ... },
#       "wave5": { ... },
#       "overall": { "status": "pending|passed",
#                    "interviewComplete": false,
#                    "workforceBuilt": false,
#                    "closeoutDelivered": false,
#                    "allWavesVerified": false }
#     }
#   }
#
# WAVE SKILL ASSIGNMENTS (mirrors the install plan in install.sh):
#   Wave 1 (FOUNDATION):    01, 02
#   Wave 2 (INTEGRATIONS):  03,04,05,06,07,08,09,10,12,14
#   Wave 3 (CONTENT/SVC):   15,16,17,18,19,20,24,25,26,27,28,29,30,43
#   (11 and 21 were archived in v12.26.0 — see "ARCHIVED skills" note below.)
#   Wave 4 (INFRASTRUCTURE):31,36
#   Wave 5 (USER-INTERACT): 22,23,32,35
#   Wave 6 (EXTENSIONS):    44,45,47,48,49,50,51,52,53,54,55,56,57,69,70,71
#   (46, 58-62 and 72 are deliberately NOT gated; the launch family 78-83 IS gated
#   by its verify.sh — see the OC_WAVE6_SKILLS note: CON-14.)
#
# PER-WAVE GOAL DEFINITION (all must hold for wave to pass):
#   (a) All skills in the wave have status=qc-passed (or interview-pending for Wave 5)
#   (b) Each skill's folder is present on disk in $OC_SKILLS_DIR
#   (c) Each skill with CORE_UPDATES.md has its sentinel present
#   (d) Each skill's qc-*.sh (if present) has recorded qcExit=0
#
# OVERALL GOAL (all must hold):
#   (i)   all 6 waves passed
#   (ii)  interviewComplete = true in workforce-build-state.json
#   (iii) workforce built (department-floor.py would exit 0 — checked by proxy:
#         buildCompletedAt is set in workforce-build-state.json)
#   (iv)  closeout delivered (closeoutStatus=done in workforce-build-state.json)
# ============================================================

# Canonical wave skill lists (match 5-wave install plan in install.sh).
#
# ARCHIVED skills are NEVER listed here. A wave passes only when every skill it
# names is present on disk (goal condition (b) above), so naming a folder that
# does not exist wedges that wave permanently on every box. Skills 11
# (superdesign) and 21 (tavily-search) were archived to `11-superdesign-ARCHIVED`
# / `21-tavily-search-ARCHIVED` in v12.26.0 (commit 0e53c677) but were left in
# Wave 2 / Wave 3 here, which is exactly that failure. Enforced by
# scripts/qc-assert-wave-list-integrity.sh — every name below must resolve to a
# real, non-ARCHIVED skill directory.
OC_WAVE1_SKILLS="01-teach-yourself-protocol 02-back-yourself-up-protocol"
OC_WAVE2_SKILLS="03-agent-browser 04-superpowers 05-ghl-setup 06-ghl-install-pages 07-kie-setup 08-vercel-setup 09-context7 10-github-setup 12-openrouter-setup 14-google-workspace-integration 63-agnes-image"
OC_WAVE3_SKILLS="15-blackceo-team-management 16-summarize-youtube 17-self-improving-agent 18-proactive-agent 19-humanizer 20-youtube-watcher 24-storyboard-writer 25-video-creator 26-caption-creator 27-video-editor 28-cinematic-forge 29-ghl-convert-and-flow 30-fish-audio-api-reference 64-agnes-video 43-graphify-knowledge-graph"
OC_WAVE4_SKILLS="31-upgraded-memory-system 36-ghl-mcp-setup"
OC_WAVE5_SKILLS="22-book-to-persona-coaching-leadership-system 23-ai-workforce-blueprint 32-command-center-setup 35-social-media-planner"

# Wave 6: EXTENSIONS & DOMAIN VERTICALS (skills 44-62, plus 69-archify, 70-lean-core-file-system and 71-blackceo-signature-page).
#
# WHY A SIXTH WAVE, AND WHY IT IS TERMINAL
# ----------------------------------------
# Skills 44-62 are copied to every box unconditionally by the generic `[0-9]*/`
# loop in install.sh (only `*ARCHIVED*` is skipped), but until this list existed
# they appeared in NO wave — so nothing verified they had been installed. The
# per-wave goal check was the ONLY live per-skill verification path: the other
# candidate, oc_onboarding_complete, is never called by any caller (install.sh
# defines a `return 1` stub for it and nothing else references it), so for skills
# 44-62 "installed" was asserted by nothing at all.
#
# These skills land in a SIXTH wave rather than being folded into Waves 1-5 for
# two reasons, both load-bearing:
#
#   1. DEPENDENCY ORDER. A terminal wave satisfies every prerequisite by
#      construction. Several of these skills depend on skills spread across the
#      earlier waves (e.g. 45-design-intelligence-library requires 07-kie-setup,
#      which is in Wave 2 — and Wave 2 runs in PARALLEL, so 45 could not go there
#      without creating an intra-wave ordering violation that 11-superdesign, the
#      skill 45 replaced, never had). Placing them after Wave 5 means no
#      per-skill prerequisite reasoning is required and none can be violated.
#
#   2. NO REGRESSION TO A PASSING WAVE. Adding entries to an existing wave can
#      only ever turn a passing wave into a failing one. Waves 1 and 5 are the
#      only waves with any passing box in the live fleet, so leaving all six
#      existing lists byte-identical means no box can lose a wave it holds today.
#
# Wave 6 is EXTENSIONS, matching the name Start Here.md already gives it
# ("Wave 6 — Extensions & domain verticals").
#
# WHAT IS DELIBERATELY *NOT* IN THIS LIST
# ---------------------------------------
# 44-62 is nineteen folders; six of them are EXCLUDED on the same principle that
# keeps ARCHIVED skills out of the lists above — a wave must name only skills
# that can actually reach qc-passed on an ordinary client box. Gating a skill
# that is designed not to activate would wedge Wave 6 fleet-wide, which is the
# same defect as the phantom entries, just pointed the other way:
#
#   46-kie-callback-relay        Not a per-client install. DEPLOY.md ships ONE
#                                Cloudflare Worker to the OPERATOR's own account
#                                "for the entire operator fleet", and the relay is
#                                only engaged for decks over a size threshold.
#                                It also ships no CORE_UPDATES.md.
#   58-podcast-production-engine SKILL.md: "CANARY, THEN HOLD ... Fleet rollout is
#   59-anthology-engine          HELD at repo-only until the operator gives the
#                                explicit OK. No client box is touched by the
#                                build." A box without these is the DOCUMENTED
#                                CORRECT STATE, not a defect.
#   60-zhc-early-warning-system  Files ship everywhere, but activation is gated on
#   61-loop-protection-system    rollout.json / OPENCLAW_LOOP_PROTECTION_ROLLOUT
#                                and no-ops with a HELD note until the operator
#                                arms it ("A repo merge is not a roll.").
#   62-cinematic-web-funnel-engine  SKILL.md: "This is the skeleton unit ... the
#                                front door today correctly and honestly refuses
#                                to certify any run, because no phase gate scripts
#                                exist yet."
#
# Those six stay ungated until the operator lifts the HOLD (58-61), the skeleton
# is finished (62), or the relay is modelled as operator infrastructure rather
# than a client skill (46). Add them here at that point — not before.
#
# THE LAUNCH FAMILY 78-83 (78-signature-product-selection, 79-signature-order-form,
# 80-signature-upsell, 81-signature-downsell, 82-signature-thank-you,
# 83-black-friday-launcher) IS GATED (CON-14 cured): each ships a verify.sh
# (version lockstep plus its unit suite; 80 wraps its verify.py), and
# oc_gate_skill runs that verify.sh for every skill named in
# OC_VERIFY_GATED_SKILLS because the family ships no qc-*.sh. A verify.sh that
# exits nonzero, or is missing, makes the skill qc-failed. The one runtime
# requirement, `jsonschema`, is provisioned before the gate by oc_ensure_jsonschema
# (install.sh Step 6.5c, update-skills.sh post-stamp convergence,
# `--prereqs-check` to inspect; declared in 83-black-friday-launcher/PREREQS.json).
# 72-motion-video-plus (verify.sh, no qc-*.sh, not part of the 78-83 seam family)
# stays ungated: EXPLICIT EXCLUSION, CON-14, 72-motion-video-plus, until the
# operator rules on it. Entries sit in ascending order, after 77.
#
# ORDERING WITHIN THE WAVE: several entries name an earlier Wave 6 skill as a
# prerequisite (49 and 56 need 47; 50 and 56 need 44). Ascending skill-number
# order satisfies every one of those, which is why the watchdog prompt tells the
# agent to install this wave in ascending order and to read each skill's
# SKILL.md Prerequisites section first.
#
# 69-archify (added v25.1.0) is the wave's first entry above the original 44-62
# range, so it sorts last and changes no existing entry's position. It is GATED
# because it satisfies the same test the six exclusions above fail: it reaches
# qc-passed on an ordinary client box, verified rather than assumed —
# `node bin/archify.mjs doctor` reports all 15 subsystems ok (exit 0), the
# runtime has ZERO package dependencies (package.json declares none; bin/ only
# imports `node:` builtins), so there is no `npm install` step to fail, and its
# only prerequisite is Node >= 18, which every box already has because OpenClaw
# itself requires it. That prerequisite is declared machine-readably in
# 69-archify/PREREQS.json (a `binary` entry) so a box without Node reports a
# named missing prereq via shared-utils/check-skill-prereqs.sh instead of
# wedging the wave. The verification path is
# 69-archify/scripts/onboarding-smoke.sh (doctor + validate + render, exits
# non-zero on failure). Note that 69-archify's upstream repo-level npm scripts
# (check:viewer, check:release-identity, build:*) are deliberately NOT usable
# here and are NOT part of the qc-passed path — they reference the upstream
# monorepo root ../scripts/, which is not vendored.
#
# 70-lean-core-file-system (added with skill 70 v1.0.0) sorts after 69 and changes
# no existing entry's position. It is GATED on the same test: its qc gate
# (70-lean-core-file-system/qc-70-lean-core-file-system.sh) needs only bash and
# python3, builds throwaway fixtures and a fake `openclaw`, and never depends on
# the box's gateway or model list, so it reaches qc-passed on any ordinary
# client box. Its CORE_UPDATES sentinel is stamped by its own wire.sh, which
# update-skills.sh runs on every roll. The weekly cron job it registers is
# deliberately NOT part of qc-passed: a box whose model list lacks one of the
# two DeepSeek V4.1 Flash identifiers gets a named refusal (wire.sh exit 4,
# retried next roll), never a wedged wave.
#
# 71-blackceo-signature-page (added with skill 71 v1.0.0) sorts after 70 and
# changes no existing entry's position. GATED because it satisfies the same
# test: CORE_UPDATES.md ships with no target sections, so the
# update-skills.sh merger stamps its sentinel unconditionally (no mergeable
# section, WARN only); it ships no qc-*.sh and no wire.sh, so no box-side
# installer or model dependency can wedge the wave. Reaches qc-passed on any
# ordinary client box whose skills registry lists blackceo-signature-page.
#
# 77-council-of-wise-elders (added with skill 77 v1.0.0) sorts after 71 and
# changes no existing entry's position. GATED because it satisfies the same
# test: the gate resolves its bundled qc-council-of-wise-elders.sh, whose
# checks are structural only (doctor over the shipped tree: layout,
# frontmatter and version agreement, the nine-seat roster with exact profile
# labels, JSON validity, manifest hash, no state files inside the folder)
# and never depend on a model, a provider, a running service, or the
# network, so it reaches qc-passed on any ordinary client box. Its
# CORE_UPDATES.md ships one mergeable AGENTS.md section, which the generic
# update-skills.sh merger applies and stamps on every roll. It also ships
# wire.sh (builds the runtime and starts the Council service on the box),
# which cannot wedge the wave: every not-ready state (old Node, no npm, no
# pm2, port in use, no GUI session, unhealthy service) prints one typed
# COUNCIL_WIRE line and exits 0, and only RUNTIME_BUILD_FAILED exits 1, which
# merely withholds the .wired sentinel so the next roll retries. Stated
# plainly so the gate is never misread: the gate certifies the installed
# package, not a live council run. The deliberation runtime and the nine
# advisor packs are built and ship in this package (CWE-039 final
# packaging; all nine packs qualified bibliographic_only at CWE-042, and
# the Brunson private-scope material is stripped from the distributable
# archive at packaging). A live session still requires the
# client-selected route and a run grant, which the gate does not
# exercise.
OC_WAVE6_SKILLS="44-convert-and-flow-operator 45-design-intelligence-library 47-movie-producer 48-facebook-ad-generator 49-signature-funnel 50-email-engine 51-signature-presentation 52-avatar-alchemist 53-book-writer 54-anthology-writer 55-product-bio 56-sales-page-assets 57-social-media-in-a-box 69-archify 70-lean-core-file-system 71-blackceo-signature-page 77-council-of-wise-elders 78-signature-product-selection 79-signature-order-form 80-signature-upsell 81-signature-downsell 82-signature-thank-you 83-black-friday-launcher"

# Skills whose verify.sh (not a qc-*.sh) is the install gate; read by oc_gate_skill.
OC_VERIFY_GATED_SKILLS="78-signature-product-selection 79-signature-order-form 80-signature-upsell 81-signature-downsell 82-signature-thank-you 83-black-friday-launcher"

# ------------------------------------------------------------
# oc_wave_state_init
#   Seed the waveGoals block in the state file if not present.
#   Idempotent — only seeds; never clobbers existing wave status.
# ------------------------------------------------------------
oc_wave_state_init() {
  # v20.0.91: oc_state_seed can now return nonzero. Guard the call so a seed
  # failure cannot abort this function under a caller's `set -e` (it is followed
  # by further statements), while still being loud. This function's own return
  # contract is deliberately unchanged.
  if [ ! -f "$ONBOARDING_STATE_FILE" ]; then
    oc_state_seed "${OC_SKILLS_DIR:-$OC_CONFIG/skills}" \
      || printf 'oc_wave_state_init: seed failed; wave goals may be incomplete in %s\n' \
           "$ONBOARDING_STATE_FILE" >&2
  fi
  W1="$OC_WAVE1_SKILLS" W2="$OC_WAVE2_SKILLS" W3="$OC_WAVE3_SKILLS" \
  W4="$OC_WAVE4_SKILLS" W5="$OC_WAVE5_SKILLS" W6="$OC_WAVE6_SKILLS" \
  STATE_FILE="$ONBOARDING_STATE_FILE" NOW="$(oc_state_now)" python3 - <<'PYEOF' 2>/dev/null || true
import json, os
sf = os.environ["STATE_FILE"]
now = os.environ["NOW"]
try:    state = json.load(open(sf))
except Exception: state = {}
wg = state.setdefault("waveGoals", {})

for num, key in enumerate(["wave1","wave2","wave3","wave4","wave5","wave6"], 1):
    env_key = f"W{num}"
    skills = os.environ.get(env_key, "").split()
    if key not in wg:
        wg[key] = {
            "status": "pending",
            "skills": skills,
            "failStrikes": 0,
            "lastCheckedAt": None,
            "passedAt": None,
        }
    else:
        # Refresh skill list (never downgrade status)
        wg[key]["skills"] = skills
        wg[key].setdefault("failStrikes", 0)

if "overall" not in wg:
    wg["overall"] = {
        "status": "pending",
        "allWavesVerified": False,
        "interviewComplete": False,
        "workforceBuilt": False,
        "workspaceMaterialized": False,
        "closeoutDelivered": False,
    }

json.dump(state, open(sf, "w"), indent=2)
PYEOF
}

# ------------------------------------------------------------
# oc_wave_goal_check <wave_num>   (1-5)
#   CHEAP MACHINE-CHECKABLE per-wave goal check.
#   Reads .onboarding-state.json — near-zero tokens, no network.
#   Returns 0 = wave goal PASSED, 1 = incomplete.
#   Increments failStrikes on fail; records lastCheckedAt each call.
#   Does NOT call the agent or openclaw CLI.
# ------------------------------------------------------------
oc_wave_goal_check() {
  local wave_num="$1"
  local wave_key="wave${wave_num}"
  [ -f "$ONBOARDING_STATE_FILE" ] || return 1

  WAVE_KEY="$wave_key" STATE_FILE="$ONBOARDING_STATE_FILE" \
  OC_SKILLS_DIR="${OC_SKILLS_DIR:-$OC_CONFIG/skills}" NOW="$(oc_state_now)" \
  python3 - <<'PYEOF' 2>/dev/null
import json, os, sys
sf   = os.environ["STATE_FILE"]
wkey = os.environ["WAVE_KEY"]
sdir = os.environ["OC_SKILLS_DIR"]
now  = os.environ["NOW"]

try:    state = json.load(open(sf))
except Exception: sys.exit(1)

wg = state.get("waveGoals", {})
wave = wg.get(wkey)
if not wave:
    sys.exit(1)

skills = wave.get("skills", [])
sk_state = state.get("skills", {})

# Goal check: all wave skills must be qc-passed (or interview-pending for wave5)
wave5 = (wkey == "wave5")
failed = []
for skill in skills:
    st = sk_state.get(skill, {}).get("status", "pending")
    if wave5 and st == "interview-pending":
        continue
    if st != "qc-passed":
        failed.append(f"{skill}:{st}")

# (b) folder present on disk
missing_folders = []
for skill in skills:
    p = os.path.join(sdir, skill)
    if not os.path.isdir(p):
        missing_folders.append(skill)

# (c) CORE_UPDATES sentinel
missing_sentinels = []
for skill in skills:
    if sk_state.get(skill, {}).get("hasCoreUpdates") and \
       not sk_state.get(skill, {}).get("coreUpdatesSentinelPresent"):
        missing_sentinels.append(skill)

# (d) qcExit == 0 (only for skills that have a qc script)
bad_qc = []
for skill in skills:
    e = sk_state.get(skill, {})
    qc_exit = e.get("qcExit")
    if qc_exit is not None and qc_exit != 0 and qc_exit != "null":
        bad_qc.append(f"{skill}:qcExit={qc_exit}")

now_val = now
if failed or missing_folders or missing_sentinels or bad_qc:
    wave["failStrikes"] = wave.get("failStrikes", 0) + 1
    wave["lastCheckedAt"] = now_val
    json.dump(state, open(sf, "w"), indent=2)
    sys.exit(1)

# All pass — mark wave passed
wave["status"] = "passed"
wave["passedAt"] = now_val
wave["lastCheckedAt"] = now_val
wave["failStrikes"] = 0  # reset on pass
json.dump(state, open(sf, "w"), indent=2)
sys.exit(0)
PYEOF
}

# ------------------------------------------------------------
# oc_workspace_departments_materialized
#   FAIL-CLOSED workspace-shell gate wrapper. Returns:
#     0  every required workspace department is FULLY MATERIALIZED (gate rc=0)
#     1  a required dept is SHELL/PARTIAL (gate rc=3) OR no workspace yet (rc=4)
#        OR the gate could not run (rc=2 / missing) — when in doubt, FAIL.
#   This is the workspace-layer extension of the onboarding HONESTY contract:
#   a role-library TEMPLATE copied to the skills/ tree ("TEMPLATE DEPLOYED") is
#   NOT a built workspace department ("WORKSPACE INSTANTIATED"). Reporting one as
#   the other is the exact false-"done" this gate makes impossible. Sets the
#   global OC_WORKSPACE_GATE_RC so callers can distinguish "shell" (3) from
#   "no workforce yet" (4).
# ------------------------------------------------------------
oc_workspace_departments_materialized() {
  OC_WORKSPACE_GATE_RC=2
  # Resolve the gate script: sibling scripts/ in the repo, or the deployed
  # skills/scripts/ tree on a client box (Mac ~/.openclaw, VPS /data/.openclaw).
  local _self_dir gate=""
  _self_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
  for _c in \
    "${_self_dir:+$_self_dir/scripts/qc-assert-workspace-departments-built.sh}" \
    "$OC_CONFIG/skills/scripts/qc-assert-workspace-departments-built.sh" \
    "$HOME/.openclaw/skills/scripts/qc-assert-workspace-departments-built.sh" \
    "/data/.openclaw/skills/scripts/qc-assert-workspace-departments-built.sh"; do
    [ -n "$_c" ] && [ -f "$_c" ] && { gate="$_c"; break; }
  done
  # FAIL-CLOSED: if the gate is missing, we cannot prove materialization → fail.
  [ -z "$gate" ] && return 1
  # OC_WORKSPACE_DEPARTMENTS_DIR lets a caller that already resolved the
  # departments dir (tests; a build step that just wrote it) pin it precisely,
  # bypassing live detect_platform resolution. Otherwise the gate self-resolves.
  if [ -n "${OC_WORKSPACE_DEPARTMENTS_DIR:-}" ]; then
    bash "$gate" --departments-dir "$OC_WORKSPACE_DEPARTMENTS_DIR" >/dev/null 2>&1
  else
    bash "$gate" >/dev/null 2>&1
  fi
  OC_WORKSPACE_GATE_RC=$?
  [ "$OC_WORKSPACE_GATE_RC" -eq 0 ] && return 0
  return 1
}

# ------------------------------------------------------------
# oc_repo_consistency_ok
#   BUILD-START PREFLIGHT: the installed Skill 23 repo must be internally
#   consistent across its SIX independent sources of truth before a client
#   workforce build is allowed to run:
#     FLOOR (department-naming-map.json mandatory + universal-primary verticals)
#     ROSTERS (suggested-roles/*.md)         ROLE LIBRARY (templates/role-library/_index.json)
#     SOP SOURCE (role-library / Skill-42)   PERSONA DOMAINS (build-workforce dept_to_domains x2
#                                            + create_role_workspaces DEPT_DOMAIN_HINTS)
#     no ORPHANS.
#   Six departments once shipped UNBUILDABLE because NOTHING cross-checked floor
#   vs rosters. A client build must REFUSE to run against a drifted repo rather
#   than silently produce a half-built workforce. Delegates to the SAME gate CI
#   runs (qc-assert-repo-consistency.py — the BARE invocation runs BOTH the
#   5-dimension consistency gate AND the v12.25.0 artifact-coverage gate:
#   org-chart / routing / command-center / dreaming / bootstrap / skills-count /
#   version). Returns:
#     0  consistent (gate rc=0)
#     1  CONSISTENCY drift (rc=5) OR ARTIFACT drift (rc=6) OR the gate could not
#        run / is missing — FAIL-CLOSED (any nonzero rc refuses the build).
#   Sets OC_REPO_CONSISTENCY_RC so callers can distinguish 5-dimension drift (5)
#   from artifact drift (6) / could-not-run (2) / missing (127).
# ------------------------------------------------------------
oc_repo_consistency_ok() {
  OC_REPO_CONSISTENCY_RC=127
  local _self_dir gate=""
  _self_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
  for _c in \
    "${_self_dir:+$_self_dir/23-ai-workforce-blueprint/scripts/qc-assert-repo-consistency.py}" \
    "$OC_CONFIG/skills/23-ai-workforce-blueprint/scripts/qc-assert-repo-consistency.py" \
    "$HOME/.openclaw/skills/23-ai-workforce-blueprint/scripts/qc-assert-repo-consistency.py" \
    "/data/.openclaw/skills/23-ai-workforce-blueprint/scripts/qc-assert-repo-consistency.py"; do
    [ -n "$_c" ] && [ -f "$_c" ] && { gate="$_c"; break; }
  done
  # FAIL-CLOSED: if the gate is missing, we cannot prove consistency → refuse.
  [ -z "$gate" ] && return 1
  local _skill_dir
  _skill_dir="$(cd "$(dirname "$gate")/.." 2>/dev/null && pwd)"
  python3 "$gate" --skill-dir "$_skill_dir" >/dev/null 2>&1
  OC_REPO_CONSISTENCY_RC=$?
  [ "$OC_REPO_CONSISTENCY_RC" -eq 0 ] && return 0
  return 1
}

# ------------------------------------------------------------
# oc_overall_goal_check
#   CHEAP overall goal check (reads two state files, no network):
#   (i) all 6 waves passed in waveGoals, (ii) interviewComplete in
#   workforce-build-state.json, (iii) workforce built — buildCompletedAt set AND
#   the WORKSPACE-SHELL gate passes (workspace departments materialized, NOT just
#   a template on disk), (iv) closeoutStatus=done.
#   Returns 0 = all goals met, 1 = incomplete.
#
#   v12.23.0: criterion (iii) no longer trusts buildCompletedAt alone. A
#   hand-seeded buildCompletedAt while the workspace departments are empty shells
#   was the false-"done" that cost the owner real money. The workspace-shell gate
#   (qc-assert-workspace-departments-built.sh) must ALSO pass with raw counts.
# ------------------------------------------------------------
oc_overall_goal_check() {
  [ -f "$ONBOARDING_STATE_FILE" ] || return 1
  local wf_state="${OC_WORKSPACE_DEFAULT:-$OC_CONFIG/workspace}/.workforce-build-state.json"

  # FAIL-CLOSED workspace-shell gate (raw on-disk verification, not JSON state).
  local ws_materialized="false"
  if oc_workspace_departments_materialized; then ws_materialized="true"; fi

  STATE_FILE="$ONBOARDING_STATE_FILE" WF_STATE="$wf_state" \
  WS_MATERIALIZED="$ws_materialized" \
  NOW="$(oc_state_now)" python3 - <<'PYEOF' 2>/dev/null
import json, os, sys
sf  = os.environ["STATE_FILE"]
wfs = os.environ["WF_STATE"]
now = os.environ["NOW"]

try:    state = json.load(open(sf))
except Exception: sys.exit(1)

wg = state.get("waveGoals", {})
ov = wg.setdefault("overall", {"status":"pending","allWavesVerified":False,
                                "interviewComplete":False,"workforceBuilt":False,
                                "workspaceMaterialized":False,
                                "closeoutDelivered":False})

# (i) all 6 waves passed
all_waves = all(
    wg.get(f"wave{n}", {}).get("status") == "passed"
    for n in range(1, 7)
)
ov["allWavesVerified"] = all_waves

# Read workforce build state (may not exist if workforce hasn't started)
wf = {}
if os.path.isfile(wfs):
    try: wf = json.load(open(wfs))
    except Exception: pass

# (ii) interview complete
ov["interviewComplete"] = bool(wf.get("interviewComplete"))

# v12.23.0 WORKSPACE-SHELL HONESTY: "TEMPLATE DEPLOYED" != "WORKSPACE
# INSTANTIATED". The workspace-shell gate (run by the bash wrapper) verifies the
# client's WORKSPACE departments are materialized with RAW counts — a template
# copied to the skills/ tree can never satisfy it. We record it as its own field
# AND require it for "workforce built": a hand-seeded buildCompletedAt is no
# longer sufficient.
ws_materialized = (os.environ.get("WS_MATERIALIZED") == "true")
ov["workspaceMaterialized"] = ws_materialized
# (iii) workforce built = buildCompletedAt set AND workspace actually materialized
ov["workforceBuilt"] = bool(wf.get("buildCompletedAt")) and ws_materialized
# (iv) closeout delivered
ov["closeoutDelivered"] = (wf.get("closeoutStatus") == "done")

passed = (all_waves and ov["interviewComplete"] and ov["workforceBuilt"]
          and ov["workspaceMaterialized"] and ov["closeoutDelivered"])
if passed:
    ov["status"] = "passed"
else:
    ov.setdefault("status", "pending")

json.dump(state, open(sf, "w"), indent=2)
sys.exit(0 if passed else 1)
PYEOF
}

# ------------------------------------------------------------
# oc_next_incomplete_wave
#   Print the wave number (1-6) of the FIRST wave that is not passed,
#   or empty string if all waves passed.
# ------------------------------------------------------------
oc_next_incomplete_wave() {
  [ -f "$ONBOARDING_STATE_FILE" ] || { echo "1"; return 0; }
  STATE_FILE="$ONBOARDING_STATE_FILE" python3 - <<'PYEOF' 2>/dev/null
import json, os
try:    state = json.load(open(os.environ["STATE_FILE"]))
except Exception: print("1"); raise SystemExit
wg = state.get("waveGoals", {})
for n in range(1, 7):
    k = f"wave{n}"
    if wg.get(k, {}).get("status") != "passed":
        print(n); raise SystemExit
print("")  # all passed
PYEOF
}

# ------------------------------------------------------------
# oc_wave_fail_strikes <wave_num>
#   Print the failStrikes count for the wave (0 if unknown).
# ------------------------------------------------------------
oc_wave_fail_strikes() {
  local wave_num="$1"
  [ -f "$ONBOARDING_STATE_FILE" ] || { echo "0"; return 0; }
  WAVE_KEY="wave${wave_num}" STATE_FILE="$ONBOARDING_STATE_FILE" python3 - <<'PYEOF' 2>/dev/null
import json, os
try:    state = json.load(open(os.environ["STATE_FILE"]))
except Exception: print("0"); raise SystemExit
print(state.get("waveGoals",{}).get(os.environ["WAVE_KEY"],{}).get("failStrikes",0))
PYEOF
}

# ------------------------------------------------------------
# oc_wave_skills_status <wave_num>
#   Print a compact summary of skill statuses for the given wave.
#   E.g.: "01-teach-yourself-protocol:qc-passed 02-back-yourself-up-protocol:pending"
#
#   This string is what the watchdog puts in front of the agent as "Skills: ...",
#   so it must explain why the wave it accompanies is failing. It used to read the
#   state file ONLY, which meant a skill whose FOLDER had gone missing still
#   printed ":qc-passed" — the wave failed goal condition (b) while the message
#   describing it said everything was fine, giving the agent nothing to act on.
#   Disk is checked here too, and reported first, because a missing folder is the
#   condition the agent must fix before any status can mean anything.
# ------------------------------------------------------------
oc_wave_skills_status() {
  local wave_num="$1"
  [ -f "$ONBOARDING_STATE_FILE" ] || return 0
  WAVE_KEY="wave${wave_num}" STATE_FILE="$ONBOARDING_STATE_FILE" \
  OC_SKILLS_DIR="${OC_SKILLS_DIR:-$OC_CONFIG/skills}" python3 - <<'PYEOF' 2>/dev/null
import json, os
try:    state = json.load(open(os.environ["STATE_FILE"]))
except Exception: raise SystemExit
wg = state.get("waveGoals", {})
skills = wg.get(os.environ["WAVE_KEY"], {}).get("skills", [])
sk = state.get("skills", {})
sdir = os.environ.get("OC_SKILLS_DIR", "")
parts = []
for s in skills:
    if sdir and not os.path.isdir(os.path.join(sdir, s)):
        parts.append(f"{s}:MISSING-FOLDER")
        continue
    parts.append(f"{s}:{sk.get(s,{}).get('status','pending')}")
print(" ".join(parts))
PYEOF
}
# ============================================================
# U049 -- WORKFORCE BUILD-STATE SCHEMA VERSION + MIGRATION
# ============================================================
WORKFORCE_BUILD_STATE_SCHEMA_VERSION=2
_oc_state_shared_utils="$(cd "$(dirname "${BASH_SOURCE[0]}")/shared-utils" 2>/dev/null && pwd)"
migrate_build_state() {
  local state_file="$1" _rc=0
  [ -f "$state_file" ] || return 1
  python3 "$_oc_state_shared_utils/workforce_build_state.py" --migrate "$state_file" || _rc="$?"
  return "$_rc"
}
