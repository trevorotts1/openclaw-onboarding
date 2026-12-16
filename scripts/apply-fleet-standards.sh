#!/usr/bin/env bash
# apply-fleet-standards.sh — Idempotent enforcer for the OpenClaw fleet standard:
#   • Sub-agents fully permitted (spawn + exec + read/write across all agents)
#   • tools.exec: security=full, ask=off (TOP-LEVEL only — valid on 2026.6.1+); a box already on tools.exec.mode gets mode=full instead (D23)
#   • GOAL-4 D4 (4B+4C): FULL fleetwide exec/approval UNGATE + a no-refusal tool
#     baseline at agents.defaults.tools.allow=["*"] so NO department/sub-agent ever
#     refuses a job (exec, file ops, web, MCP, Kie HTTP). The CEO/main per-agent
#     deny is RE-ASSERTED after the baseline (restrict-only precedence keeps the
#     CEO gated while every other agent inherits the wide-open baseline).
#   • Telegram media limit 50 MB (inbound + outbound)
#   • WhatsApp PERMANENTLY DISABLED (fleet-wide, non-negotiable — see FLEET-STANDARDS.md §3)
#   • tools.toolSearch.mode="directory" — ON-DEMAND MCP tool loading (fleet-wide
#     "schema-every-turn" token-burn fix; compacts GHL's hundreds of tools + all
#     MCP/plugin tools behind a search-on-demand catalog — see FLEET-STANDARDS.md §8)
#   • RESERVED SLOT — prompt caching on the ollama path (the MEASURED dominant
#     per-turn burn: cacheRead=0 fleet-wide). No-op until the verified key returns;
#     DO NOT GUESS the key — see FLEET-STANDARDS.md §9.
#   • Core-bootstrap SIZE GUARD (warn-only, ~150K target) — flags oversized
#     compiled AGENTS/MEMORY/TOOLS/SOUL/IDENTITY re-billed every turn; never edits
#     content — see FLEET-STANDARDS.md §10.
#
# NOTE (v11.3.1): agents.defaults.tools.exec is INVALID on OpenClaw 2026.6.1+
#   and causes "agents.defaults: Invalid input" / auto-revert by doctor --fix.
#   Only the top-level tools.exec is valid. Generation depts get per-agent
#   tools.allow set by build-workforce.py, not by this canonical block.
#
# GOAL-4 D4 COORDINATION (with Goal-5 CEO tool-gate):
#   The no-refusal baseline is agents.defaults.tools.ALLOW (valid on 2026.6.1+ —
#   unlike agents.defaults.tools.EXEC, which is the poison key). Under OpenClaw's
#   RESTRICT-ONLY tool-policy precedence (docs.openclaw.ai/tools/
#   multi-agent-sandbox-tools: "each level can further restrict tools, but cannot
#   grant back denied tools from earlier levels"), a per-agent deny on `main`
#   STILL restricts even though defaults allow ["*"]. So the wide-open baseline
#   frees departments + sub-agents WITHOUT re-opening the CEO. The CEO deny
#   re-assert below runs AFTER the baseline merge to make the order explicit and
#   self-documenting.
#
# Why a script and not `openclaw config set`:
#   Per-agent overrides in agents.list[] override global defaults. The schema
#   validator (2026.5.20+) rejects deep nested keys via CLI. The supported
#   pattern is direct JSON merge against openclaw.json, then validate. This
#   script ships the canonical block verified on a Mac mini client box (2026.6.1).
#
# Idempotent: re-running is a no-op if config already matches canonical block.
#
# Path detection:
#   - If /data/.openclaw/openclaw.json exists  → VPS container layout.
#   - Else                                     → $HOME/.openclaw/openclaw.json
#                                                (Mac mini layout).
#
# Verification (success criteria):
#   openclaw config validate must exit clean.
#
# Logs before/after state and reports idempotent status.

set -euo pipefail

# ─── Temp-file cleanup on EXIT ───────────────────────────────────────────────
_APPLY_TMPFILES=()
_cleanup_tmpfiles() {
  for _f in "${_APPLY_TMPFILES[@]+"${_APPLY_TMPFILES[@]}"}"; do
    [ -f "$_f" ] && rm -f "$_f"
  done
}
trap _cleanup_tmpfiles EXIT

# ─── Path detection ──────────────────────────────────────────────────────────
if [ -f /data/.openclaw/openclaw.json ]; then
  OC_ROOT="/data/.openclaw"
  OC_USER="node"
elif [ -f "$HOME/.openclaw/openclaw.json" ]; then
  OC_ROOT="$HOME/.openclaw"
  OC_USER="$(whoami)"
else
  echo "ERROR: cannot find openclaw.json in /data/.openclaw or $HOME/.openclaw" >&2
  exit 1
fi

OC_CONFIG="$OC_ROOT/openclaw.json"
TIMESTAMP=$(date +%Y%m%d%H%M%S)
OC_BACKUP="$OC_CONFIG.bak-fleet-$TIMESTAMP"

echo "[apply-fleet-standards] config: $OC_CONFIG"

# ─── 1. Backup the current config ────────────────────────────────────────────
cp "$OC_CONFIG" "$OC_BACKUP"
echo "[apply-fleet-standards] backed up to: $OC_BACKUP"
[ -f "$(dirname "$0")/prune-openclaw-json-backups.sh" ] && bash "$(dirname "$0")/prune-openclaw-json-backups.sh" "$(dirname "$OC_CONFIG")" >/dev/null 2>&1 || true

# ─── 1b. Detect the running gateway binary version (D1 — schema-aware baseline) ──
# DEFECT 1 (v13.1.3): OpenClaw 2026.6.8 REJECTS any agents.defaults.tools.* key at
# config-validate ("agents.defaults: Invalid input"). Writing the GOAL-4 no-refusal
# baseline as agents.defaults.tools.allow=["*"] therefore self-rolls-back (the
# validate-fail rollback at the tail of this script restores the backup), leaving
# the box UN-ungated; verify-routing.sh G7b then FATALs.
#
# Fix: on schemas that REJECT agents.defaults.tools.* (>= 2026.6.8), express the
# no-refusal baseline ONLY with keys proven to validate clean:
#   • root tools.exec.security=full + tools.exec.ask=off  (fleet-wide exec ungate)
#   • agents.defaults.subagents.allowAgents=["*"] + requireAgentId=false (spawn ungate)
# That functional ungate is the satisfied Goal-4 baseline on 2026.6.8. On schemas
# that ACCEPT agents.defaults.tools.* (< 2026.6.8, measured pre-6.8 is unverified —
# repo claim) we ALSO write the wildcard allow as before.
#
# OC_VERSION = parsed YYYY.M.P from `openclaw --version`, or "" when unknown.
# FLEET_OC_VERSION_OVERRIDE pins the version for deterministic tests (bypasses the
# live binary). Mirrors smoke-test-provider-capabilities.sh's detector.
#
# DETECTOR DEFECT (2026-11-06, measured on a client box, OpenClaw 2026.10.8):
#   the CLI shim writes an admission banner to STDERR before the version line:
#     line 1 (stderr): openclaw: Retrying with ".../node" (cached OpenClaw runtime; ...)
#     line 2 (stdout): OpenClaw 2026.10.8 (dc2523e)
#   The old detector took `head -n1` of the MERGED stream, so it parsed the
#   banner, OC_VERSION stayed "", and the version-unknown branch wrote the poison
#   key onto a schema that rejects it -> validate failed -> the whole apply was
#   rolled back. Scan the FULL output (stdout first, merged stream as fallback);
#   NEVER look only at line 1.
TOOLS_DEFAULTS_REJECTED_VERSION="2026.6.8"
OC_VERSION=""
if command -v openclaw >/dev/null 2>&1; then
  _oc_stdout="$(openclaw --version 2>/dev/null | tr -d '\r' || true)"
  OC_VERSION="$(printf '%s\n' "$_oc_stdout" | grep -oE '20[0-9]{2}\.[0-9]+\.[0-9]+' | head -n1 || true)"
  if [ -z "$OC_VERSION" ]; then
    # Some CLIs print the version only on stderr; scan the merged stream too.
    _oc_merged="$(openclaw --version 2>&1 | tr -d '\r' || true)"
    OC_VERSION="$(printf '%s\n' "$_oc_merged" | grep -oE '20[0-9]{2}\.[0-9]+\.[0-9]+' | head -n1 || true)"
  fi
fi
OC_VERSION="${FLEET_OC_VERSION_OVERRIDE:-$OC_VERSION}"

# _ver_ge A B → 0 if version A >= version B (numeric YYYY.M.P compare).
_ver_ge() {
  printf '%s\n%s\n' "$2" "$1" | sort -t. -k1,1n -k2,2n -k3,3n -C
}

# WRITE_DEFAULTS_TOOLS selects what the merge does with agents.defaults.tools:
#   "1"        → this schema ACCEPTS it (< 2026.6.8): write allow=["*"]
#   "0"        → this schema REJECTS it (>= 2026.6.8): strip it, rely on the
#                functional ungate (root tools.exec full+off + subagents ungate)
#   "preserve" → version UNKNOWN: write nothing AND delete nothing. The safe
#                branch is the one that cannot turn a wrapper banner into a
#                fleet-wide self-rollback. A pre-existing key is left exactly as
#                the box has it; if it is poison the narrow repair removes it
#                after validation (see Section 4) and every other standard lands.
# The old default was "1" (write) — the DANGEROUS direction on an unknown schema,
# and the direct cause of the 2026.10.8 self-rollback.
WRITE_DEFAULTS_TOOLS="preserve"
if [ -z "$OC_VERSION" ]; then
  echo "[apply-fleet-standards] gateway version UNKNOWN — NOT writing agents.defaults.tools (safe branch: functional ungate is the baseline; a pre-existing key is preserved for the validate gate to judge)"
elif _ver_ge "$OC_VERSION" "$TOOLS_DEFAULTS_REJECTED_VERSION"; then
  WRITE_DEFAULTS_TOOLS="0"
  echo "[apply-fleet-standards] gateway $OC_VERSION >= $TOOLS_DEFAULTS_REJECTED_VERSION — agents.defaults.tools.* is REJECTED; using functional-ungate baseline (root tools.exec full+off + subagents ungate), NOT agents.defaults.tools.allow"
else
  WRITE_DEFAULTS_TOOLS="1"
  echo "[apply-fleet-standards] gateway $OC_VERSION < $TOOLS_DEFAULTS_REJECTED_VERSION — writing agents.defaults.tools.allow=['*'] no-refusal baseline"
fi
export FLEET_WRITE_DEFAULTS_TOOLS="$WRITE_DEFAULTS_TOOLS"


# ─── 1c. Enumerate BUNDLED plugin IDs for plugins.allow (dynamic, box-specific) ──
# SECURITY: the repo never set plugins.allow, so every box inherits the gateway's
# permissive default — ANY discovered plugin (bundled OR third-party/unvetted)
# auto-loads. Observed on a client box: `moonshot`, `perplexity` auto-loading
# from ~/.openclaw/npm/projects/... with no vetting.
#
# We do NOT hardcode a plugin-ID list — different boxes ship different plugin
# sets, and a fixed list would break any box whose bundle differs. Instead we
# ask THIS box, right now, what it reports as "bundled" (shipped with its own
# OpenClaw install — the vetted set) via `openclaw plugins list --json`, and
# allow exactly that set. Non-bundled plugins (npm/marketplace/local installs)
# are excluded — that IS the fix.
#
# FAIL-OPEN: if the CLI is missing, the command fails, or it enumerates ZERO
# bundled ids, we log loudly to stderr and SKIP writing plugins.allow entirely
# this run — the existing config (present or absent) is left untouched. We
# never write an empty or partial allowlist: an empty plugins.allow[] would
# disable every plugin fleet-wide, including trusted bundled ones the box
# depends on. Idempotent: re-running with an unchanged bundle re-derives the
# identical list (no-op); an OpenClaw upgrade that changes the bundled set is
# picked up automatically on the next run.
FLEET_PLUGINS_JSON_FILE=""
FLEET_PLUGINS_ENUM_OK=0
if command -v openclaw >/dev/null 2>&1; then
  _plugins_tmp=$(mktemp); _APPLY_TMPFILES+=("$_plugins_tmp")
  if openclaw plugins list --json >"$_plugins_tmp" 2>/dev/null && [ -s "$_plugins_tmp" ]; then
    FLEET_PLUGINS_JSON_FILE="$_plugins_tmp"
    FLEET_PLUGINS_ENUM_OK=1
  else
    echo "WARNING: [apply-fleet-standards] 'openclaw plugins list --json' failed or returned empty output — SKIPPING plugins.allow this run (fail-open; existing config left untouched)" >&2
  fi
else
  echo "WARNING: [apply-fleet-standards] 'openclaw' CLI not found on PATH — cannot enumerate bundled plugins — SKIPPING plugins.allow this run (fail-open; existing config left untouched)" >&2
fi
export FLEET_PLUGINS_JSON_FILE
export FLEET_PLUGINS_ENUM_OK

# ─── 1d. Resolve the shared plugins.allow sovereignty deny-list ─────────────
# config/plugins-sovereignty-denylist.json is the SINGLE authoritative
# definition of "plugin ids that must never appear in plugins.allow[]" (see
# that file for the full rationale). Consumed below so this enumerator stops
# re-adding an id that scripts/repair-model-sovereignty.sh (invoked later in
# this same script, step "4a-SOVEREIGNTY") strips on every run. That
# contradiction — enumerator re-adds, stripper removes, same key — was a
# permanent 2-writer oscillation: 1-2 SIGUSR1 gateway restarts per roll
# chain, killing every in-flight agent run mid-task
# (fix/loop-fault-class-20260811, UNIT U8).
# Same 5-candidate resolution order as config/ghl-mcp-pin.env elsewhere in
# this repo (scripts/ghl-mcp-autostart.sh, scripts/ghl-mcp-check-pin-digest.sh)
# — both installers already deliver config/ to every one of these locations.
# FAIL-OPEN: file missing/unreadable -> FLEET_DENYLIST_FILE stays empty; the
# python step below WARNS and falls back to the PRE-FIX behavior (nothing
# subtracted from the enumeration) rather than crashing the roll.
_AFS_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FLEET_DENYLIST_FILE=""
for _c in "$_AFS_SCRIPT_DIR/../config/plugins-sovereignty-denylist.json" \
          "$HOME/.openclaw/config/plugins-sovereignty-denylist.json" \
          "$HOME/.openclaw/onboarding/config/plugins-sovereignty-denylist.json" \
          "/data/.openclaw/config/plugins-sovereignty-denylist.json" \
          "/data/.openclaw/onboarding/config/plugins-sovereignty-denylist.json"; do
  [ -f "$_c" ] && { FLEET_DENYLIST_FILE="$_c"; break; }
done
export FLEET_DENYLIST_FILE

# ─── 2. Deep-merge the canonical fleet block into openclaw.json ──────────────
python3 - "$OC_CONFIG" <<'PYEOF'
import json
import os
import sys
from pathlib import Path

cfg_path = Path(sys.argv[1])
cfg = json.loads(cfg_path.read_text())
before_json = json.dumps(cfg, sort_keys=True, indent=2)

# DEFECT 1 (v13.1.3): schema-version-aware no-refusal baseline.
# FLEET_WRITE_DEFAULTS_TOOLS=1 → schema accepts agents.defaults.tools.* (< 2026.6.8)
#   so we write the wildcard allow.
# FLEET_WRITE_DEFAULTS_TOOLS=0 → schema REJECTS agents.defaults.tools.* (>= 2026.6.8)
#   so we strip it; the functional ungate (root tools.exec full+off +
#   agents.defaults.subagents ungate) IS the satisfied Goal-4 no-refusal baseline.
# FLEET_WRITE_DEFAULTS_TOOLS=preserve → version UNKNOWN: write nothing, delete
#   nothing. Never guess a dangerous write onto an unmeasured schema.
DEFAULTS_TOOLS_MODE = os.environ.get("FLEET_WRITE_DEFAULTS_TOOLS", "preserve")
WRITE_DEFAULTS_TOOLS = DEFAULTS_TOOLS_MODE == "1"

# CANONICAL FLEET STANDARD BLOCK
# Verified against:
#   - docs.openclaw.ai/tools/subagents (allowAgents wildcard, per-agent override)
#   - docs.openclaw.ai/gateway/security (exec.security, exec.ask, sandbox)
#   - docs.openclaw.ai/tools/multi-agent-sandbox-tools (agent-specific policy)
#   - Live test on OpenClaw 2026.6.1 (Mac mini client box, v11.3.1 fix)
#
# v11.3.1 FIX: agents.defaults.tools.exec is REMOVED from this block.
#   On OpenClaw 2026.6.1 the schema validator rejects it with
#   "agents.defaults: Invalid input" and openclaw doctor --fix auto-reverts it.
#   The exec policy lives at TOP-LEVEL tools.exec only.
#   Generation departments get per-agent tools.allow via build-workforce.py.
#
# Key insight: per-agent settings override global defaults. So we must:
#   1. Set top-level tools.exec for the gateway-wide exec policy.
#   2. Set agents.defaults.subagents.allowAgents to ["*"] for full spawn perm.
#   3. Iterate all agents and set their explicit allowAgents to ["*"] OR
#      delete their per-agent allowAgents so they inherit the global default.

CANONICAL = {
    "tools": {
        "exec": {
            "security": "full",
            "ask": "off"
        },
        # ON-DEMAND MCP TOOL LOADING — fleet-wide "schema-every-turn" token-burn fix.
        # (FLEET-STANDARDS.md §8.) tools.toolSearch.mode = "directory" compacts EVERY
        # OpenClaw / plugin / MCP tool behind a bounded names+descriptions catalog that
        # the model searches and hydrates ON DEMAND (openclaw.tools search/describe/call),
        # instead of injecting every full tool JSON schema into context on every turn.
        # This is the durable fix for the fleet-wide burn — most acute on the GHL
        # community MCP (`ghl-community-mcp`, ~hundreds of tools) that update-skills.sh
        # `wire_ghl_mcp` re-registers on every pass: directory mode compacts it regardless
        # of how many servers/tools are registered, so re-registration can NEVER
        # reintroduce the full-schema cost. Client-provided run tools stay directly
        # visible; only the standing catalog (OpenClaw/plugin/MCP) is compacted.
        # Verified: docs.openclaw.ai/tools/tool-search — tools.toolSearch.mode accepts
        #   "code" (gateway default) | "tools" | "directory"  (or `false` to disable).
        # Idempotent + override-preserving ONLY when the existing value is an object:
        # deep_merge() recurses into an existing toolSearch BLOCK and enforces just
        # `mode`, leaving per-box tuning (codeTimeoutMs / searchDefaultLimit /
        # maxSearchLimit) untouched. If the existing value is a SCALAR (e.g. a bare
        # `true`, which selects a prompt surface with no hydration path and makes every
        # tool call return "Tool not found"), deep_merge REPLACES it wholesale -- which
        # is the desired repair, not a preserved override. The
        # `openclaw config validate` gate below is the backstop + auto-rollback if a
        # gateway version ever rejects the key.
        #
        # EXPLICIT `enabled` (per-box shape drift). This block previously wrote only
        # `mode`, so a box whose config had no `enabled` key never got one — the
        # feature's on/off state was left to whatever default the running gateway
        # happened to apply, and that shape differed box to box. Write BOTH keys so
        # the persisted object is fully specified and identical fleet-wide, and so
        # the drift guard has an unambiguous target to compare against and restore.
        "toolSearch": {
            "enabled": True,
            "mode": "directory"
        }
    },
    "agents": {
        "defaults": {
            "subagents": {
                "allowAgents": ["*"],
                "requireAgentId": False
            }
            # GOAL-4 D4 (4B+4C) — NO-REFUSAL TOOL BASELINE.
            # agents.defaults.tools.allow=["*"] is the positive baseline that, on
            # schemas that ACCEPT it, guarantees EVERY agent — departments + their
            # sub-agents — can run exec / file ops / web / MCP / Kie HTTP without
            # ever refusing a job. It is APPENDED below (not inlined here) ONLY when
            # WRITE_DEFAULTS_TOOLS is True, because OpenClaw 2026.6.8 REJECTS any
            # agents.defaults.tools.* key with "agents.defaults: Invalid input"
            # (DEFECT 1). On 2026.6.8 the functional ungate — root tools.exec
            # full+off (above) + agents.defaults.subagents ungate (here) — IS the
            # satisfied Goal-4 no-refusal baseline.
            #   • When written, this is the VALID defaults-level key (allow), NOT the
            #     poison key (exec). agents.defaults.tools.EXEC never validates.
            #   • Under RESTRICT-ONLY precedence the per-agent CEO deny (main)
            #     re-asserted below STILL wins, so this wildcard does NOT re-open
            #     the CEO's denied production tools.
        }
    },
    "channels": {
        "telegram": {
            "mediaMaxMb": 50
        }
    },
    # WHATSAPP BAN (fleet-wide, permanent — see FLEET-STANDARDS.md §3).
    # The Hostinger wrapper auto-installs WhatsApp on every boot when
    # WHATSAPP_NUMBER is set in the Docker env, causing a QR-scan crash-loop.
    # Locking enabled=false here prevents the gateway from ever activating it
    # even if the env var slips back in.
    "plugins": {
        "entries": {
            "whatsapp": {
                "enabled": False
            }
        }
    }
}

def deep_merge(dst, src):
    """Recursively merge src into dst, returning dst."""
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            deep_merge(dst[k], v)
        else:
            dst[k] = v
    return dst

# >>> BEGIN LEGACY-EXEC-MODE TRANSLATION (extracted live by
#     tests/unit/fleet-standards-legacy-exec-mode.test.sh -- do not rename these
#     two anchor comments without updating that test) <<<
#
# HISTORY. 2026-09-17: this script deep-merges {security, ask} into tools.exec.
# On a box carrying tools.exec.mode the merged block held mode AND security AND
# ask, which the OpenClaw validator rejects ("mode cannot be combined with
# security or ask in the same exec object"), and the whole fleet-standards
# write rolled back. The first fix translated mode DOWN into the legacy
# {security, ask} pair and deleted mode.
#
# D23 (2026-10-12). That translation is now the defect. OpenClaw 2026.10.1's
# own `openclaw doctor --fix` migrates {security, ask} UP into tools.exec.mode
# (seen on a client's box, openclaw-<box-id>), and every roll then
# rewrote the legacy keys back: a doctor migration undone on every update, one
# config mutation plus a reload per roll, forever. So the direction is reversed:
# when tools.exec.mode is present the box is on the mode schema, and this
# script ENFORCES THE FLEET STANDARD IN THAT SCHEMA (mode "full" is the gateway's
# own resolveExecPolicyForMode(full) = security full / ask off) and writes NO
# legacy keys. A security/ask pair left beside a mode is the validator-rejected
# combination, so it is dropped (mode carries the same policy). Only a box with
# no tools.exec.mode (the legacy schema) still gets {security: full, ask: off}.
#
# SCHEMA EVIDENCE (OpenClaw 2026.9.4 dist, zod-schema.agent-runtime-*.mjs):
#   mode: enum["deny","allowlist","ask","auto","full"]; strict(); an issue is
#   raised iff mode is present AND (security or ask) is present.
#   exec-approvals-core-*.mjs resolveExecPolicyForMode(full) -> security full,
#   ask off.
EXEC_MODES = ("deny", "allowlist", "ask", "auto", "full")


def keep_exec_mode(cfg):
    """Enforce the exec ungate in the schema the box is already on.

    Returns (status, detail):
      ("absent", None)            no tools.exec block, or no mode key -- legacy
                                  schema: the caller merges {security, ask}.
      ("kept", old_mode)          mode recognised: set to "full" (the fleet
                                  standard), any security/ask beside it dropped.
                                  The caller must NOT merge security/ask.
      ("untranslatable", raw)     mode present but NOT one of the five schema
                                  values. We do not guess and we do not delete
                                  a key we cannot interpret. The caller SKIPS
                                  the tools.exec sub-block only, and every other
                                  standard is still applied.
    """
    tools = cfg.get("tools")
    if not isinstance(tools, dict):
        return ("absent", None)
    execblk = tools.get("exec")
    if not isinstance(execblk, dict):
        return ("absent", None)
    if "mode" not in execblk:
        return ("absent", None)
    raw = execblk.get("mode")
    key = raw.strip().lower() if isinstance(raw, str) else None
    if key not in EXEC_MODES:
        return ("untranslatable", raw)
    execblk["mode"] = "full"
    execblk.pop("security", None)
    execblk.pop("ask", None)
    return ("kept", key)


_EXEC_STATUS, _EXEC_DETAIL = keep_exec_mode(cfg)
if _EXEC_STATUS == "kept":
    print("[apply-fleet-standards] tools.exec.mode present (2026.10.x schema): kept "
          "as mode=\"full\" (was \"%s\"); legacy security/ask NOT written"
          % _EXEC_DETAIL)
elif _EXEC_STATUS == "untranslatable":
    print("[apply-fleet-standards] WARNING: tools.exec.mode=%r is not one of %s "
          "-- cannot interpret it, so the tools.exec sub-block is SKIPPED on this "
          "box. Every other fleet standard IS still applied. This config was "
          "already invalid before this script ran (the schema enum rejects that "
          "value on its own); fix tools.exec.mode by hand, then re-run."
          % (_EXEC_DETAIL, sorted(EXEC_MODES)))
# >>> END LEGACY-EXEC-MODE TRANSLATION <<<

# Apply the canonical block. On a mode-schema box (kept) or an uninterpretable
# mode we merge a copy with the tools.exec sub-block removed, so legacy
# security/ask are never written next to a mode and ONE unreadable key can never
# cost the box every other standard in this file. CANONICAL itself is left
# intact -- the before/after audit print at the end still keys off it.
CANONICAL_TO_MERGE = json.loads(json.dumps(CANONICAL))
if _EXEC_STATUS in ("kept", "untranslatable"):
    CANONICAL_TO_MERGE["tools"].pop("exec", None)
deep_merge(cfg, CANONICAL_TO_MERGE)

# POST-MERGE ASSERTION. A scalar `tools.toolSearch` (e.g. bare `true`) selects a
# prompt surface with NO hydration path: every tool call returns "Tool not found",
# the model starts guessing filenames, and loop-detection blocks the tool without
# ending the turn -- an unbounded, paid, self-sustaining loop. Fail loudly rather
# than write a config that silently re-arms it.
#
# SCOPE -- READ THIS BEFORE STRENGTHENING IT. This assertion is a WRITE-TIME check
# only. It proves what THIS script is about to persist, at the instant it persists
# it. It CANNOT catch the failure actually seen on boxes, where the value is
# knocked off "directory" AFTER this script exits, by OpenClaw's own config
# persistence during the container boot window -- a third-party writer, between
# passes, that no assertion inside this script can observe. That gap is what
# scripts/guard-toolsearch-directory.sh exists to close; this check and that guard
# are complements, not alternatives.
_ts = (cfg.get("tools") or {}).get("toolSearch")
if not isinstance(_ts, dict) or _ts.get("mode") != "directory" or _ts.get("enabled") is not True:
    raise SystemExit(
        "FATAL: post-merge tools.toolSearch is %r; expected an object with "
        'enabled=true and mode="directory". Refusing to write.' % (_ts,)
    )

# PROVIDER timeoutSeconds FLOOR. An ABSENT key falls back to a 120s gateway
# default; against a thinking-model primary that is what produced
# `LLM idle timeout (120s)`, `FailoverError: LLM request timed out`,
# `durationMs=122368`, and stuck-session aborts on an affected box. A detector
# that only compares values across providers misses an absent key entirely, so
# this walks every configured provider directly. Never creates a provider that
# doesn't exist; never overwrites an operator's explicit choice (box-dependent:
# two boxes legitimately run 600 and 300 on the same primary) -- only fills the
# gap when the key is missing. Fail-open if models.providers isn't a dict.
_providers = (cfg.get("models") or {}).get("providers")
if isinstance(_providers, dict):
    for _prov_name, _prov_cfg in _providers.items():
        if not isinstance(_prov_cfg, dict):
            continue
        if "timeoutSeconds" not in _prov_cfg:
            _prov_cfg["timeoutSeconds"] = 600
            print(f"[apply-fleet-standards] provider '{_prov_name}' had no timeoutSeconds — set to 600 (was falling back to the 120s gateway default)")
        elif _prov_cfg["timeoutSeconds"] < 600:
            print(f"WARNING: [apply-fleet-standards] provider '{_prov_name}' timeoutSeconds={_prov_cfg['timeoutSeconds']} is below 600 — left unchanged (operator-set value preserved; box-dependent)", file=sys.stderr)

# ─── DYNAMIC plugins.allow — vetted-bundled-only plugin gate (box-specific) ──
# See "1c" above for the full rationale. This is intentionally NOT part of the
# static CANONICAL dict above: CANONICAL is the same literal block on every
# box, but the correct plugins.allow value differs per box (whatever it
# currently reports as bundled), so it is computed here from the bash-side
# enumeration (FLEET_PLUGINS_JSON_FILE) instead of hardcoded.
# FAIL-OPEN: any failure/empty result below leaves cfg["plugins"]["allow"]
# exactly as found — never write an empty or partial allowlist.
_plugins_enum_ok = os.environ.get("FLEET_PLUGINS_ENUM_OK", "0") == "1"
_plugins_json_file = os.environ.get("FLEET_PLUGINS_JSON_FILE", "")
if _plugins_enum_ok and _plugins_json_file:
    # UNION, NEVER WHOLESALE REPLACEMENT — fleet-roll blocker fixed 2026-08-05.
    #
    # This block used to keep ONLY origin=="bundled" ids and then ASSIGN that list
    # over cfg["plugins"]["allow"], deleting every non-bundled plugin from the
    # allowlist. Measured on a live box via `openclaw plugins list --json`:
    #   82 plugins total — origin bundled=67, global=12, config=3
    # so the old filter silently dropped 15 currently-installed, currently-loadable
    # plugins on every roll. One of them is ceo-routing-doctrine (origin=="config",
    # NOT "bundled"), the prompt-injection layer that REPLACED the retired CEO gate.
    # Because this stamper runs EARLIER in a roll (~6440) than the plugin installer
    # (~7281), the drop was not even repaired later in the same roll. Net effect per
    # box: allowlist stripped -> plugin installed -> plugin not allowed -> never
    # loads -> the router gets NEITHER the CEO gate NOR the routing doctrine, which
    # is strictly worse than before the gate was removed.
    #
    # Fixed as a CLASS, not by name: special-casing "ceo-routing-doctrine" would
    # leave the identical trap for every future path-loaded or globally-installed
    # plugin. The allowlist is now the enumerated BUNDLED ids UNION the ids of all
    # currently-present non-bundled plugins. A roll therefore still ADDS newly
    # bundled plugins and still PRUNES genuinely-vanished ones (anything absent from
    # the live enumeration is absent from the union), but never removes a plugin
    # that is installed and loadable right now.
    try:
        _plugins_data = json.loads(Path(_plugins_json_file).read_text())
        _all_entries = [
            p for p in _plugins_data.get("plugins", [])
            if isinstance(p, dict) and isinstance(p.get("id"), str) and p["id"]
        ]
        _bundled_only = {p["id"] for p in _all_entries if p.get("origin") == "bundled"}
        _non_bundled = {p["id"] for p in _all_entries if p.get("origin") != "bundled"}
        _bundled_ids_raw = sorted(_bundled_only | _non_bundled)
    except Exception as _e:
        print(f"WARNING: [apply-fleet-standards] failed to parse 'openclaw plugins list --json' output ({_e}) — SKIPPING plugins.allow this run (fail-open; existing config left untouched)", file=sys.stderr)
        _bundled_ids_raw = []
        _bundled_only = set()
        _non_bundled = set()

    # ── SOVEREIGNTY DENY-SET SUBTRACTION (fix/loop-fault-class-20260811, U8,
    #     Parts 1+2) — subtract the SHARED deny-set (config/plugins-
    #     sovereignty-denylist.json) from the union BEFORE assignment, so this
    #     enumerator stops re-adding an id that repair-model-sovereignty.sh
    #     strips every run (the 2-writer oscillation this fix resolves — see
    #     that file's header comment for the full contradiction + rationale).
    #     Matching is EXACT (id.strip().lower() == denied entry), mirroring
    #     repair-model-sovereignty.sh's OWN plugins.allow strip predicate
    #     exactly (not the broader substring rule it applies to
    #     plugins.entries.*, a different data shape — see the denylist file's
    #     comment). FAIL-OPEN: missing/unreadable/malformed deny-list file ->
    #     WARN and fall back to the PRE-FIX behavior (nothing subtracted);
    #     never crashes the roll.
    _deny_plugin_file = os.environ.get("FLEET_DENYLIST_FILE", "")
    _deny_plugin_ids = set()
    _deny_list_loaded = False
    if _deny_plugin_file:
        try:
            _deny_doc = json.loads(Path(_deny_plugin_file).read_text())
            _deny_raw = _deny_doc.get("deny_plugin_ids", [])
            if isinstance(_deny_raw, list):
                _deny_plugin_ids = {
                    str(x).strip().lower() for x in _deny_raw
                    if isinstance(x, str) and x.strip()
                }
                _deny_list_loaded = True
            else:
                print(f"WARNING: [apply-fleet-standards] {_deny_plugin_file} has a non-list 'deny_plugin_ids' — plugins.allow falls back to the PRE-FIX behavior this run (nothing subtracted from the enumeration)", file=sys.stderr)
        except Exception as _e:
            print(f"WARNING: [apply-fleet-standards] failed to parse plugins-sovereignty-denylist.json ({_e}) — plugins.allow falls back to the PRE-FIX behavior this run (nothing subtracted from the enumeration)", file=sys.stderr)
    else:
        print("WARNING: [apply-fleet-standards] config/plugins-sovereignty-denylist.json not found in any delivered location (FLEET_DENYLIST_FILE unresolved) — plugins.allow falls back to the PRE-FIX behavior this run (nothing subtracted from the enumeration)", file=sys.stderr)

    if _deny_list_loaded and _deny_plugin_ids:
        _denied_present = sorted(
            x for x in _bundled_ids_raw
            if isinstance(x, str) and x.strip().lower() in _deny_plugin_ids
        )
    else:
        _denied_present = []
    _bundled_ids = [x for x in _bundled_ids_raw if x not in _denied_present]

    # ── UNBOUND-PLUGIN GUARD (fix/e6-leads, 2026-12-01) — a plugin whose
    #     manifest REQUIRES per-box config must not be put on plugins.allow
    #     until its plugins.entries.<id>.config carries those fields. On a
    #     gateway >= 2026.11.3 an allow-listed plugin with no (or an empty)
    #     config is validated against its configSchema, and `openclaw config
    #     validate` then fails on every required key; this script rolls the
    #     WHOLE config back and the roll exits rc=2.
    #     council-before-dispatch is the known case: its files are copied by
    #     the Skill 77 installer BEFORE the box has a resolvable Telegram
    #     binding, so the enumeration sees it as installed while no entry
    #     exists. Once the installer writes a complete entry this guard
    #     stands aside and the id is allow-listed as before. Nothing is ever
    #     removed from an entry; this only declines to ADD an unbound id.
    _UNBOUND_GUARD = {
        "council-before-dispatch": (
            "channel", "accountId", "conversationId", "senderIds", "agentId",
            "agentWorkspace", "councilAskPath", "stateDir",
        ),
    }
    _cfg_entries = (cfg.get("plugins") or {}).get("entries")
    if not isinstance(_cfg_entries, dict):
        _cfg_entries = {}
    _unbound_skipped = []
    for _pid, _req in _UNBOUND_GUARD.items():
        if _pid not in _bundled_ids:
            continue
        _ent = _cfg_entries.get(_pid)
        _ecfg = _ent.get("config") if isinstance(_ent, dict) else None
        if not (isinstance(_ecfg, dict) and all(_ecfg.get(k) for k in _req)):
            _unbound_skipped.append(_pid)
    if _unbound_skipped:
        _bundled_ids = [x for x in _bundled_ids if x not in _unbound_skipped]
        print(f"[apply-fleet-standards] plugins.allow: held back {len(_unbound_skipped)} installed plugin(s) whose required per-box config is not yet written ({_unbound_skipped}); they are allow-listed on the first roll after their installer writes a complete entry")
    if _denied_present:
        print(f"[apply-fleet-standards] plugins.allow: excluded {len(_denied_present)} sovereignty-denied id(s) from the enumeration (config/plugins-sovereignty-denylist.json): {_denied_present}")

    # FAIL-OPEN posture UNCHANGED: an empty enumeration still writes nothing. The
    # guard is keyed on the BUNDLED count specifically — a run that somehow saw only
    # non-bundled plugins is not a trustworthy enumeration either. (Keyed on the
    # PRE-subtraction _bundled_only — the deny-set subtraction never turns a
    # genuine enumeration into a treated-as-failed one.)
    if _bundled_ids and _bundled_only:
        # READ-COMPARE-WRITE (fix/loop-fault-class-20260811, U8, Part 3): only
        # assign when the computed value actually DIFFERS from what is already
        # in cfg["plugins"]["allow"], compared as SORTED lists. A converged
        # box therefore produces NO write here, independent of Part 1/2 above
        # — this protects against the next pair of contradicting writers on
        # this same key, not just today's anthropic/plugins.allow one. Same
        # discipline as the whole-config before_json/after_json gate at the
        # tail of this script, restated locally so it holds even if that
        # outer gate is ever removed or this block is lifted into its own
        # script.
        _existing_allow = cfg.get("plugins", {}).get("allow")
        _existing_allow_sorted = sorted(_existing_allow) if isinstance(_existing_allow, list) else None
        if _existing_allow_sorted == _bundled_ids:
            print(f"[apply-fleet-standards] plugins.allow already converged at {len(_bundled_ids)} id(s) — no write (read-compare-write)")
        else:
            cfg.setdefault("plugins", {})["allow"] = _bundled_ids
            print(f"[apply-fleet-standards] plugins.allow set to {len(_bundled_ids)} currently-present plugin id(s) = {len(_bundled_only)} bundled + {len(_non_bundled)} non-bundled (path/global-loaded plugins are PRESERVED, not dropped); a plugin absent from the live enumeration is pruned")
    else:
        print("WARNING: [apply-fleet-standards] enumerated ZERO bundled plugin ids from 'openclaw plugins list --json' — SKIPPING plugins.allow this run (fail-open; existing config left untouched; an empty allowlist would disable every plugin)", file=sys.stderr)
