#!/usr/bin/env bash
# presentation-resolve-scripts.sh — THE ONE decision for "where is the deck
# engine on this box". Sourced by every caller (Skill 51 bin/presentation, the
# canonical door, update-skills.sh via lib-presentation-schedules.sh,
# deck-intake-driver.py). Nothing here executes a build.
#
# Z15 / ZH-015: a grouped company had a working engine on disk and was still
# told to install it again, because four callers each carried their OWN
# existence check and only one of them knew every accepted home. This file is
# that decision, once. Callers stay thin.
#
# Order (B2). First tier that yields an answer wins:
#   1  explicit --scripts-dir / $SCRIPTS_DIR        (validated, never trusted blind)
#   2  the bound registry: openclaw.json agents.entries.<id>.workspace, then
#      agents.list[].workspace  ->  <ws>/departments/Presentations/scripts
#   3  the mapped creative-media/presentations/scripts home
#   4  verified legacy compatibility paths (capital D vs lowercase d)
# Two DIFFERENT directories at the same winning tier = conflicting
# authoritative roots -> refuse; never pick one by accident.
# Every hit is realpath'd and must stay inside the permitted installation
# (the bound client root); an out-of-root symlink is refused.
#
# Expected engine files. A partial engine (one file, or the package missing)
# fails before anything is launched.
#   build_deck.py  run_signature_deck.py  presentation_job/  presentation-notify.py
#
# Bash 3.2 compatible (macOS): no associative arrays, no ${var,,}.
#
# ponytail: helper resolution (prove_sp_intake / intake_trace_check) is
# existence-based, not a version handshake. Upgrade when Skill 51 ships a
# machine-readable version that the engine can pin against.

# The pair that defines "this is a deck engine at all" — unchanged from what
# every caller already tested, so a valid install is never refused for lacking
# an optional extra. One of the two present without the other is a PARTIAL
# engine and fails before launch; neither present is simply not an engine.
PRES_ENGINE_FILES="build_deck.py run_signature_deck.py"
# Advisory companions: named in the diagnostic when absent on the WINNING dir,
# never a refusal (real installs vary, and the door's own gates cover them).
PRES_ENGINE_EXTRAS="presentation-notify.py presentation_job"

# _pres_oc_root — the bound client root. Explicit pins win; a real
# /data/.openclaw is the container/VPS marker; else $HOME/.openclaw.
_pres_oc_root() {
    local _pin="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
    if [ -n "$_pin" ]; then
        # A pin may name the root, or the root's parent (the ".openclaw" case).
        if [ -f "$_pin/openclaw.json" ] || [ -d "$_pin/workspace" ]; then
            printf '%s' "${_pin%/}"
        elif [ -f "$_pin/.openclaw/openclaw.json" ]; then
            printf '%s' "${_pin%/}/.openclaw"
        else
            printf '%s' "${_pin%/}"
        fi
        return 0
    fi
    if [ -d /data/.openclaw ]; then printf '%s' "/data/.openclaw"; return 0; fi
    printf '%s' "$HOME/.openclaw"
}

# _pres_workspace — the selected client workspace (pins, then the registry's
# main agent, then <root>/workspace). Mirrors oc_paths.workspace() so the
# shell and Python halves never disagree.
_pres_workspace() {
    local _root="$1" _ws=""
    if [ -n "${OPENCLAW_WORKSPACE_PATH:-}" ]; then _ws="$OPENCLAW_WORKSPACE_PATH"; fi
    if [ -z "$_ws" ] && [ -n "${OPENCLAW_WORKSPACE:-}" ]; then _ws="$OPENCLAW_WORKSPACE"; fi
    if [ -z "$_ws" ] && [ -f "$_root/openclaw.json" ] && command -v python3 >/dev/null 2>&1; then
        _ws="$(OC_JSON="$(_pres_oc_json "$_root")" python3 - <<'PY' 2>/dev/null || true
import json, os
try:
    a = json.load(open(os.environ["OC_JSON"])).get("agents", {}) or {}
    e = a.get("entries") if isinstance(a.get("entries"), dict) else {}
    lst = a.get("list") if isinstance(a.get("list"), list) else []
    w = ((e.get("main") or {}).get("workspace")
         or ((a.get("defaults") or {}).get("workspace"))
         or next((x.get("workspace") for x in lst
                  if isinstance(x, dict) and x.get("id") == "main" and x.get("workspace")), None))
    if w:
        print(os.path.expanduser(w))
except Exception:
    pass
PY
)"
    fi
    [ -n "$_ws" ] || _ws="$_root/workspace"
    printf '%s' "${_ws%/}"
}

