#!/usr/bin/env bash
# wire.sh — Skill 63 (Agnes Image): PERFORM the core-file updates.
#
# WHY THIS EXISTS (the defect it replaces)
#   Skill 63 shipped no installer, so its CORE_UPDATES.md was consumed by the
#   generic merger in update-skills.sh (wire_core_updates). That merger copies the
#   section body VERBATIM, so what landed in every box's AGENTS.md / TOOLS.md /
#   MEMORY.md was the literal INSTRUCTION —
#       Add:
#       ```
#       ## Agnes Image 2.1 Flash
#       …
#       ```
#   — the word "Add:" and a markdown code fence wrapped around the payload, i.e. the
#   recipe pasted instead of executed. The pointer inside it was ALSO wrong: it read
#   `63-agnes-image/agnes-image-full.md`, a ROOTLESS relative path that resolves
#   against whatever directory the agent happens to be in, so the reference could
#   never be opened reliably.
#
# WHAT THIS DOES INSTEAD
#   Executes the add: writes ONE compact pointer block per core file behind a
#   VERSION-FREE marker, REPLACE-IN-PLACE (so a re-run is byte-identical and an
#   already-pasted box is HEALED, not appended to), with the master-files path
#   RESOLVED to an absolute path on this box. It then stamps the shared idempotency
#   sentinel `<!-- skill:63-agnes-image:core-update-applied -->` so the generic
#   merger short-circuits and can never paste the recipe again.
#
# STAMP-BANK SAFETY
#   AGENTS.md carries the shared stamp bank ~44 other installers key on. This script
#   only ever touches its OWN `skill:63-agnes-image:*` markers, and it only ever ADDS
#   its own sentinel — no other skill's block or stamp is read, moved or removed.
#
# Backups are timestamped and taken ONLY when a file actually changes.
# Accepts and ignores `--idempotent` (passed by update-skills.sh's wiring loop).
# Exit 0 = every core file carries exactly the current block.

set -euo pipefail

SKILL_SLUG="63-agnes-image"
SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
REFERENCE_REL="agnes-image-full.md"

# ── Resolve the workspace that owns the core files ───────────────────────────
# Same order update-skills.sh uses for its core-update wiring target, so this
# block and the shared stamp bank always land in the SAME AGENTS.md.
resolve_workspace() {
  if [ -n "${OPENCLAW_WORKSPACE:-}" ]; then printf '%s' "$OPENCLAW_WORKSPACE"; return 0; fi
  local ocroot="$HOME/.openclaw"
  [ -d /data/.openclaw ] && ocroot="/data/.openclaw"
  local ocjson="$ocroot/openclaw.json" ws=""
  if [ -f "$ocjson" ] && command -v python3 >/dev/null 2>&1; then
    ws="$(OC_JSON="$ocjson" python3 - <<'PY' 2>/dev/null || true
import json, os
try:
    cfg = json.load(open(os.environ["OC_JSON"]))
    # The main agent workspace: agents.entries (OpenClaw 2026.9.x, keyed by id)
    # or the legacy agents.list[], then agents.defaults.workspace.
    a = cfg.get("agents", {}) or {}
    e = a.get("entries") if isinstance(a.get("entries"), dict) else {}
    lst = a.get("list") if isinstance(a.get("list"), list) else []
    w = ((e.get("main") or {}).get("workspace")
         or next((x.get("workspace") for x in lst
                  if isinstance(x, dict) and x.get("id") == "main" and x.get("workspace")), None)
         or (a.get("defaults") or {}).get("workspace"))
    if w:
        print(os.path.expanduser(w))
except Exception:
    pass
PY
)"
  fi
  [ -n "$ws" ] || ws="$ocroot/workspace"
  printf '%s' "$ws"
}
WS="$(resolve_workspace)"

# ── Resolve the master-files root (absolute — never a rootless path) ─────────
if [ -n "${OPENCLAW_MASTER_FILES_DIR:-}" ]; then
  MFD="$OPENCLAW_MASTER_FILES_DIR"
elif [ -f /data/.openclaw/openclaw.json ]; then
  MFD="/data/.openclaw/master-files"
else
  MFD="$HOME/Downloads/openclaw-master-files"
fi
SKILL_DEST="$MFD/$SKILL_SLUG"
REF_DEST="$SKILL_DEST/$REFERENCE_REL"

# ── Install the pointer target so the pointer can never dangle ───────────────
if [ -f "$SKILL_DIR/$REFERENCE_REL" ] && [ "$SKILL_DIR" != "$SKILL_DEST" ]; then
  mkdir -p "$SKILL_DEST" 2>/dev/null || true
  if [ ! -f "$REF_DEST" ] || [ "$SKILL_DIR/$REFERENCE_REL" -nt "$REF_DEST" ]; then
    cp "$SKILL_DIR/$REFERENCE_REL" "$REF_DEST" 2>/dev/null \
      && echo "[skill 63] installed reference -> $REF_DEST"
  fi
fi