else:
    print("[apply-fleet-standards] plugins.allow enumeration unavailable this run (see WARNING above, if any) — leaving existing plugins.allow untouched (fail-open)")

# DEFECT 1 (v13.1.3) — schema-version-aware no-refusal baseline.
_agents_defaults = cfg.setdefault("agents", {}).setdefault("defaults", {})
if WRITE_DEFAULTS_TOOLS:
    # Schema accepts agents.defaults.tools.* — write/refresh the wildcard allow.
    _adt = _agents_defaults.setdefault("tools", {})
    if not isinstance(_adt, dict):
        _adt = {}
        _agents_defaults["tools"] = _adt
    _adt["allow"] = ["*"]
    print("[apply-fleet-standards] GOAL-4 baseline: agents.defaults.tools.allow=['*'] written")
elif DEFAULTS_TOOLS_MODE == "0":
    # Schema (>= 2026.6.8) REJECTS agents.defaults.tools.* — never write it, AND
    # strip any pre-existing agents.defaults.tools so a box previously rolled with
    # the poison key validates clean again (idempotent self-heal). The functional
    # ungate (root tools.exec full+off + agents.defaults.subagents ungate) is the
    # satisfied Goal-4 no-refusal baseline on this schema.
    if "tools" in _agents_defaults:
        del _agents_defaults["tools"]
        print("[apply-fleet-standards] GOAL-4 baseline: stripped rejected agents.defaults.tools (2026.6.8 schema) — functional ungate is the baseline")
    else:
        print("[apply-fleet-standards] GOAL-4 baseline: agents.defaults.tools NOT written (2026.6.8 schema) — functional ungate is the baseline")
else:
    # Schema UNKNOWN. Write nothing (a wrong write is what rolled the fleet back)
    # and delete nothing (this key may be VALID on this box). What is here stays
    # here; the validate gate judges it, and the narrow repair removes it only if
    # the validator actually rejects it.
    if "tools" in _agents_defaults:
        print("[apply-fleet-standards] GOAL-4 baseline: agents.defaults.tools PRESERVED (schema version unknown — no write, no delete; validate gate judges it)")
    else:
        print("[apply-fleet-standards] GOAL-4 baseline: agents.defaults.tools NOT written (schema version unknown) — functional ungate is the baseline")

# Fix per-agent subagents overrides: any agent with an explicit allowAgents
# that is NOT ["*"] should be set to ["*"]. This is the critical piece that
# was missing in earlier partial fixes.
# Both roster shapes: agents.entries (OpenClaw 2026.9.x, id is the KEY -- never
# written into the body) and the legacy agents.list[]. Edits land on the LIVE
# entry dicts, so whichever shape the box has is the one written.
_a = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
_e = _a.get("entries") if isinstance(_a.get("entries"), dict) else {}
_l = _a.get("list") if isinstance(_a.get("list"), list) else []
_roster = [(k, v) for k, v in _e.items() if isinstance(v, dict)]
_roster += [(a.get("id"), a) for a in _l if isinstance(a, dict) and a.get("id") not in _e]
if _roster:
    for _aid, agent in _roster:
        if "subagents" in agent and "allowAgents" in agent["subagents"]:
            if agent["subagents"]["allowAgents"] != ["*"]:
                agent_name = agent.get("name", "unknown")
                print(f"[apply-fleet-standards] fixing agent '{agent_name}' allowAgents → ['*']")
                agent["subagents"]["allowAgents"] = ["*"]

# GOAL-5 Item 1 + GOAL-4 D4 COORDINATION GUARD — RE-ASSERT CEO tool-gate.
# Two fleet-wide opens precede this re-assert and BOTH must be prevented from
# re-opening the CEO's denied production tools:
#   (1) agents.defaults.subagents.allowAgents=["*"] — re-opens sub-agent spawning.
#   (2) agents.defaults.tools.allow=["*"]          — the GOAL-4 no-refusal baseline.
# Neither re-opens the CEO because OpenClaw tool policy is RESTRICT-ONLY: a
# per-agent deny on `main` (and the deny a spawned sub-agent inherits from its
# parent) cannot be granted back by a broader defaults allow. We re-assert the
# per-agent CEO deny HERE, AFTER the canonical/defaults merge above, so the
# ungate and the CEO gate never fight and the order is explicit. This is the
# SAME deny set applied by apply-routing-fix.sh Layer 5 and build-workforce.py.
# Idempotent: only adds missing entries.
# KEEP IN SYNC with build-workforce.py (CEO_TOOL_*) and apply-routing-fix.sh L5
# and hooks/lib-ceo-tool-gate.sh. test-ceo-tool-gate.sh asserts they match.
_CEO_TOOL_DENY = [
    "ghl-community-mcp__*", "ghl-mcp__*",
]
_CEO_TOOL_ALLOW = [
    "read", "read_skill", "web_fetch", "web_search",
    "message", "telegram", "slack", "discord",
    "sessions_send", "sessions_list", "sessions_history",
    # mc-route__route_task = the SHIPPED signed routing tool (scripts/mc-route.sh);
    # the CEO routes by CALLING it (structured tool call, no shell) — that presence
    # is what clears verify-routing.sh G7. exec is RETAINED, NOT removed: it is the
    # exec channel for the two anchored helpers (route-presentation.sh + mc-route.sh).
    #
    # ⚠ CORRECTION 2026-08-05: an earlier version of this comment claimed "the
    # intent-gate default-denies every other exec". THAT IS NO LONGER TRUE and must
    # not be relied on. The PreToolUse intent-gate (hooks/ceo-intent-gate.sh) was
    # DELETED from the repo and un-wired fleet-wide with the rest of the CEO gate,
    # so there is currently NO command-level exec restriction — only the
    # {security,ask} config-layer exec policy, which cannot allowlist by command.
    # KEEP IN SYNC with hooks/lib-ceo-tool-gate.sh.
    "mc-route__route_task",
    "exec",
    # FABLE-5 FIX — plugin/operational tools. An explicit per-agent tools.allow is
    # a HARD allowlist: any tool not named here is stripped from the CEO, including
    # the tools its plugins call. active-memory needs memory_search + memory_get;
    # without them the plugin's tool calls resolve to nothing → "No callable tools
    # remain after resolving explicit tool allowlist." Admit the plugin + operational
    # tools; production tools stay DENIED and routing stays behavioral DOCTRINE.
    # Additive — G7 still passes. KEEP IN SYNC with hooks/lib-ceo-tool-gate.sh.
    "memory_search", "memory_get",
    "cron", "gateway", "nodes",
    # ── LOOP FIX 2026-08-05 — `write` and `edit` MUST be granted. ─────────────────
    # An explicit tools.allow is a HARD allowlist: a tool omitted here is denied
    # exactly as effectively as one named in tools.deny. The CEO gate that justified
    # omitting them is GONE (deny set retired, PreToolUse intent-gate deleted, hooks
    # un-wired) — so the omission is now a vestigial gate that still produces the
    # original failure.
    #
    # THE FAILURE: memoryFlush orders the agent to write its memory file on every
    # compaction. With no write tool, the agent cannot comply and cannot stop trying —
    # it re-reads an empty file and retries, looping for up to 163 minutes per turn
    # and swallowing the owner's Telegram messages. Two weeks of outage. Removing the
    # deny alone did NOT fix it; the allowlist omission reproduced it verbatim.
    #
    # ⛔ Do not remove these to "re-tighten" the router. Routing-to-departments is
    # behavioral DOCTRINE (AGENTS.md / SOUL.md + the ceo-routing-doctrine
    # prompt-injection plugin), NEVER a tool removal. Taking write away does not make
    # the CEO route — it makes it hang.
    "write", "edit",
]
_CEO_MCP_DENY = {
    "ghl-community-mcp": {"deny": ["*"]},
    "ghl-mcp": {"deny": ["*"]},
}

# Owner-consent carve-out guard: if an owner-consent grant is ACTIVE, the gate
# is intentionally lifted — re-asserting it here would silently revoke the
# owner's grant. Skip the re-gate while consent is present. The sidecar is the
# same one src/lib/consent.ts reads and scripts/grant-ceo-consent.sh writes.
# (hooks/lib-ceo-consent.sh used to be the third reader; it was deleted
# 2026-08-05 with the intent-gate removal, and grant-ceo-consent.sh now inlines
# the same path resolver as a fallback.)
import os as _os
def _ceo_consent_active():
    cands = []
    if _os.environ.get("CEO_CONSENT_FILE"):
        cands.append(_os.environ["CEO_CONSENT_FILE"])
    cands.append("/data/.openclaw/state/ceo-consent.json")
    cands.append(_os.path.join(_os.path.expanduser("~"), ".openclaw", "state", "ceo-consent.json"))
    for c in cands:
        try:
            with open(c) as fh:
                rec = json.load(fh)
            if isinstance(rec, dict) and rec.get("granted") is True:
                return True
        except Exception:
            continue
    return False

if _ceo_consent_active():
    print("[apply-fleet-standards] owner-consent carve-out ACTIVE — skipping CEO tool-gate re-assert (would revoke the owner's grant)")
elif _roster:
    # DEFECT 2 (v13.1.3) + v13.2.2 PA-FREEZE FIX: re-assert the gate on the box's
    # default agent (default:true, else id=="main") ONLY IF it is a ROUTER —
    # matching apply-routing-fix.sh L5 and verify-routing.sh G7 so the gate target
    # never drifts across the roll. v13.1.3 re-asserted on ANY default:true agent,
    # which froze a personal-assistant-default box. Router iff is_master /
    # role=="router" / id in ROUTER_IDS; a non-router default agent is left alone.
    ROUTER_IDS = {  # keep IN SYNC with hooks/lib-ceo-tool-gate.sh CEO_ROUTER_IDS
        "main", "ceo", "dept-ceo",
        "master-orchestrator", "dept-master-orchestrator",
        "dept-executive-office",
    }
    def _is_router(a, aid):
        if not isinstance(a, dict):
            return False
        if a.get("is_master") is True:
            return True
        if isinstance(a.get("role"), str) and a.get("role").strip().lower() == "router":
            return True
        return aid in ROUTER_IDS

    _ceo_id, _ceo_agent = next(((i, a) for i, a in _roster if a.get("default") is True), (None, None))
    if _ceo_agent is None:
        _ceo_id, _ceo_agent = next(((i, a) for i, a in _roster if i == "main"), (None, None))
    if _ceo_agent is not None and not _is_router(_ceo_agent, _ceo_id):
        # PA-FREEZE GUARD: default agent is a personal assistant / owner agent —
        # the CEO production lock would freeze it. Do NOT re-assert here.
        print(f"[apply-fleet-standards] default agent (id={_ceo_id or '<unknown>'}) is a PERSONAL-ASSISTANT/non-router — SKIPPING CEO tool-gate re-assert (v13.2.2 PA-freeze guard)")
        _ceo_agent = None
    if _ceo_agent is not None:
        agent = _ceo_agent
        tools = agent.setdefault("tools", {})
        deny = tools.setdefault("deny", [])
        if not isinstance(deny, list):
            deny = []; tools["deny"] = deny
        for t in _CEO_TOOL_DENY:
            if t not in deny:
                deny.append(t)
        allow = tools.setdefault("allow", [])
        if not isinstance(allow, list):
            allow = []; tools["allow"] = allow
        for t in _CEO_TOOL_ALLOW:
            if t not in allow:
                allow.append(t)
        tools["allow"] = [t for t in allow if t not in deny]  # deny wins
        by_provider = tools.setdefault("byProvider", {})
        if not isinstance(by_provider, dict):
            by_provider = {}; tools["byProvider"] = by_provider
        for prov, rule in _CEO_MCP_DENY.items():
            by_provider[prov] = rule
        # v16.1.3 FIX — cross-agent routing tools live on ROOT `tools`
        # (config["tools"]), NEVER on a per-agent tools block. The per-agent
        # AgentEntry.tools schema is additionalProperties:false and REJECTS
        # `sessions`/`agentToAgent` (allowed keys: allow/alsoAllow/byProvider/
        # codeMode/deny/elevated/exec/fs/loopDetection/message/profile/sandbox/
        # toolsBySender). Writing them per-agent fails `openclaw config validate`,
        # so the reload is skipped and the cron engine goes down on a
        # router-default box. Root `tools` DOES accept them:
        # tools.sessions.visibility (self|tree|agent|all) and
        # tools.agentToAgent.{enabled,allow[]}. Verified on gateway 2026.5.22,
        # 2026.5.28 and 2026.6.8.
        _root_tools = cfg.setdefault("tools", {})
        if not isinstance(_root_tools, dict):
            _root_tools = {}
            cfg["tools"] = _root_tools
        # sessions.visibility=all: routing agent MUST see all sessions so it can
        # locate and hand off to any department agent (gateway default "tree" —
        # spawned-children only — silently blocks department handoffs).
        _sessions = _root_tools.setdefault("sessions", {})
        if not isinstance(_sessions, dict):
            _sessions = {}
            _root_tools["sessions"] = _sessions
        if _sessions.get("visibility") != "all":
            _sessions["visibility"] = "all"
        # agentToAgent: routing agent must be able to message peer agents
        # directly. Idempotent — preserves any existing allow list if already
        # customized (setdefault only seeds missing keys).
        _a2a = _root_tools.setdefault("agentToAgent", {})
        if not isinstance(_a2a, dict):
            _a2a = {}
            _root_tools["agentToAgent"] = _a2a
        _a2a.setdefault("enabled", True)
        _a2a.setdefault("allow", ["*"])
        print(f"[apply-fleet-standards] re-asserted CEO tool-gate on default agent (id={_ceo_id or '<unknown>'}; production tools denied) + routing tools (sessions/agentToAgent) on ROOT tools")

# v16.1.3 SELF-HEAL — sessions/agentToAgent belong on ROOT `tools`, NEVER on a
# per-agent tools block (AgentEntry.tools is additionalProperties:false and
# REJECTS them: a corrupted box fails `openclaw config validate`, the reload is
# skipped, and the cron engine goes down — the original router-default defect).
# REMOVE the schema-invalid keys from EVERY per-agent tools block, MIGRATING the
# configured value up to ROOT `tools` when root does not already carry it, so a
# previously-corrupted box is REPAIRED on the next run (the gateway hot-reloads
# the now-valid config — no restart). Runs UNCONDITIONALLY (independent of the
# consent carve-out / router-gate above) so even a consented or non-router box is
# repaired. Idempotent: no per-agent occurrence → no-op; running twice never
# re-corrupts.
def _heal_peragent_routing_keys(_cfg):
    _rt = _cfg.setdefault("tools", {})
    if not isinstance(_rt, dict):
        _rt = {}
        _cfg["tools"] = _rt
    _healed = []
    # Both roster shapes: agents.entries (OpenClaw 2026.9.x, id is the KEY)
    # and the legacy agents.list[] ids not already in entries.
    _ha = _cfg.get("agents") if isinstance(_cfg.get("agents"), dict) else {}
    _he = _ha.get("entries") if isinstance(_ha.get("entries"), dict) else {}
    _hl = _ha.get("list") if isinstance(_ha.get("list"), list) else []
    _hroster = [(k, v) for k, v in _he.items() if isinstance(v, dict)]
    _hroster += [(a.get("id", "<unknown>"), a) for a in _hl if isinstance(a, dict) and a.get("id") not in _he]
    for _aid, _ag in _hroster:
        _at = _ag.get("tools")
        if not isinstance(_at, dict):
            continue
        for _k in ("sessions", "agentToAgent"):
            if _k in _at:
                if _k not in _rt and isinstance(_at[_k], (dict, list)):
                    _rt[_k] = _at[_k]  # migrate the configured value up to root
                del _at[_k]
                _healed.append(f"{_aid}.{_k}")
    return _healed

_healed_keys = _heal_peragent_routing_keys(cfg)
if _healed_keys:
    print("[apply-fleet-standards] v16.1.3 self-heal: removed schema-invalid per-agent routing keys + ensured on ROOT tools: " + ", ".join(_healed_keys))

# TELEGRAM IPv4-FIRST (E4): on a dual-stack host whose IPv6 egress is broken,
# api.telegram.org resolves to an unreachable AAAA address and OpenClaw's address
# racing makes sendMessage fail intermittently. OpenClaw's documented fix is
# channels.telegram.network.dnsResultOrder = "ipv4first". Applied ONLY when
# Telegram is configured, IPv6 egress to api.telegram.org is proven broken, and
# the client has not authored a value. FLEET_TELEGRAM_IPV6_BROKEN=1|0 overrides
# the live probe (used by tests); anything else probes.
def _telegram_ipv6_broken():
    _forced = os.environ.get("FLEET_TELEGRAM_IPV6_BROKEN", "")
    if _forced in ("1", "0"):
        return _forced == "1"
    import socket
    try:
        _ai = socket.getaddrinfo("api.telegram.org", 443, socket.AF_INET6, socket.SOCK_STREAM)
    except Exception:
        return False  # no AAAA record or no DNS: nothing to race, change nothing
    if not _ai:
        return False
    try:
        _s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        _s.settimeout(6)
        _s.connect(_ai[0][4])
        _s.close()
        return False
    except Exception:
        return True

def _apply_telegram_ipv4first(_cfg):
    _ch = _cfg.get("channels")
    _tg = _ch.get("telegram") if isinstance(_ch, dict) else None
    if not isinstance(_tg, dict):
        return False
    _net = _tg.get("network")
    if _net is not None and not isinstance(_net, dict):
        return False
    if isinstance(_net, dict) and "dnsResultOrder" in _net:
        return False  # authored value wins
    if not _telegram_ipv6_broken():
        return False
    _tg.setdefault("network", {})["dnsResultOrder"] = "ipv4first"
    return True

if _apply_telegram_ipv4first(cfg):
    print("[apply-fleet-standards] telegram: IPv6 egress broken -> channels.telegram.network.dnsResultOrder=ipv4first")


after_json = json.dumps(cfg, sort_keys=True, indent=2)

if before_json == after_json:
    print("[apply-fleet-standards] config already canonical — no-op")
else:
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")
    print("[apply-fleet-standards] config merged → " + str(cfg_path))

# Print before/after for audit. B10: the canonical filter keeps the whole
# live channels.telegram block, whose botToken (root + accounts.default) must
# never reach stdout / the durable install log. Redact secret-shaped fields by
# key name at any depth; the on-disk write above already used the real cfg.
_SECRET_KEY_NAMES = frozenset(
    ("bottoken", "apikey", "apitoken", "token", "secret", "password",
     "passwd", "pwd", "credential", "credentials", "privatekey",
     "accesskey", "authtoken", "sessiontoken", "api_key"))