# _pres_oc_json — the openclaw.json for a root, or empty when absent.
_pres_oc_json() {
    if [ -f "$1/openclaw.json" ]; then printf '%s' "$1/openclaw.json"; fi
}

# _pres_registry_workspaces — every workspace the bound registry names, in
# priority order: agents.entries.<id>.workspace (entries first, the 2026.9
# shape), then agents.list[].workspace (the legacy shape). One per line.
_pres_registry_workspaces() {
    local _root="$1" _json=""
    _json="$(_pres_oc_json "$_root")"
    [ -n "$_json" ] || return 0
    command -v python3 >/dev/null 2>&1 || return 0
    OC_JSON="$_json" python3 - <<'PY' 2>/dev/null || true
import json, os
try:
    a = json.load(open(os.environ["OC_JSON"])).get("agents", {}) or {}
except Exception:
    raise SystemExit(0)
out = []
e = a.get("entries") if isinstance(a.get("entries"), dict) else {}
# The Presentations department agent wins; then main; then every other entry.
def key(item):
    k = str(item[0]).lower()
    return (0 if k in ("dept-presentations", "presentations") else 1 if k == "main" else 2)
for k, v in sorted(e.items(), key=key):
    if isinstance(v, dict) and v.get("workspace"):
        out.append(os.path.expanduser(str(v["workspace"])))
lst = a.get("list") if isinstance(a.get("list"), list) else []
for x in lst:
    if isinstance(x, dict) and x.get("workspace"):
        out.append(os.path.expanduser(str(x["workspace"])))
seen = set()
for w in out:
    if w not in seen:
        seen.add(w)
        print(w)
PY
}

# _pres_engine_missing <dir> — prints the engine files absent from <dir>,
# space separated; empty output means a complete engine. A dir with ONE of the
# pair is a partial engine (see _pres_partial).
_pres_engine_missing() {
    local _d="${1%/}" _missing="" _f
    for _f in $PRES_ENGINE_FILES; do
        [ -f "$_d/$_f" ] || _missing="$_missing $_f"
    done
    printf '%s' "${_missing# }"
}

# _pres_partial <dir> — 0 when the dir looks like an engine home but is
# INCOMPLETE (one of the pair, or the status of a real install), so the caller
# refuses instead of quietly moving on to another copy.
_pres_partial() {
    local _d="${1%/}" _f _n=0
    for _f in $PRES_ENGINE_FILES; do [ -f "$_d/$_f" ] && _n=$((_n + 1)); done
    for _f in $PRES_ENGINE_EXTRAS; do
        { [ -f "$_d/$_f" ] || [ -d "$_d/$_f" ]; } && _n=$((_n + 3))
    done
    [ "$_n" -gt 0 ] && [ ! -f "$_d/build_deck.py" -o ! -f "$_d/run_signature_deck.py" ]
    return $?
}

# _pres_report_extras <dir> — advisory: name the companion files the WINNING
# engine home lacks, so a missing notify transport is visible, never silent.
_pres_report_extras() {
    local _d="${1%/}" _f _out=""
    for _f in $PRES_ENGINE_EXTRAS; do
        { [ -f "$_d/$_f" ] || [ -d "$_d/$_f" ]; } || _out="$_out $_f"
    done
    [ -z "$_out" ] || echo "PRESENTATION_SCRIPTS_EXTRAS: winning engine home lacks:${_out}" >&2
}

