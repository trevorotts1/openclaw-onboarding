#!/usr/bin/env bash
# full-read-pin-tick.sh - cron tick for the FULL-READ, NO-SKIP RULE keeper (VPS /
# Docker / Contabo). Zero model tokens: it only runs the idempotent pinner.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="$(command -v python3 || true)"
[ -n "$PY" ] || { echo "full-read-pin-tick: python3 missing"; exit 0; }
[ -f "$HERE/pin-full-read-rule.py" ] || { echo "full-read-pin-tick: pinner missing"; exit 0; }
# This file lives in <root>/scripts, so the box root is its parent unless OC_ROOT is set.
OC_ROOT="${OC_ROOT:-$(dirname "$HERE")}" "$PY" "$HERE/pin-full-read-rule.py" --all
rc=$?
[ "$rc" -eq 2 ] && echo "full-read-pin-tick: pinner reported a refusal (advisory)"
exit 0