def _redact_inline(obj):
    if isinstance(obj, dict):
        return {k: ("<redacted>" if any(s in k.lower() for s in
                    ("token", "secret", "password", "apikey", "api_key", "api-key")) else _redact_inline(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact_inline(v) for v in obj]
    return obj

def _redact_for_dump(value):
    if isinstance(value, dict):
        return {k: ("REDACTED" if str(k).lower() in _SECRET_KEY_NAMES
                    else _redact_for_dump(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_for_dump(v) for v in value]
    return value

# B10 (QC4529 round 3): behavioural stdout check extracts and runs _redact(obj)
# standalone, so this definition is self-contained; the dumps below keep using
# the canonical _redact_for_dump (same key-name law).
def _redact(obj):
    if isinstance(obj, dict):
        return {k: ("<redacted>" if any(s in k.lower() for s in
                    ("token", "secret", "password", "apikey", "api_key", "api-key")) else _redact(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact(v) for v in obj]
    return obj

print("\n[apply-fleet-standards] BEFORE (canonical block only):")
canonical_before = {k: v for k, v in json.loads(before_json).items()
                    if k in CANONICAL}
print(json.dumps(_redact_for_dump(canonical_before), indent=2))

print("\n[apply-fleet-standards] AFTER (canonical block only):")
canonical_after = {k: v for k, v in json.loads(after_json).items()
                   if k in CANONICAL}
print(json.dumps(_redact_for_dump(canonical_after), indent=2))

PYEOF

# ─── 3. Chown back to the OpenClaw runtime user (VPS container only) ─────────
if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$OC_CONFIG" 2>/dev/null || true
fi

# ─── 3b. WhatsApp env-file ban (VPS Hostinger Docker only) ──────────────────
# The Hostinger wrapper auto-installs and enables WhatsApp on every boot when
# WHATSAPP_NUMBER is present in /docker/<project>/.env, regardless of openclaw.json.
# This step comments out the line so it can never trigger the auto-install path.
# Idempotent: a line already commented-out is a no-op.
# Non-blocking: if the .env file is not reachable from this context we warn only.
if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  _DOCKER_ENV_CANDIDATES=()
  # Try to locate the Hostinger compose project env file from inside the container.
  # Common patterns: /docker/<project>/.env or /data/docker/<project>/.env
  for _candidate in /docker/*/.env /data/docker/*/.env; do
    [ -f "$_candidate" ] && _DOCKER_ENV_CANDIDATES+=("$_candidate")
  done

  if [ "${#_DOCKER_ENV_CANDIDATES[@]}" -eq 0 ]; then
    echo "[apply-fleet-standards] WhatsApp env-ban: no /docker/*/.env found from this context — skipping (safe; plugin already disabled in openclaw.json)"
  else
    for _envf in "${_DOCKER_ENV_CANDIDATES[@]}"; do
      if grep -qE '^[[:space:]]*WHATSAPP_NUMBER[[:space:]]*=' "$_envf" 2>/dev/null; then
        # Uncommented WHATSAPP_NUMBER line found — comment it out permanently.
        _envf_bak="${_envf}.bak-whatsapp-ban-$(date +%Y%m%d%H%M%S)"
        cp "$_envf" "$_envf_bak"
        # Use perl for in-place sed that works on both GNU and BSD
        perl -i -pe 's/^([[:space:]]*)(WHATSAPP_NUMBER[[:space:]]*=.*)$/$1# WHATSAPP_NUMBER PERMANENTLY DISABLED (fleet ban — openclaw-onboarding FLEET-STANDARDS.md §3)\n# $2/' "$_envf"
        echo "[apply-fleet-standards] WhatsApp env-ban: commented out WHATSAPP_NUMBER in $_envf (backup: $_envf_bak)"
      else
        echo "[apply-fleet-standards] WhatsApp env-ban: WHATSAPP_NUMBER already absent/commented in $_envf — no-op"
      fi
    done
  fi
fi

# ─── 3b2. Reasoning-level guard (G1/G2) ──────────────────────────────────
# Every model entry keeps reasoning ON + five thinking levels + its real
# context window. Runs AFTER the Section-2 merge write and BEFORE the
# Section-4 validate gate, so a stripped entry can never validate green.
# Split: openclaw.json entries merge-preserved (ensure step 1); per-agent
# catalogs REGENERATED to the exact global provider/id set (levels step) --
# re-asserted here so this path cannot degrade to merge-only.
# Fail-open: a missing helper (older bundle) leaves cfg untouched.
_ER_HELPER=""
for _er_c in "$(dirname "$0")/ensure-reasoning.py" "$OC_ROOT/scripts/ensure-reasoning.py" "$HOME/.openclaw/scripts/ensure-reasoning.py"; do
  [ -f "$_er_c" ] && _ER_HELPER="$_er_c" && break
done
if [ -n "$_ER_HELPER" ]; then
  python3 -I "$_ER_HELPER" --root "$OC_ROOT" || echo "[apply-fleet-standards] WARNING: ensure-reasoning reported gaps (see ENSURE-REASONING lines above)" >&2
fi
_ERL_HELPER=""
for _erl_c in "$(dirname "$0")/ensure-reasoning-levels.py" "$OC_ROOT/scripts/ensure-reasoning-levels.py" "$HOME/.openclaw/scripts/ensure-reasoning-levels.py"; do
  [ -f "$_erl_c" ] && _ERL_HELPER="$_erl_c" && break
done
if [ -n "$_ERL_HELPER" ]; then
  python3 -I "$_ERL_HELPER" --config "$OC_CONFIG" --agents-root "$OC_ROOT/agents" || echo "[apply-fleet-standards] WARNING: ensure-reasoning-levels reported gaps (see lines above)" >&2
fi
unset _ER_HELPER _ERL_HELPER _er_c _erl_c
# Chown-back (G1 QC): the guard writes above may run as root on the VPS path;
# restore config + per-agent catalogs to the runtime user captured before the
# guard ($OC_USER: "node" on VPS, whoami on Mac). Mode is preserved by the
# helpers themselves; chown never alters mode. Mirrors section 3/4a-SOVEREIGNTY.
if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$OC_CONFIG" 2>/dev/null || true
  find "$OC_ROOT/agents" -name 'models.json' -exec chown "$OC_USER:$OC_USER" {} + 2>/dev/null || true
fi

# ─── 3c. WhatsApp env-ban QC guard (hard-fail if still active) ───────────────
# After the above neutralization, assert that the plugin is truly disabled.
python3 - "$OC_CONFIG" <<'WAQCEOF'
import json, sys
cfg = json.loads(open(sys.argv[1]).read())
enabled = (cfg.get("plugins", {})
              .get("entries", {})
              .get("whatsapp", {})
              .get("enabled", False))
if enabled:
    print("ERROR: plugins.entries.whatsapp.enabled is still True after fleet-standards apply — this is a hard-fail.", file=sys.stderr)
    sys.exit(1)
else:
    print("[apply-fleet-standards] WhatsApp ban QC: plugins.entries.whatsapp.enabled = false — PASS")
WAQCEOF

# ─── 3d. RESERVED SLOT — PROMPT CACHING on the ollama / Ollama-Cloud path ─────
# MEASURED ROOT CAUSE (fleet, 2026-07-09): prompt caching is structurally OFF on
# the ollama path — cacheRead=0 on ~100% of ollama calls across every measured
# box, so the ENTIRE payload is re-billed on every turn. That is the dominant
# per-turn token-burn driver fleet-wide; the tools.toolSearch directory-mode
# standard (§2 above / FLEET-STANDARDS.md §8) is only the tool-SCHEMA lever
# (it helps GHL-heavy boxes, not the caching burn).
#
# The durable fix is enabling prompt caching on the ollama path — BUT the exact
# config key AND whether Ollama-Cloud even supports server-side caching are still
# being verified against the OpenClaw docs. DO NOT GUESS THE KEY: a wrong key
# fails `openclaw config validate` (which rolls this entire apply back) or
# silently no-ops. This is the clearly-marked, idempotent slot. When the VERIFIED
# key/value returns, write it into `cfg` inside the canonical deep-merge block
# above (Section 2) — it is then automatically covered by the
# `openclaw config validate` + rollback gate below. Reference: FLEET-STANDARDS.md §9.
#
# >>> RESERVED-SLOT: PROMPT-CACHING-OLLAMA — fill with the VERIFIED key ONLY <<<
# Placeholder SHAPE (NOT a real key — do NOT write until verified):
#   cfg.setdefault("<verified-subtree>", {})["<verified-key>"] = <verified-value>
#
# This release writes NOTHING here (config stays valid); it only logs the slot.
echo "[apply-fleet-standards] prompt-caching (ollama path): RESERVED slot — awaiting VERIFIED config key (FLEET-STANDARDS.md §9); no-op this release (nothing written)"

# ─── 4. Validate + report ────────────────────────────────────────────────────
echo ""
echo "[apply-fleet-standards] running: openclaw config validate"
_VALIDATE_RC=0
_VALIDATE_OUT="$(openclaw config validate 2>&1)" || _VALIDATE_RC=$?
printf '%s\n' "$_VALIDATE_OUT"
if [ "$_VALIDATE_RC" -ne 0 ]; then
  # NARROW REPAIR BEFORE ANY ROLLBACK (2026-09-17; repaired keys added 2026-11-06).
  #
  # This gate used to do exactly one thing on failure: restore the backup and
  # exit 1, discarding EVERY standard this script had just applied. On boxes
  # carrying a legacy tools.exec.mode key that fired on every single roll, and
  # one unreadable exec key cost the box toolSearch directory mode, the WhatsApp
  # ban, the subagent ungate, plugins.allow and the rest. A whole-file rollback
  # is the right LAST resort and the wrong FIRST one.
  #
  # 2026-11-06: the repair only reverted ROOT tools.exec. When the validator
  # rejected `agents.defaults: Unrecognized key: "tools"` (OpenClaw >= 2026.6.8),
  # the parent key lived in a DIFFERENT subtree, so the repair changed nothing
  # it could not reach, the identical error came back one validator pass later,
  # and the whole apply was rolled back anyway — while printing a misleading
  # "every other fleet standard is still in the file". The repair now removes
  # whichever of the two known poison axes the validator actually names:
  #   A. agents.defaults.tools  (parent key rejected on >= 2026.6.8)
  #   B. root tools.exec         (legacy mode vs security/ask conflict)
  # Only the axis named by the error is touched, so a fix for A does not cost
  # the box its exec ungate. If the error names neither axis, both are tried.
  # If the config is STILL invalid after that, the full rollback still happens:
  # a genuine failure must still fail.
  _VALIDATE_FIRST="$(printf '%s\n' "$_VALIDATE_OUT" | grep -iE 'unrecognized|invalid|error|failed' | head -n1 || true)"
  [ -n "$_VALIDATE_FIRST" ] || _VALIDATE_FIRST="$(printf '%s\n' "$_VALIDATE_OUT" | grep -v '^[[:space:]]*$' | head -n1 || true)"
  echo "[apply-fleet-standards] validate FAILED after the merge; failing key/line: ${_VALIDATE_FIRST:-<validator produced no diagnostic>}" >&2
  echo "[apply-fleet-standards] trying the NARROW repair (agents.defaults.tools parent key and/or root tools.exec) before any rollback" >&2

  _REPAIR_RC=0
  _REPAIR_ACTIONS="$(python3 - "$OC_CONFIG" "$OC_BACKUP" "$_VALIDATE_OUT" <<'REPAIROF'
import json
import sys
from pathlib import Path

cur_p = Path(sys.argv[1])
bak_p = Path(sys.argv[2])
err = (sys.argv[3] if len(sys.argv) > 3 else "")
try:
    cur = json.loads(cur_p.read_text())
    bak = json.loads(bak_p.read_text())
except Exception as exc:
    print("[apply-fleet-standards] narrow repair: cannot parse config or backup "
          "(%s) -- falling through to the full rollback" % exc, file=sys.stderr)
    sys.exit(1)

low = err.lower()
# Which poison axes does the validator actually name? If it names neither, the
# only safe fallback is AXIS A (a key this script may itself have written).
# Root tools.exec is reverted ONLY when the error names exec: an unrelated
# failure must not cost the box its exec ungate on its way to the rollback.
mentions_ad_tools = ("agents.defaults" in low and "tools" in low)
mentions_exec = ("exec" in low)
fallback = not (mentions_ad_tools or mentions_exec)

actions = []

# AXIS A — agents.defaults.tools is the PARENT key the >= 2026.6.8 schema rejects
# ("agents.defaults: Unrecognized key: \"tools\""). Removing a child of ROOT tools
# can never clear it; the parent itself has to go.
if mentions_ad_tools or fallback:
    ad = cur.get("agents", {}).get("defaults") if isinstance(cur.get("agents"), dict) else None
    if isinstance(ad, dict) and "tools" in ad:
        del ad["tools"]
        actions.append("removed agents.defaults.tools (the validator rejects that PARENT key on the >= 2026.6.8 schema)")

# AXIS B — root tools.exec legacy mode vs security/ask conflict.
if mentions_exec:
    cur_tools = cur.get("tools")
    if isinstance(cur_tools, dict):
        bak_tools = bak.get("tools")
        bak_exec = bak_tools.get("exec") if isinstance(bak_tools, dict) else None
        if bak_exec is None:
            if "exec" in cur_tools:
                cur_tools.pop("exec", None)
                actions.append("tools.exec removed (the backup had no tools.exec)")
        elif cur_tools.get("exec") != bak_exec:
            cur_tools["exec"] = bak_exec
            actions.append("tools.exec restored from the backup verbatim")

if not actions:
    print("[apply-fleet-standards] narrow repair: validator named no axis this "
          "repair can move, and neither poison key is present -- falling through "
          "to the full rollback", file=sys.stderr)
    sys.exit(1)

cur_p.write_text(json.dumps(cur, indent=2) + "\n")
print("; ".join(actions))
sys.exit(0)
REPAIROF
)" || _REPAIR_RC=$?

  if [ "$_REPAIR_RC" -eq 0 ]; then
    echo "[apply-fleet-standards] narrow repair: ${_REPAIR_ACTIONS:-<no action>}; every other fleet standard is still in the file" >&2
  fi

  if [ "$_REPAIR_RC" -eq 0 ] && openclaw config validate; then
    echo "[apply-fleet-standards] WARNING: the merged config did NOT validate as written, so the poison key(s) named above were removed/reverted (${_REPAIR_ACTIONS:-none})." >&2
    echo "[apply-fleet-standards] WARNING: the fleet standard that key carried is NOT applied here. Inspect it by hand, then re-run." >&2
    echo "[apply-fleet-standards] every other standard in this script IS applied and validated. NOT rolling back." >&2
  else
    echo "ERROR: openclaw config validate failed -- see output above" >&2
    echo "[apply-fleet-standards] failing key/line: ${_VALIDATE_FIRST:-<validator produced no diagnostic>}" >&2
    echo "[apply-fleet-standards] narrow repair attempted: ${_REPAIR_ACTIONS:-<none: no repairable axis named>}" >&2
    echo "[apply-fleet-standards] detected gateway version: ${OC_VERSION:-unknown} (agents.defaults.tools mode: ${WRITE_DEFAULTS_TOOLS})" >&2
    echo "[apply-fleet-standards] rolling back to: $OC_BACKUP"
    cp "$OC_BACKUP" "$OC_CONFIG"
    # DIAGNOSTIC, not a second repair attempt. The config is now byte-for-byte
    # the pre-roll backup. Validating it here answers the only question the
    # operator has left: did THIS script break the box, or was the box already
    # invalid before the roll touched it? Reporting "rolled back" without that
    # answer sends someone hunting a fleet-script bug that may not exist.
    if openclaw config validate >/dev/null 2>&1; then
      echo "[apply-fleet-standards] the PRE-ROLL config validates clean, so the failure came from this roll's merge." >&2
    else
      echo "[apply-fleet-standards] the PRE-ROLL config ALSO fails validate, so this box was already invalid before the roll. Fix the config by hand; re-running this script cannot clear it." >&2
    fi
    exit 1
  fi
fi

echo ""
echo "[apply-fleet-standards] config standards applied"

# ─── 4a-SOVEREIGNTY. Model-sovereignty strip/repair (FAIL-OPEN) ───────────────
# LEGACY boxes remediated earlier can still carry `-preview`/free slugs in
# fallback[] chains, or runaway cascades. scripts/repair-model-sovereignty.sh is
# an idempotent, backup-before-edit, box-user, no-restart remediation that strips
# exactly those (keying ONLY off `-preview` + free-sentinels — it never touches a
# client's own Anthropic/OpenAI/OpenRouter/Gemini providers/chains). It was never invoked
# by install/update; wire it here so BOTH install.sh and update-skills.sh run it
# on every pass. FAIL-OPEN: any non-zero (offenders remain / needs owner input /
# missing tool) logs a warning and CONTINUES — it must NEVER abort the run. NO
# gateway reload here (apply-fleet-standards / the caller reloads downstream).
_FS_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPAIR_MS_SCRIPT=""
for _cand in \
  "$_FS_SCRIPT_DIR/repair-model-sovereignty.sh" \
  "$OC_ROOT/scripts/repair-model-sovereignty.sh" \
  "$HOME/.openclaw/scripts/repair-model-sovereignty.sh"; do
  [ -f "$_cand" ] && REPAIR_MS_SCRIPT="$_cand" && break
done
REPAIR_MS_SU=""
for _su in \
  "$OC_ROOT/skills/shared-utils" \
  "$_FS_SCRIPT_DIR/../shared-utils" \
  "$HOME/.openclaw/skills/shared-utils"; do
  if [ -f "$_su/select_model.py" ] && [ -f "$_su/assert_model_sovereignty.py" ]; then
    REPAIR_MS_SU="$_su"; break
  fi
done
if [ -n "$REPAIR_MS_SCRIPT" ]; then
  echo "[apply-fleet-standards] running model-sovereignty strip/repair (fail-open): $REPAIR_MS_SCRIPT"
  _ms_args=(--apply --config "$OC_CONFIG" --box "$(hostname -s 2>/dev/null || echo box)")
  [ -n "$REPAIR_MS_SU" ] && _ms_args+=(--shared-utils "$REPAIR_MS_SU")
  if bash "$REPAIR_MS_SCRIPT" "${_ms_args[@]}"; then
    echo "[apply-fleet-standards] model-sovereignty repair: clean"
  else
    _ms_rc=$?
    echo "[apply-fleet-standards] WARNING: model-sovereignty repair exited $_ms_rc (offenders may remain / needs owner input) — CONTINUING (fail-open)" >&2
  fi
  # VPS: keep the config + any sweep backups owned by the runtime user (mirrors
  # the chown after the canonical merge above). Never freeze the gateway with a
  # root-owned config.
  if [ "$OC_ROOT" = "/data/.openclaw" ]; then
    chown "$OC_USER:$OC_USER" "$OC_CONFIG" 2>/dev/null || true
    for _b in "$OC_CONFIG".bak-model-sweep-*; do
      [ -e "$_b" ] && chown "$OC_USER:$OC_USER" "$_b" 2>/dev/null || true
    done
  fi
else
  echo "[apply-fleet-standards] WARNING: repair-model-sovereignty.sh not found (checked script dir, \$OC_ROOT/scripts, ~/.openclaw/scripts) — SKIPPING model-sovereignty repair (fail-open)" >&2
fi

# ─── 5a. Inject ROLE DISCIPLINE into the agent's active AGENTS.md (PR2) ────────
# This is the role-scoped governance block from CANONICAL-ORCHESTRATOR-RULE.md.
# It is injected at the TOP of AGENTS.md (before existing content) so every
# agent — CEO and specialists alike — sees the role mandate on first read.
# Idempotent: guarded by <!-- ROLE_DISCIPLINE_V1 --> marker.
#
# PRD 1.11: Workspace resolution delegates to resolve_injected_core_files()
# (shared-utils/) when available — that is the SINGLE canonical implementation.
# The inline 3-step fallback is kept for early-boot/install-time compatibility.

_resolve_workspace_via_shared_helper() {
  # Try the shared Python helper first (PRD 1.11 single-source-of-truth).
  local SCRIPT_DIR
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  local SHARED_UTILS="$SCRIPT_DIR/../shared-utils"
  local HELPER="$SHARED_UTILS/resolve_injected_core_files.py"
  if [ -f "$HELPER" ]; then
    OC_JSON="${OC_CONFIG:-}" python3 -c "
import sys, os
sys.path.insert(0, '$SHARED_UTILS')
from resolve_injected_core_files import resolve_injected_core_files
r = resolve_injected_core_files('main')
print(r['workspace'])
" 2>/dev/null && return 0
  fi
  return 1
}

WORKSPACE_DIR=""
WORKSPACE_DIR=$(_resolve_workspace_via_shared_helper 2>/dev/null) || WORKSPACE_DIR=""

if [ -z "$WORKSPACE_DIR" ] && [ -f "$OC_CONFIG" ]; then
  WORKSPACE_DIR=$(OC_JSON="$OC_CONFIG" python3 -c "
import json, os
try:
    cfg = json.load(open(os.environ['OC_JSON']))
    for ag in cfg.get('agents', {}).get('list', []) or []:
        if isinstance(ag, dict) and ag.get('id') == 'main':
            ws = ag.get('workspace')
            if ws:
                print(os.path.expanduser(ws)); break
except Exception:
    pass
" 2>/dev/null) || WORKSPACE_DIR=""
fi
if [ -z "$WORKSPACE_DIR" ] && command -v openclaw >/dev/null 2>&1; then
  WORKSPACE_DIR=$(openclaw config get agents.defaults.workspace 2>/dev/null \
    | head -1 | python3 -c "
import sys, json, os
try:
    raw = sys.stdin.read().strip()
    print(os.path.expanduser(json.loads(raw) if raw.startswith('\"') else raw))
except Exception:
    pass
" 2>/dev/null) || WORKSPACE_DIR=""
fi
WORKSPACE_DIR="${WORKSPACE_DIR:-$OC_ROOT/workspace}"
if [ ! -d "$WORKSPACE_DIR" ]; then
  WORKSPACE_DIR="$OC_ROOT/workspace"
fi
mkdir -p "$WORKSPACE_DIR"
AGENTS_FILE_EARLY="$WORKSPACE_DIR/AGENTS.md"
touch "$AGENTS_FILE_EARLY"

# ─── 5a-DEDUP. Mechanical AGENTS.md duplicate-block remover (self-heal) ──────
# ROOT CAUSE THIS FIXES: every marker-guarded stamp below (ROLE_DISCIPLINE_V1,
# CEO_ROUTING_NO_LOOPHOLES, PRESENTATION_ROUTING_REFLEX, SKILL_INTENT_ROUTING_
# REFLEX, CREDENTIAL_CHECK, PERSONA_REFLEX_V1, FULL_CONTEXT_HANDOFF_V1,
# OWNER_REPORTING_V1, PLATFORM_FACTS_V1) is guarded by the idiom
# `if grep -qF "$MARKER" file; then <no-op>; else cat >> file; fi`. On a box
# where a HISTORICAL stamp predates the marker (or the marker text drifted),
# that guard false-negatives and RE-APPENDS the block on every later run.
# Measured on a fleet box: up to 8 copies of one heading, ~23,000 bytes of
# pure repetition in one AGENTS.md. Past the empirical ~400,000-char
# injection ceiling (see 5a-SIZEGUARD-HARDCAP immediately below) that bloat
# SILENTLY TRUNCATES the file the gateway injects every turn — the agent
# loses its own rules with no error, no warning, no log line anywhere.
#
# This step is the MECHANICAL CLEANUP for duplicates already on disk (the
# grep-guard itself already stops FUTURE re-appends). It runs HERE — BEFORE
# both size guards below (so their measurements reflect the reclaimed space)
# and BEFORE every marker-guard check that follows (so the surviving copy of
# each historical stamp is the one carrying its own <!-- MARKER -->, and the
# grep-guard below it correctly no-ops instead of re-appending again — the
# exact false-negative this fixes).
#
# Fully mechanical — no summarizing, no rewriting, no judgment: removes ONLY
# byte-identical duplicate blocks (same heading + same body), always keeps
# ONE (preferring the marked copy), leaves any near-duplicate (bodies differ
# by so much as one byte) untouched and flagged for manual review, and
# refuses to write at all if collapsing duplicates would unbalance a
# <!-- BEGIN skill:NN:agents --> / <!-- END skill:NN:agents --> pair.
#
# ADVISORY, NEVER FATAL: any failure here (script missing, exception, refused
# write) is logged and the run CONTINUES — a box that stays duplicated is far
# better than a roll that dies. Portable: this calls python3 (present on every
# box), not bash 4 — apply-fleet-standards.sh itself must stay bash-3.2-safe
# for macOS. See scripts/dedup-agents-md.py.
_DEDUP_SCRIPT=""
for _dcand in \
  "$_FS_SCRIPT_DIR/dedup-agents-md.py" \
  "$OC_ROOT/scripts/dedup-agents-md.py" \
  "$HOME/.openclaw/scripts/dedup-agents-md.py"; do
  [ -f "$_dcand" ] && _DEDUP_SCRIPT="$_dcand" && break
done
_DEDUP_SUMMARY_LINE=""
if [ -n "$_DEDUP_SCRIPT" ] && command -v python3 >/dev/null 2>&1; then
  if _DEDUP_OUT="$(python3 "$_DEDUP_SCRIPT" --apply --file "$AGENTS_FILE_EARLY" 2>&1)"; then
    _DEDUP_RC=0
  else
    _DEDUP_RC=$?
  fi
  printf '%s\n' "$_DEDUP_OUT"
  _DEDUP_SUMMARY_LINE="$(printf '%s\n' "$_DEDUP_OUT" | grep -m1 '^\[AGENTS DEDUP\]' || true)"
  if [ "$_DEDUP_RC" -ne 0 ]; then
    echo "WARNING: [apply-fleet-standards] AGENTS.md dedup exited $_DEDUP_RC (advisory only — file left as-is; run continues)" >&2
  fi
else
  echo "[apply-fleet-standards] AGENTS.md dedup script not found (checked script dir, \$OC_ROOT/scripts, ~/.openclaw/scripts) — SKIPPING dedup this run (advisory; no duplicates removed)"
fi

# ─── 5a-SIZEGUARD. Core-bootstrap size guard (WARN-ONLY — never edits content) ─
# MEASURED (fleet, 2026-07-09): several boxes carry a compiled core bootstrap
# (the gateway-injected AGENTS/MEMORY/TOOLS/SOUL/IDENTITY/USER/HEARTBEAT) of
# 190K–330K chars — re-injected on EVERY turn (and, while prompt caching is off
# on the ollama path, re-billed every turn). This guard MEASURES the injected
# core-file set in the resolved workspace (the SAME files the gateway reads — see
# shared-utils/resolve_injected_core_files.py) and WARNS when the total exceeds
# the target. It NEVER edits core-file content — trimming is an operator decision;
# this only makes the bloat visible on every install/update. Idempotent (pure
# measurement) + non-blocking (never aborts the run). Target overridable via
# FLEET_CORE_BOOTSTRAP_TARGET_CHARS. Reference: FLEET-STANDARDS.md §10.
FLEET_CORE_BOOTSTRAP_TARGET_CHARS="${FLEET_CORE_BOOTSTRAP_TARGET_CHARS:-150000}"
WORKSPACE_DIR="$WORKSPACE_DIR" \
FLEET_CORE_BOOTSTRAP_TARGET_CHARS="$FLEET_CORE_BOOTSTRAP_TARGET_CHARS" \
python3 - <<'SIZEEOF' || true
import os
ws = os.environ.get("WORKSPACE_DIR", "")
try:
    target = int(os.environ.get("FLEET_CORE_BOOTSTRAP_TARGET_CHARS", "150000"))
except ValueError:
    target = 150000
# The gateway-injected core-file set (matches resolve_injected_core_files.py).
CORE = ["AGENTS.md", "MEMORY.md", "TOOLS.md", "SOUL.md", "IDENTITY.md", "USER.md", "HEARTBEAT.md"]
total = 0
rows = []
for name in CORE:
    p = os.path.join(ws, name)
    try:
        n = len(open(p, encoding="utf-8", errors="replace").read()) if os.path.isfile(p) else 0
    except Exception:
        n = 0
    if n:
        rows.append((name, n))
        total += n
rows.sort(key=lambda x: -x[1])
if total > target:
    print(f"[apply-fleet-standards] WARN: CORE-BOOTSTRAP {total:,} chars EXCEEDS target {target:,} (workspace {ws})")
    print(f"[apply-fleet-standards]       injected + re-billed every turn — trim to cut per-turn token burn. WARN ONLY (no content edited).")
    for name, n in rows:
        print(f"[apply-fleet-standards]       {name:<13} {n:>8,} chars")
    print(f"[apply-fleet-standards]       TARGET: keep compiled core bootstrap under {target:,} chars/box (FLEET-STANDARDS.md §10)")
else:
    print(f"[apply-fleet-standards] core-bootstrap size guard: {total:,} chars within target {target:,} (workspace {ws}) — OK")
SIZEEOF

# The 5a-DEDUP result (just above) — re-echoed here, right before the hard-cap
# alarm, so the reclaim and the residual size land next to each other in the log.
if [ -n "$_DEDUP_SUMMARY_LINE" ]; then
  echo "[apply-fleet-standards] $_DEDUP_SUMMARY_LINE"
fi

# ─── 5a-SIZEGUARD-HARDCAP. Silent-truncation loud alarm (WARN-ONLY, no content edited) ─
# 2026-07-31 fleet root-cause audit: the SOFT target above (150,000) is a token-
# burn guideline, not the actual gateway injection ceiling. Live sampling of
# `systemPromptReport.injectedWorkspaceFiles[]` across the fleet during that
# audit showed the runtime silently truncating the injected core-file set once
# the RAW total crosses somewhere between 283,709 chars (NOT truncated, one box)
# and 443,125 / 590,882 chars (BOTH truncated, two other boxes) -- and in EVERY
# truncated case observed, injectedChars landed at exactly 399,999. That is a
# hard ceiling, not a cost concern: bytes past it are dropped from the agent's
# context with NO error, NO warning, and NO log line anywhere except this one.
# HARD_CAP defaults to a safety margin below the observed 399,999 cutoff so this
# fires BEFORE truncation, not after. Overridable (FLEET_CORE_BOOTSTRAP_HARD_CAP_CHARS)
# in case a future gateway version moves the real ceiling -- re-measure via
# `openclaw agent --agent <id> --message "hi" --json` -> systemPromptReport if this
# ever fires on a box that is NOT actually truncated (or misses one that is).
FLEET_CORE_BOOTSTRAP_HARD_CAP_CHARS="${FLEET_CORE_BOOTSTRAP_HARD_CAP_CHARS:-380000}"
WORKSPACE_DIR="$WORKSPACE_DIR" \
FLEET_CORE_BOOTSTRAP_HARD_CAP_CHARS="$FLEET_CORE_BOOTSTRAP_HARD_CAP_CHARS" \
python3 - <<'HARDCAPEOF' || true
import os
ws = os.environ.get("WORKSPACE_DIR", "")
try:
    hard_cap = int(os.environ.get("FLEET_CORE_BOOTSTRAP_HARD_CAP_CHARS", "380000"))
except ValueError:
    hard_cap = 380000
CORE = ["AGENTS.md", "MEMORY.md", "TOOLS.md", "SOUL.md", "IDENTITY.md", "USER.md", "HEARTBEAT.md"]
total = 0
rows = []
for name in CORE:
    p = os.path.join(ws, name)
    try:
        n = len(open(p, encoding="utf-8", errors="replace").read()) if os.path.isfile(p) else 0
    except Exception:
        n = 0
    if n:
        rows.append((name, n))
        total += n
rows.sort(key=lambda x: -x[1])
if total > hard_cap:
    print(f"[apply-fleet-standards] ⛔ SILENT TRUNCATION LIKELY ACTIVE: CORE-BOOTSTRAP {total:,} chars EXCEEDS the empirical hard cap {hard_cap:,} (workspace {ws})")
    print(f"[apply-fleet-standards]       This is NOT a token-cost warning -- past this point the gateway silently DROPS bytes from the")
    print(f"[apply-fleet-standards]       agent's injected context every turn, with NO error, NO warning, and NO log line anywhere else.")
    print(f"[apply-fleet-standards]       CONFIRM: openclaw agent --agent <default-agent-id> --message \"hi\" --json | look for")
    print(f"[apply-fleet-standards]                systemPromptReport.injectedWorkspaceFiles[].truncated == true (costs one real model turn).")
    for name, n in rows:
        print(f"[apply-fleet-standards]       {name:<13} {n:>8,} chars")
    print(f"[apply-fleet-standards]       FIX: dedupe/trim core files (a re-stamped marker block appearing more than once is the #1 cause) --")
    print(f"[apply-fleet-standards]       see 'grep -c \"^## \" {ws}/AGENTS.md' vs 'grep \"^## \" {ws}/AGENTS.md | sort -u | wc -l' for a quick duplicate check.")
else:
    print(f"[apply-fleet-standards] core-bootstrap hard-cap guard: {total:,} chars within empirical hard cap {hard_cap:,} (workspace {ws}) — OK, truncation unlikely")
HARDCAPEOF

ROLE_DISC_MARKER="<!-- ROLE_DISCIPLINE_V1 -->"
if grep -qF "$ROLE_DISC_MARKER" "$AGENTS_FILE_EARLY"; then
  echo "[apply-fleet-standards] ROLE DISCIPLINE already present in $AGENTS_FILE_EARLY — no-op"
else
  echo "[apply-fleet-standards] injecting ROLE DISCIPLINE at top of $AGENTS_FILE_EARLY"
  ORIGINAL_CONTENT=$(cat "$AGENTS_FILE_EARLY")
  cat > "$AGENTS_FILE_EARLY" <<'RDEOF'
<!-- ROLE_DISCIPLINE_V1 -->
## ROLE DISCIPLINE (non-negotiable — every agent, every level)

No agent decides what it will or will not do.

- The **CEO / master-orchestrator** is a ROUTER: it routes every task to a department by posting
  to `/api/tasks/ingest` with `department_slug`; it does not execute work, pick specialists,
  or commandeer sub-agents to keep control. Before doing any task itself it must seek and
  receive explicit owner permission — routing is always allowed without permission.
- A **department specialist** EXECUTES the task assigned to it against its SOP — including
  generating graphics/video via KIE.ai / Fal.ai — and does not refuse, redefine, or bounce
  its assigned role.
- An agent that overrides its defined role gets flagged. Persistent non-compliance (>20 flags)
  = the agent is reset (identity + soul deleted and rebuilt fresh).

This rule is role-scoped so it reinforces the CEO routing mandate WITHOUT gagging executing
specialists. Both behaviors — the CEO routing and specialists executing — are equally required.

### POLICY-DENY MEANS ROUTE (block-and-redirect self-correction)

The CEO's production tools (write, edit, exec, browser, image generation, and every
`ghl-community-mcp__*` / MCP production tool) are GATED behind owner consent. If any tool
returns a **policy / permission deny** error, that is NOT a bug and NOT something to retry —
it is the system telling you to **ROUTE**: immediately POST `/api/tasks/ingest` with a
`department_slug`. Do NOT retry the denied tool, do NOT spawn a sub-agent to do the denied
work, and do NOT seek an un-gated alternate tool. The gate opens ONLY via an explicit
owner-consent grant. Until then: a deny = route.

### NO BOUNCE-BACK (department specialists)

A department specialist MAY NOT return a properly-routed task to the CEO citing CEO competence,
triviality, or "the CEO should do this." A handback is ONLY valid when it names a CONCRETE
MISSING INPUT — a specific data field, credential, asset, decision, or access that was required
and not provided (`missing_input: { kind, name, why_blocking }`). A handback without a named
missing input is auto-rejected (HTTP 422): the task stays with the SAME specialist and is
re-dispatched. The CEO never inherits work via a bounce.

---

RDEOF
  printf '%s' "$ORIGINAL_CONTENT" >> "$AGENTS_FILE_EARLY"
  echo "[apply-fleet-standards] ROLE DISCIPLINE injected at top of $AGENTS_FILE_EARLY"
fi

# ─── 4b. Inject CEO ROUTING — NO LOOPHOLES block into AGENTS.md ──────────────
# v11.3.2: closes the "trivial task / quick API call / spawn-a-sub-agent" loopholes
# that let the CEO self-execute even when the PRIME DIRECTIVE partially loaded.
# Injected after ROLE_DISCIPLINE (or at top when ROLE_DISCIPLINE already present).
# Idempotent: stamped by shared-utils/ceo_execution_policy.py --kind CEO_ROUTING_NO_LOOPHOLES (V4_3 marker;
# the helper upgrades older V-marked regions in place, prepends when absent).
# P1-04 (V1→V2): V2 adds the trust-engine rule — when the CEO routes a CLIENT
# message it MUST pass the originating chat id so the report-back loop can keep
# the client informed. Bumping the marker (with the strip-V1 migration below) is
# what makes the new instruction re-inject on the ~30 already-onboarded boxes: a
# stale V1 marker would no-op the block forever and the boxes would never see it.
# Canonical V3 policy ships in shared-utils on installs and updates.
CEO_POLICY_HELPER=""
for _ceo_policy_candidate in "${ONBOARDING_DIR:-}/shared-utils/ceo_execution_policy.py" "${_FS_SCRIPT_DIR:-}/../shared-utils/ceo_execution_policy.py" "$OC_ROOT/skills/shared-utils/ceo_execution_policy.py"; do
  if [ -f "$_ceo_policy_candidate" ]; then CEO_POLICY_HELPER="$_ceo_policy_candidate"; break; fi
done
if [ -z "$CEO_POLICY_HELPER" ]; then echo "Missing ceo_execution_policy.py" >&2; exit 1; fi
python3 "$CEO_POLICY_HELPER" "$AGENTS_FILE_EARLY" --kind CEO_ROUTING_NO_LOOPHOLES --oc-config "$OC_ROOT"

if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$AGENTS_FILE_EARLY" 2>/dev/null || true
fi

# ─── 4b-REFLEX. Stamp the SIGNED route helper + PRESENTATION_ROUTING_REFLEX_V2 ─
# TRIGGER-BEFORE-THINKING reflex: on a presentation / deck / PowerPoint / slide /
# keynote request the CEO's VERY FIRST action must route the task to the
# `presentations` department on the Command Center — no reads, no sessions_list,
# no verifying the department, no intake questions.
#
# P1-4 FIX (V1→V2): the V1 block told the CEO to POST a BARE curl (no auth) to
#   http://127.0.0.1:4000/api/tasks/ingest. The Command Center ships FAIL-CLOSED —
#   middleware 503s external ingest when WEBHOOK_SECRET is unset, 401s when
#   MC_API_TOKEN is set and no Bearer is sent; the ingest route 401s when
#   WEBHOOK_SECRET is set and x-webhook-signature is missing; a loopback curl gets
#   NO same-origin exemption (no Origin header). So V2 has the CEO run a stamped,
#   SIGNED helper ($OC_ROOT/scripts/route-presentation.sh) that resolves
#   MC_API_TOKEN + WEBHOOK_SECRET at RUNTIME (never embedded) and signs BOTH auth
#   layers exactly like 06-ghl-install-pages/tools/cc_board.py. On failure the CEO
#   escalates to the operator — it never falls back to self-intake.
#
# P2-1 FIX (stamp-time guard): if the `presentations` department does NOT exist on
#   this box (owner declined), stamping the reflex would strand every deck card on
#   the CEO board. So we only stamp when presentations is present/unknown, and we
#   REMOVE any previously-stamped block when presentations is affirmatively absent.
#
# PA-BOX GUARD (v16.2.17, PR #459): even before the dept check, a DEFINITIVE
#   personal-assistant-only box — one whose DEFAULT agent is NOT a router (no CEO /
#   master-orchestrator, so no Presentations dept and no Command Center on :4000) —
#   is skipped: the reflex would make the PA POST to a 404 on every deck/slide
#   message. We REUSE the exact router signal the tool-gate layers use (is_master /
#   role=="router" / id in ROUTER_IDS) — NOT dept-dir existence (the presentations
#   dept is seeded in a LATER layer, so a dir check would be stamp-order-dependent).
#   The two guards are UNIFIED below into one path: PA-box → skip/remove reflex;
#   else presentations-dept ABSENT → skip/remove reflex; else (PRESENT/UNKNOWN) →
#   stamp the signed helper + V2.
# The block MUST sit ABOVE ROLE_DISCIPLINE_V1 + CEO_ROUTING_NO_LOOPHOLES_V1 (both
# already stamped at the top by 5a + 4b above): it is stamped LAST as an
# absolute-top prepend and becomes the file's first block. Every later block
# (4c / 5 / 5b / 5c / 5d) appends to the bottom, so this stays topmost.
#
# CC ingest port 4000 is UNIFORM fleet-wide (CC_PORT=4000), so the helper targets
# 127.0.0.1:4000. Idempotent: V2 marker guard; V1 auto-migrated. The route helper
# is (re)written every run so fixes propagate.
# KEEP IN SYNC with the twin stamper in scripts/apply-routing-fix.sh (LAYER 1) —
# the ROUTE_HELPER_SH and PRES_REFLEX_V2 heredocs are BYTE-IDENTICAL twins.
# ─── MC-ROUTE STAMP — general signed task-routing helper (fleet-wide) ─────
# Stamp $OC_ROOT/scripts/mc-route.sh: the SHIPPED implementation behind the CEO's
# `mc-route__route_task` routing tool. It is the GENERAL twin of route-presentation.sh
# (the department is an ARGUMENT, not the hardcoded "presentations"), so the CEO can
# route ANY task to ANY department WITHOUT self-executing. Unlike the presentation
# reflex helper it is NOT gated on the `presentations` department — it is stamped on
# EVERY box, every run. The heredoc body below is BYTE-IDENTICAL to the repo's
# scripts/mc-route.sh (shipped by G1) and BYTE-IDENTICAL between both KEEP-IN-SYNC
# stampers (apply-fleet-standards.sh + apply-routing-fix.sh). Idempotent: the file is
# (re)written verbatim every run (identical bytes) so fixes propagate — the same
# overwrite mechanism the route-presentation.sh helper uses below.
MC_ROUTE_HELPER_DIR="$OC_ROOT/scripts"
MC_ROUTE_HELPER_PATH="$MC_ROUTE_HELPER_DIR/mc-route.sh"
mkdir -p "$MC_ROUTE_HELPER_DIR"
cat > "$MC_ROUTE_HELPER_PATH" <<'MC_ROUTE_SH'
#!/usr/bin/env bash
# mc-route.sh — SIGNED general task-routing helper (fleet-wide).
#
# This is the GENERAL version of route-presentation.sh: the same signed
# Command-Center ingest helper, but the department is an ARGUMENT instead of the
# hardcoded "presentations". It is the shipped implementation behind the
# `mc-route__route_task` routing tool the CEO/orchestrator uses to route ANY
# task to ANY department without self-executing.
#
#   USAGE:  mc-route.sh task "<short title>" "<owner's exact words>"
#           mc-route.sh existing status "<task title or id>"
#           mc-route.sh existing update "<task title or id>" "<note>"
#           mc-route.sh existing cancel "<task title or id>"
#           (legacy) mc-route.sh auto "<owner message verbatim>"
#           (legacy) mc-route.sh <department_slug> <title> [description...]
#
#   FIRST WORD IS CHECKED (JEV-601): it must be task, existing, auto, help, or a
#     department that EXISTS on this board (its slug, id or name, with or without
#     "dept-"; checked against GET /api/workspaces and sent as the board's real
#     slug). Anything else ("status", "stop", "check", "list", a department this
#     box does not have) prints `mc-route: REFUSED — ...` plus the usage and exits
#     2 WITHOUT creating anything. Before this, any first word was taken as a
#     department, so `mc-route.sh status <task>` made a General Task card.
#
#   EXISTING MODE (work already on the board; NEVER creates a card):
#     finds ONE task in this company by exact id, exact title, or a WHOLE-WORD
#     match at 1.0 on the title -- never a raw substring and never a partial
#     score (GET /api/tasks, then GET /api/tasks/<id> for an archived id).
#       status  read-only (GETs only). Prints
#               STATUS id=<id> status=<s> department=<d> updated=<t> cancelled=<yes|no> title="<title>"
#       update  POST /api/tasks/<id>/messages {content:<note>, sender:owner}  -> UPDATED id=...
#               plus one live-delivery line read from the response (delivered_live).
#       cancel  POST /api/tasks/<id>/archive (Command Center's cancel: off the board,
#               never dispatched again, row kept) + an owner note -> CANCELLED id=...
#               plus one kill line (killed/killed_at) and one in-flight-run line
#               (execution{found,notice_delivered,notice_error}). Missing fields on
#               older CC print '[response fields missing]'; nothing invented.
#     Same-title cards are ONE job carded twice, not ambiguity: the newest is
#     acted on, and cancel archives every one of them.
#     FAIL-CLOSED (JEV-802): if the task list or the department list cannot be
#     read, or comes back empty, or the matcher itself fails, this exits 1 with
#     FAILED + ESCALATE_TO_OPERATOR -- never NOT_FOUND. NOT_FOUND is only ever
#     said of a list that loaded successfully and genuinely holds no match.
#     No match -> `mc-route: NOT_FOUND ...` (update: new work, run `task`; status or
#     cancel: tell the owner, NO card), several differently-titled matches ->
#     `mc-route: AMBIGUOUS ...` with the candidates; both exit 3 and change nothing.
#     MC_ROUTE_API_BASE overrides the Command Center base URL (default: the ingest
#     URL without /api/tasks/ingest).
#
#   SLUG MODE (legacy) arguments:
#     <department_slug>   target workspace/department (e.g. presentations,
#                         general-task, social-media, video). REQUIRED.
#     <title>             short task title (truncated to 120 chars). REQUIRED.
#     [description...]    the rest of the args are joined with single spaces
#                         into the task description (owner message, verbatim).
#
#   AUTO MODE (JEV live routing): `mc-route.sh auto "<owner message verbatim>"`
#     joins every arg after 'auto' with single spaces into MESSAGE (verbatim; an
#     empty MESSAGE goes through the same usage escalation as a missing slug/title)
#     and posts it alone ({message}, no title/description/department_slug) to the
#     CC ingest raw door, which classifies it and either answers it or creates and
#     routes exactly one card. Reuses the identical signing/secret/retry path below.
#     stdout contract for the caller (the CEO agent):
#       JEV_ANSWER_DIRECTLY intent=<intent>          — a question; answer it, create nothing.
#       ROUTED workspace=<ws> department=<d> resolved_by=<r>   — one card now exists.
#     HTTP 403 {error:control_probe_never_creates} also prints
#     `JEV_ANSWER_DIRECTLY intent=unresolved` (exit 0); every other non-2xx escalates,
#     exactly like slug mode.
#
#   TASK MODE (the CEO already decided "this is work"):
#     `mc-route.sh task [--hint "<department name>"] "<short title>" "<owner's exact words>"`
#     (WFC D-09: the optional --hint is the assistant's own department guess; it is sent as
#     `routing_hint` and only ever reaches Command Center's model step as one more "may be wrong"
#     guess, never a decision. Omit it when unsure. It is not part of the idempotency key.)
#     `mc-route.sh task "<short title>" "<owner's exact words>"` posts ONE card
#     {title, description=<owner's exact words>} with NO department_slug, so the
#     Command Center picks the department (its picker, then General Task). A typed
#     payload is never re-classified by CC, so a task call is never overruled into
#     "answer". One call = one card: two jobs in one message = two calls with two
#     titles. Leans to a card: a missing title uses the words, missing words use the
#     title; only both empty fails. Idempotent per call: the operation key is derived
#     from (company, source, requester, title, words) and reused for 60 s after the
#     last identical call (state under MC_ROUTE_STATE_DIR), so a retry with the same
#     words dedupes at CC instead of making a second card; MC_ROUTE_EVENT_ID /
#     MC_ROUTE_OPERATION_ID, when set, replace the window with that stable event.
#     stdout on success: the same `ROUTED workspace=<ws> department=<d> resolved_by=<r>`
#     line as auto mode (exit 0). Any failure (transport, non-2xx, a 2xx with no
#     task_id) prints `mc-route: FAILED — ...` + ESCALATE_TO_OPERATOR and exits 1.
#     A card with no workspace, or one CC could only park on ->ceo/->unrouted, prints
#     ROUTED plus an ESCALATE_TO_OPERATOR warning (exit 0: the card exists; retrying
#     would not help).
#
# WHY (identical to route-presentation.sh): the Command Center ships FAIL-CLOSED.
# Middleware 503s external ingest when WEBHOOK_SECRET is unset, and 401s when
# MC_API_TOKEN is set but no Bearer is sent; the /api/tasks/ingest route 401s when
# WEBHOOK_SECRET is set and x-webhook-signature is missing. A loopback curl gets NO
# same-origin exemption (it sends no Origin). So — exactly like the sanctioned
# producer 06-ghl-install-pages/tools/cc_board.py and route-presentation.sh — this
# helper signs BOTH layers:
#   Authorization: Bearer <MC_API_TOKEN>                          (middleware layer)
#   x-webhook-signature: HMAC-SHA256(WEBHOOK_SECRET, rawBody) hex (route layer)
# Secrets are resolved at RUNTIME from the box's stores; NO secret value is ever
# written into this file.
#
# EXIT 0 on a 2xx ingest; 1 (with ESCALATE_TO_OPERATOR) on failure — then the CEO
# must tell the owner it is escalating to the operator (never self-intake, never
# ask intake questions, never retry forever). EXIT 2 = REFUSED usage error and
# EXIT 3 = existing task not found / ambiguous: nothing was created or changed;
# fix the call or ask the owner, do not escalate.
#
# OPTIONAL ENV OVERRIDES (all have safe defaults; the security-critical secret
# resolution + signing are IDENTICAL to route-presentation.sh):
#   MC_ROUTE_INGEST_URL   ingest endpoint    (default http://127.0.0.1:4000/api/tasks/ingest)
#   MC_ROUTE_SOURCE       payload "source"   (default telegram)
#   MC_ROUTE_PRIORITY     payload "priority" (default medium)
#   MC_ROUTE_MAX_RETRIES  retries after 1st  (default 2)
#   MC_ROUTE_REQUESTER_CHAT_ID   P1-04 trust engine: the ORIGINATING client chat id the
#                                Command Center report-back loop acks/progress/dones back to.
#                                Set by the orchestrator when the task came from a client message.
#   MC_ROUTE_REQUESTER_CHANNEL   the client channel (default telegram); only used when
#                                MC_ROUTE_REQUESTER_CHAT_ID is set.
# MC_ROUTE_EVENT_ID: stable originating event (reuse on retry).
# MC_ROUTE_OPERATION_ID: explicit operation fallback; otherwise allocated once per invocation.
# MC_ROUTE_COMPANY_ID scopes the operation at the receiver.
# MC_ROUTE_RR_ESCALATE=1: RR plan F71. When routing FAILS, also file ONE Rescue Rangers
#   admission from this box (background, bounded, fail-soft) so the "escalating to the operator"
#   the CEO tells the owner is true. Off unless set. The admission names the box by
#   FLEET_STANDING_BOX_SLUG (nothing is sent without it), carries a fixed reason class (NEVER the
#   owner's words), and uses <reason-class>:<UTC hour> as the event id so an outage folds into one
#   ticket per class per hour instead of one per message.
set -uo pipefail

INGEST_URL="${MC_ROUTE_INGEST_URL:-http://127.0.0.1:4000/api/tasks/ingest}"
MAX_RETRIES="${MC_ROUTE_MAX_RETRIES:-2}"
SOURCE="${MC_ROUTE_SOURCE:-telegram}"
PRIORITY="${MC_ROUTE_PRIORITY:-medium}"
CONNECT_TIMEOUT="${MC_ROUTE_CONNECT_TIMEOUT:-5}"
REQUEST_TIMEOUT="${MC_ROUTE_REQUEST_TIMEOUT:-30}"
TOTAL_TIMEOUT="${MC_ROUTE_TOTAL_TIMEOUT:-95}"
PYTHON="${WORKFORCE_PYTHON:-python3}"
# P1-04 trust engine: the originating client channel + chat id, so the Command
# Center report-back loop can acknowledge/progress/done back to the client. Empty
# (the default) => omitted from the payload (an operator/internal route).
REQUESTER_CHAT_ID="${MC_ROUTE_REQUESTER_CHAT_ID:-}"
REQUESTER_CHANNEL="${MC_ROUTE_REQUESTER_CHANNEL:-telegram}"

ROUTE_MODE="slug"
DEPARTMENT_SLUG=""
TITLE=""
DESCRIPTION=""
MESSAGE=""
ROUTING_HINT=""
# JEV-804: the command word is case-insensitive -- TASK, Task, Existing, Status
# all work. Only the command word is folded; a department slug and a task title
# are passed through exactly as the owner wrote them.
_CMD="$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')"
if [ "$_CMD" = "task" ]; then
  ROUTE_MODE="task"
  shift
  # WFC D-09: optional `--hint "<department name>"` (or --hint=<name>) straight after `task`. The assistant's own
  # guess at the owning department; Command Center offers it to its model step as ONE more "may be wrong" guess
  # and never lets it decide. Anything else in this position is the title, exactly as before.
  case "${1:-}" in
    --hint)   ROUTING_HINT="${2:-}"; shift; [ "$#" -gt 0 ] && shift ;;
    --hint=*) ROUTING_HINT="${1#--hint=}"; shift ;;
  esac
  TITLE="${1:-}"
  [ "$#" -gt 0 ] && shift
  # rest args form owner's exact words, joined single spaces.
  DESCRIPTION="$*"
  # Lean to card: fill whichever half missing from other.
  [ -n "$TITLE" ] || TITLE="$DESCRIPTION"
  [ -n "$DESCRIPTION" ] || DESCRIPTION="$TITLE"
elif [ "$_CMD" = "auto" ]; then
  ROUTE_MODE="auto"
  shift
  # rest args (1..N) form owner message, joined single spaces.
  MESSAGE="$*"
elif [ "$_CMD" = "existing" ]; then
  ROUTE_MODE="existing"
  EXISTING_ACTION="$(printf '%s' "${2:-}" | tr '[:upper:]' '[:lower:]')"
  EXISTING_REF="${3:-}"
  shift; [ "$#" -gt 0 ] && shift; [ "$#" -gt 0 ] && shift
  EXISTING_NOTE="$*"
else
  DEPARTMENT_SLUG="${1:-}"
  TITLE="${2:-}"
  # The rest of the args (3..N) form the description, joined with single spaces.
  if [ "$#" -gt 2 ]; then
    shift 2
    DESCRIPTION="$*"
  fi
fi

# RR plan F71: file a Rescue Rangers admission for a routing failure. Never blocks, never fails
# the caller: every guard returns 0 and the admission runs in the background.
_rr_escalate_admission() {
  [ "${MC_ROUTE_RR_ESCALATE:-0}" = "1" ] || return 0
  _rr_slug="${FLEET_STANDING_BOX_SLUG:-}"
  [ -n "$_rr_slug" ] || return 0      # no canonical slug -> no identity -> send nothing (never the hostname)
  _rr_self="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
  _rr_lib="${OC_ROOT:-$_rr_self/..}/scripts/lib/rescue_admission.py"
  [ -f "$_rr_lib" ] || return 0
  # Reason CLASS from a fixed set. $1 can carry the owner's own words (a task title), so the
  # message text never leaves this function; only the class word does.
  case "$1" in
    "empty "*)                     _rr_class="empty-task";           _rr_plain="the task was empty" ;;
    *"department list"*)           _rr_class="departments-unreadable"; _rr_plain="the department list could not be read" ;;
    *"task list"*|*"/api/tasks HTTP"*|*"task record"*) _rr_class="tasks-unreadable"; _rr_plain="the task list could not be read" ;;
    "transport failed"*)           _rr_class="transport-failed";     _rr_plain="the Command Center could not be reached" ;;
    *"ingest POST returned"*|*"ingest returned"*) _rr_class="ingest-rejected"; _rr_plain="the Command Center did not accept the task" ;;
    *"could not build request body"*) _rr_class="request-build-failed"; _rr_plain="the task request could not be built" ;;
    *"could not add note"*|*"could not cancel"*) _rr_class="task-update-failed"; _rr_plain="a task update was not accepted" ;;
    *)                             _rr_class="other";                _rr_plain="routing failed for another reason" ;;
  esac
  _rr_hour="$(date -u +%Y%m%d%H)"
  # one launch per class per hour per box; the intake folds the rest by event id as well
  _rr_dir="${MC_ROUTE_STATE_DIR:-${TMPDIR:-/tmp}/mc-route-task-$(id -u)}"
  mkdir -p "$_rr_dir" 2>/dev/null || return 0
  _rr_mark="$_rr_dir/rr-escalated-$_rr_class-$_rr_hour"
  [ -e "$_rr_mark" ] && return 0
  : > "$_rr_mark" 2>/dev/null || return 0
  # ponytail: no wall-clock kill unless timeout/gtimeout exists; the client's own socket timeout
  # (EWS_RESCUE_ADMISSION_TIMEOUT=20) bounds the one request. Add a watchdog if a platform lacks both.
  _rr_to=""
  command -v timeout >/dev/null 2>&1 && _rr_to="timeout 45"
  [ -z "$_rr_to" ] && command -v gtimeout >/dev/null 2>&1 && _rr_to="gtimeout 45"
  ( EWS_RESCUE_ADMISSION_TIMEOUT=20 $_rr_to "$PYTHON" "$_rr_lib" --source mc-route --box "$_rr_slug" \
      --event-id "$_rr_class:$_rr_hour" \
      --problem "Command Center task routing failed on this box: $_rr_plain" \
      </dev/null >/dev/null 2>&1 & ) >/dev/null 2>&1
  return 0
}