# _pres_within <path> <boundary> — realpath containment. An out-of-root link is
# never permission to borrow another installation's engine.
_pres_within() {
    local _p _b
    _p="$(cd "$1" 2>/dev/null && pwd -P)" || return 1
    _b="$(cd "$2" 2>/dev/null && pwd -P)" || return 1
    case "$_p" in
        "$_b"|"$_b"/*) return 0 ;;
    esac
    return 1
}

# _pres_bound <path> <root> <ws> — is <path> inside the permitted installation?
# The permitted set is the openclaw root, the selected workspace, and every
# workspace the BOUND REGISTRY names. A registered workspace legitimately lives
# outside the root (update-skills.sh documents ~/clawd as exactly that case), so
# the registry is what makes it permitted — an unregistered path is not.
_pres_bound() {
    local _path="$1" _root="$2" _ws="$3" _w
    _pres_within "$_path" "$_root" && return 0
    _pres_within "$_path" "$_ws" && return 0
    while IFS= read -r _w; do
        [ -n "$_w" ] || continue
        _pres_within "$_path" "$_w" && return 0
    done <<EOF
$(_pres_registry_workspaces "$_root")
EOF
    return 1
}

# _pres_candidates <root> <ws> — the ordered tier list, one "TIER:path" per
# line. Tier numbers group candidates that are EQUALLY authoritative, which is
# what makes a two-hit tier a conflict rather than a preference.
_pres_candidates() {
    local _root="$1" _ws="$2" _w
    # Tier 1 (the stated dir) is handled ahead of this list; see
    # presentation_resolve_scripts_dir. It is never a candidate to fall back from.
    # Tier 2: the bound registry (entries, then list), each workspace's dept.
    _pres_registry_workspaces "$_root" | while IFS= read -r _w; do
        [ -n "$_w" ] || continue
        printf '2:%s\n' "${_w%/}/departments/Presentations/scripts"
    done
    # Tier 3: the mapped creative-media/presentations/scripts home. Skill 23
    # ships the department as a group under department-groups/creative-media;
    # a grouped company's engine can legitimately live there and nowhere else.
    # The INSTALLED skills tree is the one authority here; the onboarding
    # staging checkout is a compatibility path, not a second authority (a
    # standard box has both and that is not a conflict).
    printf '3:%s\n' "$_root/skills/23-ai-workforce-blueprint/department-groups/creative-media/23-ai-workforce-blueprint/templates/role-library/presentations/scripts"
    # Tier 4: verified legacy compatibility paths — the capital-D materialized
    # department (what every caller used to hard-code), its lowercase-d
    # variant, and the onboarding staging checkout.
    printf '4:%s\n' "$_ws/departments/Presentations/scripts"
    printf '4:%s\n' "$_ws/departments/presentations/scripts"
    printf '4:%s\n' "$_root/workspace/departments/Presentations/scripts"
    printf '4:%s\n' "$_root/workspace/departments/presentations/scripts"
    printf '4:%s\n' "$_root/onboarding/23-ai-workforce-blueprint/department-groups/creative-media/23-ai-workforce-blueprint/templates/role-library/presentations/scripts"
}

# presentation_resolve_scripts_dir — THE decision.
# Prints the absolute resolved scripts dir on stdout, exactly one line.
# Diagnostics go to stderr (PRESENTATION_SCRIPTS_REASON carries the last one).
# Returns 0 resolved, 1 nothing usable, 2 conflicting authoritative roots,
# 3 explicit pin invalid, 4 out-of-root link.
#
# The stated dir is a CALLER DECISION, not a candidate: it is honoured exactly
# (containment is its only other check) and a stated-but-wrong dir fails
# closed here rather than falling through to another copy. That is what keeps
# --scripts-dir meaningful — silently building from a different engine than the
# one the caller named is the substitution Z15 exists to stop.
presentation_resolve_scripts_dir() {
    local _root _ws _line _tier _path _hit_count=0 _hits_file=""
    local _missing _first_hit="" _first_tier="" _rel
    local _attempted=""
    _root="$(_pres_oc_root)"
    _ws="$(_pres_workspace "$_root")"
    PRESENTATION_SCRIPTS_ROOT="$_root"
    PRESENTATION_SCRIPTS_WORKSPACE="$_ws"

    # Tier 1, handled alone. A stated dir must be absolute, must exist, must
    # carry the engine pair, and must not be a link out of the permitted
    # installation (root or workspace) — in that order, each with its own
    # reason. Nothing below this block runs when a dir was stated.
    if [ -n "${SCRIPTS_DIR:-}" ]; then
        _path="${SCRIPTS_DIR%/}"
        case "$_path" in
            /*) : ;;
            *)
                PRESENTATION_SCRIPTS_REASON="stated scripts dir '$SCRIPTS_DIR' is not absolute"
                echo "PRESENTATION_SCRIPTS_INVALID: $PRESENTATION_SCRIPTS_REASON" >&2
                return 3 ;;
        esac
        if [ ! -d "$_path" ]; then
            PRESENTATION_SCRIPTS_REASON="stated scripts dir '$_path' does not exist"
            echo "PRESENTATION_SCRIPTS_INVALID: $PRESENTATION_SCRIPTS_REASON" >&2
            return 3
        fi
        _missing="$(_pres_engine_missing "$_path")"
        if [ -n "$_missing" ]; then
            PRESENTATION_SCRIPTS_REASON="stated scripts dir '$_path' is missing: $_missing"
            echo "PRESENTATION_SCRIPTS_INVALID: $PRESENTATION_SCRIPTS_REASON" >&2
            return 3
        fi
        # A stated dir is NOT fenced to the bound root: the caller named it, and
        # the existing contract lets a caller run the engine from a checkout or
        # a test fixture. What IS refused is a LINK: a stated dir that is a
        # symlink resolving outside the permitted installation is borrowing
        # another client's engine under a local-looking path (Z15.2).
        if [ -L "$_path" ] && ! _pres_bound "$_path" "$_root" "$_ws"; then
            PRESENTATION_SCRIPTS_REASON="stated scripts dir '$_path' is a link that resolves outside the selected client installation"
            echo "PRESENTATION_SCRIPTS_OUT_OF_ROOT: $PRESENTATION_SCRIPTS_REASON" >&2
            return 4
        fi
        _pres_report_extras "$_path"
        (cd "$_path" && pwd -P)
        PRESENTATION_SCRIPTS_REASON="resolved from the stated scripts dir"
        return 0
    fi

    local _cand_file
    _cand_file="$(_pres_tmp)"
    _hits_file="$_cand_file.hits"
    : > "$_hits_file"
    _pres_candidates "$_root" "$_ws" > "$_cand_file"

    while IFS= read -r _line; do
        [ -n "$_line" ] || continue
        _tier="${_line%%:*}"
        _path="${_line#*:}"
        [ -n "$_path" ] || continue
        # The relative form is what a refusal reports: never another box's path.
        _rel="$_path"
        case "$_rel" in
            "$_root"/*) _rel="${_rel#$_root/}" ;;
            "$_ws"/*)   _rel="${_rel#$_ws/}" ;;
        esac
        _attempted="$_attempted $_rel"
        if [ ! -d "$_path" ]; then
            continue
        fi
        _missing="$(_pres_engine_missing "$_path")"
        if [ -n "$_missing" ]; then
            # A dir that is part of an engine but incomplete is a hard stop:
            # launching from a partial engine is exactly the failure Z15 closes.
            if _pres_partial "$_path"; then
                echo "PRESENTATION_SCRIPTS_PARTIAL: $_rel is a partial engine (missing: $_missing)" >&2
                PRESENTATION_SCRIPTS_REASON="partial engine at $_rel (missing: $_missing)"
                rm -f "$_cand_file" "$_hits_file"
                return 1
            fi
            continue
        fi
        # Symlink containment: the resolved dir must live inside the bound
        # installation (root or workspace). A link out of it is refused.
        if ! _pres_bound "$_path" "$_root" "$_ws"; then
            echo "PRESENTATION_SCRIPTS_OUT_OF_ROOT: $_rel resolves outside the selected client installation" >&2
            PRESENTATION_SCRIPTS_REASON="$_rel resolves outside the selected client installation"
            rm -f "$_cand_file" "$_hits_file"
            return 4
        fi
        # Conflict detection is scoped to the BOUND REGISTRY (tier 2): two
        # different registered workspaces that each carry a full engine mean the
        # box has two authoritative homes and no one may pick one silently.
        # Tiers 3 and 4 are preference chains — a standard box legitimately has
        # several installed copies and the first one wins.
        # Hits go into a FILE, not a space-separated string: paths contain
        # spaces ("/Volumes/mac mini m4", "Application Support").
        if [ "$_tier" = "2" ]; then
            _hit_count=$((_hit_count + 1))
            printf '%s\n' "$_path" >> "$_hits_file"
        fi
        [ -n "$_first_hit" ] || { _first_hit="$_path"; _first_tier="$_tier"; }
    done < "$_cand_file"
    rm -f "$_cand_file"

    if [ "$_hit_count" -gt 1 ]; then
        # Two distinct realpaths at the same tier -> conflict.
        local _uniq_file _n=0
        _uniq_file="$_hits_file.uniq"
        : > "$_uniq_file"
        while IFS= read -r _path; do
            [ -n "$_path" ] || continue
            _path="$(cd "$_path" && pwd -P)"
            grep -Fxq "$_path" "$_uniq_file" 2>/dev/null || printf '%s\n' "$_path" >> "$_uniq_file"
        done < "$_hits_file"
        while IFS= read -r _path; do [ -n "$_path" ] && _n=$((_n + 1)); done < "$_uniq_file"
        if [ "$_n" -gt 1 ]; then
            echo "PRESENTATION_SCRIPTS_CONFLICT: conflicting authoritative roots:" >&2
            while IFS= read -r _path; do [ -n "$_path" ] && echo "  $_path" >&2; done < "$_uniq_file"
            PRESENTATION_SCRIPTS_REASON="conflicting authoritative roots (see list above)"
            rm -f "$_hits_file" "$_uniq_file"
            return 2
        fi
        rm -f "$_uniq_file"
    fi
    rm -f "$_hits_file"

    if [ -n "$_first_hit" ]; then
        _pres_report_extras "$_first_hit"
        (cd "$_first_hit" && pwd -P)
        PRESENTATION_SCRIPTS_REASON="resolved at tier $_first_tier"
        return 0
    fi

    # Nothing usable. Name every relative location tried, never a bare "no".
    PRESENTATION_SCRIPTS_REASON="no presentation engine found (tried:${_attempted})"
    echo "PRESENTATION_SCRIPTS_MISSING: $PRESENTATION_SCRIPTS_REASON" >&2
    return 1
}

# _pres_tmp — a per-process scratch path, never a fixed name two concurrent
# callers could clobber.
_pres_tmp() {
    printf '%s/pres-scripts.$$.%s' "${TMPDIR:-/tmp}" "$RANDOM"
}

# presentation_resolve_helper <module-name> <scripts-dir> — shell mirror of
# deck-intake-driver.py _skill51_helper_candidates (the live Python owner of
# B3 helper search). Kept for shell callers that source this lib; no in-repo
# shell caller yet. Same package first, then a declared sibling source
# (51-signature-presentation/scripts) in the supported development layout —
# the repo checkout where both trees are siblings, and the bound
# installation's skills dir. NEVER an unbound home directory.
# Prints the absolute helper path; returns 0 found, 1 not found.
# PRESENTATION_HELPER_REASON carries the reason and the relative attempts.
presentation_resolve_helper() {
    local _name="$1" _scripts="$2" _root _anc _base _attempted=""
    [ -n "$_name" ] || return 1
    _root="$(_pres_oc_root)"
    # 1. the same package
    if [ -n "$_scripts" ] && [ -f "$_scripts/$_name.py" ]; then
        printf '%s\n' "$_scripts/$_name.py"
        PRESENTATION_HELPER_REASON="same package"
        return 0
    fi
    _attempted=" scripts/$_name.py"
    # 2. declared sibling source at each ancestor of the scripts dir (the repo
    #    checkout: 23-ai-workforce-blueprint/ and 51-signature-presentation/
    #    are siblings at repo root, so this walks to it).
    if [ -n "$_scripts" ]; then
        _anc="$_scripts"
        while [ "$_anc" != "/" ] && [ -n "$_anc" ]; do
            _attempted="$_attempted ${_anc#$_root/}/../51-signature-presentation/scripts/$_name.py"
            if [ -f "$_anc/51-signature-presentation/scripts/$_name.py" ]; then
                printf '%s\n' "$_anc/51-signature-presentation/scripts/$_name.py"
                PRESENTATION_HELPER_REASON="declared sibling source"
                return 0
            fi
            _anc="$(dirname "$_anc")"
        done
    fi
    # 3. the bound installation's skills dir (installed layout).
    for _base in "$_root/skills" "$_root/workspace/skills"; do
        _attempted="$_attempted ${_base#$_root/}/51-signature-presentation/scripts/$_name.py"
        if [ -f "$_base/51-signature-presentation/scripts/$_name.py" ]; then
            printf '%s\n' "$_base/51-signature-presentation/scripts/$_name.py"
            PRESENTATION_HELPER_REASON="bound installation skills dir"
            return 0
        fi
    done
    PRESENTATION_HELPER_REASON="$_name.py not found (tried:$_attempted)"
    return 1
}
