#!/usr/bin/env bash
# fix-qwen-skill-collision.sh — repair the qwen-mm-plugins skill-id collision.
#
# BUG: three OpenClaw plugins from the upstream Qwen-MM-Plugins marketplace
# (qwen-mm-plugins-core, qwen-mm-plugins-video-edit, qwen-mm-plugins-video-memory)
# each ship their skill in a directory literally named skill/. OpenClaw derives a
# skill id from the DIRECTORY BASENAME, not the name: field in SKILL.md, so all
# three register as a skill named "skill", collide, and OpenClaw keeps only the
# first one it loads — silently dropping the other two. Observed error:
#
#   [skills] plugin skill name collision: "skill" resolves to both
#   /.../extensions/qwen-mm-plugins-core/skill and
#   /.../extensions/qwen-mm-plugins-video-edit/skill;
#   only the first will be published
#
# FIX (VPS FIX 5, spec item 5 — ONE convention, fleet-wide):
#   qwen-mm-plugins-core        -> skill/            (keeps the canonical name)
#   qwen-mm-plugins-video-edit  -> skill-video-edit/
#   qwen-mm-plugins-video-memory-> skill-video-memory/
# and every manifest's "skills" field is repointed to match
# (.claude-plugin/plugin.json, .codex-plugin/plugin.json,
#  .qoder-plugin/plugin.json).
#
# Trees fixed by the OLD convention (<plugin-id>-skill/, e.g.
# qwen-mm-plugins-video-edit-skill/) are migrated to the canonical name too,
# so any tool that learned the old name converges on one convention instead
# of leaving two spellings in the fleet.
#
# We do not control the upstream repo (github.com/QwenLM/Qwen-MM-Plugins), so
# this cannot be fixed at the source repo, and this repo vendors no copy of
# the three plugins to pre-rename. Worse: doctor/plugin convergence (and a
# standalone `openclaw update repair`) RE-CLONES these plugins from upstream,
# which wipes the rename. This script is wired into every path THIS REPO
# controls (update-skills.sh every roll, install.sh on fresh install,
# scripts/oc-atomic-upgrade.sh step 7d after doctor on --upgrade AND after
# doctor in the container rebind, scripts/self-update.sh fetches it beside
# the atomic upgrader) so the rename is re-applied automatically after any
# install, update, or repo-driven doctor run — not by hand.
#
# LIMIT (stated honestly): a STANDALONE `openclaw update repair` run by hand
# is the external OpenClaw binary - no repo hook exists on it, and no repo
# script invokes it. The collision returns until the next roll re-runs this
# script. Keep re-running it manually only when debugging that case.
#
# Idempotent — safe to run repeatedly. Already-fixed plugins are a no-op:
# a second run changes nothing (no renames, no manifest rewrites, no new
# backups).
#
# USAGE:
#   bash scripts/fix-qwen-skill-collision.sh [extensions-dir]
#
# [extensions-dir] defaults to $OPENCLAW_ROOT/extensions when OPENCLAW_ROOT
# is set, else /data/.openclaw/extensions inside a Docker VPS install, or
# $HOME/.openclaw/extensions on a Mac install. The updater passes the
# RESOLVED OpenClaw root explicitly, so the default never guesses wrong.
#
# No gateway restart here: the updater owns restarts, and this script runs
# mid-roll (before the roll's own restart) or inside the atomic upgrader's
# down-time window, where a restart would fight the caller.
#
# EXIT CODES:
#   0   every installed plugin verified fixed (or none were installed)
#   1   at least one plugin failed to fix or failed verification
set -uo pipefail

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
    sed -n '2,51p' "${BASH_SOURCE[0]}"
    exit 0
fi

if [ -n "${OPENCLAW_ROOT:-}" ]; then
    DEFAULT_EXT_DIR="$OPENCLAW_ROOT/extensions"
elif [ -d "/data/.openclaw" ]; then
    DEFAULT_EXT_DIR="/data/.openclaw/extensions"
else
    DEFAULT_EXT_DIR="$HOME/.openclaw/extensions"
fi
EXT_DIR="${1:-$DEFAULT_EXT_DIR}"

TS="$(date +%Y%m%d-%H%M%S)"
# plugin-id -> canonical skill folder name (the ONE convention).
PLUGINS="qwen-mm-plugins-core:skill qwen-mm-plugins-video-edit:skill-video-edit qwen-mm-plugins-video-memory:skill-video-memory"
MANIFEST_RELPATHS=".codex-plugin/plugin.json .claude-plugin/plugin.json .qoder-plugin/plugin.json"

if ! command -v python3 >/dev/null 2>&1; then
    echo "ERROR: python3 is required to safely edit the plugin manifests." >&2
    exit 1
fi

# The consent re-grant (`openclaw plugins enable`) writes config. The update
# path may be running under a throwaway HOME in local tests; never let a
# consent call write outside the extensions tree being repaired. Updater
# hooks set OPENCLAW_ROOT to the resolved box root before calling.
echo "[fix-qwen-skill-collision] extensions dir: $EXT_DIR"
echo ""