AGENTS_BODY="## Agnes Image (default model 2.5 Flash)
- Synchronous text-to-image + image-to-image on Agnes AI. Key: AGNES_AI_API_KEY (existing fleet credential; referenced, NEVER printed).
- Model: agnes-image-2.5-flash (default); explicit legacy pin agnes-image-2.1-flash. Endpoint: POST https://apihub.agnes-ai.com/v1/images/generations
- Required: model, prompt, size (1K/2K/3K/4K). ratio optional (16:9, 9:16, 1:1, 3:4, 4:3, 2:3, 3:2, 21:9).
- response_format lives in extra_body (NOT top level); image-to-image needs no tags.
- The IMAGE endpoint is synchronous — the response holds the image (data[0].url or data[0].b64_json). No polling.
- Full reference: $REF_DEST"

TOOLS_BODY="## Agnes Image API
- Auth: Bearer <AGNES_AI_API_KEY> (referenced, never printed)
- POST https://apihub.agnes-ai.com/v1/images/generations (synchronous, one request -> one image)
- Model: agnes-image-2.5-flash (default); explicit legacy pin agnes-image-2.1-flash
- Size tiers: 1K / 2K / 3K / 4K crossed with ratio (16:9 2K = 2624x1472)
- Output: data[0].url (URL) or data[0].b64_json (Base64); response_format in extra_body
- Image-to-image: extra_body.image[] (URL or Data-URI Base64), no tags
- Rate limits by account tier; treat 429 as the live ceiling. Currently \$0/image.
- Full reference: $REF_DEST"

MEMORY_BODY="## Agnes Image — installed (default model 2.5 Flash)
- Uses the existing AGNES_AI_API_KEY (same key as the agnes / agnes-3.0-flash model).
- Synchronous image endpoint: POST /v1/images/generations — no task polling.
- response_format in extra_body; image-to-image via extra_body.image, no tags.
- Full reference: $REF_DEST"

CHANGED=0

write_block() { # <file> <target-key> <body>
  local file="$1" target="$2" body="$3"
  local begin="<!-- BEGIN skill:${SKILL_SLUG}:${target} -->"
  local end="<!-- END skill:${SKILL_SLUG}:${target} -->"
  [ -f "$file" ] || touch "$file" 2>/dev/null || { echo "[skill 63] cannot create $file — skipping"; return 0; }

  local tmp; tmp="$(mktemp)"
  FILE="$file" BEGIN="$begin" END="$end" BODY="$body" OUT="$tmp" python3 - <<'PY'
import os

path = os.environ["FILE"]
begin = os.environ["BEGIN"]
end = os.environ["END"]
body = os.environ["BODY"]
out = os.environ["OUT"]

with open(path, "r", encoding="utf-8", errors="surrogateescape") as fh:
    lines = fh.read().split("\n")

# REPLACE-IN-PLACE across the whole marker pair, however many copies exist. Only
# this skill's own BEGIN/END pair is matched; nothing else in the file is read.
kept = []
i = 0
first = None
while i < len(lines):
    if lines[i].strip() == begin:
        j = i + 1
        while j < len(lines) and lines[j].strip() != end:
            j += 1
        if j < len(lines):
            if first is None:
                first = len(kept)
            if kept and kept[-1] == "":
                kept.pop()
                if first is not None:
                    first = min(first, len(kept))
            i = j + 1
            continue
    kept.append(lines[i])
    i += 1

block = [""] + [begin] + body.split("\n") + [end]
if first is None:
    while kept and kept[-1] == "":
        kept.pop()
    kept.extend(block)
else:
    kept[first:first] = block

# A re-render must not touch the file's trailing newlines: the updater's UPDATE
# PENDING notice ends the file with a blank line, and trimming it made this step
# rewrite (and back up) AGENTS.md on every roll although its own block was
# already current. Only when a block is replaced in place; an append keeps the
# single final newline it always wrote.
_orig = "\n".join(lines)
_tail = (_orig[len(_orig.rstrip("\n")):] or "\n") if first is not None else "\n"
text = "\n".join(kept).rstrip("\n") + _tail
with open(out, "w", encoding="utf-8", errors="surrogateescape") as fh:
    fh.write(text)
PY

  if cmp -s "$file" "$tmp"; then
    rm -f "$tmp"
    echo "[skill 63] $(basename "$file"): block '$target' already current — no change, no backup"
    return 0
  fi
  cp -p "$file" "$file.bak-skill63-$(date -u +%Y%m%dT%H%M%SZ)"
  cat "$tmp" > "$file"
  rm -f "$tmp"
  CHANGED=1
  echo "[skill 63] $(basename "$file"): wrote block '$target' (replace-in-place)"
}

write_block "$WS/AGENTS.md" agents "$AGENTS_BODY"
write_block "$WS/TOOLS.md"  tools  "$TOOLS_BODY"
write_block "$WS/MEMORY.md" memory "$MEMORY_BODY"

# ── Shared idempotency sentinel ──────────────────────────────────────────────
# ADD-ONLY. This is what makes update-skills.sh's generic wire_core_updates()
# short-circuit for this skill, so the "Add:" + code-fence recipe can never be
# pasted again. No other skill's stamp is touched.
SENTINEL="<!-- skill:${SKILL_SLUG}:core-update-applied -->"
if ! grep -qF "$SENTINEL" "$WS/AGENTS.md" 2>/dev/null; then
  printf '\n%s\n' "$SENTINEL" >> "$WS/AGENTS.md"
  echo "[skill 63] stamped $SENTINEL"
fi

echo "[skill 63] core-file wiring complete (workspace: $WS; reference: $REF_DEST; changed=$CHANGED)"
exit 0