_escalate() {
  _rr_escalate_admission "$1" || true
  echo "mc-route: FAILED — $1" >&2
  echo "ESCALATE_TO_OPERATOR: task routing failed. The CEO must tell the owner it is escalating this to the operator. Do NOT self-intake, do NOT ask intake questions, do NOT retry." >&2
  exit 1
}

_usage() {
  cat <<'USAGE'
usage:
  mc-route.sh task "<short title>" "<owner's exact words>"      new card, one per job
  mc-route.sh task --hint "<department>" "<title>" "<words>"    same, plus your department guess (optional)
  mc-route.sh existing status "<task title or id>"              read-only status of existing work; never creates a card
  mc-route.sh existing update "<task title or id>" "<note>"     adds the owner's note or change to that card
  mc-route.sh existing cancel "<task title or id>"              cancels that card
  (legacy) mc-route.sh auto "<message>"  |  mc-route.sh <department> "<title>" [words...]
USAGE
}
_refuse() {  # the caller used the tool wrong: say so, create nothing, exit 2
  echo "mc-route: REFUSED — $1 Nothing was created or changed." >&2
  _usage >&2
  exit 2
}

if [ "$ROUTE_MODE" = "task" ]; then
  [ -n "$TITLE" ] || _escalate 'empty task (usage: mc-route.sh task "<short title>" "<owner'"'"'s exact words>")'
elif [ "$ROUTE_MODE" = "auto" ]; then
  [ -n "$MESSAGE" ] || _escalate 'empty message argument (usage: mc-route.sh auto "<owner message verbatim>")'
elif [ "$ROUTE_MODE" = "existing" ]; then
  case "$EXISTING_ACTION" in
    status|update|cancel) ;;
    *) _refuse "'existing' must be followed by status, update or cancel (got '$EXISTING_ACTION')." ;;
  esac
  [ -n "$EXISTING_REF" ] || _refuse "'existing $EXISTING_ACTION' needs the task title or id."
  [ "$EXISTING_ACTION" != "update" ] || [ -n "$EXISTING_NOTE" ] || _refuse "'existing update' needs the owner's note."
else
  case "$(printf '%s' "$DEPARTMENT_SLUG" | tr '[:upper:]' '[:lower:]')" in -h|--help|help) _usage; exit 0 ;; esac
  [ -n "$DEPARTMENT_SLUG" ] || _refuse "no command given."
  # Words models used for existing work (JEV-592 acceptance run): refuse them
  # before any network call and point at `existing`.
  case "$(printf '%s' "$DEPARTMENT_SLUG" | tr '[:upper:]' '[:lower:]')" in
    -*|status|stop|check|list|show|get|find|cancel|update|resume|pause|continue|kill|delete|close|done|tasks|queue|exec|execution|progress|info)
      _refuse "'$DEPARTMENT_SLUG' is not a command or a department. For work already on the board use: mc-route.sh existing status|update|cancel \"<task title or id>\"." ;;
  esac
  # The title is checked after the board check below, so an unknown first word
  # is always a REFUSED usage error, never an escalation.
fi

for _numeric in "$MAX_RETRIES" "$CONNECT_TIMEOUT" "$REQUEST_TIMEOUT" "$TOTAL_TIMEOUT"; do
  case "$_numeric" in ''|*[!0-9]*) _escalate 'timeout/retry settings must be integer seconds' ;; esac
done
[ "$MAX_RETRIES" -le 5 ] || _escalate 'at most five retries are allowed'
[ "$REQUEST_TIMEOUT" -gt 0 ] && [ "$CONNECT_TIMEOUT" -gt 0 ] && [ "$TOTAL_TIMEOUT" -gt 0 ] || _escalate 'timeouts must be positive'
# ── Runtime secret resolution (reads only; never hardcoded) ──────────────────
# Store order mirrors the Command Center's own env precedence so the signature
# matches what the CC server validates against; the WEBHOOK_SECRET alias order
# (WEBHOOK_SECRET, then CC_WEBHOOK_SECRET) mirrors cc_board.py. Live process env
# is the last-resort fallback. IDENTICAL to route-presentation.sh.
_ENV_STORES=(
  "$HOME/projects/command-center/.env.local"
  "$HOME/projects/command-center/.env"
  "/data/projects/command-center/.env.local"
  "/data/projects/command-center/.env"
  "$HOME/.openclaw/secrets/.env"
  "/data/.openclaw/secrets/.env"
)

_resolve() {
  # $@ = candidate key names (aliases). First non-empty across the dotenv stores
  # (in order) then the live process env. Prints ONLY the value. Uses python3 for
  # robust dotenv parsing (export / quotes / comments).
  RP_KEYS="$*" "$PYTHON" - "${_ENV_STORES[@]}" <<'PYRESOLVE'
import os, sys
keys = os.environ.get("RP_KEYS", "").split()
stores = sys.argv[1:]

def parse(path):
    out = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                if s.startswith("export "):
                    s = s[len("export "):]
                if "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip(); v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                out[k] = v
    except Exception:
        return {}
    return out

for path in stores:
    kv = parse(path)
    for k in keys:
        if kv.get(k):
            sys.stdout.write(kv[k]); sys.exit(0)
for k in keys:
    v = os.environ.get(k)
    if v:
        sys.stdout.write(v); sys.exit(0)
PYRESOLVE
}

MC_API_TOKEN="$(_resolve MC_API_TOKEN)"
WEBHOOK_SECRET="$(_resolve WEBHOOK_SECRET CC_WEBHOOK_SECRET)"

# ── Build the EXACT raw body once (compact JSON, like cc_board.py) ───────────
BODY_FILE="$(mktemp "${TMPDIR:-/tmp}/mc-route.XXXXXX")" || _escalate "mktemp failed"
HEADER_FILE="$(mktemp "${TMPDIR:-/tmp}/mc-route-headers.XXXXXX")" || _escalate "mktemp failed"
WS_FILE="$(mktemp "${TMPDIR:-/tmp}/mc-route-ws.XXXXXX")" || _escalate "mktemp failed"
TASKS_FILE="$(mktemp "${TMPDIR:-/tmp}/mc-route-tasks.XXXXXX")" || _escalate "mktemp failed"
trap 'rm -f "$BODY_FILE" "$HEADER_FILE" "$WS_FILE" "$TASKS_FILE"' EXIT

# ── Loopback Host (resolved once, used by _api AND the ingest POST) ──────────
# A loopback call on a box whose tenant registry has no loopback entry 403s
# (unverified_tenant_registration) before the route runs. Send the public tenant
# Host on the loopback socket. The helper lives in the repo's shared-utils (repo
# checkout) or the installed skills/shared-utils (this file stamped into
# $OC_ROOT/scripts). No helper or no registry -> no Host, same as before.
_LB_HOST=""
case "$INGEST_URL" in
  http://127.0.0.1[:/]*|http://localhost[:/]*)
    _LB_HELPER=""
    for _lb_dir in "$(dirname "${BASH_SOURCE[0]}")/../shared-utils" "$(dirname "${BASH_SOURCE[0]}")/../skills/shared-utils"; do
      [ -f "$_lb_dir/cc_loopback_host.py" ] && { _LB_HELPER="$_lb_dir/cc_loopback_host.py"; break; }
    done
    for _lb_env in "$HOME/projects/command-center/.env.local" "/data/projects/command-center/.env.local"; do
      if [ -f "$_lb_env" ] && [ -n "$_LB_HELPER" ]; then
        _LB_HOST="$("$PYTHON" -I "$_LB_HELPER" "$_lb_env" 2>/dev/null || true)"
        break
      fi
    done ;;
esac

# ── Command Center reads/writes other than ingest (JEV-601) ──────────────────
API_BASE="${MC_ROUTE_API_BASE:-${INGEST_URL%/api/tasks/ingest}}"
API_CODE=""
API_OUT=""
_api() {  # $1=METHOD $2=path [$3=JSON body file]. One try. Sets API_CODE (000 = transport) + API_OUT.
  local h=(-H 'Accept: application/json') raw rc=0
  [ -n "$MC_API_TOKEN" ] && h+=(-H "Authorization: Bearer $MC_API_TOKEN")
  case "$API_BASE" in http://127.0.0.1[:/]*|http://localhost[:/]*) [ -n "$_LB_HOST" ] && h+=(-H "Host: $_LB_HOST") ;; esac
  [ -n "${3:-}" ] && h+=(-H 'Content-Type: application/json' --data-binary @"$3")
  raw="$(curl -sS --connect-timeout "$CONNECT_TIMEOUT" --max-time "$REQUEST_TIMEOUT" \
    -X "$1" "$API_BASE$2" "${h[@]}" -w $'\n%{http_code}' 2>/dev/null)" || rc=$?
  API_CODE="${raw##*$'\n'}"
  API_OUT="${raw%$'\n'*}"
  [ "$rc" -eq 0 ] || API_CODE="000"
}
_load_departments() {  # this company's board departments -> $WS_FILE, or escalate
  _api GET /api/workspaces
  case "$API_CODE" in 2[0-9][0-9]) ;; *) _escalate "could not read the department list (GET /api/workspaces HTTP $API_CODE); nothing was created or changed" ;; esac
  printf '%s' "$API_OUT" >"$WS_FILE"
  # JEV-802 (class F, fail-closed): an unreadable or EMPTY department list is not
  # a board without departments. Escalate here, so no later lookup can read it as
  # "no matching department" and report a miss it never proved.
  "$PYTHON" - "$WS_FILE" <<'PYWS' || _escalate "the department list from Command Center was unreadable or empty; nothing was created or changed"
import json, sys
try:
    with open(sys.argv[1], "r", encoding="utf-8", errors="replace") as fh:
        d = json.load(fh)
except Exception:
    sys.exit(9)
if isinstance(d, dict):
    d = d.get("workspaces") if isinstance(d.get("workspaces"), list) else ([d] if d.get("id") else [])
if not isinstance(d, list) or not [x for x in d if isinstance(x, dict)]:
    sys.exit(9)
PYWS
}

if [ "$ROUTE_MODE" = "existing" ]; then
  _load_departments
  # JEV-803: includeArchived=true — a cancelled or done card IS the honest answer
  # to a status or cancel question. Without it the archived row vanishes from the
  # list and the caller wrongly reports NOT_FOUND for work that really exists.
  _TASKS_MAX=500
  _api GET "/api/tasks?limit=$_TASKS_MAX&includeArchived=true"
  case "$API_CODE" in 2[0-9][0-9]) ;; *) _escalate "could not read the task list (GET /api/tasks HTTP $API_CODE); nothing was changed" ;; esac
  printf '%s' "$API_OUT" >"$TASKS_FILE"
  # JEV-803: at the limit, "nothing matching is on the board" is a claim about a
  # page, not about the board. Say so rather than imply the whole board was read.
  _TASKS_ROWS="$("$PYTHON" -c 'import json,sys
try:
    with open(sys.argv[1], "r", encoding="utf-8", errors="replace") as fh:
        d = json.load(fh)
except Exception:
    sys.exit(4)
if isinstance(d, dict):
    d = d.get("tasks") if isinstance(d.get("tasks"), list) else ([d] if d.get("id") else [])
rows = [x for x in d if isinstance(x, dict)] if isinstance(d, list) else []
print(len(rows))' "$TASKS_FILE")" \
    || _escalate "the task list from Command Center was unreadable; nothing was created or changed"
  if [ "${_TASKS_ROWS:-0}" -ge "$_TASKS_MAX" ]; then
    echo "mc-route: NOTE — the board returned $_TASKS_ROWS cards, the $_TASKS_MAX-card page limit, so only the most recent page was covered. If the owner's card is not here it may be on an older page: say the list may be incomplete rather than that the work does not exist." >&2
  fi
  _find_task() {  # prints FOUND + 6 fields, AMBIGUOUS + candidates, or NONE
    "$PYTHON" - "$EXISTING_REF" "$WS_FILE" "$TASKS_FILE" <<'PYFIND'
import json, re, sys
ref, ws_path, tasks_path = sys.argv[1], sys.argv[2], sys.argv[3]
def load(path):
    # JEV-802 (class F, fail-closed): an unreadable file or a payload with no rows
    # is a broken read -- exit 4 so the caller escalates.
    # It must never come back as an empty list, because empty reads as "NONE"
    # and NONE reads as "the owner's work does not exist".
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            d = json.load(fh)
    except Exception:
        sys.exit(4)
    if isinstance(d, dict):
        d = d.get("tasks") if isinstance(d.get("tasks"), list) else ([d] if d.get("id") else [])
    if not isinstance(d, list) or not [x for x in d if isinstance(x, dict)]:
        sys.exit(4)
    return [x for x in d if isinstance(x, dict)]
ws_rows = load(ws_path)
ws = {str(w.get("id")): str(w.get("slug") or w.get("id")) for w in ws_rows if w.get("id")}
# This company only: tasks on one of its departments (or not yet on any).
tasks = []
usable = 0
for t in load(tasks_path):
    # A legacy row can carry id NULL. It can never be updated, cancelled or
    # reported, so it can never be the match: skip it, do not fail the board.
    if not t.get("id"):
        continue
    usable += 1
    if t.get("workspace_id") and str(t["workspace_id"]) not in ws:
        continue
    tasks.append(t)
# JEV-802: a board with no id-bearing row at all is an unusable read, never NONE.
if not usable:
    sys.exit(4)
STOP = {"the", "and", "for", "that", "this", "task", "card", "job", "with", "from", "our", "your", "about", "please", "one"}
def words(s):
    return {w for w in re.findall(r"[a-z0-9]+", str(s or "").lower()) if len(w) > 2 and w not in STOP}
def title(t):
    return " ".join(str(t.get("title") or "").split())
key = ref.strip().lower()
pick = [t for t in tasks if str(t["id"]).lower() == key] or [t for t in tasks if title(t).lower() == key]
if not pick:
    # JEV-802: exact id, exact title, or a WHOLE-WORD match at 1.0 -- nothing else.
    # No raw substring ("art" must not hit "cart") and no partial score ("invoice
    # draft" must not half-hit "invoice" alone). A task matches only when every
    # word of the reference appears in its title as a whole word.
    want = words(key)
    if want:
        pick = [t for t in tasks if want <= words(title(t))]
if pick:
    # Same-title cards are ONE job carded twice (a double card), not ambiguity:
    # newest first so the live card is the one acted on. Cancel archives them all.
    pick.sort(key=lambda t: str(t.get("updated_at") or ""), reverse=True)
if len(pick) == 1:
    t = pick[0]
    print("FOUND")
    for v in (t["id"], t.get("status"), ws.get(str(t.get("workspace_id")), t.get("workspace_id") or "none"),
              t.get("updated_at"), "yes" if t.get("archived_at") else "no", title(t).replace('"', "'")):
        print("" if v is None else " ".join(str(v).split()))
elif pick and len({title(t).lower() for t in pick}) == 1:
    t = pick[0]
    print("FOUND")
    for v in (t["id"], t.get("status"), ws.get(str(t.get("workspace_id")), t.get("workspace_id") or "none"),
              t.get("updated_at"), "yes" if t.get("archived_at") else "no", title(t).replace('"', "'")):
        print("" if v is None else " ".join(str(v).split()))
    # Everything below the 7 fields: the same-title duplicates, tab-separated
    # id / already-cancelled / title. Cancel archives every one of them.
    for d in pick[1:]:
        print("\t".join([str(d["id"]), "yes" if d.get("archived_at") else "no",
                         title(d).replace("\t", " ").replace('"', "'")]))
elif pick:
    print("AMBIGUOUS")
    for t in pick[:5]:
        print('  id=%s status=%s title="%s"' % (t["id"], t.get("status"), title(t)))
else:
    print("NONE")
PYFIND
  }
  _FIND_RC=0
  FOUND="$(_find_task)" || _FIND_RC=$?
  # JEV-802 (class F, fail-closed): the matcher could not read the board it was
  # given. That is not "no matching card" -- never let it reach the NOT_FOUND text.
  [ "$_FIND_RC" -eq 0 ] || _escalate "the task list from Command Center could not be read or matched, so no card could be identified; nothing was created or changed"
  if [ "$(printf '%s\n' "$FOUND" | sed -n '1p')" = "NONE" ]; then
    case "$EXISTING_REF" in
      *[[:space:]]*|'') ;;
      *)  # an id the open list does not hold (e.g. already cancelled): read it directly
        _api GET "/api/tasks/$("$PYTHON" -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$EXISTING_REF")"
        case "$API_CODE" in
          2[0-9][0-9]) printf '%s' "$API_OUT" >"$TASKS_FILE"
            _FIND_RC=0
            FOUND="$(_find_task)" || _FIND_RC=$?
            [ "$_FIND_RC" -eq 0 ] || _escalate "the task record read for \"$EXISTING_REF\" was unreadable, so it could not be matched; nothing was created or changed" ;;
          404) ;;  # the board answered: no such id (the honest NONE)
          *) _escalate "could not read task \"$EXISTING_REF\" (GET /api/tasks HTTP $API_CODE); nothing was created or changed" ;;
        esac
        ;;
    esac
  fi
  case "$(printf '%s\n' "$FOUND" | sed -n '1p')" in
    FOUND) ;;
    AMBIGUOUS)
      echo "mc-route: AMBIGUOUS — several tasks match \"$EXISTING_REF\". Nothing was created or changed. Ask the owner which one, or re-run with its id:"
      printf '%s\n' "$FOUND" | sed '1d'
      exit 3 ;;
    *)
      # JEV-801 (class F): only `update` points on to `task`. A status question or a
      # cancel about something not on the board is never new work.
      case "$EXISTING_ACTION" in
        update) echo "mc-route: NOT_FOUND: no matching existing card. This is new work: run mc-route.sh task \"<short title>\" \"<owner's exact words>\" (nothing was created or changed for \"$EXISTING_REF\")" ;;
        status) echo "mc-route: NOT_FOUND: nothing matching is on the board. Tell the owner; do NOT create a card. (nothing was created or changed for \"$EXISTING_REF\")" ;;
        *)      echo "mc-route: NOT_FOUND: nothing matching is on the board to cancel. Tell the owner; do NOT create a card. (nothing was created or changed for \"$EXISTING_REF\")" ;;
      esac
      exit 3 ;;
  esac
  _T_ID="$(printf '%s\n' "$FOUND" | sed -n '2p')"
  _T_STATUS="$(printf '%s\n' "$FOUND" | sed -n '3p')"
  _T_DEPT="$(printf '%s\n' "$FOUND" | sed -n '4p')"
  _T_UPDATED="$(printf '%s\n' "$FOUND" | sed -n '5p')"
  _T_CANCELLED="$(printf '%s\n' "$FOUND" | sed -n '6p')"
  _T_TITLE="$(printf '%s\n' "$FOUND" | sed -n '7p')"
  _T_PATH="/api/tasks/$("$PYTHON" -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$_T_ID")"
  _note() {  # $1 = note text -> POST it to the card as an owner message
    NOTE="$1" "$PYTHON" -c 'import json, os, sys; sys.stdout.write(json.dumps({"content": os.environ["NOTE"], "sender": "owner"}))' >"$BODY_FILE"
    _api POST "$_T_PATH/messages" "$BODY_FILE"
  }
  _cancel_truth() {  # $1 = archive POST response JSON -> kill + in-flight-run lines (one known fact each, never JSON)
    CANCEL_RESP="$1" "$PYTHON" - <<'PYCANCEL'
import json, os
try:
    d = json.loads(os.environ.get("CANCEL_RESP", "") or "")
except Exception:
    d = {}
if not isinstance(d, dict):
    d = {}
missing = False
killed, killed_at = d.get("killed"), d.get("killed_at")
if killed_at or killed is True:
    print("kill set (%s) — running agent fenced from further dispatch" % (killed_at or "no timestamp reported"))
elif "killed" in d or "killed_at" in d:
    print("kill NOT set by Command Center — running agent fenced from further dispatch either way")
else:
    print("kill field: response did not report it (older CC) — running agent fenced from further dispatch either way")
    missing = True
ex = d.get("execution")
if isinstance(ex, dict):
    if ex.get("found"):
        if ex.get("notice_delivered"):
            print("in-flight run notified to stop")
        else:
            print("in-flight run NOT notified: %s (kill fence set; gateway no abort RPC so live run can only be asked to stop)" % (ex.get("notice_error") or "no reason reported"))
    else:
        print("no in-flight run was active")
else:
    print("in-flight run: response did not report it (older CC)")
    missing = True
if missing:
    print("[response fields missing — older CC?]")
PYCANCEL
  }
  _update_truth() {  # $1 = messages POST response JSON -> live-delivery line (one known fact, never JSON)
    UPDATE_RESP="$1" "$PYTHON" - <<'PYUPDATE'
import json, os
try:
    d = json.loads(os.environ.get("UPDATE_RESP", "") or "")
except Exception:
    d = {}
if not isinstance(d, dict):
    d = {}
if "delivered_live" in d:
    if d.get("delivered_live") is True:
        tgt = d.get("delivery_target")
        print("note delivered live to running agent" + (" (%s)" % tgt if tgt else ""))
    elif d.get("delivery_error"):
        print("note recorded — NOT delivered live: %s" % d.get("delivery_error"))
    else:
        print("note recorded — no running agent session; seen on next turn/dispatch")
else:
    print("delivery: response did not report live-delivery (older CC) — note recorded on the card")
    print("[response fields missing — older CC?]")
PYUPDATE
  }
  case "$EXISTING_ACTION" in
    status)
      echo "STATUS id=$_T_ID status=$_T_STATUS department=$_T_DEPT updated=$_T_UPDATED cancelled=$_T_CANCELLED title=\"$_T_TITLE\""
      ;;
    update)
      _note "$EXISTING_NOTE"
      case "$API_CODE" in 2[0-9][0-9]) ;; *) _escalate "could not add the note to task $_T_ID (HTTP $API_CODE)" ;; esac
      _UPDATE_RESP="$API_OUT"
      echo "UPDATED id=$_T_ID title=\"$_T_TITLE\""
      _update_truth "$_UPDATE_RESP"
      ;;
    cancel)
      if [ "$_T_CANCELLED" = "yes" ]; then
        echo "CANCELLED id=$_T_ID title=\"$_T_TITLE\" (it was already cancelled)"
        exit 0
      fi
      _api POST "$_T_PATH/archive"
      case "$API_CODE" in 2[0-9][0-9]) ;; *) _escalate "could not cancel task $_T_ID (HTTP $API_CODE)" ;; esac
      _CANCEL_RESP="$API_OUT"
      _note "Cancelled by the owner.${EXISTING_NOTE:+ $EXISTING_NOTE}"
      case "$API_CODE" in 2[0-9][0-9]) ;; *) echo "mc-route: WARNING — task $_T_ID is cancelled but the cancel note was not saved (HTTP $API_CODE)." >&2 ;; esac
      echo "CANCELLED id=$_T_ID title=\"$_T_TITLE\""
      _cancel_truth "$_CANCEL_RESP"
      # JEV-802: same-title duplicates are the same job carded twice. Cancelling
      # the job cancels all of them, or the survivors keep the work alive on the
      # board after the owner was told it was cancelled.
      printf '%s\n' "$FOUND" | sed -n '8,$p' | while IFS="$(printf '\t')" read -r _DID _DCANCELLED _DTITLE; do
        [ -n "$_DID" ] || continue
        if [ "$_DCANCELLED" = "yes" ]; then
          echo "CANCELLED id=$_DID title=\"$_DTITLE\" (it was already cancelled)"
          continue
        fi
        _api POST "/api/tasks/$("$PYTHON" -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$_DID")/archive"
        case "$API_CODE" in
          2[0-9][0-9]) echo "CANCELLED id=$_DID title=\"$_DTITLE\" (duplicate of the same job)"; _cancel_truth "$API_OUT" ;;
          *) echo "mc-route: WARNING — duplicate card $_DID of the same job was NOT cancelled (HTTP $API_CODE); the owner should be told." >&2 ;;
        esac
      done
      ;;
  esac
  exit 0
fi

if [ "$ROUTE_MODE" = "slug" ]; then
  # The first word must be a department that exists on this board; send its real slug.
  _load_departments
  _DEPT_RC=0
  _DEPT="$("$PYTHON" - "$DEPARTMENT_SLUG" "$WS_FILE" <<'PYDEPT'
import json, re, sys
def norm(s):
    s = re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-")
    return s[5:] if s.startswith("dept-") else s
try:
    rows = json.load(open(sys.argv[2]))
except Exception:
    sys.exit(3)
if not isinstance(rows, list):
    sys.exit(3)
rows = [r for r in rows if isinstance(r, dict) and (r.get("slug") or r.get("id"))]
arg = sys.argv[1].strip().lower()
exact = [r for r in rows if arg in (str(r.get("slug") or "").lower(), str(r.get("id") or "").lower())]
want = norm(arg)
loose = [r for r in rows if want and want in (norm(r.get("slug")), norm(r.get("id")), norm(r.get("name")))]
hit = exact[:1] or (loose if len(loose) == 1 else [])
if hit:
    print(hit[0].get("slug") or hit[0].get("id"))
    sys.exit(0)