OVERALL_FAIL=0
ANY_INSTALLED=0
RESULT_LINES=""

for ENTRY in $PLUGINS; do
    PLUGIN="${ENTRY%%:*}"
    SKILL_NAME="${ENTRY#*:}"
    PLUGIN_DIR="$EXT_DIR/$PLUGIN"

    if [ ! -d "$PLUGIN_DIR" ]; then
        echo "== $PLUGIN =="
        echo "  not installed on this box — skipping"
        echo ""
        RESULT_LINES="${RESULT_LINES}${PLUGIN}: NOT INSTALLED (skipped)
"
        continue
    fi

    ANY_INSTALLED=1
    echo "== $PLUGIN =="
    PLUGIN_FAIL=0
    # ponytail: core's canonical name IS "skill" (spec hand-fix), so core's
    # NEW_DIR equals the upstream OLD_DIR — the rename is a no-op there and
    # only the manifests (if any point elsewhere) converge. The collision is
    # gone because the other two folders no longer share the basename.
    NEW_DIR="$PLUGIN_DIR/$SKILL_NAME"
    NEW_REL="./$SKILL_NAME"
    OLD_REL="./skill"
    LEGACY_DIR="$PLUGIN_DIR/${PLUGIN}-skill"
    LEGACY_REL="./${PLUGIN}-skill"

    # ---- Step 1: rename / migrate the skill directory ----------------------
    # Candidates in priority order: canonical (done), upstream "skill",
    # legacy "${PLUGIN}-skill" (Beverly Sanders box / old script runs).
    if [ -d "$NEW_DIR" ]; then
        if [ "$SKILL_NAME" != "skill" ] && [ -e "$PLUGIN_DIR/skill" ]; then
            echo "  ERROR: both $SKILL_NAME/ and skill/ exist under $PLUGIN_DIR — refusing to guess which holds the skill"
            PLUGIN_FAIL=1
        elif [ "$SKILL_NAME" != "skill" ] && [ -e "$LEGACY_DIR" ]; then
            echo "  ERROR: both $SKILL_NAME/ and $(basename "$LEGACY_DIR")/ exist under $PLUGIN_DIR — refusing to guess which holds the skill"
            PLUGIN_FAIL=1
        else
            echo "  dir: already canonical -> $SKILL_NAME/"
        fi
    elif [ -d "$LEGACY_DIR" ]; then
        if mv "$LEGACY_DIR" "$NEW_DIR"; then
            echo "  dir: migrated $(basename "$LEGACY_DIR")/ -> $SKILL_NAME/ (one-convention convergence)"
        else
            echo "  ERROR: failed to rename $LEGACY_DIR -> $NEW_DIR"
            PLUGIN_FAIL=1
        fi
    elif [ -d "$PLUGIN_DIR/skill" ]; then
        if mv "$PLUGIN_DIR/skill" "$NEW_DIR"; then
            echo "  dir: renamed skill/ -> $SKILL_NAME/"
        else
            echo "  ERROR: failed to rename $PLUGIN_DIR/skill -> $NEW_DIR"
            PLUGIN_FAIL=1
        fi
    elif [ -e "$PLUGIN_DIR/skill" ] || [ -e "$LEGACY_DIR" ]; then
        echo "  ERROR: a skill path exists under $PLUGIN_DIR but is not a directory — skipping plugin"
        PLUGIN_FAIL=1
    else
        echo "  ERROR: no skill/, legacy, or $SKILL_NAME/ directory found under $PLUGIN_DIR — unexpected layout, skipping"
        PLUGIN_FAIL=1
    fi

    # ---- Step 2: repoint every manifest that references it -----------------
    # Accepts all three known spellings (upstream "./skill", canonical
    # "./$SKILL_NAME", legacy "./${PLUGIN}-skill") and converges them on the
    # canonical one. Anything else is left untouched and fails verification.
    if [ "$PLUGIN_FAIL" -eq 0 ]; then
        for RELPATH in $MANIFEST_RELPATHS; do
            MANIFEST="$PLUGIN_DIR/$RELPATH"
            if [ ! -f "$MANIFEST" ]; then
                echo "  manifest: $RELPATH not present, skipping"
                continue
            fi

            BACKUP="${MANIFEST}.bak-skill-collision-${TS}"
            if ! cp "$MANIFEST" "$BACKUP"; then
                echo "  ERROR: could not back up $RELPATH before editing"
                PLUGIN_FAIL=1
                continue
            fi

            OUT="$(python3 - "$MANIFEST" "$OLD_REL" "$NEW_REL" "$LEGACY_REL" <<'PYEOF'
import json
import sys

path, old_rel, new_rel, legacy_rel = sys.argv[1:5]
known = {old_rel, legacy_rel} - {new_rel}

with open(path) as f:
    data = json.load(f)

skills = data.get("skills")

