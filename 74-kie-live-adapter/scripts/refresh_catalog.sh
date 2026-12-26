#!/usr/bin/env bash
# Skill 74 - live KIE catalog READ refresh (no paid generation, no submit, no upload).
# Reads the operator's own key by NAME only: sources ~/.openclaw/secrets/.env when present and
# tests -n "$KIE_API_KEY"; the value is never printed, copied or written. No key -> no live read:
# the saved copy (if any) is shown with its age and nothing is sent to KIE.
# Usage: scripts/refresh_catalog.sh [--snapshot-dir DIR]
set -euo pipefail
D="$(cd "$(dirname "$0")" && pwd)"
ENV_FILE="${OPENCLAW_SECRETS_ENV:-$HOME/.openclaw/secrets/.env}"
if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE" >/dev/null 2>&1 || true
  set +a
fi
if test -n "${KIE_API_KEY:-}"; then
  echo "KIE_API_KEY: SET (live read only; no paid call)" >&2
  exec python3 "$D/kie_live_adapter.py" catalog --refresh --json "$@"
fi
echo "KIE_API_KEY: NOT-SET (no live read; saved catalog copy left as is)" >&2
exec python3 "$D/kie_live_adapter.py" catalog --json "$@"