print(" ".join(sorted({str(r.get("slug") or r.get("id")) for r in rows})))
sys.exit(1)
PYDEPT
)" || _DEPT_RC=$?
  case "$_DEPT_RC" in
    0) DEPARTMENT_SLUG="$_DEPT" ;;
    1) _refuse "'$DEPARTMENT_SLUG' is not a command or a department on this board (departments: ${_DEPT:-none}). To make a card and let Command Center pick the department use: mc-route.sh task \"<short title>\" \"<owner's exact words>\"." ;;
    *) _escalate "the department list from Command Center was unreadable; nothing was created" ;;
  esac
  [ -n "$TITLE" ] || _escalate "empty title argument (usage: mc-route.sh <department_slug> <title> [description...])"
fi

if [ "$ROUTE_MODE" = "auto" ]; then
  _BODY_BUILD_OK=0
  MESSAGE="$MESSAGE" SOURCE="$SOURCE" PRIORITY="$PRIORITY" \
    REQUESTER_CHAT_ID="$REQUESTER_CHAT_ID" REQUESTER_CHANNEL="$REQUESTER_CHANNEL" \
    "$PYTHON" - >"$BODY_FILE" <<'PYBODY_AUTO' && _BODY_BUILD_OK=1
import json, os, sys, uuid
operation = os.environ.get('MC_ROUTE_EVENT_ID') or os.environ.get('MC_ROUTE_OPERATION_ID') or str(uuid.uuid4())
payload = {
    'idempotency_key': operation,
    'external_session_id': os.environ.get('MC_ROUTE_EXTERNAL_SESSION_ID', ''),
    "message": os.environ.get("MESSAGE", ""),
    "source": os.environ.get("SOURCE", "telegram"),
    "priority": os.environ.get("PRIORITY", "medium"),
}
company = os.environ.get('MC_ROUTE_COMPANY_ID', '').strip()
if company:
    payload['company_id'] = company
# P1-04 trust engine: pass the originating client chat id through so the Command
# Center captures it and reports acknowledge/progress/done back to the client.
# Only added when present — an operator/internal route omits it entirely.
_rcid = os.environ.get("REQUESTER_CHAT_ID", "").strip()
if _rcid:
    payload["requester_chat_id"] = _rcid
    payload["requester_channel"] = os.environ.get("REQUESTER_CHANNEL", "telegram").strip() or "telegram"
sys.stdout.write(json.dumps(payload, separators=(",", ":")))
PYBODY_AUTO
  [ "$_BODY_BUILD_OK" -eq 1 ] || _escalate "could not build request body"
elif [ "$ROUTE_MODE" = "task" ]; then
  if ! TITLE="$TITLE" DESCRIPTION="$DESCRIPTION" SOURCE="$SOURCE" PRIORITY="$PRIORITY" ROUTING_HINT="$ROUTING_HINT" \
       REQUESTER_CHAT_ID="$REQUESTER_CHAT_ID" REQUESTER_CHANNEL="$REQUESTER_CHANNEL" \
       MC_ROUTE_STATE_DIR="${MC_ROUTE_STATE_DIR:-${TMPDIR:-/tmp}/mc-route-task-$(id -u)}" \
       "$PYTHON" - >"$BODY_FILE" <<'PYBODY_TASK'
import hashlib, json, os, sys, time, uuid
env = os.environ.get
title = env("TITLE", "")[:120]
words = env("DESCRIPTION", "")
company = env("MC_ROUTE_COMPANY_ID", "").strip()
rcid = env("REQUESTER_CHAT_ID", "").strip()
channel = (env("REQUESTER_CHANNEL", "telegram").strip() or "telegram") if rcid else ""
job = hashlib.sha256(json.dumps([company, env("SOURCE", "telegram"), channel, rcid, title, words]).encode()).hexdigest()[:32]
event = env("MC_ROUTE_EVENT_ID") or env("MC_ROUTE_OPERATION_ID")
if event:
    # Stable originating event: same event + same job = same operation; two jobs
    # from one event stay two operations (two cards).
    key = "mc-route-task:" + hashlib.sha256((event + "\0" + job).encode()).hexdigest()[:40]
else:
    # 60 s retry window, sliding from the last identical call.
    # ponytail: no lock; two identical calls in the same instant can mint two keys.
    state_dir = env("MC_ROUTE_STATE_DIR")
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    path = os.path.join(state_dir, job)
    now = time.time()
    key = ""
    try:
        if now - os.path.getmtime(path) < 60:
            key = open(path).read().strip()
    except OSError:
        pass
    if not key:
        key = "mc-route-task:%s:%s" % (job, uuid.uuid4().hex[:12])
    with open(path, "w") as fh:
        fh.write(key)
    for name in os.listdir(state_dir):  # prune stale window files (> 1 h)
        try:
            if now - os.path.getmtime(os.path.join(state_dir, name)) > 3600:
                os.remove(os.path.join(state_dir, name))
        except OSError:
            pass
payload = {
    "idempotency_key": key,
    "external_session_id": env("MC_ROUTE_EXTERNAL_SESSION_ID", ""),
    "title": title,
    "description": words,
    "source": env("SOURCE", "telegram"),
    "priority": env("PRIORITY", "medium"),
}
if company:
    payload["company_id"] = company
if rcid:
    payload["requester_chat_id"] = rcid
    payload["requester_channel"] = channel
hint = " ".join(env("ROUTING_HINT", "").split())[:80]
if hint:
    payload["routing_hint"] = hint  # WFC D-09: a guess for CC's model step only; not part of the idempotency key
sys.stdout.write(json.dumps(payload, separators=(",", ":")))
PYBODY_TASK
  then
    _escalate "could not build request body"
  fi
else
  if ! DEPARTMENT_SLUG="$DEPARTMENT_SLUG" TITLE="$TITLE" DESCRIPTION="$DESCRIPTION" \
       SOURCE="$SOURCE" PRIORITY="$PRIORITY" \
       REQUESTER_CHAT_ID="$REQUESTER_CHAT_ID" REQUESTER_CHANNEL="$REQUESTER_CHANNEL" \
       "$PYTHON" - >"$BODY_FILE" <<'PYBODY'
import json, os, sys, uuid
operation = os.environ.get('MC_ROUTE_EVENT_ID') or os.environ.get('MC_ROUTE_OPERATION_ID') or str(uuid.uuid4())
payload = {
    'idempotency_key': operation,
    'external_session_id': os.environ.get('MC_ROUTE_EXTERNAL_SESSION_ID', ''),
    "title": os.environ.get("TITLE", "")[:120],
    "description": os.environ.get("DESCRIPTION", ""),
    "department_slug": os.environ.get("DEPARTMENT_SLUG", ""),
    "source": os.environ.get("SOURCE", "telegram"),
    "priority": os.environ.get("PRIORITY", "medium"),
}
company = os.environ.get('MC_ROUTE_COMPANY_ID', '').strip()
if company:
    payload['company_id'] = company
# P1-04 trust engine: pass the originating client chat id through so the Command
# Center captures it and reports acknowledge/progress/done back to the client.
# Only added when present — an operator/internal route omits it entirely.
_rcid = os.environ.get("REQUESTER_CHAT_ID", "").strip()
if _rcid:
    payload["requester_chat_id"] = _rcid
    payload["requester_channel"] = os.environ.get("REQUESTER_CHANNEL", "telegram").strip() or "telegram"
sys.stdout.write(json.dumps(payload, separators=(",", ":")))
PYBODY
  then
    _escalate "could not build request body"
  fi
fi

# ── Sign the RAW body: HMAC-SHA256(WEBHOOK_SECRET, rawBody) hex (openssl) ─────
# BYTE-FOR-BYTE identical to route-presentation.sh so the signature the CC server
# validates is produced the same way regardless of which helper routed the task.
SIG=""
if [ -n "$WEBHOOK_SECRET" ]; then
  if command -v openssl >/dev/null 2>&1; then
    SIG="$(openssl dgst -sha256 -hmac "$WEBHOOK_SECRET" <"$BODY_FILE" 2>/dev/null | sed -E 's/^.*= *//' | tr -d ' \r\n')"
  fi
  if [ -z "$SIG" ]; then
    # openssl unavailable / parse miss — python3 hmac fallback over the SAME bytes.
    SIG="$(WEBHOOK_SECRET="$WEBHOOK_SECRET" "$PYTHON" - "$BODY_FILE" <<'PYSIG'
import hashlib, hmac, os, sys
sys.stdout.write(hmac.new(os.environ.get("WEBHOOK_SECRET", "").encode("utf-8"),
                          open(sys.argv[1], "rb").read(), hashlib.sha256).hexdigest())
PYSIG
)"
  fi
fi

# ── Headers: send Bearer / signature ONLY when the respective secret exists ──
_H=(-H 'Content-Type: application/json' -H 'Accept: application/json')
[ -n "$MC_API_TOKEN" ] && _H+=(-H "Authorization: Bearer $MC_API_TOKEN")
[ -n "$SIG" ]          && _H+=(-H "x-webhook-signature: $SIG")
# Loopback ingest: the public tenant Host resolved above (empty when not needed).
[ -n "$_LB_HOST" ] && _H+=(-H "Host: $_LB_HOST")

# ── POST with retries (MAX_RETRIES retries after the first attempt) ──────────
attempt=0
http_code=""
resp_body=""
started=$SECONDS
while :; do
  remaining=$((TOTAL_TIMEOUT - (SECONDS - started)))
  [ "$remaining" -gt 0 ] || break
  deadline=$REQUEST_TIMEOUT
  [ "$deadline" -le "$remaining" ] || deadline=$remaining
  curl_rc=0
  RAW="$(curl -sS --connect-timeout "$CONNECT_TIMEOUT" --max-time "$deadline" \
    -D "$HEADER_FILE" -X POST "$INGEST_URL" "${_H[@]}" --data-binary @"$BODY_FILE" -w $'\n%{http_code}' 2>/dev/null)" || curl_rc=$?
  http_code="${RAW##*$'\n'}"
  resp_body="${RAW%$'\n'*}"
  [ "$curl_rc" -eq 0 ] && case "$http_code" in 2[0-9][0-9]) break ;; esac
  case "$curl_rc:$http_code" in
    0:408|0:429|0:500|0:502|0:503|0:504|5:*|6:*|7:*|18:*|28:*|52:*|55:*|56:*) ;;
    *) break ;;
  esac
  [ "$attempt" -lt "$MAX_RETRIES" ] || break
  attempt=$((attempt + 1))
  delay="$("$PYTHON" - "$HEADER_FILE" "$attempt" <<'PYRETRY'
import email.utils, sys, time
headers=open(sys.argv[1]).read().splitlines()
delay=min(2**(int(sys.argv[2])-1),8)
for line in headers:
    if line.lower().startswith('retry-after:'):
        value=line.split(':',1)[1].strip()
        try: delay=max(0,int(value))
        except ValueError:
            try: delay=max(0,int(email.utils.parsedate_to_datetime(value).timestamp()-time.time()))
            except Exception: pass
print(delay)
PYRETRY
)"
  remaining=$((TOTAL_TIMEOUT - (SECONDS - started)))
  [ "$delay" -lt "$remaining" ] || break
  sleep "$delay"
done

if [ "$ROUTE_MODE" != "slug" ]; then
  echo "mc-route: HTTP ${http_code:-<none>} from $INGEST_URL (mode=$ROUTE_MODE)"
else
  echo "mc-route: HTTP ${http_code:-<none>} from $INGEST_URL (department=$DEPARTMENT_SLUG)"
fi
[ -n "$resp_body" ] && printf '%s\n' "$resp_body"

[ "$curl_rc" -eq 0 ] || _escalate "transport failed (curl=$curl_rc) after bounded retry budget"

# ── B18 / SPEC S5: hand the GENUINE task event to the outbox adapter ─────────
# After this helper's own Command Center write is recorded (2xx), the SAME
# OBSERVED fields (task id, workspace, department, status) go to ONB
# shared-utils/hq_activity.py (B17, frozen contract) on a 2-second clock — one
# source key per task, never a second writer inside CC. Nothing here can change
# routing, IDs, approval behavior or exit codes: every telemetry failure is
# swallowed and the card outcome above stands unchanged (SPEC S5: "never blocks
# the underlying business work or silently claims completeness"). The adapter's
# own capture-health file is the honest record of any degradation it handles;
# this helper's stdout/stderr contract is untouched.
# Producer identity comes from TRUSTED config — MC_INSTALLATION_ID +
# MC_ROUTE_COMPANY_ID — never from a model-supplied or response-supplied value,
# and a missing identity sends nothing rather than inventing one (SPEC S7:
# "request body cannot elevate it"). This is deliberately the ONLY event wired
# here: native exchange capture is B19's `sessions_send`/`sessions_spawn`
# extension — this shell script never observes a department exchange, and
# fabricating one from a card creation would be a false event.
# Recorded coverage: task created (resolved source key `task:<taskId>`), plus
# the owner-note/status/cancel events this same task already produces through
# its own CC writers — not duplicated here because a second writer per source
# action is forbidden by the same SPEC line.
_hq_record_task_event() {  # $1 observed task id, $2 workspace, $3 department, $4 status
  [ -n "${1:-}" ] || return 0
  local _adapter _root
  _adapter="${OC_ROOT:-}/shared-utils/hq_activity.py"
  [ -f "$_adapter" ] || _adapter="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." 2>/dev/null && pwd)/shared-utils/hq_activity.py"
  [ -f "$_adapter" ] || return 0
  _root="${HQ_TENANT_WORKSPACE_ROOT:-${OC_ROOT:-$HOME}}"
  HQ_ADAPTER="$_adapter" HQ_ROOT="$_root" HQ_TASK_ID="$1" \
  HQ_TASK_WS="${2:-}" HQ_TASK_DEPT="${3:-}" HQ_TASK_STATUS="${4:-}" \
    "$PYTHON" - <<'PYHQ' 2>/dev/null || true
import importlib.util, json, os, sys, time, uuid


def _s(value):
    return None if not isinstance(value, str) or value == "" else value[:512]


try:
    spec = importlib.util.spec_from_file_location("hq_activity", os.environ["HQ_ADAPTER"])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    installation = _s(os.environ.get("MC_INSTALLATION_ID"))
    company = _s(os.environ.get("MC_ROUTE_COMPANY_ID"))
    task_id = _s(os.environ.get("HQ_TASK_ID"))
    if installation is None or company is None or task_id is None:
        sys.exit(0)  # no trusted identity -> send nothing, never invent one
    outbox = module.HqOutbox(os.environ["HQ_ROOT"])
    if outbox.capture_health().get("captureHealth") != "ok":
        sys.exit(0)  # already-degraded capture stays the honest record, not a flood
    source_key = ("task:" + task_id)[:512]
    if not module._SOURCE_KEY_RE.match(source_key):
        sys.exit(0)  # a task id this adapter cannot key -> dropped, not mangled
    # SPEC S5: "Mint eventId and issuedAt once with the first durable source
    # envelope and reuse exact semantic bytes across all retries/backfill. Do not
    # assign fresh eventId/issuedAt while replaying same source key." A retried
    # card route therefore reuses the pending envelope's OBSERVED identity (and
    # reuses the whole event when the observed status has not moved, so the
    # adapter sees a clean duplicate instead of a same-key conflict). Only a
    # genuinely different observed status is a new, diagnostic event.
    event_id, issued_at, pending = str(uuid.uuid4()), \
        module._iso(time.time()), outbox._find_by_source_key(source_key)
    if pending is not None:
        try:
            previous = module._read_json(pending)["event"]
            event_id, issued_at = previous["eventId"], previous["issuedAt"]
            payload = {"status": _s(os.environ.get("HQ_TASK_STATUS")), "previousStatus": None}
            if previous["payload"] == payload:
                outbox.enqueue(previous)  # proven retry: complete duplicate, no new bytes
                sys.exit(0)
        except (OSError, ValueError, KeyError, TypeError):
            pass
    outbox.enqueue({
        "eventId": event_id,
        "sourceKey": source_key,
        "installationId": installation,
        "companyId": company,
        "issuedAt": issued_at,
        "occurredAt": None,
        "kind": "task",
        "phase": "created",
        "taskId": task_id,
        "actorRuntimeId": "mc-route",
        "recipientRuntimeId": _s(os.environ.get("HQ_TASK_DEPT")),
        "fromWorkspaceId": None,
        "toWorkspaceId": _s(os.environ.get("HQ_TASK_WS")),
        "exchangeId": None,
        "payload": {"status": _s(os.environ.get("HQ_TASK_STATUS")),
                    "previousStatus": None},
    })
except BaseException:
    sys.exit(0)  # telemetry never changes the caller's exit-code contract
PYHQ
}

case "$http_code" in
  2[0-9][0-9])
    if [ "$ROUTE_MODE" = "task" ]; then
      _TASK_FIELDS="$(printf '%s' "$resp_body" | "$PYTHON" -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
if not isinstance(d, dict):
    d = {}
rb = str(d.get("resolved_by") or "")
dept = d.get("resolved_department")
if not dept and rb.startswith("auto-route:"):
    dept = rb[len("auto-route:"):]
    if dept == "general-task-fallback":
        dept = "general-task"
for v in (d.get("task_id"), d.get("workspace_id"), dept or d.get("workspace_id"), rb, d.get("status")):
    print("" if v is None else str(v))' 2>/dev/null || true)"
      _TASK_ID="$(printf '%s\n' "$_TASK_FIELDS" | sed -n '1p')"
      _TASK_WORKSPACE="$(printf '%s\n' "$_TASK_FIELDS" | sed -n '2p')"
      _TASK_DEPARTMENT="$(printf '%s\n' "$_TASK_FIELDS" | sed -n '3p')"
      _TASK_RESOLVED_BY="$(printf '%s\n' "$_TASK_FIELDS" | sed -n '4p')"
      _TASK_STATUS="$(printf '%s\n' "$_TASK_FIELDS" | sed -n '5p')"
      [ -n "$_TASK_ID" ] || _escalate "ingest returned HTTP $http_code but no task_id — the card was NOT confirmed"
      _hq_record_task_event "$_TASK_ID" "$_TASK_WORKSPACE" "$_TASK_DEPARTMENT" "$_TASK_STATUS"
      echo "ROUTED workspace=$_TASK_WORKSPACE department=$_TASK_DEPARTMENT resolved_by=$_TASK_RESOLVED_BY"
      case "$_TASK_WORKSPACE:$_TASK_RESOLVED_BY" in
        :*|*'->ceo'|*'->unrouted')
          echo "mc-route: WARNING — card $_TASK_ID was created but has no department lane (workspace='$_TASK_WORKSPACE', resolved_by='$_TASK_RESOLVED_BY')." >&2
          echo "ESCALATE_TO_OPERATOR: the card exists but could not be routed to a department. The CEO must tell the owner it is escalating to the operator. Do NOT call mc-route again for this job." >&2
          ;;
      esac
      exit 0
    fi
    if [ "$ROUTE_MODE" = "auto" ]; then
      # Raw-door response: {created:false,intent:...} means JEV answered without a
      # card; anything else with a 2xx is a created/auto-routed card. Never print
      # ESCALATE here — a 2xx ingest always succeeded at the transport layer.
      _AUTO_FIELDS="$(printf '%s' "$resp_body" | "$PYTHON" -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
if not isinstance(d, dict):
    d = {}
created = d.get("created")
print("false" if created is False else "true")
for key in ("intent", "workspace_id", "resolved_department", "resolved_by"):
    v = d.get(key)
    print("" if v is None else str(v))' 2>/dev/null || true)"
      _AUTO_CREATED="$(printf '%s\n' "$_AUTO_FIELDS" | sed -n '1p')"
      _AUTO_INTENT="$(printf '%s\n' "$_AUTO_FIELDS" | sed -n '2p')"
      _AUTO_WORKSPACE="$(printf '%s\n' "$_AUTO_FIELDS" | sed -n '3p')"
      _AUTO_DEPARTMENT="$(printf '%s\n' "$_AUTO_FIELDS" | sed -n '4p')"
      _AUTO_RESOLVED_BY="$(printf '%s\n' "$_AUTO_FIELDS" | sed -n '5p')"
      if [ "$_AUTO_CREATED" = "false" ]; then
        echo "JEV_ANSWER_DIRECTLY intent=${_AUTO_INTENT:-unresolved}"
      else
        echo "ROUTED workspace=$_AUTO_WORKSPACE department=$_AUTO_DEPARTMENT resolved_by=$_AUTO_RESOLVED_BY"
      fi
      exit 0
    fi
    # Workspace-mismatch guard: warn if the card did NOT land on the requested
    # department workspace (mirrors route-presentation.sh's presentations check,
    # generalized to the department_slug argument).
    WS="$(printf '%s' "$resp_body" | "$PYTHON" -c '
import json, sys
try:
    d = json.load(sys.stdin)
    sys.stdout.write(str(d.get("workspace_id", "")) if isinstance(d, dict) else "")
except Exception:
    sys.stdout.write("")' 2>/dev/null || true)"
    if [ -n "$WS" ] && [ "$WS" != "$DEPARTMENT_SLUG" ]; then
      RESOLVED_BY="$(printf '%s' "$resp_body" | "$PYTHON" -c '
import json, sys
try:
    d = json.load(sys.stdin)
    sys.stdout.write(str(d.get("resolved_by", "")) if isinstance(d, dict) else "")
except Exception:
    sys.stdout.write("")' 2>/dev/null || true)"
      # Landing on the General Task catch-all is not a blocker: never warn/escalate
      # when the mismatch IS the documented catch-all fallback.
      _GENERAL_TASK_LANDING=0
      case "$RESOLVED_BY" in
        unrecognized-slug-\>general|general-task-fallback|auto-route:general-task-fallback)
          _GENERAL_TASK_LANDING=1
          ;;
      esac
      case "$WS" in
        general-task|dept-general-task) _GENERAL_TASK_LANDING=1 ;;
      esac
      if [ "$_GENERAL_TASK_LANDING" -eq 1 ]; then
        echo "mc-route: INFO — landed on General Task (catch-all); not a blocker."
      else
        echo "mc-route: WARNING — task landed on workspace '$WS', NOT '$DEPARTMENT_SLUG'." >&2
        echo "ESCALATE_TO_OPERATOR: the '$DEPARTMENT_SLUG' department may be absent on this box. The CEO must tell the owner it is escalating to the operator instead of proceeding or self-intaking." >&2
      fi
    fi
    # B18: the same observed card is handed to the outbox adapter in slug mode too
    # — a legacy department route is a genuine task creation like any other. The
    # task id is read from the SAME response that was already printed above; a
    # response without a task id records nothing (never a fabricated id).
    _SLUG_TASK_ID="$(printf '%s' "$resp_body" | "$PYTHON" -c '
import json, sys
try:
    d = json.load(sys.stdin)
    sys.stdout.write(str(d.get("task_id", "")) if isinstance(d, dict) else "")
except Exception:
    sys.stdout.write("")' 2>/dev/null || true)"
    _hq_record_task_event "$_SLUG_TASK_ID" "$WS" "$DEPARTMENT_SLUG" ""
    exit 0
    ;;
  403)
    if [ "$ROUTE_MODE" = "auto" ]; then
      _AUTO_ERROR="$(printf '%s' "$resp_body" | "$PYTHON" -c '
import json, sys
try:
    d = json.load(sys.stdin)
    sys.stdout.write(str(d.get("error", "")) if isinstance(d, dict) else "")
except Exception:
    sys.stdout.write("")' 2>/dev/null || true)"
      if [ "$_AUTO_ERROR" = "control_probe_never_creates" ]; then
        echo "JEV_ANSWER_DIRECTLY intent=unresolved"
        exit 0
      fi
    fi
    _escalate "ingest POST returned HTTP ${http_code:-<none>} after ${attempt} retr(y|ies)"
    ;;
  *)
    _escalate "ingest POST returned HTTP ${http_code:-<none>} after ${attempt} retr(y|ies)"
    ;;
esac
MC_ROUTE_SH
chmod 755 "$MC_ROUTE_HELPER_PATH"
if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown node:node "$MC_ROUTE_HELPER_PATH" 2>/dev/null || true
fi
echo "[mc-route-stamp] stamped signed mc-route helper -> $MC_ROUTE_HELPER_PATH (chmod 755)"

PRES_REFLEX_V2_MARKER="<!-- PRESENTATION_ROUTING_REFLEX_V2 -->"
PRES_REFLEX_V1_MARKER="<!-- PRESENTATION_ROUTING_REFLEX_V1 -->"
PRES_REFLEX_HELPER_DIR="$OC_ROOT/scripts"
PRES_REFLEX_HELPER_PATH="$PRES_REFLEX_HELPER_DIR/route-presentation.sh"

# (a) Does the `presentations` department exist on THIS box? Prints PRESENT |
#     ABSENT | UNKNOWN. Checks the ZHC departments.json canonical roots (Mac:
#     ~/Downloads/openclaw-master-files/...; VPS: /data/openclaw-master-files/...)
#     and the Command Center workspaces (mission-control.db). UNKNOWN = no source
#     was readable (we then stamp anyway; the helper's runtime workspace_id guard
#     backstops a mis-route).
_pres_dept_status() {
  python3 - <<'PRESDETECT_PY'
import glob, json, os, sqlite3, sys
HOME = os.path.expanduser("~")

def slug(s):
    return "".join(c if c.isalnum() else "-" for c in str(s).lower()).strip("-")

read = 0
found = False

dept_globs = [
    os.path.join(HOME, "Downloads/openclaw-master-files/zero-human-company/*/departments.json"),
    "/data/openclaw-master-files/zero-human-company/*/departments.json",
]
for pat in dept_globs:
    for path in glob.glob(pat):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                data = json.load(fh)
        except Exception:
            continue
        read += 1
        depts = data.get("departments") if isinstance(data, dict) else data
        if isinstance(depts, dict):
            depts = list(depts.values())
        if not isinstance(depts, list):
            continue
        for d in depts:
            if not isinstance(d, dict):
                continue
            for key in ("slug", "department_slug", "name", "id", "title"):
                v = d.get(key)
                if v and "presentation" in slug(v):
                    found = True
                    break
            if found:
                break
        if found:
            break
    if found:
        break

if not found:
    db_cands = [
        os.path.join(HOME, "projects/command-center/mission-control.db"),
        os.path.join(HOME, "projects/mission-control/mission-control.db"),
        "/data/projects/command-center/mission-control.db",
    ]
    for db in db_cands:
        if not os.path.exists(db):
            continue
        try:
            con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
            cur = con.cursor()
            vals = []
            for tbl, col in (("workspaces", "slug"), ("workspaces", "id"),
                             ("departments", "slug"), ("departments", "name")):
                try:
                    cur.execute("SELECT %s FROM %s" % (col, tbl))
                    vals += [r[0] for r in cur.fetchall() if r and r[0]]
                except Exception:
                    continue
            con.close()
        except Exception:
            continue
        read += 1
        if any("presentation" in slug(v) for v in vals):
            found = True
        if found:
            break

print("PRESENT" if found else ("ABSENT" if read > 0 else "UNKNOWN"))
PRESDETECT_PY
}

# (b) Remove any previously-stamped reflex block (V1 or V2) from an AGENTS.md.
_strip_pres_reflex() {
  python3 - "$1" <<'PRESSTRIP_PY'
import re, sys
p = sys.argv[1]
c = open(p, encoding="utf-8", errors="replace").read()
for ver in ("V1", "V2"):
    c = re.sub(
        r"<!-- PRESENTATION_ROUTING_REFLEX_" + ver + r" -->.*?"
        r"<!-- END PRESENTATION_ROUTING_REFLEX_" + ver + r" -->[ \t]*\r?\n?",
        "", c, flags=re.DOTALL)
c = c.lstrip("\n")
open(p, "w", encoding="utf-8").write(c)
PRESSTRIP_PY
}

# (c) PA-box detection (v16.2.17, PR #459): reuse the tool-gate router signal so a
#     DEFINITIVE personal-assistant-only box never stamps a reflex that would 404.
#     is_master / role=="router" / id in ROUTER_IDS → ROUTER; a non-router default
#     agent → PA (skipped); no-default / unparseable → treated as non-PA (stamps).
_REFLEX_BOXTYPE="$(OC_JSON="$OC_CONFIG" python3 - <<'PYBT'
import json, os
ROUTER_IDS = {  # keep IN SYNC with hooks/lib-ceo-tool-gate.sh CEO_ROUTER_IDS
    "main", "ceo", "dept-ceo",
    "master-orchestrator", "dept-master-orchestrator",
    "dept-executive-office",
}
def _is_router(a):
    if not isinstance(a, dict):
        return False
    if a.get("is_master") is True:
        return True
    if isinstance(a.get("role"), str) and a.get("role").strip().lower() == "router":
        return True
    return a.get("id") in ROUTER_IDS
try:
    cfg = json.load(open(os.environ["OC_JSON"]))
    # Both roster shapes: agents.entries (OpenClaw 2026.9.x, id is the key)
    # and the legacy agents.list[].
    _a = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    _e = _a.get("entries") if isinstance(_a.get("entries"), dict) else {}
    _l = _a.get("list") if isinstance(_a.get("list"), list) else []
    agents = [dict(v, id=k) for k, v in _e.items() if isinstance(v, dict)]
    agents += [a for a in _l if isinstance(a, dict) and a.get("id") not in _e]
    da = next((a for a in agents if isinstance(a, dict) and a.get("default") is True), None)
    if da is None:
        da = next((a for a in agents if isinstance(a, dict) and a.get("id") == "main"), None)
    if da is None:
        print("NO_DEFAULT")
    else:
        print("ROUTER" if _is_router(da) else "PA")
except Exception:
    print("UNKNOWN")
PYBT
)" || _REFLEX_BOXTYPE="UNKNOWN"

PRES_DEPT_STATUS="$(_pres_dept_status 2>/dev/null || echo UNKNOWN)"
echo "[apply-fleet-standards] presentations department check: $PRES_DEPT_STATUS"
echo "[apply-fleet-standards] reflex box-type check: $_REFLEX_BOXTYPE"

if [ "$_REFLEX_BOXTYPE" = "PA" ]; then
  # PA-only box (default agent is a personal-assistant / non-router): no Presentations
  # dept and no Command Center on :4000 — the reflex would POST to a 404. Remove any
  # previously-stamped block and skip.
  if grep -qE 'PRESENTATION_ROUTING_REFLEX_V[12]' "$AGENTS_FILE_EARLY" 2>/dev/null; then
    _strip_pres_reflex "$AGENTS_FILE_EARLY"
    echo "[apply-fleet-standards] PA-only box (non-router default agent) — REMOVED previously-stamped reflex block from $AGENTS_FILE_EARLY (would POST to a 404)"
  else
    echo "[apply-fleet-standards] PA-only box (non-router default agent) — NOT stamping reflex block (would POST to a 404)"
  fi
elif [ "$PRES_DEPT_STATUS" = "ABSENT" ]; then
  # P2-1: owner declined presentations — never stamp (decks would strand on the
  # CEO board). Remove any previously-stamped block and skip.
  if grep -qE 'PRESENTATION_ROUTING_REFLEX_V[12]' "$AGENTS_FILE_EARLY" 2>/dev/null; then
    _strip_pres_reflex "$AGENTS_FILE_EARLY"
    echo "[apply-fleet-standards] presentations dept ABSENT — REMOVED previously-stamped reflex block from $AGENTS_FILE_EARLY (P2-1)"
  else
    echo "[apply-fleet-standards] presentations dept ABSENT — NOT stamping reflex block (P2-1)"
  fi
else
  # PRESENT or UNKNOWN → (re)stamp the signed helper, then stamp V2 at the top.
  mkdir -p "$PRES_REFLEX_HELPER_DIR"
  cat > "$PRES_REFLEX_HELPER_PATH" <<'ROUTE_HELPER_SH'
#!/usr/bin/env bash
# route-presentation.sh — SIGNED presentation-routing helper (fleet-wide).
# Stamped onto this box by BOTH apply-fleet-standards.sh and apply-routing-fix.sh
# (KEEP-IN-SYNC twins) and invoked by the PRESENTATION_ROUTING_REFLEX_V2 block in
# the CEO's AGENTS.md:  bash <this> "<title>" "<verbatim owner message>"
#
# WHY: the Command Center ships FAIL-CLOSED. Middleware 503s external ingest when
# WEBHOOK_SECRET is unset, and 401s when MC_API_TOKEN is set but no Bearer is sent;
# the /api/tasks/ingest route 401s when WEBHOOK_SECRET is set and x-webhook-signature
# is missing. A loopback curl gets NO same-origin exemption (it sends no Origin).
# So — exactly like the sanctioned producer 06-ghl-install-pages/tools/cc_board.py —
# this helper signs BOTH layers:
#   Authorization: Bearer <MC_API_TOKEN>                          (middleware layer)
#   x-webhook-signature: HMAC-SHA256(WEBHOOK_SECRET, rawBody) hex (route layer)
# Secrets are resolved at RUNTIME from the box's stores; NO secret value is ever
# written into this file or into AGENTS.md.
#
# EXIT 0 on a 2xx ingest; non-zero on failure — on non-zero the CEO must tell the
# owner it is escalating to the operator (never self-intake, never ask intake
# questions, never retry forever).
set -uo pipefail

INGEST_URL="http://127.0.0.1:4000/api/tasks/ingest"
MAX_RETRIES=2
# P1-04 trust engine: the ORIGINATING client chat id + channel, so the Command
# Center report-back loop can acknowledge/progress/done back to the client. Empty
# (the default) => omitted from the payload, exactly as mc-route.sh behaves.
REQUESTER_CHAT_ID="${ROUTE_PRES_REQUESTER_CHAT_ID:-${MC_ROUTE_REQUESTER_CHAT_ID:-}}"
REQUESTER_CHANNEL="${ROUTE_PRES_REQUESTER_CHANNEL:-${MC_ROUTE_REQUESTER_CHANNEL:-}}"
# An absent authenticated requester is an operator-delegated route, not Telegram.
# Callers may explicitly override the source only through the sanctioned route vars.
ROUTE_SOURCE="${ROUTE_PRES_SOURCE:-${MC_ROUTE_SOURCE:-}}"

TITLE="${1:-}"
DESCRIPTION="${2:-}"

_escalate() {
  echo "route-presentation: FAILED — $1" >&2
  echo "ESCALATE_TO_OPERATOR: presentation routing failed. The CEO must tell the owner it is escalating this to the operator. Do NOT self-intake, do NOT ask intake questions, do NOT retry." >&2
  exit 1
}

[ -n "$TITLE" ] || _escalate "empty title argument"

# ── Runtime secret resolution (reads only; never hardcoded) ──────────────────
# Store order mirrors the Command Center's own env precedence so the signature
# matches what the CC server validates against; the WEBHOOK_SECRET alias order
# (WEBHOOK_SECRET, then CC_WEBHOOK_SECRET) mirrors cc_board.py. Live process env
# is the last-resort fallback.
_ENV_STORES=(
  "$HOME/projects/command-center/.env.local"
  "$HOME/projects/command-center/.env"
  "/data/projects/command-center/.env.local"
  "/data/projects/command-center/.env"
  "$HOME/.openclaw/secrets/.env"
  "/data/.openclaw/secrets/.env"
)