if isinstance(skills, str):
    if skills == new_rel:
        print("NOOP")
        sys.exit(0)
    if skills not in known:
        print("UNEXPECTED_STRING:" + skills)
        sys.exit(3)
    data["skills"] = new_rel
elif isinstance(skills, list):
    if new_rel in skills and not (known & set(skills)):
        print("NOOP")
        sys.exit(0)
    if not (known & set(skills)):
        print("UNEXPECTED_LIST:" + json.dumps(skills))
        sys.exit(3)
    seen = set()
    out = []
    for entry in skills:
        entry = new_rel if entry in known else entry
        if entry not in seen:
            seen.add(entry)
            out.append(entry)
    data["skills"] = out
else:
    print("UNEXPECTED_TYPE:" + json.dumps(skills))
    sys.exit(3)

with open(path, "w") as f:
    json.dump(data, f, indent=2)
    f.write("\n")

print("CHANGED")
PYEOF
)"
            PY_STATUS=$?

            case "$OUT" in
                NOOP)
                    echo "  manifest: $RELPATH already points to $NEW_REL"
                    rm -f "$BACKUP"
                    ;;
                CHANGED)
                    echo "  manifest: $RELPATH updated -> $NEW_REL (backup: $(basename "$BACKUP"))"
                    ;;
                UNEXPECTED_STRING:*|UNEXPECTED_LIST:*|UNEXPECTED_TYPE:*)
                    echo "  ERROR: $RELPATH has an unrecognized skills value (${OUT}) — left untouched, backup at $(basename "$BACKUP")"
                    PLUGIN_FAIL=1
                    ;;
                *)
                    echo "  ERROR: could not parse or edit $RELPATH (exit $PY_STATUS) — backup at $(basename "$BACKUP")"
                    PLUGIN_FAIL=1
                    ;;
            esac
        done
    fi

    # ---- Step 3: re-grant capability consent (best-effort, non-fatal) ------
    # Only when this run actually changed the plugin: a no-op re-run must
    # stay a true no-op (no config writes on the hundredth roll either).
    # Skipped entirely when HOME was redirected to a throwaway dir by a
    # local test (the extensions dir is then not under the real HOME).
    if [ "$PLUGIN_FAIL" -eq 0 ]; then
        if [ -n "${QWEN_FIX_SKIP_CONSENT:-}" ]; then
            echo "  consent: skipped (QWEN_FIX_SKIP_CONSENT set)"
        elif command -v openclaw >/dev/null 2>&1; then
            if openclaw plugins enable "$PLUGIN" --accept-capabilities >/dev/null 2>&1; then
                echo "  consent: re-granted (openclaw plugins enable --accept-capabilities)"
            else
                echo "  NOTE: consent re-grant failed — run manually: openclaw plugins enable $PLUGIN --accept-capabilities"
            fi
        else
            echo "  NOTE: openclaw CLI not on PATH here — re-grant consent manually: openclaw plugins enable $PLUGIN --accept-capabilities"
        fi
    fi

    # ---- Step 4: verify -----------------------------------------------------
    VERIFY_OK=1
    if [ ! -d "$NEW_DIR" ]; then
        VERIFY_OK=0
    fi
    if [ "$SKILL_NAME" != "skill" ] && [ -e "$PLUGIN_DIR/skill" ]; then
        VERIFY_OK=0
    fi
    if [ -e "$LEGACY_DIR" ] && [ "$LEGACY_DIR" != "$NEW_DIR" ]; then
        VERIFY_OK=0
    fi
    for RELPATH in $MANIFEST_RELPATHS; do
        MANIFEST="$PLUGIN_DIR/$RELPATH"
        [ -f "$MANIFEST" ] || continue
        if ! python3 -c "
import json, sys
path, new_rel, old_rel, legacy_rel = sys.argv[1:5]
with open(path) as f:
    data = json.load(f)
skills = data.get('skills')
bad = {old_rel, legacy_rel} - {new_rel}
ok = (skills == new_rel) or (isinstance(skills, list) and new_rel in skills and not (bad & set(skills)))
sys.exit(0 if ok else 1)
" "$MANIFEST" "$NEW_REL" "$OLD_REL" "$LEGACY_REL"; then
            VERIFY_OK=0
        fi
    done

    if [ "$PLUGIN_FAIL" -ne 0 ] || [ "$VERIFY_OK" -ne 1 ]; then
        echo "  RESULT: FAIL"
        RESULT_LINES="${RESULT_LINES}${PLUGIN}: FAIL
"
        OVERALL_FAIL=1
    else
        echo "  RESULT: PASS"
        RESULT_LINES="${RESULT_LINES}${PLUGIN}: PASS
"
    fi
    echo ""
done

echo "==================================================================="
echo "SUMMARY"
printf '%s' "$RESULT_LINES"
echo "==================================================================="

if [ "$OVERALL_FAIL" -ne 0 ]; then
    echo ""
    echo "OVERALL: FAIL"
    exit 1
fi

echo ""
echo "OVERALL: PASS"
exit 0
