#!/usr/bin/env bash
# generate_podcast_audio_multi.sh, Podcast Production Engine (Skill 58) Step 11
# multi-voice render wrapper (card F27).
#
# A thin wrapper. It checks its inputs and runs multi_voice_tts.py, where the
# work lives: the cast lock, guest permissions, cost estimate, the bounded
# Fish Audio queue, the join, and the loudness master.
#
# Usage:
#   bash generate_podcast_audio_multi.sh <dialogue_json> <host_reference_id> <job_id> \
#        [output_mp3] [client_name] [episode_title] \
#        [--state-dir DIR] [--db-path PATH] [--model NAME]
#
#   dialogue_json      dialogue JSON file with cast (index, name, role) and
#                      turns (speaker, text); 2 to 9 voices, speaker 0 the host
#   host_reference_id  the show's saved Fish Audio voice ID (speaker 0, the host)
#   job_id             job id; cast.json, audio-estimate.json and
#                      audio-progress.json go in the job's folder
#   output_mp3         optional output path; default podcast_audio.mp3, or
#                      "<client_name> - <episode_title>.mp3" when both are given
#   client_name        optional client name, placed FIRST in the derived filename
#   episode_title      optional episode title, placed after the client name
#
# Environment:
#   FISH_AUDIO_API_KEY    required; resolved from env or the client secret stores
#   FISH_MAX_CONCURRENT   at most this many requests at once (default from
#                         config/voice-rules.json, 5)
#   FISH_TTS_ATTEMPTS_MAX tries per turn (default 2, at most 2)
#
# Exit codes are multi_voice_tts.py's: 0 ok, 1 render or master failed,
# 2 bad arguments or lock refusal, 3 permission refused, 4 guest sample
# missing expired or unusable (case opened, finished turns kept), 5 cancelled.
#
# Secrecy: the Fish Audio API key is reported as SET or NOT SET only; its value
# is never printed, echoed, or written to any output.

set -euo pipefail

log() { printf '[generate_podcast_audio_multi] %s\n' "$*"; }
err() { printf '[generate_podcast_audio_multi][ERR ] %s\n' "$*" >&2; }

DIALOGUE="${1:-}"
HOST_REFERENCE_ID="${2:-}"
JOB_ID="${3:-}"

if [[ -z "$DIALOGUE" || -z "$HOST_REFERENCE_ID" || -z "$JOB_ID" ]]; then
  err "Usage: bash generate_podcast_audio_multi.sh <dialogue_json> <host_reference_id> <job_id> [output_mp3] [client_name] [episode_title] [--state-dir DIR] [--db-path PATH] [--model NAME]"
  err "  host_reference_id is the show's saved Fish Audio voice ID (speaker 0, the host)."
  err "  Guest voices are made fresh from each guest's clip; no guest voice model is saved."
  exit 2
fi

if [[ ! -f "$DIALOGUE" || ! -s "$DIALOGUE" ]]; then
  err "dialogue file not found or empty: $DIALOGUE"
  exit 2
fi

if ! command -v python3 >/dev/null 2>&1; then
  err "python3 not installed"
  exit 2
fi

# --- Fish Audio key resolution (value never printed) ---
if [[ -z "${FISH_AUDIO_API_KEY:-}" ]]; then
  SECRETS_CANDIDATES=(
    "$HOME/.openclaw/secrets/.env"
    "/data/.openclaw/secrets/.env"
    "$HOME/clawd/secrets/.env"
  )
  for f in "${SECRETS_CANDIDATES[@]}"; do
    if [[ -f "$f" ]] && grep -q "FISH_AUDIO_API_KEY=" "$f" 2>/dev/null; then
      set +u
      # shellcheck disable=SC1090
      . "$f"
      set -u
      break
    fi
  done
fi

if [[ -z "${FISH_AUDIO_API_KEY:-}" ]]; then
  err "FISH_AUDIO_API_KEY: NOT SET."
  err "  Set it in a client secret store or export it before calling this script."
  err "  The client's OWN Fish Audio key is required; no shared or operator key."
  exit 2
fi
export FISH_AUDIO_API_KEY
log "FISH_AUDIO_API_KEY: SET"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ ! -f "$SCRIPT_DIR/multi_voice_tts.py" ]]; then
  err "multi_voice_tts.py is missing beside this wrapper"
  exit 2
fi

log "Dialogue:      $DIALOGUE"
log "Job:           $JOB_ID"
log "Host voice:    saved voice set"

exec python3 "$SCRIPT_DIR/multi_voice_tts.py" "$@"