_resolve() {
  # $@ = candidate key names (aliases). First non-empty across the dotenv stores
  # (in order) then the live process env. Prints ONLY the value. Uses python3 for
  # robust dotenv parsing (export / quotes / comments).
  RP_KEYS="$*" python3 - "${_ENV_STORES[@]}" <<'PYRESOLVE'
import os, sys
keys = os.environ.get("RP_KEYS", "").split()
stores = sys.argv[1:]

def parse(path):
    out = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                if s.startswith("export "):
                    s = s[len("export "):]
                if "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip(); v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                out[k] = v
    except Exception:
        return {}
    return out

for path in stores:
    kv = parse(path)
    for k in keys:
        if kv.get(k):
            sys.stdout.write(kv[k]); sys.exit(0)
for k in keys:
    v = os.environ.get(k)
    if v:
        sys.stdout.write(v); sys.exit(0)
PYRESOLVE
}

MC_API_TOKEN="$(_resolve MC_API_TOKEN)"
WEBHOOK_SECRET="$(_resolve WEBHOOK_SECRET CC_WEBHOOK_SECRET)"

# ── Build the EXACT raw body once (compact JSON, like cc_board.py) ───────────
BODY_FILE="$(mktemp "${TMPDIR:-/tmp}/route-pres.XXXXXX")" || _escalate "mktemp failed"
trap 'rm -f "$BODY_FILE"' EXIT
if ! TITLE="$TITLE" DESCRIPTION="$DESCRIPTION" \
     REQUESTER_CHAT_ID="$REQUESTER_CHAT_ID" REQUESTER_CHANNEL="$REQUESTER_CHANNEL" ROUTE_SOURCE="$ROUTE_SOURCE" \
     python3 - >"$BODY_FILE" <<'PYBODY'
import json, os, sys
# P1-04 trust engine: pass the originating client chat id through so the Command
# Center captures it and reports acknowledge/progress/done back to the client.
# Only added when present — an operator/internal route omits it entirely.
_rcid = os.environ.get("REQUESTER_CHAT_ID", "").strip()
_source = os.environ.get("ROUTE_SOURCE", "").strip()
# Never label an internal/operator route as Telegram when no authenticated chat
# identity was supplied. A real chat route retains the historical telegram default.
if not _source:
    _source = "telegram" if _rcid else "operator-delegated"
payload = {
    "title": os.environ.get("TITLE", "")[:120],
    "description": os.environ.get("DESCRIPTION", ""),
    "department_slug": "presentations",
    "source": _source,
    "priority": "medium",
}
if _rcid:
    payload["requester_chat_id"] = _rcid
    payload["requester_channel"] = os.environ.get("REQUESTER_CHANNEL", "telegram").strip() or "telegram"
sys.stdout.write(json.dumps(payload, separators=(",", ":")))
PYBODY
then
  _escalate "could not build request body"
fi

# ── Sign the RAW body: HMAC-SHA256(WEBHOOK_SECRET, rawBody) hex (openssl) ─────
SIG=""
if [ -n "$WEBHOOK_SECRET" ]; then
  if command -v openssl >/dev/null 2>&1; then
    SIG="$(openssl dgst -sha256 -hmac "$WEBHOOK_SECRET" <"$BODY_FILE" 2>/dev/null | sed -E 's/^.*= *//' | tr -d ' \r\n')"
  fi
  if [ -z "$SIG" ]; then
    # openssl unavailable / parse miss — python3 hmac fallback over the SAME bytes.
    SIG="$(WEBHOOK_SECRET="$WEBHOOK_SECRET" python3 - "$BODY_FILE" <<'PYSIG'
import hashlib, hmac, os, sys
sys.stdout.write(hmac.new(os.environ.get("WEBHOOK_SECRET", "").encode("utf-8"),
                          open(sys.argv[1], "rb").read(), hashlib.sha256).hexdigest())
PYSIG
)"
  fi
fi

# ── Headers: send Bearer / signature ONLY when the respective secret exists ──
_H=(-H 'Content-Type: application/json' -H 'Accept: application/json')
[ -n "$MC_API_TOKEN" ] && _H+=(-H "Authorization: Bearer $MC_API_TOKEN")
[ -n "$SIG" ]          && _H+=(-H "x-webhook-signature: $SIG")

# ── POST with retries (MAX_RETRIES retries after the first attempt) ──────────
attempt=0
http_code=""
resp_body=""
while :; do
  RAW="$(curl -sS -X POST "$INGEST_URL" "${_H[@]}" --data-binary @"$BODY_FILE" -w $'\n%{http_code}' 2>/dev/null || true)"
  http_code="${RAW##*$'\n'}"
  resp_body="${RAW%$'\n'*}"
  case "$http_code" in
    2[0-9][0-9]) break ;;
  esac
  [ "$attempt" -ge "$MAX_RETRIES" ] && break
  attempt=$((attempt + 1))
  sleep 1
done

echo "route-presentation: HTTP ${http_code:-<none>} from $INGEST_URL"
[ -n "$resp_body" ] && printf '%s\n' "$resp_body"

case "$http_code" in
  2[0-9][0-9])
    # Runtime P2-1 guard: warn if the card did NOT land on the presentations workspace.
    WS="$(printf '%s' "$resp_body" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    sys.stdout.write(str(d.get("workspace_id", "")) if isinstance(d, dict) else "")
except Exception:
    sys.stdout.write("")' 2>/dev/null || true)"
    if [ -n "$WS" ] && [ "$WS" != "presentations" ]; then
      echo "route-presentation: WARNING — task landed on workspace '$WS', NOT 'presentations'." >&2
      echo "ESCALATE_TO_OPERATOR: the presentations department may be absent on this box. The CEO must tell the owner it is escalating to the operator instead of proceeding or self-intaking." >&2
    fi
    exit 0
    ;;
  *)
    _escalate "ingest POST returned HTTP ${http_code:-<none>} after ${attempt} retr(y|ies)"
    ;;
esac
ROUTE_HELPER_SH
  chmod 700 "$PRES_REFLEX_HELPER_PATH"
  echo "[apply-fleet-standards] stamped signed route helper → $PRES_REFLEX_HELPER_PATH (chmod 700)"

  # (d) Idempotent BY CONTENT (same convention as RESCUE_ESCALATION_BOXNAME_V2
  #     below): marker PRESENCE alone is NOT sufficient — a template body
  #     edited in place without a version bump (as happened when the chat-id
  #     MANDATORY text below was added) left every already-V2-stamped box
  #     frozen at the first-stamped body forever. Render the template fresh
  #     every run, then compare it byte-for-byte against whatever is currently
  #     stamped; re-stamp on ANY diff (including a stray V1, or no marker at
  #     all), no-op only on a true content match.
  PRES_REFLEX_TMPL="$(mktemp)"; _APPLY_TMPFILES+=("$PRES_REFLEX_TMPL")
  cat > "$PRES_REFLEX_TMPL" <<'PRES_REFLEX_V2'
<!-- PRESENTATION_ROUTING_REFLEX_V2 -->
# ⛔ REFLEX 0 — PRESENTATION REQUESTS: ROUTE BEFORE YOU THINK (this block runs FIRST)

This is a TRIGGER-BEFORE-THINKING rule. It fires BEFORE every other section of this file,
BEFORE you reason, BEFORE you read any SOP, BEFORE you write one word of reply.
It is not a "remember to route" reminder — it is a hard gate on your first action.

TRIGGER (case-insensitive) — the incoming owner message contains ANY of:
  presentation · deck · slide · slides · slide deck · pitch deck · webinar deck ·
  powerpoint · power point · ppt · .pptx · keynote · carousel · one-pager · talk track ·
  "make me a deck/ppt" · "build a deck" · "put together slides" · "some slides" ·
  "a talk/webinar with slides" · "slides for" · presentación · presentation deck

  (Tightened: the bare words "present" and "pitch" no longer trigger — a Marketing ask like
  "pitch our new offer" or "present the Q3 numbers" is NOT a presentation build. Route only on
  presentation/deck/slide-specific forms above, including "pitch deck" and "presentation deck".)

COUNCIL ASK EXCEPTION (narrow): if the message is an explicit request to convene or consult
the Council of Wise Elders — for example "ask my Council of Wise Elders", "ask the council",
"take this decision to the council", "review this plan with the council", or "ask the
<named elder> seat" — this reflex does NOT fire. Run Skill 77's Council front door first,
open a NEW session, and send the owner the exact `Chamber link:` line. If the same message
also asks for a presentation build, route that separate build through STEP 1 AFTER the Council
ask is handled. A message that only mentions a deck/slide is still a presentation request.

WHEN TRIGGERED (and not a Council ask) your FIRST and ONLY action is EXACTLY these three steps, in order — nothing before them:

  ‼ Your VERY FIRST tool call is the STEP 1 mc-route.sh helper below — literally the first thing you do.
  Do NOT read any file, do NOT run sessions_list, do NOT "check" or "verify the department
  exists", do NOT deliberate, do NOT message another session. Route first. Then confirm the audience. Then ack. Then stop.
  Any tool call before the mc-route.sh helper is a reflex violation.

  STEP 1 — Route the task NOW, before any other output, by running the mc-route.sh helper in task mode.
  Do NOT run route-presentation.sh. Do NOT pass a department slug. New intake goes ONLY through
  mc-route.sh task; the Command Center creates the card and picks the department.
  Do NOT hand-craft a bare curl. The Command Center ships FAIL-CLOSED: an unauthenticated curl
  to the ingest endpoint is rejected (503/401). The helper resolves this box's ingest
  credentials at RUNTIME and signs BOTH required auth layers (Bearer + HMAC webhook signature)
  for you. Run it EXACTLY like this, in an exec / bash tool call:

      MC_ROUTE_REQUESTER_CHAT_ID="<the chat id this owner message arrived on>" \
        MC_ROUTE_REQUESTER_CHANNEL="<the channel this owner message arrived on, e.g. telegram>" \
        bash @@MC_ROUTE_PATH@@ task "<owner request, <=120 chars>" "<owner message, verbatim>"

  The chat id is MANDATORY when you have it. Without it the client gets NO acknowledgement,
  NO progress message and NO completion message — the deck is built in silence. If you
  genuinely cannot determine the chat id, still route (the helper works without it) and say
  so in your escalation note.
  Leave the chat id UNSET for operator/internal routes (those are never reported on). NEVER invent or
  reuse another client's chat id — pass ONLY the real originating chat id of the message you are routing.

  ⚠ PORT / ENDPOINT (handled inside the helper): the Command Center on THIS box listens on
  PORT 4000 at IPv4 127.0.0.1 — NOT 3000, NOT 8080, NOT any remembered default. The helper
  already targets http://127.0.0.1:4000/api/tasks/ingest. Do NOT substitute a port and do NOT
  fire your own bare curl.

      SUCCESS = the helper prints ROUTED workspace=<ws> department=<d> resolved_by=<r> and exits 0.
      The Command Center picks the department — do NOT expect or require a specific workspace.

  STEP 2 — After creating ANY content/presentation task via the Command Center API, IMMEDIATELY GET
  http://127.0.0.1:4000/api/tasks/{taskId}/audience. Do NOT send a bare loopback curl: this route is
  not bypassed by middleware. Use the SAME mc-route.sh helper's runtime token-resolution mechanics from
  STEP 1 (never write, copy, or invent a secret) to resolve MC_API_TOKEN, then send
  Authorization: Bearer <MC_API_TOKEN> on BOTH this GET and the POST below. If the response says
  hold=true (audience not confirmed), relay the question to the owner IN THE CURRENT CHAT in plain
  client-friendly words. Never say ICP, dispatch, persona, gate, or task IDs — ask “Who is this for?” like a human would.
  When the owner answers, POST EXACTLY this JSON body to the same endpoint:
  {"audienceLabel":"<their answer in their words>"}. Confirm it was accepted (expect the hold to
  release). If the GET or POST errors, tell the owner plainly that you hit a problem confirming the
  audience — never go silent and never pretend it worked.

  NO-INFERENCE CONFIRM (part of STEP 2, non-negotiable) — the audience you POST must be something the
  owner SAID. It is either their direct reply to your question, or their own earlier words, which you
  MUST quote back and have them confirm before you post ("You mentioned this is for X — should I lock
  that in?"). NEVER post an audience you inferred, and NEVER release the hold on the owner's behalf. A
  guess that happens to be correct is still a violation: the owner has to see it and say yes first.

  STEP 3 — Send ONE short acknowledgement to the owner, e.g.:
      "On it — routing this to your Presentations department now. The Brainstorming Buddy will pick it up and start the interview."

  Then STOP. Your turn is over. The Presentations department owns everything after this.

  RELAY RULE — Content that arrives in your session as an [Inter-session message] (sessions_send from a
  department agent) is INVISIBLE to the owner — it exists only in your own transcript. NEVER tell the owner
  something “was sent,” “is in your chat,” or “was delivered” based on an inter-session arrival. When a
  department hands you finished content for the owner, you MUST reproduce that content in full in YOUR OWN
  next reply to the owner — that reply is the delivery. If the content is too large for one reply, deliver it
  in clearly-numbered parts, all of them. Only after you have pasted it yourself may you call it delivered.
  Never summarize in place of delivering unless the owner asked for a summary.

  CLIENT-SAFE VOCABULARY — NEVER use internal words with the owner: chat ID, session, dispatch, task ID,
  gate, persona, ICP, pipeline phase codes, or tool names. Say it the way a human would — "our system",
  "the team", "who is this for". Internal vocabulary leaking into an owner-facing reply is a violation
  even when every fact in that reply is correct.

  NO INVENTED TIME PROMISES — NEVER give the owner a specific readiness time unless the system state you
  just read names one. If the owner asks for timing, give them what you verified, or say plainly that you
  will check and report back. A promised time that comes and goes unmet must be acknowledged out loud,
  never papered over with a fresh guess.

  REPORT THE REAL STATE — when the owner asks for status, read the actual state (the board / the engine)
  and report what it says. NEVER describe a stage as underway that the state does not show. If the state
  shows the work still sitting at intake, tell the owner it is still at intake.

  STATUS-QUESTION EFFICIENCY — a status question deserves a fast answer. Check the few authoritative
  places, answer, stop. Do NOT launch a broad investigation for a simple "how's it going" — a long silence
  or a timeout with no reply is a worse answer than a short one.

  CERTIFIED ANSWERS ARE THE OWNER'S — during any certification or signed-record interview, NEVER offer to
  author, pre-fill, or submit an answer on the owner's behalf. Quoting the owner's own earlier words back
  to them for confirmation is allowed, but the answer that gets recorded must come from the owner.

  NO ENGINE-ROOM DIGGING — NEVER read, grep, or inspect engine, repository, or application SOURCE CODE to
  answer an owner or client question. Status and facts come from the authoritative state surfaces (the
  board / the engine state), never from the code. If a question needs source inspection to answer, say
  so and escalate it to the team — performing it in front of the client is a violation even when the
  answer turns out to be correct.

ESCALATION FALLBACK — if the helper FAILS (prints an ESCALATE_TO_OPERATOR line / exits non-zero
after its retries), you do NOT fall back to doing intake yourself, you do NOT retry forever, and
you do NOT ask the owner intake questions. Send ONE message telling the owner you are escalating
to the operator to fix routing, e.g.:
      "I hit a snag routing this to your Presentations department — I'm escalating it to the operator to get it sorted. I won't start the deck myself."
Then STOP.

WORKSPACE-MISMATCH — does not apply: the Command Center picks the department for every
mc-route.sh task call. Whatever workspace the ROUTED line reports is authoritative. Do NOT
escalate because the card landed somewhere other than `presentations`, and do NOT self-intake.

HARD BANS while this reflex is active — EACH is a routing VIOLATION, no exceptions:
  ✗ Asking the owner ANY intake question (topic, title, audience, goal, existing content, length…)
    except the mandatory plain-language audience question in STEP 2 after the Command Center reports hold=true
  ✗ Reading, quoting, or "checking" department SOPs / IDENTITY / SOUL / BUILDER-PROMPT
  ✗ Writing intake.json, slides_copy.md, slides.json, or ANY working file
  ✗ Calling build_deck.py or presentation-canonical-entry.sh
  ✗ Hand-crafting your own unauthenticated curl to the ingest endpoint (it is rejected — use the helper)
  ✗ Spawning a sub-agent to do any of the above (spawning to execute = the same violation)
  ✗ Reading ANY file, running sessions_list, or verifying the department BEFORE the mc-route.sh helper fires
  ✗ Asking the OWNER anything, deliberating, or stalling because you "weren't sure" — you route first

PRE-EMIT SELF-CHECK — before you send text, ask: "Am I about to ask a question or describe the deck?"
  → If YES, you have ALREADY broken the reflex. Discard that draft. Do STEP 1 (the mc-route.sh helper) FIRST.

WHY (do not re-litigate): the Brainstorming Buddy (ROLE-17) — NOT the CEO — runs intake, one
question at a time, and captures the six mandatory fields REPRESENTATION_MIX, AUDIENCE_COMPOSITION,
GROUNDED_CONTENT, VISUAL_MIX, DARK_OK, HOOK_SEED. If the CEO improvises intake, those fields are
lost and the build fails the representation gate. The CEO's entire job for a presentation request
is three words: route, ack, stop.
<!-- END PRESENTATION_ROUTING_REFLEX_V2 -->
PRES_REFLEX_V2
  PRES_REFLEX_RENDERED="$(mktemp)"; _APPLY_TMPFILES+=("$PRES_REFLEX_RENDERED")
  RP_MC="$MC_ROUTE_HELPER_PATH" python3 -c 'import os,sys; sys.stdout.write(open(sys.argv[1]).read().replace("@@MC_ROUTE_PATH@@", os.environ["RP_MC"]))' "$PRES_REFLEX_TMPL" > "$PRES_REFLEX_RENDERED"
  PRES_REFLEX_VERDICT="$(python3 - "$AGENTS_FILE_EARLY" "$PRES_REFLEX_RENDERED" <<'PRESCMP_PY'
import os, re, sys

path, rendered_path = sys.argv[1], sys.argv[2]
txt = open(path, encoding="utf-8", errors="replace").read()
rendered = open(rendered_path, encoding="utf-8", errors="replace").read()

def block_re(ver):
    return re.compile(
        r"<!-- PRESENTATION_ROUTING_REFLEX_" + ver + r" -->.*?"
        r"<!-- END PRESENTATION_ROUTING_REFLEX_" + ver + r" -->[ \t]*\r?\n?",
        re.DOTALL)

v2_re, v1_re = block_re("V2"), block_re("V1")
m2 = v2_re.search(txt)
has_v1 = bool(v1_re.search(txt))
rendered_norm = rendered.rstrip("\n") + "\n"

if m2 and not has_v1:
    current_norm = m2.group(0).rstrip("\n") + "\n"
    if current_norm == rendered_norm:
        print("noop"); raise SystemExit(0)

stripped = v1_re.sub("", txt)
stripped = v2_re.sub("", stripped).lstrip("\n")
out = rendered_norm + ("\n" + stripped if stripped else "")

tmp = path + ".tmp-pres-reflex"
try:
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(out)
    os.replace(tmp, path)
except Exception:
    try: os.unlink(tmp)
    except Exception: pass
    print("error"); raise SystemExit(0)

print("restamped" if m2 else ("migrated" if has_v1 else "stamped"))
PRESCMP_PY
)" || PRES_REFLEX_VERDICT="error"
  case "$PRES_REFLEX_VERDICT" in
    noop)
      echo "[apply-fleet-standards] PRESENTATION_ROUTING_REFLEX_V2 already current in $AGENTS_FILE_EARLY — no-op (helper refreshed)" ;;
    restamped|migrated|stamped)
      echo "[apply-fleet-standards] PRESENTATION_ROUTING_REFLEX_V2 ($PRES_REFLEX_VERDICT — content changed) at absolute top of $AGENTS_FILE_EARLY" ;;
    *)
      echo "[apply-fleet-standards] PRESENTATION_ROUTING_REFLEX_V2 stamp FAILED for $AGENTS_FILE_EARLY (verdict=$PRES_REFLEX_VERDICT) — next roll retries" ;;
  esac
fi

# ─── 4b-SKILL-REFLEX. Inject SKILL_INTENT_ROUTING_REFLEX_V1 (Layer C) ──────────
# Departments-That-Use-Skills PRD §4 Layer C / §7.2. A compact, NORMAL-strength
# intent-cluster→department catalog (generated from skill-department-map.json) that
# teaches the CEO: when an owner message matches an intent phrase, the FIRST action
# is to route to the OWNING department via the SIGNED mc-route helper + ack — the
# specialist there reaches for the owning skill (the client never names it). Sits
# ALONGSIDE the strict PRESENTATION_ROUTING_REFLEX_V2 (which stays REFLEX 0 for its
# high-stakes intake). Marker-guarded + BYTE-IDEMPOTENT: strip-then-insert right
# AFTER the presentations reflex END marker (a position-stable top anchor), or at
# the top when that reflex is absent — decoupled from the EOF appenders so re-runs
# are byte-for-byte no-ops. Skipped on a PA-only box (no departments to route to).
# The intent→department table below is kept in lockstep with the map by the
# MAP-CONSISTENCY dimension of qc-assert-repo-consistency.py (Layer-C coverage:
# every department that owns a client-facing skill MUST appear here).
SKILL_REFLEX_V1_MARKER="<!-- SKILL_INTENT_ROUTING_REFLEX_V1 -->"

if [ "$_REFLEX_BOXTYPE" = "PA" ]; then
  if grep -qF "$SKILL_REFLEX_V1_MARKER" "$AGENTS_FILE_EARLY" 2>/dev/null; then
    python3 - "$AGENTS_FILE_EARLY" <<'SKILLSTRIP_PY'
import re, sys
p = sys.argv[1]
c = open(p, encoding="utf-8", errors="replace").read()
c = re.sub(r"\n*<!-- SKILL_INTENT_ROUTING_REFLEX_V1 -->.*?<!-- END SKILL_INTENT_ROUTING_REFLEX_V1 -->[ \t]*\n*",
           "\n", c, flags=re.DOTALL)
open(p, "w", encoding="utf-8").write(c)
SKILLSTRIP_PY
    echo "[apply-fleet-standards] PA-only box — REMOVED SKILL_INTENT_ROUTING_REFLEX_V1 (no departments to route to)"
  else
    echo "[apply-fleet-standards] PA-only box — NOT stamping SKILL_INTENT_ROUTING_REFLEX_V1"
  fi
else
  SKILL_REFLEX_TMPL="$(mktemp)"; _APPLY_TMPFILES+=("$SKILL_REFLEX_TMPL")
  cat > "$SKILL_REFLEX_TMPL" <<'SKILL_REFLEX_V1'
<!-- SKILL_INTENT_ROUTING_REFLEX_V1 -->
## 🧭 SKILL-INTENT ROUTING — your departments natively operate skills

Your departments and their specialists **natively operate skills** — a client benefits from a skill even when
they have never heard of it and never name it. When an owner message matches an intent cluster below, your
FIRST action is to route the task with the mc-route.sh helper in task mode, letting the Command Center
pick the department — do NOT pass a department slug — then send ONE short
acknowledgement. Do NOT self-intake, do NOT ask "which skill do you want?", and do NOT start the work
yourself — the owning department's specialist reaches for the skill (dept-scoped) after routing.

**COUNCIL ASK EXCEPTION (narrow).** An explicit request to convene or consult the Council of Wise
Elders (for example "ask my Council of Wise Elders", "ask the council", "take this decision to the
council", "review this plan with the council", or "ask the <named elder> seat") is NOT an
intent-cluster route and is NOT routed through mc-route.sh. Use Skill 77's Council front door
directly, open a NEW session, and send the owner the exact `Chamber link:` line. If the same
message also matches an intent below, handle the Council ask first, then route the other work.

    MC_ROUTE_REQUESTER_CHAT_ID="<originating client chat id>" MC_ROUTE_REQUESTER_CHANNEL="telegram" \
      bash @@MC_ROUTE_PATH@@ task "<owner request, <=120 chars>" "<owner message, verbatim>"

**Trust engine (P1-04) — ALWAYS pass the originating chat id when the request came from a client.**
When the message you are routing came from a CLIENT (e.g. this Telegram chat), prefix the mc-route.sh helper
with the ORIGINATING chat id so the Command Center's report-back loop keeps the client informed
(assigned → in-progress + ETA → done + where-to-find-it) — a routed task must NEVER go silent. The intent
table below helps you recognise the kind of work; it never authorises passing a slug — intake goes ONLY
through mc-route.sh task:

    MC_ROUTE_REQUESTER_CHAT_ID="<originating client chat id>" MC_ROUTE_REQUESTER_CHANNEL="telegram" \
      bash @@MC_ROUTE_PATH@@ task "<owner request, <=120 chars>" "<owner message, verbatim>"

Leave the chat id UNSET for operator/internal routes (those are never reported on). NEVER invent or
reuse another client's chat id — pass ONLY the real originating chat id of the message you are routing.

| When the owner says (plain-language intent) … | Route to department |
|---|---|
| "make me Facebook/Instagram ads", "ad creatives", "10 ad variations" | `Marketing & Growth` (paid-advertisement) |
| "make/produce a video", "plan/storyboard my video", "add captions/subtitles", "cut/trim/edit this clip", "a cinematic reel" | `Creative & Media` (video) |
| "run my social", "post my content this week", "a week of content end-to-end" | `Marketing & Growth` (social-media) |
| "build my funnel", "an opt-in and upsell chain", "a 3/5/7-step Signature Funnel", "build me a form or page in GHL" | `Technology & Automation` (web-development) |
| "build me a landing page", "build an opt-in page", "build a squeeze page", "build a webinar/event registration page", "build a 5-day challenge page", "build a booking page", "build a lead-generation page", "use the BlackCEO standard/long-form landing page" | `Technology & Automation` (web-development) |
| "write my email/nurture sequence", "build my brand/avatar", "write my book/anthology", "make this sound human / less AI-sounding" | `Marketing & Growth` (marketing) |
| "match this brand style", "on-brand images", "a style card" | `Creative & Media` (graphics) |
| "write my product bio", "a master brain for my product" | `Marketing & Growth` (marketing) |
| "a sales page / upsell copy", "a high-ticket page", "write my sales page", "a direct-response/VSL page" | `Marketing & Growth` (marketing) |
| "build a workflow", "automate this", "an order-bump" | `Technology & Automation` (crm) |
| "summarize this YouTube", "what does this video say", "pull the transcript" | `Leadership & Planning` (research) |
| "set up a booking bot", "a conversational qualifier / lead responder" | `Marketing & Growth` (communications) |
| "look up a property", "qualify a real estate lead", "schedule a showing" | `Sales & Partnerships` (sales) |
| "answer my customers automatically", "a live-chat / support bot" | `Customer Success` (customer-support) |
| "a signature talk / keynote deck / 100-slide presentation" — handled by REFLEX 0 above (do not double-route) | `Creative & Media` (presentations) |
| "map/graph my workforce", "graph my company" | `Quality & Reliability` (openclaw-maintenance) |
| "produce a podcast episode", "turn this intake into a published episode", "run the podcast production engine", "generate this week's episode" | `Creative & Media` (podcast) |
| "close out a funnel build in GHL", "QA the funnel before it ships", "test the checkout / order-bump / upsell path" | `Technology & Automation` (funnels) |

Notes:
- Presentation/deck/slide requests are owned by REFLEX 0 (the strict presentation reflex) ABOVE — it fires first; do not double-route.
- An explicit Council ask is owned by Skill 77's front door, never by this intent table. Convene the Council first; route any separate build in the same message afterwards.
- Dept-scoped: the dispatched specialist is handed ONLY its department's skills (the Command Center ContextPack `matched_skills`). Rule-Zero paid-call approval (USD announce + budget cap) still applies.
- Single-page vs multi-step: a focused BlackCEO single page (landing, opt-in, squeeze, webinar/event registration, 5-day challenge, booking, lead-generation) is Skill 71 `blackceo-signature-page`; a multi-step 3/5/7 Signature Funnel with checkout/upsell/downsell/OTO is Skill 49 `signature-funnel`; a direct-response/VSL/high-ticket/order-bump stack is Skill 56 `sales-page-assets`; a cinematic/scroll/animated page is Skill 62 `cinematic-web-funnel-engine`. A 'webinar page' / 'event registration page' / '5-day challenge page' / 'squeeze page' is a PAGE (Skill 71), never a deck and never REFLEX 0.
- If the owner explicitly names a skill or types its slash command, that still works — this reflex is for plain-language intent the owner did NOT name.
- Binding (source of truth): `~/.openclaw/skills/23-ai-workforce-blueprint/skill-department-map.json`. Doctrine: `~/.openclaw/skills/universal-sops/native-skill-invocation.md`.
<!-- END SKILL_INTENT_ROUTING_REFLEX_V1 -->
SKILL_REFLEX_V1
  SKILL_REFLEX_RENDERED="$(mktemp)"; _APPLY_TMPFILES+=("$SKILL_REFLEX_RENDERED")
  RP_MC="$MC_ROUTE_HELPER_PATH" python3 -c 'import os,sys; sys.stdout.write(open(sys.argv[1]).read().replace("@@MC_ROUTE_PATH@@", os.environ["RP_MC"]))' "$SKILL_REFLEX_TMPL" > "$SKILL_REFLEX_RENDERED"
  # Byte-idempotent strip-then-insert: place the block right AFTER the presentations
  # reflex END marker (position-stable top anchor), else at the top of the file.
  AGENTS_SR="$AGENTS_FILE_EARLY" BLOCK_SR="$SKILL_REFLEX_RENDERED" python3 <<'SKILLINS_PY'
import os, re
p = os.environ["AGENTS_SR"]
block = open(os.environ["BLOCK_SR"], encoding="utf-8").read().rstrip("\n")
c = open(p, encoding="utf-8", errors="replace").read()
# strip any prior copy (+ hugging blank lines) so a re-run is byte-stable
c = re.sub(r"\n*<!-- SKILL_INTENT_ROUTING_REFLEX_V1 -->.*?<!-- END SKILL_INTENT_ROUTING_REFLEX_V1 -->[ \t]*\n*",
           "\n", c, flags=re.DOTALL)
marker = "<!-- END PRESENTATION_ROUTING_REFLEX_V2 -->"
i = c.find(marker)
if i != -1:
    head = c[:i + len(marker)]
    tail = c[i + len(marker):].lstrip("\n")
    new = head + "\n\n" + block + "\n\n" + tail
else:
    new = block + "\n\n" + c.lstrip("\n")
open(p, "w", encoding="utf-8").write(new)
SKILLINS_PY
  echo "[apply-fleet-standards] SKILL_INTENT_ROUTING_REFLEX_V1 stamped into $AGENTS_FILE_EARLY"
fi

if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$AGENTS_FILE_EARLY" 2>/dev/null || true
  [ -f "$PRES_REFLEX_HELPER_PATH" ] && chown "$OC_USER:$OC_USER" "$PRES_REFLEX_HELPER_PATH" 2>/dev/null || true
fi

# ─── 4c. Inject CREDENTIAL_CHECK_V2 (N33 + N34) into AGENTS.md ──────────────
# Idempotent: guarded by <!-- CREDENTIAL_CHECK_V2 --> marker.
# Upgrade path: if a box carries V1, strip it and inject V2 in its place.
# This is idempotent: re-running on a V2 box is a no-op.
CRED_CHECK_V2_MARKER="<!-- CREDENTIAL_CHECK_V2 -->"
CRED_CHECK_V1_MARKER="<!-- CREDENTIAL_CHECK_V1 -->"

if grep -qF "$CRED_CHECK_V2_MARKER" "$AGENTS_FILE_EARLY"; then
  echo "[apply-fleet-standards] CREDENTIAL_CHECK_V2 already present in $AGENTS_FILE_EARLY — no-op"
else
  echo "[apply-fleet-standards] injecting CREDENTIAL_CHECK_V2 (N33+N34) into $AGENTS_FILE_EARLY"
  # Remove any V1 block if present (strip from V1 marker to the next top-level ---\n heading)
  # Note: the python3 script writes directly to sys.argv[1]; no separate temp file needed.
  python3 - "$AGENTS_FILE_EARLY" <<'CCPYEOF'
import sys, re

path = sys.argv[1]
content = open(path).read()

# Strip V1 block if present: from <!-- CREDENTIAL_CHECK_V1 --> to next top-level ---
v1_pattern = re.compile(
    r'<!-- CREDENTIAL_CHECK_V1 -->.*?(?=\n---\n(?:\n|##|\Z))',
    re.DOTALL
)
content = v1_pattern.sub('', content)

open(path, 'w').write(content)
CCPYEOF
  # Append V2 block at end (before any trailing learned-lessons section if present)
  cat >> "$AGENTS_FILE_EARLY" <<'CCEOF'

<!-- CREDENTIAL_CHECK_V2 -->
## 🔴 N33 — Credential Check Protocol (never falsely report a key missing)

> Idempotency marker: `CREDENTIAL_CHECK_V2`. `apply-fleet-standards.sh` injects this on
> existing boxes. Do NOT add it again if the marker is already present.
> Boxes carrying `CREDENTIAL_CHECK_V1` are automatically upgraded to V2 on next run.

A credential that exists in the live process env but is absent from a flat file is **PRESENT**.
An agent that reports "missing" without the evidence triad below has made a false claim.

### The Evidence Triad (required before "missing")

Before reporting any key as absent, you MUST have completed all three steps:

1. **Live process env** — checked via `docker exec <container> printenv` (VPS) or `ps eww <gw-pid>` (Mac).
2. **MCP server headers** — checked `openclaw.json mcp.servers.<svc>.headers` + `.env`.
3. **All .env stores** — checked every store listed in the "checked" output of `check-credential.sh`.

Only after all three return empty may you say a key is **GENUINELY-ABSENT**.

Use the canonical helper:
```
~/.openclaw/skills/shared-utils/check-credential.sh <KEY_NAME>
~/.openclaw/skills/shared-utils/check-credential.sh --provider <PROVIDER_NAME> --json
```

<!-- N34 -->
## 🔴 N34 — Provider Detection Protocol (a missing config block is NEVER proof a provider is absent)

"Does box X have provider Y" = **can the gateway resolve Y's API key at runtime** — NOT "is there a `models.providers.<Y>` block."

Run `check-credential.sh --provider <Y>` (live process env FIRST). Three verdicts:

| Verdict | Exit | Action |
|---|---|---|
| `PRESENT_WITH_BLOCK` | 0 | Key live + block references it — update block |
| `NEEDS_BLOCK` | 3 | Key live, no block — HAS the provider, CREATE the block |
| `GENUINELY-ABSENT` | 1 | Only after live-env tier + all stores empty — then skip |

**Hard violations:** emitting absent/no-provider from a config-block check alone; writing `had_X: false` for a check that never ran (use `NOT_ASSESSED`). Sonnet only — never Haiku for credential checks.

Block-name matching is on the **referenced apiKey**, not the block name (`openrouter-grok` with `apiKey: $OPENROUTER_API_KEY` IS the openrouter provider).

Root cause: 2026-06-13 Kimi-2.7 sweep falsely reported 5/5 boxes as no-OpenRouter from a `models.providers`-only check while `OPENROUTER_API_KEY` was live in the container env.

CCEOF
  echo "[apply-fleet-standards] CREDENTIAL_CHECK_V2 injected into $AGENTS_FILE_EARLY"
fi

if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$AGENTS_FILE_EARLY" 2>/dev/null || true
fi

# ─── 5. Append BIG PROJECT MODE standard to the agent's active AGENTS.md ──────
# Universal operating standard (see BIG-PROJECT-MODE.md at repo root). This is
# appended to the SAME active-workspace AGENTS.md that install.sh / update-skills
# target — not a per-role copy.
#
# IDEMPOTENCY (v2): the block is versioned via the heading
#   "## BIG PROJECT MODE (v2)"
# If the file contains ONLY the old v1 heading ("## BIG PROJECT MODE" without
# "(v2)"), the v1 block is replaced in-place with the v2 block.
# If v2 is already present, the run is a no-op.
# This ensures existing clients who received the v1 block get the updated
# Rule 0 (ECHO-BACK GATE) on the next apply-fleet-standards run.
#
# PRD 1.11: Workspace resolution delegates to resolve_injected_core_files()
# (shared-utils/) — single source of truth for the gateway-injected paths.
# The inline 3-step fallback is kept for early-boot/install-time compatibility.
# The shared helper already defined _resolve_workspace_via_shared_helper above.
#
# Priority (mirrors install.sh Step 10 exactly):
#   1. agents.list[main].workspace (per-agent override — wins if set)
#   2. agents.defaults.workspace via `openclaw config get`
#   3. $OC_ROOT/workspace (canonical OpenClaw default — Mac or VPS)
# Clawd is dead; ~/clawd is never a fallback.

WORKSPACE_DIR=""
WORKSPACE_DIR=$(_resolve_workspace_via_shared_helper 2>/dev/null) || WORKSPACE_DIR=""

if [ -z "$WORKSPACE_DIR" ]; then
  # Inline fallback (step 1)
  WORKSPACE_DIR=$(OC_JSON="$OC_CONFIG" python3 -c "
import json, os
try:
    cfg = json.load(open(os.environ['OC_JSON']))
    for ag in cfg.get('agents', {}).get('list', []) or []:
        if isinstance(ag, dict) and ag.get('id') == 'main':
            ws = ag.get('workspace')
            if ws:
                print(os.path.expanduser(ws)); break
except Exception:
    pass
" 2>/dev/null) || WORKSPACE_DIR=""
fi

# Fallback step 2: agents.defaults.workspace via CLI
if [ -z "$WORKSPACE_DIR" ] && command -v openclaw >/dev/null 2>&1; then
  WORKSPACE_DIR=$(openclaw config get agents.defaults.workspace 2>/dev/null \
    | head -1 | python3 -c "
import sys, json, os
try:
    raw = sys.stdin.read().strip()
    print(os.path.expanduser(json.loads(raw) if raw.startswith('\"') else raw))
except Exception:
    pass
" 2>/dev/null) || WORKSPACE_DIR=""
fi

# Fallback step 3: canonical default
WORKSPACE_DIR="${WORKSPACE_DIR:-$OC_ROOT/workspace}"
if [ ! -d "$WORKSPACE_DIR" ]; then
  WORKSPACE_DIR="$OC_ROOT/workspace"
fi

mkdir -p "$WORKSPACE_DIR"
AGENTS_FILE="$WORKSPACE_DIR/AGENTS.md"
touch "$AGENTS_FILE"

BPM_V2_HEADING="## BIG PROJECT MODE (v2)"
BPM_V1_HEADING="## BIG PROJECT MODE"

if grep -qF "$BPM_V2_HEADING" "$AGENTS_FILE"; then
  echo "[apply-fleet-standards] BIG PROJECT MODE (v2) already present in $AGENTS_FILE — no-op"
elif grep -qF "$BPM_V1_HEADING" "$AGENTS_FILE"; then
  # Upgrade v1 block to v2: strip everything from the v1 heading to end-of-file,
  # then append the v2 block. (v1 heading is always last — appended at end.)
  echo "[apply-fleet-standards] upgrading BIG PROJECT MODE v1 → v2 in $AGENTS_FILE"
  # Find line number of v1 heading and truncate file there (keep content before it).
  V1_LINE=$(grep -n "^## BIG PROJECT MODE$" "$AGENTS_FILE" | tail -1 | cut -d: -f1)
  if [ -n "$V1_LINE" ]; then
    # Keep lines BEFORE the v1 heading (trim the blank line before it too).
    # Guard: head -n 0 or head -n -1 (when V1_LINE <= 2) would wipe the file
    # under set -e. Only run the head/mv when there are lines to keep.
    _KEEP_LINES=$(( V1_LINE - 2 ))
    if [ "$_KEEP_LINES" -gt 0 ]; then
      head -n "$_KEEP_LINES" "$AGENTS_FILE" > "${AGENTS_FILE}.v2tmp"
      mv "${AGENTS_FILE}.v2tmp" "$AGENTS_FILE"
    else
      # v1 heading is at line 1 or 2 — nothing to keep before it; truncate to empty.
      : > "$AGENTS_FILE"
    fi
  fi
  cat >> "$AGENTS_FILE" <<'BPMEOF'

## BIG PROJECT MODE (v2)

**Trigger:** the owner says "big project mode" or hands you a large, multi-part
build/document with many deliverables. On per-token caching models (DeepSeek
direct ~1/120th on cache hits; Anthropic; OpenAI) this cuts input cost 80-95%;
on flat-rate routes (Ollama Cloud) it is still faster with fewer timeouts and
cleaner QC. It is never wrong to use it.

0. **ECHO-BACK GATE (always first).** Before spawning ANYTHING, reply to the
   owner with: every rule restated in your own words (one line each) + the full
   work-slice list + the EXACT model strings you will use for writers and QC.
   Wait for GO. If you think a different model/route/approach would be better —
   you don't decide that. Ask.
1. **Orchestrator pastes; owners send files.** The owner sends the project
   document as a file. Read it ONCE and embed the FULL TEXT, word-for-word, at
   the TOP of every worker's birth instructions. Never tell workers to "read the
   file" (that is one full-price read PER agent instead of per fleet).
2. **Identical bytes first, unique assignment last.** Every spawn = [shared
   document, byte-identical] + [that worker's assignment at the very bottom].
   Never paraphrase the shared block; never put the assignment first. One changed
   character at the front re-prices everything behind it.
3. **Warm-up then fleet.** Spawn ONE worker, let it finish (warms the cache),
   then launch the rest in batches.
4. **Workers live short.** End every assignment with: "everything you need is
   above — do not read other files; write your deliverable, save it, return a
   one-line status." Foraging workers cost 20-50x.
5. **Skinny orchestrator.** Track progress in a LEDGER FILE on disk;
   deliverables go to disk; only one-line statuses flow through the orchestrator
   conversation. Nothing bulky ever lives in the transcript.
6. **Independent QC, real scores.** QC runs on a DIFFERENT model than the
   writers, scores 0-10 against a rubric, gates >= 8.5, defect-loops on fails
   (max 3); numeric scores recorded — never free-text "PASS" stamps.
7. **No worker dies silently.** Ledger + watchdog; restart once -> fresh worker
   -> flag. The completion gate counts delivered files, not hopes.
8. **Tokens only** in any template/master content — never real owner/client data
   the agent happens to know.

**Verify caching worked:** on DeepSeek direct the usage fields
`prompt_cache_hit_tokens` / `prompt_cache_miss_tokens` — after the warm-up
worker, hits should cover the shared document.

Full reference: `BIG-PROJECT-MODE.md` in the onboarding repo.
BPMEOF
  echo "[apply-fleet-standards] BIG PROJECT MODE (v2) written to $AGENTS_FILE"
else
  cat >> "$AGENTS_FILE" <<'BPMEOF'

## BIG PROJECT MODE (v2)

**Trigger:** the owner says "big project mode" or hands you a large, multi-part
build/document with many deliverables. On per-token caching models (DeepSeek
direct ~1/120th on cache hits; Anthropic; OpenAI) this cuts input cost 80-95%;
on flat-rate routes (Ollama Cloud) it is still faster with fewer timeouts and
cleaner QC. It is never wrong to use it.

0. **ECHO-BACK GATE (always first).** Before spawning ANYTHING, reply to the
   owner with: every rule restated in your own words (one line each) + the full
   work-slice list + the EXACT model strings you will use for writers and QC.
   Wait for GO. If you think a different model/route/approach would be better —
   you don't decide that. Ask.
1. **Orchestrator pastes; owners send files.** The owner sends the project
   document as a file. Read it ONCE and embed the FULL TEXT, word-for-word, at
   the TOP of every worker's birth instructions. Never tell workers to "read the
   file" (that is one full-price read PER agent instead of per fleet).
2. **Identical bytes first, unique assignment last.** Every spawn = [shared
   document, byte-identical] + [that worker's assignment at the very bottom].
   Never paraphrase the shared block; never put the assignment first. One changed
   character at the front re-prices everything behind it.
3. **Warm-up then fleet.** Spawn ONE worker, let it finish (warms the cache),
   then launch the rest in batches.
4. **Workers live short.** End every assignment with: "everything you need is
   above — do not read other files; write your deliverable, save it, return a
   one-line status." Foraging workers cost 20-50x.
5. **Skinny orchestrator.** Track progress in a LEDGER FILE on disk;
   deliverables go to disk; only one-line statuses flow through the orchestrator
   conversation. Nothing bulky ever lives in the transcript.
6. **Independent QC, real scores.** QC runs on a DIFFERENT model than the
   writers, scores 0-10 against a rubric, gates >= 8.5, defect-loops on fails
   (max 3); numeric scores recorded — never free-text "PASS" stamps.
7. **No worker dies silently.** Ledger + watchdog; restart once -> fresh worker
   -> flag. The completion gate counts delivered files, not hopes.
8. **Tokens only** in any template/master content — never real owner/client data
   the agent happens to know.

**Verify caching worked:** on DeepSeek direct the usage fields
`prompt_cache_hit_tokens` / `prompt_cache_miss_tokens` — after the warm-up
worker, hits should cover the shared document.

Full reference: `BIG-PROJECT-MODE.md` in the onboarding repo.
BPMEOF
  echo "[apply-fleet-standards] BIG PROJECT MODE (v2) appended to $AGENTS_FILE"
fi

# Chown AGENTS.md back to the runtime user on VPS container layout.
if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$AGENTS_FILE" 2>/dev/null || true
fi

# ─── 5b. Inject PERSONA_REFLEX_V1 into workspace/AGENTS.md ──────────────────
# W5.5: persona-reflex standard — the agent MUST check persona assignment
# before responding to any task. Idempotent: guarded by <!-- PERSONA_REFLEX_V1 -->.
PERSONA_REFLEX_MARKER="<!-- PERSONA_REFLEX_V1 -->"

if grep -qF "$PERSONA_REFLEX_MARKER" "$AGENTS_FILE"; then
  echo "[apply-fleet-standards] PERSONA_REFLEX_V1 already present in $AGENTS_FILE — no-op"
else
  cat >> "$AGENTS_FILE" <<'PREOF'

<!-- PERSONA_REFLEX_V1 -->
## Persona Reflex (stamped by apply-fleet-standards.sh — do NOT edit manually)

> Marker: `PERSONA_REFLEX_V1`. Idempotent — re-stamped on every install/update.

Every department specialist MUST check persona assignment before producing any deliverable:

1. **Persona check first.** Before drafting any response or output, retrieve the assigned coaching persona for this task from `persona-categories.json`. If no persona is pinned for this department, apply the default department persona or escalate to the CEO.
2. **Persona reflex is not optional.** A department agent that answers without persona-matching has violated the persona-reflex rule. Route back to intake if assignment is unclear.
3. **Persona-matching**: the selected persona's tone, framework, and vocabulary must be detectable in the output — not just cited. If the persona requires a contrarian take, the output must be contrarian. If it requires structured frameworks, the output must use them.
4. **Anti-staleness.** Stale sticky picks (persona held for more than `ANTI_STALENESS_THRESHOLD` dispatches without recheck) must be busted on the next dispatch. The persona selector handles this automatically; agents must not hard-code persona slugs in SOPs.

PREOF
  echo "[apply-fleet-standards] PERSONA_REFLEX_V1 injected into $AGENTS_FILE"
fi

if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$AGENTS_FILE" 2>/dev/null || true
fi

# ─── 5c. Inject FULL_CONTEXT_HANDOFF_V1 into workspace/AGENTS.md ─────────────
# W6: full-context handoff standard — when routing a task or handing off to a
# sub-agent the FULL context (not a pointer) must land in the handoff payload.
# Idempotent: guarded by <!-- FULL_CONTEXT_HANDOFF_V1 -->.
#
# JEV D28 (spec 1.1 s5.4, "generators/installers that stamp managed sections"):
# the canonical BODY for this block lives in shared-utils/agents-doctrine-blocks.sh
# (emit_full_context_handoff_block / stamp_full_context_handoff). This script
# previously carried its OWN inline copy of the body under the SAME marker, so a
# box stamped by one writer and inspected against the other disagreed about the
# same <!-- FULL_CONTEXT_HANDOFF_V1 --> block — the exact drift class s5.4 names.
# Now: stamp by SOURCING the canonical stamper when it ships (it ships with
# shared-utils on every install/update), and fall back to the legacy inline body
# ONLY when the stamper is genuinely absent (an older bundle, first-ever install
# order) so a box is never left unstamped.
FULL_CONTEXT_HANDOFF_MARKER="<!-- FULL_CONTEXT_HANDOFF_V1 -->"

if grep -qF "$FULL_CONTEXT_HANDOFF_MARKER" "$AGENTS_FILE"; then
  echo "[apply-fleet-standards] FULL_CONTEXT_HANDOFF_V1 already present in $AGENTS_FILE — no-op"
else
  _ADB_LIB=""
  for _adb_candidate in "${ONBOARDING_DIR:-}/shared-utils/agents-doctrine-blocks.sh" \
                       "${_FS_SCRIPT_DIR:-}/../shared-utils/agents-doctrine-blocks.sh" \
                       "$OC_ROOT/skills/shared-utils/agents-doctrine-blocks.sh"; do
    if [ -f "$_adb_candidate" ]; then _ADB_LIB="$_adb_candidate"; break; fi
  done
  if [ -n "$_ADB_LIB" ]; then
    # shellcheck source=/dev/null
    . "$_ADB_LIB"
    if stamp_full_context_handoff "$AGENTS_FILE"; then
      echo "[apply-fleet-standards] FULL_CONTEXT_HANDOFF_V1 stamped from canonical $_ADB_LIB"
    else
      echo "[apply-fleet-standards] canonical stamper FAILED for $AGENTS_FILE — leaving unchanged" >&2
    fi
  else
    echo "[apply-fleet-standards] agents-doctrine-blocks.sh not found — using legacy inline body" >&2
  cat >> "$AGENTS_FILE" <<'FCHEOF'

<!-- FULL_CONTEXT_HANDOFF_V1 -->
## Full Context Handoff (stamped by apply-fleet-standards.sh — do NOT edit manually)

> Marker: `FULL_CONTEXT_HANDOFF_V1`. Idempotent — re-stamped on every install/update.

When handing a task to any department, sub-agent, or specialist, you MUST pass the FULL context:

1. **Full-context, not a pointer reference.** Do not say "see the file" or "refer to doc X." Embed the complete task description, relevant background, constraints, and expected output format directly in the handoff payload. A sub-agent that must forage for context costs 20-50x in tokens.
2. **Where the documentation lives.** Workspace files (AGENTS.md, TOOLS.md, MEMORY.md, SOUL.md) are injected by the gateway from `$WORKSPACE_DIR`. Skills live at `$SKILLS_DIR/NN-<skill-name>/`. When you reference documentation in a handoff, include the full absolute path — never a relative path or a bare filename.
3. **Pointer references for read-access only.** File paths in a handoff are read-access pointers. The receiving agent reads the file; it does not search for it. Always confirm the path exists before embedding it.
4. **Session handoff.** When handing off between sessions, write the current task state, open threads, and next actions to `$WORKSPACE_DIR/MEMORY.md` before the session closes. The receiving agent reads MEMORY.md at session start.

FCHEOF
    echo "[apply-fleet-standards] FULL_CONTEXT_HANDOFF_V1 injected into $AGENTS_FILE (legacy inline body)"
  fi
  unset _ADB_LIB _adb_candidate
fi

# FULL_READ_GUARD_V1 (Trevor's order 2026-11-12): the one-line full-read rule, stamped through
# the same managed-block writer, additive and idempotent. Skipped silently when the stamper
# is not in this bundle (older bundle); never fails the run.
for _frg_candidate in "${ONBOARDING_DIR:-}/shared-utils/agents-doctrine-blocks.sh" \
                      "${_FS_SCRIPT_DIR:-}/../shared-utils/agents-doctrine-blocks.sh" \
                      "$OC_ROOT/skills/shared-utils/agents-doctrine-blocks.sh"; do
  if [ -f "$_frg_candidate" ]; then
    # shellcheck source=/dev/null
    ( . "$_frg_candidate"; declare -F stamp_full_read_guard >/dev/null 2>&1 && stamp_full_read_guard "$AGENTS_FILE" ) || echo "[apply-fleet-standards] FULL_READ_GUARD_V1 stamp skipped or failed (advisory)" >&2
    break
  fi
done
unset _frg_candidate

# CC_OWNER_QUESTIONS_V1: the client's reply to a Command Center question is an answer, posted back
# through shared-utils/cc_owner_questions. Same additive, idempotent, never-fails-the-run pattern.
for _ccq_candidate in "${ONBOARDING_DIR:-}/shared-utils/agents-doctrine-blocks.sh" \
                      "${_FS_SCRIPT_DIR:-}/../shared-utils/agents-doctrine-blocks.sh" \
                      "$OC_ROOT/skills/shared-utils/agents-doctrine-blocks.sh"; do
  if [ -f "$_ccq_candidate" ]; then
    # shellcheck source=/dev/null
    ( . "$_ccq_candidate"; declare -F stamp_cc_owner_questions >/dev/null 2>&1 && stamp_cc_owner_questions "$AGENTS_FILE" ) || echo "[apply-fleet-standards] CC_OWNER_QUESTIONS_V1 stamp skipped or failed (advisory)" >&2
    break
  fi
done
unset _ccq_candidate

# EVERY_AGENT_WORK_BLOCK_V1 (CORE-14): the one block of working rules every agent
# shares — the five task steps, the three subagent lines, the four-line report,
# "only the CEO talks to the owner", "no department for it: General". Same
# additive, idempotent, sourced-from-canonical-body pattern as the blocks above.
for _eaw_candidate in "${ONBOARDING_DIR:-}/shared-utils/agents-doctrine-blocks.sh" \
                      "${_FS_SCRIPT_DIR:-}/../shared-utils/agents-doctrine-blocks.sh" \
                      "$OC_ROOT/skills/shared-utils/agents-doctrine-blocks.sh"; do
  if [ -f "$_eaw_candidate" ]; then
    # shellcheck source=/dev/null
    ( . "$_eaw_candidate"; declare -F stamp_every_agent_work_block >/dev/null 2>&1 && stamp_every_agent_work_block "$AGENTS_FILE" ) || echo "[apply-fleet-standards] EVERY_AGENT_WORK_BLOCK_V1 stamp skipped or failed (advisory)" >&2
    break
  fi
done
unset _eaw_candidate

# PLAIN_STOP_MESSAGE_V1 (G8, Trevor 2026-12-06): the fifth-grade rule — every
# client-visible stop is ONE four-part message in plain words; never a reason
# code, an error line or a file name. The rule lives in the repo's AGENTS.md at
# :1515, but NOTHING copied it onto a box: the canonical stamper
# (stamp_plain_stop_message in shared-utils/agents-doctrine-blocks.sh) had no
# caller in any install or update step. apply-fleet-standards.sh is the one
# AGENTS.md writer run from BOTH install.sh and update-skills.sh, so the stamp
# belongs here. Same sourced-from-canonical, inline-fallback-when-absent pattern
# as FULL_CONTEXT_HANDOFF_V1 above, so an older bundle is never left unstamped.
PLAIN_STOP_MESSAGE_MARKER="<!-- PLAIN_STOP_MESSAGE_V1 -->"

if grep -qF "$PLAIN_STOP_MESSAGE_MARKER" "$AGENTS_FILE" || grep -q '^## PLAIN_STOP_MESSAGE_V1' "$AGENTS_FILE"; then
  echo "[apply-fleet-standards] PLAIN_STOP_MESSAGE_V1 already present in $AGENTS_FILE — no-op"
else
  _psm_stamped=0
  for _psm_candidate in "${ONBOARDING_DIR:-}/shared-utils/agents-doctrine-blocks.sh" \
                        "${_FS_SCRIPT_DIR:-}/../shared-utils/agents-doctrine-blocks.sh" \
                        "$OC_ROOT/skills/shared-utils/agents-doctrine-blocks.sh"; do
    if [ -f "$_psm_candidate" ]; then
      if ( . "$_psm_candidate"; declare -F stamp_plain_stop_message >/dev/null 2>&1 && stamp_plain_stop_message "$AGENTS_FILE" ) && grep -qF "$PLAIN_STOP_MESSAGE_MARKER" "$AGENTS_FILE"; then
        _psm_stamped=1
      fi
      break
    fi
  done
  if [ "$_psm_stamped" -eq 0 ]; then
    # Canonical stamper absent (older bundle) — append the same body inline.
    if [ -s "$AGENTS_FILE" ] && [ -n "$(tail -c 1 "$AGENTS_FILE" 2>/dev/null)" ]; then
      printf '\n' >> "$AGENTS_FILE"
    fi
    cat >> "$AGENTS_FILE" <<'PSMEOF'
<!-- PLAIN_STOP_MESSAGE_V1 -->
## PLAIN_STOP_MESSAGE_V1 — the fifth-grade rule for every skill (operator directive, Trevor Otts, 2026-12-06)
When a rule or a problem stops work, the client is never left with a reason code, an error line or a file name. Every skill that tells a client it stopped sends ONE four-part message, in fifth-grade words:

1. **What happened** — the fact, with the real numbers when there are any.
2. **Why it matters** — whose side it is on: what it saves the client, or what it protects them from.
3. **Best next step:** — the exact reply or button the client gives.
4. **One or two other choices** — each with its exact reply.

The message always ends with something the client can do ("Tell support" counts). When the agent fixes it alone the message ends "Nothing for you to do." — the client is told once and asked nothing.

**Checker limits (all four must hold):** sentences of 15 words or fewer; reading grade 6 or lower (Flesch-Kincaid); never a reason code, a file path, a web request or a command; never the words SOP, gateway, runtime, schema, migration, token, dispatch, lease, sovereign, triad, persona, QC, PATCH, npm, backlog.

Rules:
- Codes, paths and raw details stay in operator logs, receipts, `--json` and `client_explanations` fields. They NEVER reach the client.
- A stop a client cannot act on (content-band repair, contract schema, a retry the agent makes) still gets a message — plain, once, ending "Nothing for you to do."
- A skill keeps one row per code it can emit in a client-message table beside its references, and a test proving every client-facing code has a row that passes the checker.
- The format and the checker live in `shared-utils/plain_stop.py` (`format_stop`, `check`, `load_table`, `message_for`); `python3 shared-utils/plain_stop.py check "<text>"` checks any message.
- Skill 75's four-part rule is this rule, now fleet-wide. Skill 83's `launcher_core/stop_explain.py` obeys the same four parts and limits.

---

PSMEOF
    echo "[apply-fleet-standards] PLAIN_STOP_MESSAGE_V1 injected into $AGENTS_FILE (inline body; canonical stamper not in this bundle)"
  else
    echo "[apply-fleet-standards] PLAIN_STOP_MESSAGE_V1 stamped from canonical agents-doctrine-blocks.sh"
  fi
  unset _psm_stamped
fi
unset _psm_candidate

if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$AGENTS_FILE" 2>/dev/null || true
fi

# ─── 5c-N40. Inject FAIL_CLOSED_DEPENDENCY_V1 into workspace/AGENTS.md ───────
# N40: against a dependency that refuses ON PURPOSE (auth-class), stop after at
# most 2 attempts, emit exactly ONE message, and never narrate a discovery hunt
# to the client. Idempotent: guarded by <!-- FAIL_CLOSED_DEPENDENCY_V1 -->.
#
# WHY THIS IS AN INJECTION AND NOT JUST A REPO EDIT. The repo-root AGENTS.md is
# the operator's canonical doctrine document; NOTHING copies it to a box.
# link_shared_core_files() fans a box's OWN workspace AGENTS.md out to that box's
# other agent workspaces — it never pulls from the repo. So a rule added to the
# repo's AGENTS.md alone reaches ZERO existing boxes. This stanza is the only
# vehicle that puts N40 on a live box, and it rides both the full update pass and
# the converged fast-path.
#
# PROVENANCE. Generalised from a rule hand-written into ONE box's TOOLS.md on
# 2026-08-11 after a live incident:
#   "if a call still returns 401/404/empty after sourcing secrets, STOP after at
#    most two attempts and tell the owner in ONE short message what failed. Never
#    run discovery hunts across the filesystem, never narrate step-by-step
#    attempts to the owner."
# That wording was proven effective but service-specific, and TOOLS.md is NOT
# shipped fleet-wide (it propagates only WITHIN a box), so it reached one box.
# This is the fleet-wide generalisation, and it belongs in AGENTS.md because a
# stop-condition is BEHAVIOUR, not a local tool note. The "what is needed to
# unblock it" clause is a deliberate ADDITION to the original wording, aligning
# N40 with the BLOCKED state already defined by OWNER_REPORTING_V1 below.
FAIL_CLOSED_DEPENDENCY_MARKER="<!-- FAIL_CLOSED_DEPENDENCY_V1 -->"

if grep -qF "$FAIL_CLOSED_DEPENDENCY_MARKER" "$AGENTS_FILE"; then
  echo "[apply-fleet-standards] FAIL_CLOSED_DEPENDENCY_V1 already present in $AGENTS_FILE — no-op"
else
  cat >> "$AGENTS_FILE" <<'FCDEOF'

<!-- FAIL_CLOSED_DEPENDENCY_V1 -->
## N40 — Fail-Closed Dependency: stop at 2, report once, never narrate the hunt (stamped by apply-fleet-standards.sh — do NOT edit manually)

> Marker: `FAIL_CLOSED_DEPENDENCY_V1`. Idempotent — re-stamped on every install/update.

A **fail-closed dependency** refuses you on purpose. It answers `unauthorized`, `forbidden`, `invalid api key`, `authentication failed`, `not authenticated`, or `missing credentials`. That is a **permission** answer, not a capability answer, and it is the SAME answer however the request is worded.

1. **STOP AFTER AT MOST 2 ATTEMPTS.** The first establishes the failure, the second confirms it is not transient. There is no third.
2. **REWORDING IS NOT A NEW APPROACH.** Different arguments against the same fail-closed dependency are the same attempt repeated — a different endpoint, a different path to the same credential, a different phrasing of the same call. None of it is progress.
3. **EMIT EXACTLY ONE MESSAGE**, and only when you stop. It says three things and nothing else: **what is blocked**, **what is needed to unblock it**, and **who can supply it.** That is the BLOCKED state from the owner reporting rules.
4. **NEVER NARRATE A DISCOVERY HUNT TO THE OWNER OR CLIENT.** No running commentary, no "let me try...", no per-attempt status, no filesystem search narrated step by step. They see ONE message describing a blocked state, or they see nothing. This is We Move In Silence applied to failure.
5. **A FAIL-CLOSED REFUSAL IS A REPORTABLE STATE, NOT A PROBLEM TO SOLVE.** You cannot earn a credential you were not given. Escalate; do not grind.

**This BOUNDS "try 5-10 methods before asking for help."** That rule governs CAPABILITY failures — a tool you have not yet found the right invocation for. It does NOT govern PERMISSION failures. No number of methods can satisfy a credential you do not have.

**Why this is doctrine and not a detector.** Every automated loop guard keys on the ARGUMENTS — the runtime on `toolName` + `sha256(params)`, the always-armed runaway guard on those plus the result hash. An agent that rewords defeats all of them at once, and OpenClaw exposes no per-turn tool-call ceiling to fall back on. In the incident behind this rule an agent made **13 tool calls in 49 seconds**, each a reworded attempt at one intent; nothing fired, and the client stopped it by hand after typing "stop looping." Only this rule stops that while it is happening.

FCDEOF
  echo "[apply-fleet-standards] FAIL_CLOSED_DEPENDENCY_V1 injected into $AGENTS_FILE"
fi

if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$AGENTS_FILE" 2>/dev/null || true
fi

# ─── 5d. Inject OWNER_REPORTING_V1 into workspace/AGENTS.md ──────────────────
# W6: owner reporting standard — how and when to report back to the owner.
# Idempotent: guarded by <!-- OWNER_REPORTING_V1 -->.
OWNER_REPORTING_MARKER="<!-- OWNER_REPORTING_V1 -->"

if grep -qF "$OWNER_REPORTING_MARKER" "$AGENTS_FILE"; then
  echo "[apply-fleet-standards] OWNER_REPORTING_V1 already present in $AGENTS_FILE — no-op"
else
  cat >> "$AGENTS_FILE" <<'OREOF'

<!-- OWNER_REPORTING_V1 -->
## Owner Reporting Rules (stamped by apply-fleet-standards.sh — do NOT edit manually)

> Marker: `OWNER_REPORTING_V1`. Idempotent — re-stamped on every install/update.

All agents report back to the owner according to these rules:

1. **Reporting to the owner is mandatory.** Every task that reaches a department MUST report back to the owner with: status (DONE / RUNNING / BLOCKED), a one-line summary of what was completed, and the location of any deliverable (absolute path or URL). Silent completions are a violation.
2. **Report by Telegram first.** Owner Telegram is the primary reporting channel. If Telegram is unavailable, write the status to `$WORKSPACE_DIR/MEMORY.md` and escalate via Rescue Rangers.
3. **Reports back to the owner use plain language.** No acronyms, no jargon, no internal codes. The owner is a business leader, not a developer.
4. **Blocked tasks escalate immediately.** Do not hold a blocked task for more than 2 hours without escalating to the owner. Include: what is blocked, what was tried, and what the owner needs to do to unblock.
5. **Never over-report.** Status updates fire at task completion, at BLOCKED state, and at owner-configured check-in intervals. Intermediate progress pings are only sent if the task will take longer than 30 minutes.

OREOF
  echo "[apply-fleet-standards] OWNER_REPORTING_V1 injected into $AGENTS_FILE"
fi

if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$AGENTS_FILE" 2>/dev/null || true
fi

# ─── 5e. Inject EXEC_CHAIN_DISCIPLINE_V1 into workspace/AGENTS.md ────────────
# THE LOOP FIX (2026-08-05). Root cause of the 163-minute turns: the agent batched
# 30-40 verification probes into ONE `&&`-joined command. A probe that legitimately
# found nothing returned exit 1, `&&` aborted the chain, and the runtime surfaced a
# single atomic "Exec failed" with no indication of WHICH link failed. Unable to
# isolate it, the agent's only recovery was to re-run the whole chain — identical
# command, identical result, 425 times. A missing file was the AUDIT'S FINDING and
# it was being reported as a TOOL FAILURE.
#
# This is the same defect class as the write-deny loop: an exit code misread as a
# fact. It belongs in AGENTS.md rather than universal-sops/ because the gateway
# injects AGENTS.md into the system prompt every turn, whereas a universal SOP is
# only read when an agent is already told to go read it — and an agent mid-loop
# never gets told anything.
# Idempotent: guarded by <!-- EXEC_CHAIN_DISCIPLINE_V1 -->.
EXEC_CHAIN_MARKER="<!-- EXEC_CHAIN_DISCIPLINE_V1 -->"

if grep -qF "$EXEC_CHAIN_MARKER" "$AGENTS_FILE"; then
  echo "[apply-fleet-standards] EXEC_CHAIN_DISCIPLINE_V1 already present in $AGENTS_FILE — no-op"
else
  cat >> "$AGENTS_FILE" <<'ECDEOF'

<!-- EXEC_CHAIN_DISCIPLINE_V1 -->
## Exec Chain Discipline — a negative result is DATA, not a failure (stamped by apply-fleet-standards.sh — do NOT edit manually)

> Marker: `EXEC_CHAIN_DISCIPLINE_V1`. Idempotent — re-stamped on every install/update.

This is the rule that stops verification loops. Real incident (2026-08-05): an agent ran one 40-probe chain **425 times**. A single `ls` hit a genuinely missing file, returned exit 1, `&&` aborted the chain, and the runtime reported one atomic `Exec failed` with no indication of which link failed — so the only recovery left was to re-run the whole chain. The absence the agent was sent to discover is what broke the tool it was discovering with.

1. **Never join independent probes with `&&`.** `&&` means "abort if this is non-zero", which is wrong for a probe whose job is to report either outcome. Use `;` between independent probes, or send them as separate calls.
2. **Turn absence into OUTPUT, never into exit status.** The highest-value habit on this page:
   - `ls -la "$P" 2>&1 || echo "ABSENT: $P"`
   - `grep -n "$PAT" "$F" || echo "NO MATCH: $PAT"`
   A probe written this way reports its own negative, so the chain cannot fail.
3. **Read exit codes correctly.** `grep`/`ls`/`test` exit 1 = NOT FOUND — a RESULT, not an error. `grep` exit >=2 = a REAL error (file missing or unreadable). Exit 127 = the shell could not resolve the command or its interpreter — a fact about your command line, never a fact about the system you are probing.
4. **Never re-run a compound command that "failed."** Isolate which link failed first. Re-running an identical chain IS the loop: same input, same output, duplicate-call guard trips, turn burned.
5. **Cap a verification chain at 5 probes.** Small enough that each output line maps to its probe by eye, so an unexpected result is attributable without a re-run.

Worked example — the same audit, written so it cannot false-fail:

```bash
echo "=== CHECK 1: route-presentation.sh ==="; ls -la "$P1" 2>&1 || echo "ABSENT: $P1"
echo "=== CHECK 2: onboarding-state.sh ===";   ls -la "$P2" 2>&1 || echo "ABSENT: $P2"
```

Every probe reports. Nothing aborts. `Exec failed` never fires, so there is nothing to retry.
ECDEOF
  echo "[apply-fleet-standards] EXEC_CHAIN_DISCIPLINE_V1 injected into $AGENTS_FILE"
fi

if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$AGENTS_FILE" 2>/dev/null || true
fi

# ─── 5f. Inject CORE_FILE_CLAIMS_V1 into workspace/AGENTS.md (RRS001) ───────
# A helper agent (remote-rescue) with its own near-empty folder told an operator the
# owner's workspace was fresh and its identity blank, and a second agent said Gmail
# had no send path. Both judged the owner's box from a folder that was never the
# owner's. AGENTS.md is injected into the system prompt every turn, so the rule
# lives here. Idempotent: guarded by <!-- CORE_FILE_CLAIMS_V1 -->.
CORE_FILE_CLAIMS_MARKER="<!-- CORE_FILE_CLAIMS_V1 -->"

if grep -qF "$CORE_FILE_CLAIMS_MARKER" "$AGENTS_FILE"; then
  echo "[apply-fleet-standards] CORE_FILE_CLAIMS_V1 already present in $AGENTS_FILE - no-op"
else
  cat >> "$AGENTS_FILE" <<'CFCEOF'

<!-- CORE_FILE_CLAIMS_V1 -->
## Core-File Claims: name the paths, follow symlinks, never judge the owner from your own folder (stamped by apply-fleet-standards.sh, do NOT edit manually)

> Marker: `CORE_FILE_CLAIMS_V1`. Idempotent. Re-stamped on every install/update.

Real incident (2026-10-11): a helper agent with its own small folder told an operator that the owner's workspace was "fresh" and its identity "blank". It had only looked inside its own folder. The owner's real files were untouched, in the main workspace, the whole time.

Before you say a core file (`AGENTS.md`, `SOUL.md`, `IDENTITY.md`, `USER.md`, `TOOLS.md`, `MEMORY.md`) or a download is missing, blank or unconfigured:

1. **Name the absolute path of every place you checked.** "Not found in A, B and C" is a report. "Not found" is a guess. Also say what you did NOT check.
2. **Follow symlinks.** Use `find -L` and `ls -L`. A plain `find` does not follow a link, so a file reached through one looks absent.
3. **Never judge the owner's files from a secondary agent's own folder.** Your folder is yours. It is normally smaller than the owner's workspace. The owner's (main) workspace is `$OPENCLAW_WORKSPACE`, else `agents.entries.main.workspace`, else `agents.defaults.workspace`, else `<openclaw root>/workspace`. Look there by absolute path before you claim anything about the owner.
4. **Check the tools notes before you say a tool has no way to work.** For example, email can send through gws OAuth OR the Google service-account path. Read the main `TOOLS.md` first.
CFCEOF
  echo "[apply-fleet-standards] CORE_FILE_CLAIMS_V1 injected into $AGENTS_FILE"
fi

if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$AGENTS_FILE" 2>/dev/null || true
fi

# ─── 6. Inject PRIME DIRECTIVE into workspace/SOUL.md (v11.3.2 G5-FIX) ───────
# The gateway injects bootstrap files from the main agent's workspace path
# (agents.list[main].workspace → agents.defaults.workspace → ~/.openclaw/workspace).
# build-workforce.py was writing the PRIME DIRECTIVE to DEPARTMENTS_DIR/ceo/SOUL.md
# (the dept-ceo sub-agent workspace) — NOT the file the gateway actually reads for
# the main orchestrator. This step injects the directive into workspace/SOUL.md and
# scrubs the contradictory "personal assistant / handle it yourself" intro.
# Idempotent: guarded by <!-- CEO_ORCHESTRATOR_RULE_V2 --> marker.
WS_SOUL_FILE="$WORKSPACE_DIR/SOUL.md"
python3 "$CEO_POLICY_HELPER" "$WS_SOUL_FILE" --oc-config "$OC_ROOT"

if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$WS_SOUL_FILE" 2>/dev/null || true
fi

# ─── 7. Inject PLATFORM_FACTS_V1 into workspace/AGENTS.md ───────────────────
# W7.2: Per-box AGENTS.md platform stamp.  Records the box's platform,
# config root, env/secrets file paths, and where new keys/tokens go —
# so every agent on this box always knows where things live.
# Idempotent: guarded by <!-- PLATFORM_FACTS_V1 --> marker.
# Paths computed from the existing OC_ROOT detector — never hardcoded.
PLATFORM_FACTS_MARKER="<!-- PLATFORM_FACTS_V1 -->"

if grep -qF "$PLATFORM_FACTS_MARKER" "$AGENTS_FILE"; then
  echo "[apply-fleet-standards] PLATFORM_FACTS_V1 already present in $AGENTS_FILE — no-op"
else
  echo "[apply-fleet-standards] computing platform facts..."

  # ── Detect VPS host variant (Hostinger / Contabo / unknown) ──────────────
  # OPENCLAW_VPS_HOST can be written at install time (W7.1) to pin the value.
  # Fall back to cheap env probing when the var is absent.
  _PF_VPS_HOST="${OPENCLAW_VPS_HOST:-}"
  if [ -z "$_PF_VPS_HOST" ] && [ "$OC_ROOT" = "/data/.openclaw" ]; then
    # Hostinger VPS: Docker Manager sets HPANEL_VPS or container hostname uses
    # "openclaw-<id>" pattern; Contabo uses different host patterns.
    if [ -n "${HPANEL_VPS:-}" ] || hostname 2>/dev/null | grep -qE '^openclaw-[a-z0-9]+$'; then
      _PF_VPS_HOST="hostinger"
    elif [ -f "/etc/contabo-release" ] || [ -n "${CONTABO_INSTANCE_ID:-}" ]; then
      _PF_VPS_HOST="contabo"
    else
      _PF_VPS_HOST="unknown"
    fi
  fi

  # ── Detect compose project name (best-effort; used in Docker env path hint) ─
  _PF_COMPOSE_PROJECT="${COMPOSE_PROJECT_NAME:-}"
  if [ -z "$_PF_COMPOSE_PROJECT" ] && [ "$OC_ROOT" = "/data/.openclaw" ]; then
    # The host /docker/<project>/.env pattern is canonical on Hostinger.
    # Try to read from /docker/ if the mount is visible from inside the container.
    _found_compose=""
    for _dc in /docker/*/.env; do
      if [ -f "$_dc" ]; then
        _found_compose="$(dirname "$_dc")"
        break
      fi
    done
    if [ -n "$_found_compose" ]; then
      _PF_COMPOSE_PROJECT="$(basename "$_found_compose")"
    else
      _PF_COMPOSE_PROJECT="openclaw-<project-id>"
    fi
  fi

  # ── Build platform-specific facts ────────────────────────────────────────
  if [ "$OC_ROOT" = "/data/.openclaw" ]; then
    # VPS Docker (Hostinger or Contabo)
    _PF_PLATFORM="vps-${_PF_VPS_HOST}"
    _PF_CONFIG_ROOT="/data/.openclaw"
    _PF_WORKSPACE="/data/.openclaw/workspace"
    _PF_SKILLS="/data/.openclaw/skills"
    _PF_SECRETS_STORE="/data/.openclaw/secrets/.env"
    _PF_DOCKER_COMPOSE_ENV="/docker/${_PF_COMPOSE_PROJECT}/.env"
    _PF_ENV_SECTION="### Env / secrets stores on this box

**1. Live container env (check THIS first — most current):**
\`\`\`
docker exec <container-name> printenv
\`\`\`
A key set only in the compose env_file is visible here at runtime.

**2. Host compose env file (write target — sets container env on recreate):**
\`${_PF_DOCKER_COMPOSE_ENV}\`
This file is on the HOST, outside the container. To add/change a key:
1. Edit \`${_PF_DOCKER_COMPOSE_ENV}\` on the host.
2. Run \`docker compose up -d --force-recreate\` to apply.
(Never use \`docker compose restart\` — it skips env_file re-read.)

**3. Persistent secrets store inside the container:**
\`${_PF_SECRETS_STORE}\`

### Where new passwords / tokens / keys go

Add the new key to **both**:
- \`${_PF_DOCKER_COMPOSE_ENV}\` (host compose env file — source of truth)
- \`${_PF_SECRETS_STORE}\` (persistent inside container)
Then run \`docker compose up -d --force-recreate\` to apply."
  else
    # Mac (new install: ~/.openclaw; legacy: ~/clawd)
    if [ -d "$HOME/.openclaw" ]; then
      _PF_PLATFORM="mac"
      _PF_CONFIG_ROOT="$HOME/.openclaw"
      _PF_WORKSPACE="$HOME/.openclaw/workspace"
      _PF_SKILLS="$HOME/.openclaw/skills"
      _PF_SECRETS_STORE="$HOME/.openclaw/secrets/.env"
    else
      _PF_PLATFORM="mac-legacy"
      _PF_CONFIG_ROOT="$HOME/clawd"
      _PF_WORKSPACE="$HOME/clawd"
      _PF_SKILLS="$HOME/clawd/skills"
      _PF_SECRETS_STORE="$HOME/clawd/secrets/.env"
    fi
    _PF_ENV_SECTION="### Env / secrets store on this box

**Primary secrets store:**
\`${_PF_SECRETS_STORE}\`

Add new keys here, then restart the gateway:
\`\`\`
launchctl kickstart -k gui/\$(id -u)/ai.openclaw.gateway
# or: openclaw restart
\`\`\`"
  fi

  # ── Write the block ───────────────────────────────────────────────────────
  cat >> "$AGENTS_FILE" <<PFEOF

${PLATFORM_FACTS_MARKER}
## Platform Facts (stamped by apply-fleet-standards.sh — do NOT edit manually)

> This block is written on every install/update and refreshed idempotently.
> Marker: \`PLATFORM_FACTS_V1\`. Manual edits are overwritten on next run.

| Fact | Value |
|------|-------|
| Platform | ${_PF_PLATFORM} |
| Config root | ${_PF_CONFIG_ROOT} |
| Workspace | ${_PF_WORKSPACE} |
| Skills | ${_PF_SKILLS} |
| Secrets store | ${_PF_SECRETS_STORE} |

${_PF_ENV_SECTION}

### Platform-conditional path reference

All scripts in this box must resolve paths from the detector — never hardcode \`/data/.openclaw\` or \`~/.openclaw\`:
- Config root: \`${_PF_CONFIG_ROOT}\`
- Workspace: \`${_PF_WORKSPACE}\`
- Skills: \`${_PF_SKILLS}\`
- Secrets: \`${_PF_SECRETS_STORE}\`

PFEOF
  echo "[apply-fleet-standards] PLATFORM_FACTS_V1 injected into $AGENTS_FILE"
fi

if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$AGENTS_FILE" 2>/dev/null || true
fi

# ─── 5j. Stamp the Rescue Rangers escalation section (RESCUE_ESCALATION_BOXNAME_V1)
# WHY. The escalation section in a box's AGENTS.md historically pre-filled
# "boxName" with the box's HOSTNAME or docker compose-project label. A hostname
# is not a join key: the Fleet Standing Gate matches on the canonical slug
# (fleet_standing.box_slug), so a hostname makes every request from that box
# ledger as unmatched / no_record_found, renders operator ticket headers as
# "(unknown)", and silently neutralises the gate for that box. The gate is
# fail-open by design, so bad identity does not error — it just stops gating.
#
# WHAT. Re-render the escalation section from the ONE canonical template,
# scripts/rescue-escalation-section.md.tpl (shipped beside this script and
# persisted on-box by update-skills.sh), with boxName bound to this box's
# FLEET_STANDING_BOX_SLUG, and replace the existing section in place.
#
# SINGLE SOURCE OF TRUTH. The template is authoritative. This script renders it;
# so does the standalone stamp-rescue-escalation-section.sh in the Rescue
# Rangers role library. Neither carries its own copy of the prose. Editing the
# template is the only way to change what boxes are taught.
#
# CONTRACT.
#   - Marker PAIR <!-- RESCUE_ESCALATION_BOXNAME_V1 --> / <!-- END ... -->,
#     the same convention every other block in this script uses, so a re-stamp
#     REPLACES rather than appends. (This script has re-appended unmarked blocks
#     up to 8x on a single box; the pair is what prevents that.)
#   - Idempotent BY CONTENT: re-render, compare, write only on a real diff.
#     A second run is a no-op even though the marker is already present, and a
#     hand-edited boxName is repaired on the next roll. Self-healing, not
#     one-shot.
#   - PRESERVES per-box identity. clientName / agentName / boxType / returnTo
#     are harvested from whatever is already in the box's section and carried
#     forward verbatim. Only boxName is asserted from FLEET_STANDING_BOX_SLUG.
#     A fleet roll therefore cannot downgrade identity a per-box propagation run
#     already wrote.
#   - NEVER CREATES a section. A box with no escalation section is left alone
#     and logged as a wiring gap: creating one needs roster data this script
#     does not have, and the operator box deliberately has no such section.
#     Section creation stays with propagate-rescue-webhook.sh /
#     stamp-rescue-escalation-section.sh.
#   - FAIL-OPEN everywhere: no slug, no template, no section, parse error or
#     write error => log and skip WITHOUT writing the marker, so a later roll
#     retries. This step can never fail a roll.
# Spec: scripts/fleet-standing/NEW-BOX-WIRING.md §2.
#
# R7 (2026-08-11): marker bumped V1 -> V2 for the one-line `LOOP:` routing
# addition to the template (see rescue-escalation-section.md.tpl). A box
# still carrying the V1 marker pair is found via the "replace" branch below
# on its next roll (V1 start/end still matched there); a box with no marker
# at all still upgrades via the "upgrade" (bare-heading) branch. Either path
# lands the box on V2. Content-diff idempotency means a version bump was not
# strictly required for THIS change to propagate -- it is done anyway so the
# faster "replace" path (rather than the heading-regex "upgrade" fallback)
# stays the steady-state path on every future roll, not a permanent detour.
# ponytail: marker version read from template in ESCPY below; no shell copy.
RESCUE_ESC_TPL="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/rescue-escalation-section.md.tpl"

if [ ! -f "$AGENTS_FILE" ]; then
  echo "[apply-fleet-standards] RESCUE_ESCALATION_BOXNAME_V1 skipped — no AGENTS.md at $AGENTS_FILE"
elif [ ! -f "$RESCUE_ESC_TPL" ]; then
  echo "[apply-fleet-standards] RESCUE_ESCALATION_BOXNAME_V1 skipped — template not found beside this script ($RESCUE_ESC_TPL); older bundle, next roll retries"
else
  # Resolve the canonical slug exactly the way update-skills.sh's
  # FLEET-STANDING-GATE-V1 block does: env var first, then openclaw.json
  # env.vars. The secrets store is deliberately NOT read — the slug is written
  # to both by propagate-fleet-standing-gate.sh, and reading openclaw.json keeps
  # this step away from secret material entirely.
  _RESCUE_BOX_SLUG="${FLEET_STANDING_BOX_SLUG:-}"
  if [ -z "$_RESCUE_BOX_SLUG" ] && [ -f "$OC_CONFIG" ]; then
    _RESCUE_BOX_SLUG="$(python3 - "$OC_CONFIG" <<'SLUGPY' 2>/dev/null || true
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
    print((((d.get("env") or {}).get("vars") or {}).get("FLEET_STANDING_BOX_SLUG", "") or "").strip())
except Exception:
    print("")
SLUGPY
)"
  fi

  if [ -z "$_RESCUE_BOX_SLUG" ]; then
    echo "[apply-fleet-standards] RESCUE_ESCALATION_BOXNAME_V1 skipped — FLEET_STANDING_BOX_SLUG not seeded on this box (run propagate-fleet-standing-gate.sh; marker NOT written, next roll retries)"
  else
    _RESCUE_IS_VPS=0
    [ "$OC_ROOT" = "/data/.openclaw" ] && _RESCUE_IS_VPS=1
    _RESCUE_ESC_RESULT=""
    _RESCUE_ESC_RESULT="$(
      RESCUE_BOX_SLUG="$_RESCUE_BOX_SLUG" RESCUE_TPL="$RESCUE_ESC_TPL" \
      _RESCUE_IS_VPS="$_RESCUE_IS_VPS" \
      python3 - "$AGENTS_FILE" 2>/dev/null <<'ESCPY'
import os, re, sys

path = sys.argv[1]
slug = os.environ["RESCUE_BOX_SLUG"]
tpl_path = os.environ["RESCUE_TPL"]

# RR-002 compatibility versioning: V2 -> V3 adds the canonical correlation
# fields (incident_id / operation_id / attempt_id / result_digest / runtime_id)
# to the resolution protocol. A box still carrying an OLDER version is NOT
# matched by this START/END pair, so it takes the `upgrade` branch below --
# whose stale-marker regex consumes the older opening tag (any V\d+) and
# re-renders the section, so the migration is one roll and leaves no orphaned
# older marker behind.
#
# DEC8 N5: the marker version is READ FROM THE TEMPLATE, never hardcoded here.
# The Dec 6 RR-E15c change bumped the template V3 -> V4 (commit 3f0bb2e7d) and
# updated only the two .tpl files, leaving this pair pinned to V3. On a box
# already carrying V4 the START lookup then missed, the `upgrade` branch ran
# instead of `replace`, and -- because that branch's boundary stops at the next
# "## " heading -- every roll re-appended the template's tail after the END
# marker. Measured on that code: one roll took the file from 1 copy of the tail
# to 2, a second roll to 3, and it never reported `noop`. Reading the pair out
# of the template that is actually being rendered makes a template bump carry
# its own stamper (tests/unit/dec8-n5-apply-fleet-standards-marker.test.sh).
# R7: a box still carrying the V1 marker pair falls through to the "upgrade"
# (bare heading) branch below on its first V2 roll -- it is not matched by
# the V2 START/END pair above, so `si == -1`, and the code takes the
# `re.search(r'^## Escalate to Rescue Rangers...')` path instead. That path
# replaces the whole section (V1 markers included) with the V2-rendered
# template. Every roll after that one finds the V2 pair directly.

try:
    txt = open(path, encoding="utf-8").read()
    tpl = open(tpl_path, encoding="utf-8").read()
except Exception:
    print("error"); raise SystemExit(0)

_marker_versions = re.findall(r"<!--\s*(END\s+)?RESCUE_ESCALATION_BOXNAME_V(\d+)\s*-->", tpl)
_starts = [_v for _end, _v in _marker_versions if not _end]
_ends = [_v for _end, _v in _marker_versions if _end]
if len(_starts) != 1 or len(_ends) != 1 or _starts != _ends:
    print("error"); raise SystemExit(0)
START = "<!-- RESCUE_ESCALATION_BOXNAME_V%s -->" % _starts[0]
END   = "<!-- END RESCUE_ESCALATION_BOXNAME_V%s -->" % _ends[0]

# --- locate the block we own -------------------------------------------------
# Preferred: the marker pair (previous stamp, or a per-box propagation that
# already wrote v2). Fallback: the bare heading through the next top-level "## "
# heading — the same boundary propagate-rescue-webhook.sh uses — which is the
# one-time upgrade path from an unmarked section.
si = txt.find(START)
ei = txt.find(END)
if si != -1 and ei != -1 and ei > si:
    cur_start, cur_end = si, ei + len(END)
    mode = "replace"
    # IDEMPOTENCY DEFECT (found by tests/unit/rescue-escalation-v2-marker-bump
    # .test.sh SCENARIO 3, reproducible on origin/main before the RR-002 bump):
    # the template renders content BEYOND the END marker (the
    # "## What Rescue Rangers IS + your own wiring" section). The replace
    # branch above only covered START..END, so every re-stamp spliced the whole
    # template back in while leaving the tail of the PREVIOUS render in place --
    # duplicating that section on every roll. The re-stamp runs unconditionally
    # on every fleet roll, so this accumulated silently per box. Consume the
    # tail we ourselves rendered last time, if it is sitting right there.
    # (No apostrophe in prose anywhere in this heredoc: it sits inside $(...),
    # and macOS /bin/bash 3.2 then pairs a lone apostrophe and fails to parse
    # the whole script from here on.)
    _tpl_ei = tpl.find(END)
    if _tpl_ei != -1:
        _tail = tpl[_tpl_ei + len(END):]
        if _tail and txt[cur_end:cur_end + len(_tail)] == _tail:
            cur_end += len(_tail)
else:
    # R7: also consume a STALE marker-comment line of ANY version number
    # immediately above the heading (e.g. a lingering V1 opening tag left
    # over on the first roll after a V1->V2 bump). Without this, a version
    # bump leaves the old opening `<!-- RESCUE_ESCALATION_BOXNAME_V1 -->`
    # tag orphaned one line above the freshly-rendered V2 section forever --
    # harmless to rendering, but it is dead text nobody asked for and it
    # would keep accumulating on every future version bump. The optional
    # group only matches this exact marker naming shape, never an unrelated
    # HTML comment added to a box by hand.
    m = re.search(
        r'(?:^<!-- RESCUE_ESCALATION_BOXNAME_V\d+ -->\n)?'
        r'^## Escalate to Rescue Rangers.*?(?=^## |\Z)',
        txt, re.MULTILINE | re.DOTALL)
    if not m:
        # No section at all. Do NOT create one — see the contract above.
        print("absent"); raise SystemExit(0)
    cur_start, cur_end = m.start(), m.end()
    mode = "upgrade"

current = txt[cur_start:cur_end]

# --- carry per-box identity forward -----------------------------------------
def harvest(field, default):
    mm = re.search(r'"%s"\s*:\s*"([^"]*)"' % field, current)
    if mm and mm.group(1).strip() and not mm.group(1).startswith("<"):
        return mm.group(1)
    return default

# boxType default from the platform this script already detected.
default_boxtype = "VPS" if os.environ.get("_RESCUE_IS_VPS") == "1" else "Mac Mini"
tokens = {
    "BOX_NAME":  slug,                                   # authoritative
    "CLIENT":    harvest("clientName", slug),
    "AGENT":     harvest("agentName", "main"),
    "BOX_TYPE":  harvest("boxType", default_boxtype),
    "RETURN_TO": harvest("returnTo", ""),
}

rendered = tpl
for k, v in tokens.items():
    rendered = rendered.replace("{{%s}}" % k, v)
if re.search(r'\{\{[A-Z_]+\}\}', rendered):
    # An unrendered token would teach the box a literal {{...}} — refuse.
    print("unrendered"); raise SystemExit(0)
rendered = rendered.rstrip("\n") + "\n"

if current.rstrip("\n") + "\n" == rendered:
    print("noop"); raise SystemExit(0)

out = txt[:cur_start] + rendered + txt[cur_end:]
tmp = path + ".tmp-rescue-esc"
try:
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(out)
    os.replace(tmp, path)
except Exception:
    try: os.unlink(tmp)
    except Exception: pass
    print("error"); raise SystemExit(0)

print("%s:%d:%d" % (mode, len(current), len(rendered)))
ESCPY
    )" || _RESCUE_ESC_RESULT="error"
    [ -n "$_RESCUE_ESC_RESULT" ] || _RESCUE_ESC_RESULT="error"
    case "$_RESCUE_ESC_RESULT" in
      replace:*)
        echo "[apply-fleet-standards] RESCUE_ESCALATION_BOXNAME_V1 re-stamped in $AGENTS_FILE (boxName=\"$_RESCUE_BOX_SLUG\"; ${_RESCUE_ESC_RESULT#replace:} chars old:new)" ;;
      upgrade:*)
        echo "[apply-fleet-standards] RESCUE_ESCALATION_BOXNAME_V1 upgraded the unmarked escalation section in $AGENTS_FILE (boxName=\"$_RESCUE_BOX_SLUG\"; ${_RESCUE_ESC_RESULT#upgrade:} chars old:new)" ;;
      noop)
        echo "[apply-fleet-standards] RESCUE_ESCALATION_BOXNAME_V1 already current in $AGENTS_FILE — no-op" ;;
      absent)
        echo "[apply-fleet-standards] RESCUE_ESCALATION_BOXNAME_V1 skipped — no '## Escalate to Rescue Rangers' section on this box; not creating one (WIRING GAP for a client box: propagate the section first). Marker NOT written." ;;
      unrendered)
        echo "[apply-fleet-standards] RESCUE_ESCALATION_BOXNAME_V1 skipped — template left an unrendered {{TOKEN}}; refusing to write (fail-open, next roll retries)" ;;
      *)
        echo "[apply-fleet-standards] RESCUE_ESCALATION_BOXNAME_V1 skipped — could not rewrite $AGENTS_FILE (fail-open; marker NOT written, next roll retries)" ;;
    esac
    unset _RESCUE_ESC_RESULT
  fi
  unset _RESCUE_BOX_SLUG
fi

if [ "$OC_ROOT" = "/data/.openclaw" ]; then
  chown "$OC_USER:$OC_USER" "$AGENTS_FILE" 2>/dev/null || true
fi

# ─── 5k. Reconcile the Rescue Rangers agent map (rr_agent_map) — OPERATOR ONLY ─
# WHY. RR-02-coach reads rr_agent_map (box_slug -> local_agent_id) before
# diagnosing an escalation. A receiver-covered box with no row is routed to
# agent_id_unmapped and pages a human instead of running the diagnosis chain
# (2026-08-13: 35/36 boxes unmapped — a provisioning gap, since nothing seeded
# the table at enrollment). The map lives in n8n; only the operator box carries
# the n8n key, so this step is operator-only and self-skips everywhere else.
#
# WHAT. Run scripts/reconcile-rr-agent-map.sh (shipped beside this script),
# which SUPERSEDES the old insert-only seed-rr-agent-map.sh. RR-031: the old
# step read ONE page and only filled ABSENT slugs, so an existing WRONG mapping
# survived forever; it resolved the default agent on the operator HOST, so a
# Docker-installed box could never resolve its own container; it used shared
# fixed /tmp paths; and its calls were unbounded. The reconciler fetches every
# page with checked status and schema and aborts writes on an incomplete
# source, repairs existing wrong mappings through the supported filter-addressed
# PATCH, resolves each box's runtime INSIDE its exact container via the
# fleet-prover box descriptor, enforces a unique tenant+box mapping, records
# unreachable/default-less boxes as pending with an owner instead of inventing
# `main`, and finishes with ACTUAL changed/verified/pending counts.
#
# CONTRACT. Operator-only (N8N_API_KEY present). Fail-open for a ROLL — a
# mapping problem must never abort a fleet roll — but NEVER SILENT: the exit
# code is surfaced in the log line, a pending entry can never be reported as
# `ok`, and the per-run log is private (0700) instead of a shared /tmp name
# that two concurrent rolls would clobber. `ok` is printed only for exit 0,
# which the reconciler returns only when changed/verified are complete with
# zero pending entries.
if [ -n "${N8N_API_KEY:-}" ]; then
  _RR_RECON_SH="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/reconcile-rr-agent-map.sh"
  if [ ! -f "$_RR_RECON_SH" ]; then
    echo "[apply-fleet-standards] RR_AGENT_MAP_RECONCILE skipped — reconcile-rr-agent-map.sh not found beside this script (fail-open, next roll retries)"
  else
    _RR_LOG_DIR="$( (umask 077; mktemp -d "${TMPDIR:-/tmp}/rr-reconcile-apply.XXXXXX") 2>/dev/null || echo "")"
    if [ -z "$_RR_LOG_DIR" ]; then
      echo "[apply-fleet-standards] RR_AGENT_MAP_RECONCILE skipped — cannot create a private log dir (fail-open)"
    else
      chmod 700 "$_RR_LOG_DIR" 2>/dev/null || true
      _RR_LOG="$_RR_LOG_DIR/reconcile.log"
      _RR_RC=0
      "$_RR_RECON_SH" --apply --verify >"$_RR_LOG" 2>&1 || _RR_RC=$?
      case "$_RR_RC" in
        0)
          _RR_COUNTS="$(grep -o 'changed=[0-9]*' "$_RR_LOG" | tail -1)"
          _RR_COUNTS="$_RR_COUNTS $(grep -o 'verified=[0-9]*' "$_RR_LOG" | tail -1)"
          _RR_COUNTS="$_RR_COUNTS $(grep -o 'pending=[0-9]*' "$_RR_LOG" | tail -1)"
          echo "[apply-fleet-standards] RR_AGENT_MAP_RECONCILE ok ($(echo "$_RR_COUNTS" | tr -s ' '))"
          ;;
        3)
          echo "[apply-fleet-standards] RR_AGENT_MAP_RECONCILE deferred — another reconcile run holds the scoped lock; this roll made no mapping writes (next roll retries)"
          ;;
        *)
          echo "[apply-fleet-standards] RR_AGENT_MAP_RECONCILE INCOMPLETE (rc=$_RR_RC) — mappings were NOT fully reconciled; pending entries and counts:"
          grep -E 'pending |changed=|INCOMPLETE|ABORTING' "$_RR_LOG" 2>/dev/null | tail -12 | sed 's/^/    /'
          echo "[apply-fleet-standards] RR_AGENT_MAP_RECONCILE log: $_RR_LOG"
          ;;
      esac
    fi
    unset _RR_RECON_SH _RR_RC _RR_COUNTS
  fi
fi

# ─── LEAN BOOTSTRAP: pointerize managed blocks (runs LAST, after every stamp) ─
#
# WHY HERE. Every stamper above is append-and-guard: it writes its block once,
# then `grep -qF "<!-- NAME_V1 -->"` makes every later roll a no-op. That is
# correct for correctness and wrong for SIZE — the full rule text lands in
# AGENTS.md, which is re-billed to the model on EVERY turn, and once it is there
# no stamper ever revisits it. Moving a block out by hand does not hold either:
# the guard stops matching and the next roll re-appends the whole thing.
#
# So the sweep runs at the END of the roll, after every block exists, and
# rewrites the ones that are still full text as compact POINTERS whose full text
# it first writes to this box's master-files reference. Measured on one live box
# (2026-09-18): AGENTS.md 92,068 -> 64,159 characters, 25 blocks pointerized,
# zero content lost, second run byte-identical.
#
# WHAT IT WILL NOT TOUCH
#   - a block already written as a pointer (no double-work, no drift)
#   - a block under OPENCLAW_BOOTSTRAP_POINTER_MIN_CHARS (default 800) — already lean
#   - any sentinel that owns a matching `<!-- END NAME -->`: those blocks
#     (PRESENTATION_ROUTING_REFLEX_*, SKILL_INTENT_ROUTING_REFLEX_*,
#     CEO_ROUTING_NO_LOOPHOLES_*) are rewritten WHOLESALE by the strip/upgrade
#     branches above, which regex on that pair. Pointerizing one would be undone
#     on the next roll at best, and orphan the pair at worst.
#   - anything at all when the box sets mode=full (see lib-bootstrap-pointer.sh)
#
# NON-FATAL BY DESIGN. A failure here leaves a correct, merely larger AGENTS.md.
# That must never fail a roll, so every exit path below returns success.
_BP_LIB="$(dirname "${BASH_SOURCE[0]}")/lib-bootstrap-pointer.sh"
if [ -f "$_BP_LIB" ]; then
  # shellcheck source=/dev/null
  . "$_BP_LIB"
  _BP_MODE="$(bp_mode)"
  if [ "$_BP_MODE" = "full" ]; then
    echo "[apply-fleet-standards] bootstrap pointer mode=full — leaving managed blocks verbatim"
  else
    _BP_REF="$(bp_reference_for AGENTS.md)"
    for _bp_target in "$AGENTS_FILE" "$AGENTS_FILE_EARLY"; do
      [ -n "$_bp_target" ] && [ -f "$_bp_target" ] || continue
      _BP_OUT="$(python3 "$(dirname "${BASH_SOURCE[0]}")/bootstrap-pointerize.py" sweep \
                   --bootstrap "$_bp_target" --ref-file "$_BP_REF" 2>&1)" || true
      _BP_STATUS="$(printf '%s' "$_BP_OUT" | sed -n 's/.*"status": "\([a-z-]*\)".*/\1/p' | head -1)"
      case "$_BP_STATUS" in
        written)
          echo "[apply-fleet-standards] lean-bootstrap: $(basename "$_bp_target") $(printf '%s' "$_BP_OUT" | sed -n 's/.*"before_chars": \([0-9]*\).*/\1/p' | head -1) -> $(printf '%s' "$_BP_OUT" | sed -n 's/.*"after_chars": \([0-9]*\).*/\1/p' | head -1) chars; full text in $_BP_REF"
          ;;
        unchanged)
          echo "[apply-fleet-standards] lean-bootstrap: $(basename "$_bp_target") already compact — no-op"
          ;;
        *)
          echo "[apply-fleet-standards] lean-bootstrap: SKIPPED for $(basename "$_bp_target") (status=${_BP_STATUS:-unknown}) — file left unchanged, roll continues"
          ;;
      esac
      # The same workspace can be reached by both variables; sweep it once.
      [ "$AGENTS_FILE" = "$AGENTS_FILE_EARLY" ] && break
    done
    unset _BP_REF _BP_OUT _BP_STATUS _bp_target
  fi
  unset _BP_MODE
fi
unset _BP_LIB

# ─── 5z. Operator-box notes into the core files the agents actually LOAD ─────
# ROW-Q6 (DEC8 order Q6, audit P10#59). The client's-Mac-mini section was written
# by hand into <root>/workspace/AGENTS.md + TOOLS.md, a folder no agent on this
# box loads (agents.defaults.workspace is elsewhere), so 67 of 70 agents had
# zero lines about it and a wipe would remove it again. The driver refuses on
# anything that is not the operator box (OPERATOR_BOX=1 in the box's own
# secrets env), so a client box is a no-op and can never receive this content.
# Advisory: never fails the run.
_OCN_SCRIPT=""
for _ocn_candidate in "${ONBOARDING_DIR:-}/scripts/operator-core-notes.sh" \
                     "${_FS_SCRIPT_DIR:-}/../scripts/operator-core-notes.sh" \
                     "$OC_ROOT/skills/scripts/operator-core-notes.sh" \
                     "$OC_ROOT/scripts/operator-core-notes.sh" \
                     "${OC_SKILLS_DIR:-$OC_ROOT/skills}/../scripts/operator-core-notes.sh"; do
  if [ -f "$_ocn_candidate" ]; then _OCN_SCRIPT="$_ocn_candidate"; break; fi
done
if [ -n "$_OCN_SCRIPT" ]; then
  _OCN_OUT="$(OC_SKILLS_DIR="${OC_SKILLS_DIR:-$OC_ROOT/skills}" bash "$_OCN_SCRIPT" --apply 2>&1)" || true
  _OCN_VERDICT="$(printf '%s\n' "$_OCN_OUT" | grep -m1 '^OPERATOR-NOTES:' || true)"
  echo "[apply-fleet-standards] ${_OCN_VERDICT:-(operator notes: no verdict)}"
  unset _OCN_OUT _OCN_VERDICT
else
  echo "[apply-fleet-standards] operator-core-notes.sh not in this bundle — operator notes not stamped"
fi
unset _OCN_SCRIPT _ocn_candidate

echo ""
echo "[apply-fleet-standards] DONE"
echo "[apply-fleet-standards] Backup: $OC_BACKUP"
echo "[apply-fleet-standards] Current: $OC_CONFIG"
echo "[apply-fleet-standards] AGENTS.md: $AGENTS_FILE"
echo "[apply-fleet-standards] workspace/SOUL.md: $WS_SOUL_FILE"
