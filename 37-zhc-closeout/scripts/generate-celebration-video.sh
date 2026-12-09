#!/usr/bin/env bash
# generate-celebration-video.sh - ZHC celebration video, with local MP4 download.
#
# Model strategy (DEC6 FIN-C, 2026-12-06): MiniMax H3 first.
#   1. minimax-h3/reference-to-video  default; up to 9 pictures, so the workforce-chart PNG
#      and the client logo still carry through.
#   2. minimax-h3/text-to-video       prompt only; also the FIRST attempt when no reference
#      picture could be made public (the reference route requires at least one).
#   3. gemini-omni-video              the previous default, kept as the last backstop.
# Three things a name-only switch breaks, all handled below: Gemini Omni needs duration as a
# STRING and H3 a whole NUMBER; H3's prompt floor is 5,000 characters (Skill 74 refuses a
# shorter paid submit), so the H3 routes use templates/minimax-h3-prompt.txt; and a supplied
# short celebration clip (<=15s) goes through reference_audio_urls (decision 4).
#   OVERRIDE: ZHC_CELEBRATION_VIDEO_MODEL keeps the old order: that model twice, then veo3_fast.
#
# KIE transport: every call (upload, createTask, poll, download) is Skill 74's CLI via lib-kie74.sh; Skill 74
# submits to the path each model's schema declares. If Skill 74 is not installed this script stops with a clear
# error. The veo3 / veo3_fast fallback therefore needs a model whose schema Skill 74 can read.
#
# Env overrides:
#   ZHC_CELEBRATION_VIDEO_MODEL  default: minimax-h3/reference-to-video
#                                accepts:  minimax-h3/reference-to-video | minimax-h3/text-to-video
#                                          | gemini-omni-video | veo3 | veo3_fast
#   ZHC_VIDEO_DURATION           default: 8 (H3, Gemini Omni and Veo)
#                                H3: whole number 4-15. Gemini Omni: 4/6/8/10 (sent as a string).
#                                Veo3: 4, 6 or 8.
#   ZHC_CELEBRATION_VIDEO_ASPECT default: 16:9. Accepts 16:9 or 9:16.
#   ZHC_CELEBRATION_AUDIO_URL    default: empty. One optional clip of 15s or less, public or
#                                on disk, sent as reference_audio_urls. A real render came back
#                                with sound on its own (2026-12-06), so this is an override.
#   ZHC_VIDEO_POLL_TIMEOUT_SEC   default: 1800 (was 900 in v10.X.3).
#                                Veo3 jobs commonly take 5-20 min; 900s
#                                aborted before completion on a prior run.
#
# v10.X.4 fixes (2026-05-26 closeout postmortem):
#   - submit_gemini_omni() now always sets aspect_ratio (KIE 422 fix)
#   - VEO poll timeout bumped to 1800s + transient 500 retry (max 3)
#
# PUBLIC-REFERENCE-IMAGE fix (2026-06-20 closeout postmortem -- recurring
# "Gemini Omni: Image fetch failed" across multiple recent closeouts):
#   ROOT CAUSE: the reference images handed to the video model were not
#   reliably reachable by KIE/Gemini's own servers. The org-chart infographic
#   (infographic1Url) is rendered LOCALLY and stored as a file:// path; the
#   AI-generated infographics are stored as KIE tempfile.* URLs that auto-delete
#   after a few days and whose CDN the Gemini Omni backend intermittently
#   cannot fetch. file:// was silently dropped (losing the brand reference) and
#   tempfile URLs were passed verbatim with NO retry -> "Image fetch failed".
#   FIX: ensure_public_url() now GUARANTEES every reference image is a fresh,
#   durable, model-reachable https URL BEFORE the video call:
#     - file:// or on-disk path -> KIE upload (Skill 74 `upload --file`)
#     - existing http(s) URL     -> KIE re-host (Skill 74 `upload --url`), so an expired
#                                   or flaky tempfile becomes a fresh KIE-hosted
#                                   URL the model can fetch.
#   Both uploaders retry-with-backoff. submit_gemini_omni()/poll also treat
#   "image fetch failed" as a transient and retry. Uploaded files are
#   retained ~3 days -- ample for the closeout window. If a reference still can't
#   be made public, it is simply OMITTED (the video renders prompt-only) rather
#   than poisoning the request with an unfetchable URL.
#
# CRITICAL (Lesson 2): NEVER pass tempfile.aiquickdraw.com URLs directly to
# Telegram. The CDN returns content-disposition: attachment, so Telegram
# renders the message as a download card rather than an inline video player.
# This script ALWAYS downloads the MP4 bytes to disk first, then exports
# the LOCAL path so the Telegram step can upload via Telegram's multipart
# sendVideo endpoint.

set -u

if [[ -d /data/.openclaw ]]; then
  OC_ROOT=/data/.openclaw
elif [[ -d "$HOME/.openclaw" ]]; then
  OC_ROOT="$HOME/.openclaw"
else
  echo "[veo] no OpenClaw root" >&2
  exit 1
fi

STATE_FILE="${ZHC_STATE_FILE:-$OC_ROOT/workspace/.workforce-build-state.json}"
LOG_FILE="${ZHC_LOG_FILE:-$OC_ROOT/workspace/.zhc-closeout.log}"
SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Gemini Omni / Veo share the original prompt; the H3 routes need their own (5,000-char floor).
TEMPLATE="$SKILL_DIR/templates/veo-prompt.txt"
TEMPLATE_H3="$SKILL_DIR/templates/minimax-h3-prompt.txt"
STEP_LABEL="celebration-video"
# SK1-15: isolate the rendered video per client. run-closeout.sh's lock is
# per-slug so different clients run concurrently; a fixed .zhc-celebration-video.mp4
# let one client's render overwrite another's, shipping the wrong video. Key the
# path on the same slug run-closeout.sh locks on (direct jq — state_get is defined
# further down).
_client_slug="$(jq -r '.companySlug // .companyName // empty' "$STATE_FILE" 2>/dev/null | tr '[:upper:]' '[:lower:]' | tr -cs 'a-z0-9' '-' | sed 's/^-*//; s/-*$//')"
[[ -z "$_client_slug" ]] && _client_slug="default"
LOCAL_MP4="$OC_ROOT/workspace/.zhc-celebration-video.${_client_slug}.mp4"

log() {
  printf '%s [%-5s] step=%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$STEP_LABEL" "$2" >> "$LOG_FILE"
  # Console copy goes to STDERR, never STDOUT. Several helpers below have their
  # STDOUT captured by command substitution (submit_*, poll_*, ensure_public_url,
  # _upload_*). Logging to stdout would poison those captures (e.g. a warning line
  # interleaved into the createTask JSON response broke task_id extraction).
  printf '%s [%-5s] step=%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$STEP_LABEL" "$2" >&2
}
state_get() { jq -r "$1 // empty" "$STATE_FILE" 2>/dev/null; }

# ORDER 4 (decision C, 2026-12-08): the H3 render had sound but it was too quiet
# on a phone (mean about -40 dB). Every celebration video is mastered to normal
# phone loudness (about -16 LUFS) BEFORE it can be sent. Works on the bytes
# already on disk: no kie.ai call, no credit, no regeneration. Idempotent -- a
# file already in band is not re-encoded. Failure is reported, never silent: the
# video is not recorded as a deliverable, and the send path refuses it too.
_normalize_celebration_audio() {
  local video="$1" norm out rc
  norm="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/normalize-celebration-audio.sh"
  if [[ ! -f "$norm" ]]; then
    log "ERROR" "audio: normalizer missing at $norm -- the video is NOT placed (un-normalized audio never ships)"
    state_set '.celebrationAudioNormalized = "failed" | .celebrationAudioReason = "normalize-celebration-audio.sh missing from the skill bundle"'
    return 1
  fi
  out=$(bash "$norm" "$video" 2>&1); rc=$?
  # Receipts are written as plain assignment, never through --arg: the shared
  # state_set wrapper forwards ONE jq argument, so "state_set --arg ..." would
  # call jq with only --arg and lose the filter. jq's @json escapes the text.
  # lib-closeout-state.sh resolves jq itself; call it by absolute path so the
  # receipt is written even on a box whose PATH is stripped (skip state cleanly).
  _jq="$(command -v jq 2>/dev/null || true)"
  [[ -n "$_jq" ]] || _jq=/usr/bin/jq
  _receipt_json() { "$_jq" -n --arg r "$1" '$r' 2>/dev/null || printf '""'; }
  if (( rc == 0 )); then
    log "INFO" "audio: $out"
    state_set ".celebrationAudioNormalized = \"ok\" | .celebrationAudioReceipt = $(_receipt_json "$out")"
    return 0
  fi
  log "ERROR" "audio: NOT normal -- ${out:-normalizer produced no receipt}; the video is NOT placed"
  state_set ".celebrationAudioNormalized = \"failed\" | .celebrationAudioReceipt = $(_receipt_json "${out:-normalizer produced no receipt}")"
  return 1
}
# SK1-13: shared, concurrency-safe state_set (portable mkdir-mutex + stale-lock
# breaker) replaces the former unlocked jq->tmp->mv copy, so a resume-cron write
# can never lost-update a concurrent run-closeout write. See lib-closeout-state.sh.
# shellcheck source=lib-closeout-state.sh disable=SC1090,SC1091
if ! source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib-closeout-state.sh" 2>/dev/null; then
  # Fallback for an older bundle without the shared lib: unlocked atomic write.
  state_set() { local tmp; tmp=$(mktemp); jq "$1" "$STATE_FILE" > "$tmp" && mv "$tmp" "$STATE_FILE"; }
fi

# One KIE path: Skill 74 (upload, createTask, poll, download). See lib-kie74.sh.
# shellcheck source=lib-kie74.sh disable=SC1090,SC1091
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib-kie74.sh"

# ----------------------------------------------------------------------
# PUBLIC REFERENCE IMAGE RESOLUTION (2026-06-20 "Image fetch failed" fix)
#
# The video model (Gemini Omni via KIE) downloads each reference image from
# its OWN servers. So every reference MUST be a publicly reachable https URL.
# Two failure modes we have to defeat:
#   1. file:// / on-disk path  -> not reachable by anyone but this box.
#   2. ephemeral / flaky URL   -> e.g. a KIE tempfile.* that has expired or a
#      CDN the model backend intermittently cannot pull -> "Image fetch failed".
#
# Uploads and re-hosting go through Skill 74 (`upload --file` / `upload --url`, KIE temp-file service,
# durable ~3 day KIE-hosted https URL). KIE_UPLOAD_BASE / KIE_API_BASE remain test hooks only (lib-kie74.sh
# maps them to Skill 74's localhost-only KIE_LIVE_* hooks, so a harness can point the pipeline at a local mock).
# Re-host EVERY reference (even already-public ones) so the model always gets a
# fresh, first-party KIE URL? Default on -- this is what kills the recurring
# transient "Image fetch failed" on tempfile/CDN URLs. Set 0 to pass through
# already-public http(s) URLs unchanged.
ZHC_REHOST_PUBLIC_REFS="${ZHC_REHOST_PUBLIC_REFS:-1}"

# _is_local_path <str> -> 0 if it is a file:// URL or an on-disk path.
_is_local_path() {
  local u="$1"
  [[ "$u" == file://* ]] && return 0
  [[ "$u" == /* && -e "$u" ]] && return 0   # absolute path that exists on disk
  return 1
}

# _local_to_disk <str> -> strips file:// to a plain filesystem path on stdout.
_local_to_disk() {
  local u="$1"
  [[ "$u" == file://* ]] && u="${u#file://}"
  printf '%s' "$u"
}

# _upload_local_to_public <disk_path> -> echoes a public KIE URL (Skill 74 upload), or non-zero.
_upload_local_to_public() { kie74_upload_file "$(_local_to_disk "$1")"; }

# _rehost_url_to_public <http_url> -> echoes a fresh KIE-hosted URL (Skill 74 upload --url), or non-zero.
_rehost_url_to_public() { kie74_upload_url "$1"; }

# ensure_public_url <raw_ref> -> echoes a model-reachable https URL on stdout,
# or echoes nothing + returns non-zero if the ref cannot be made public (the
# caller then OMITS it rather than poisoning the request). Idempotent + cached.
ensure_public_url() {
  local raw="$1"
  [[ -z "$raw" || "$raw" == "null" ]] && return 1
  if _is_local_path "$raw"; then
    _upload_local_to_public "$raw" && return 0
    return 1
  fi
  if [[ "$raw" == http://* || "$raw" == https://* ]]; then
    if [[ "$ZHC_REHOST_PUBLIC_REFS" == "1" ]]; then
      # Re-host to a fresh first-party KIE URL. On failure, fall back to the
      # original URL (better to try the original than to drop the reference).
      local rehosted
      if rehosted="$(_rehost_url_to_public "$raw")"; then
        printf '%s' "$rehosted"
        return 0
      fi
      log "WARN" "ref: re-host failed for $raw; falling back to original public URL"
    fi
    printf '%s' "$raw"
    return 0
  fi
  # unknown scheme -> not usable
  log "WARN" "ref: unrecognized reference '$raw' (not file://, path, or http[s]); omitting"
  return 1
}

# FIX-S36-03 (idempotency guard): this generator is now invoked through
# run-closeout.sh's generate_rate_gate, which ALWAYS calls it (the old Step-4
# `celebrationVideoUrl already set` short-circuit was removed when the video was
# brought under the 8.5 gate). To avoid RE-SPENDING on the paid Veo/KIE backend
# on every resume-cron re-entry, self-skip when the video is already produced:
# a non-null celebrationVideoUrl AND a non-empty local mp4 on disk. The gate then
# rates the existing artifact instead of regenerating it. Mirrors the infographic
# generators' own "already populated -> skip" idempotency.
_existing_video_url=$(state_get '.celebrationVideoUrl')
if [[ -n "$_existing_video_url" && "$_existing_video_url" != "null" && -s "$LOCAL_MP4" ]]; then
  log "INFO" "celebration video already produced (url set + $LOCAL_MP4 present) -- skipping regeneration (idempotent; no paid re-spend)"
  # ORDER 4: a video produced before this fix was never normalized. Its bytes are
  # on disk, so bringing them to about -16 LUFS costs no credit and no render.
  _normalize_celebration_audio "$LOCAL_MP4" || exit 1
  exit 0
fi
# ORDER 4: a previous run kept the paid render because its master failed. Try
# the master again on those bytes before any new paid submit. No URL is invented:
# the local bytes are what the rating gate and the send path use.
if [[ -s "$LOCAL_MP4.unnormalized" && ! -s "$LOCAL_MP4" ]]; then
  log "INFO" "audio: retrying the master on the kept paid render $LOCAL_MP4.unnormalized (no new submit)"
  if mv -f "$LOCAL_MP4.unnormalized" "$LOCAL_MP4" \
     && _normalize_celebration_audio "$LOCAL_MP4" \
     && state_set ".celebrationVideoLocalPath = \"$LOCAL_MP4\""; then
    exit 0
  fi
  [[ -s "$LOCAL_MP4" ]] && mv -f "$LOCAL_MP4" "$LOCAL_MP4.unnormalized" 2>/dev/null
fi

# Skill 74 is required from here on (the idempotent skip above does not need it).
kie74_locate || exit 1

# BU-64: one call to closeout_facts.py replaces this script's own reads of the
# company name, owner, agent and industry.
CLOSEOUT_FACTS=$(python3 -B "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/closeout_facts.py" "$STATE_FILE" --json 2>/dev/null)
[[ -z "$CLOSEOUT_FACTS" ]] && CLOSEOUT_FACTS='{}'
facts_get() { printf '%s' "$CLOSEOUT_FACTS" | jq -r "$1 // empty" 2>/dev/null; }

COMPANY_NAME=$(facts_get '.companyName'); [[ -z "$COMPANY_NAME" ]] && COMPANY_NAME="Your Company"
OWNER_NAME=$(facts_get '.ownerName'); [[ -z "$OWNER_NAME" ]] && OWNER_NAME="the Owner"
AGENT_NAME=$(facts_get '.agentName'); [[ -z "$AGENT_NAME" ]] && AGENT_NAME="the CEO Agent"
INDUSTRY=$(facts_get '.industry'); [[ -z "$INDUSTRY" ]] && INDUSTRY="modern business"
INFOGRAPHIC1_URL=$(state_get '.infographic1Url')
# Read client logo URL from branding-questions.json capture (PRD step 4 -- logo fix)
LOGO_URL=$(state_get '.logoUrl // .logo_url')
[[ "$LOGO_URL" == "null" ]] && LOGO_URL=""
if [[ -z "$LOGO_URL" ]]; then
  # Fallback: search branding-questions.json in the workspace
  _branding_file=""
  for _bf in "$OC_ROOT/workspace/branding-questions.json" "$OC_ROOT/workspace/.branding-questions.json"; do
    [[ -f "$_bf" ]] && _branding_file="$_bf" && break
  done
  if [[ -n "$_branding_file" ]]; then
    LOGO_URL=$(jq -r '.logo_url // .logoUrl // .logo // empty' "$_branding_file" 2>/dev/null || true)
    [[ "$LOGO_URL" == "null" ]] && LOGO_URL=""
  fi
fi

# ----------------------------------------------------------------------
# Make every reference image PUBLIC before the video call (Image-fetch fix).
# After this block, INFOGRAPHIC1_URL / LOGO_URL are EITHER a model-reachable
# https URL OR empty (omitted). The on-disk org-chart PNG is preferred as the
# source for infographic1 when present, since it is a guaranteed-good local
# file we can upload, vs an already-ephemeral KIE tempfile URL.
# ----------------------------------------------------------------------
INFOGRAPHIC1_LOCAL=$(state_get '.infographic1LocalPath')

# Prefer the on-disk PNG (upload it) over a stale tempfile URL when available.
_inf1_src="$INFOGRAPHIC1_URL"
if [[ -n "$INFOGRAPHIC1_LOCAL" && "$INFOGRAPHIC1_LOCAL" != "null" && -s "$INFOGRAPHIC1_LOCAL" ]]; then
  _inf1_src="$INFOGRAPHIC1_LOCAL"
fi
# Preserve the ORIGINAL sources so an "image fetch failed" mid-job can re-host
# them to a fresh KIE URL and re-submit (see the retry loop below).
INF1_SRC_ORIG="$_inf1_src"
LOGO_SRC_ORIG="$LOGO_URL"

if [[ -n "$_inf1_src" && "$_inf1_src" != "null" ]]; then
  if _pub=$(ensure_public_url "$_inf1_src"); then
    log "INFO" "reference image infographic1 -> public URL: $_pub"
    INFOGRAPHIC1_URL="$_pub"
  else
    log "WARN" "reference image infographic1 could not be made public ('$_inf1_src'); OMITTING it from the video request (prompt-only render)"
    INFOGRAPHIC1_URL=""
  fi
else
  INFOGRAPHIC1_URL=""
fi

if [[ -n "$LOGO_URL" && "$LOGO_URL" != "null" ]]; then
  if _pub=$(ensure_public_url "$LOGO_URL"); then
    log "INFO" "reference image logo -> public URL: $_pub"
    LOGO_URL="$_pub"
  else
    log "WARN" "reference image logo could not be made public ('$LOGO_URL'); OMITTING it from the video request"
    LOGO_URL=""
  fi
fi

if [[ ! -f "$TEMPLATE" ]]; then
  log "ERROR" "video prompt template missing: $TEMPLATE"
  exit 1
fi

# Optional celebration audio (decision 4): one clip of 15s or less, made public like the
# images and passed as reference_audio_urls. Unusable -> dropped with a warning, never fatal.
CELEBRATION_AUDIO_URL=""
if [[ -n "${ZHC_CELEBRATION_AUDIO_URL:-}" && "${ZHC_CELEBRATION_AUDIO_URL}" != "null" ]]; then
  _asrc="$(_local_to_disk "$ZHC_CELEBRATION_AUDIO_URL")"
  _alen=""
  if [[ -f "$_asrc" ]] && command -v ffprobe >/dev/null 2>&1; then
    _alen=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$_asrc" 2>/dev/null || true)
  fi
  if [[ -n "$_alen" ]] && awk -v d="$_alen" 'BEGIN{exit !(d>15)}'; then
    log "WARN" "celebration audio is ${_alen}s (limit 15s); dropping it"
  elif _pub=$(ensure_public_url "$ZHC_CELEBRATION_AUDIO_URL"); then
    CELEBRATION_AUDIO_URL="$_pub"; log "INFO" "celebration audio -> public URL: $_pub"
  else
    log "WARN" "celebration audio could not be made public; dropping it"
  fi
fi
# The H3 routes need their own prompt; the Gemini one is refused below the 5,000-char floor.
if [[ ! -f "$TEMPLATE_H3" ]]; then
  log "ERROR" "H3 video prompt template missing: $TEMPLATE_H3"
  exit 1
fi

# BU-76: values are substituted literally, never through sed. A company name with
# `&` or `|` used to corrupt the prompt: sed treats `&` as the matched text in the
# replacement, and `|` ended the `s|..|..|g` delimiter early. _literal_replace is
# copied from generate-infographics.sh so both generators share one substitution.
_literal_replace() {  # <haystack> <needle> <replacement> -> stdout (literal)
  local needle="$2" repl="$3" out="" rest="$1"
  while [[ "$rest" == *"$needle"* ]]; do
    out+="${rest%%"$needle"*}$repl"
    rest="${rest#*"$needle"}"
  done
  printf '%s' "$out$rest"
}
build_prompt() {
  local p; p="$(cat "$1")"
  p="$(_literal_replace "$p" '{{COMPANY_NAME}}' "$COMPANY_NAME")"
  p="$(_literal_replace "$p" '{{OWNER_NAME}}'   "$OWNER_NAME")"
  p="$(_literal_replace "$p" '{{AGENT_NAME}}'   "$AGENT_NAME")"
  p="$(_literal_replace "$p" '{{INDUSTRY}}'     "$INDUSTRY")"
  printf '%s' "$p"
}
PROMPT="$(build_prompt "$TEMPLATE")"
PROMPT_H3="$(build_prompt "$TEMPLATE_H3")"

MODEL="${ZHC_CELEBRATION_VIDEO_MODEL:-${ZHC_VIDEO_MODEL:-minimax-h3/reference-to-video}}"
# An operator override keeps the old attempt order: that model twice, then veo3_fast.
OVERRODE=0
[[ -n "${ZHC_CELEBRATION_VIDEO_MODEL:-}${ZHC_VIDEO_MODEL:-}" ]] && OVERRODE=1

# Snap duration to a model-valid value for the model about to run.
snap_duration() {
  local m="$1" i="${ZHC_VIDEO_DURATION:-}"
  if [[ "$m" == minimax-h3/* ]]; then
    if [[ "$i" =~ ^[0-9]+$ ]] && (( i >= 4 && i <= 15 )); then DURATION="$i"; else
      DURATION="8"; [[ -n "$i" ]] && log "WARN" "ZHC_VIDEO_DURATION='$i' is not a whole number in the H3 range (4-15); using 8"
    fi
  elif [[ "$m" == "gemini-omni-video" ]]; then
    case "$i" in 4|6|8|10) DURATION="$i" ;; "") DURATION="8" ;;
      *) DURATION="8"; log "WARN" "ZHC_VIDEO_DURATION='$i' is not a Gemini Omni duration (4/6/8/10); using 8" ;; esac
  else
    case "$i" in 4|6|8) DURATION="$i" ;; "") DURATION="8" ;;
      *) DURATION="8"; log "WARN" "ZHC_VIDEO_DURATION='$i' is not a Veo duration (4/6/8); using 8" ;; esac
  fi
}

# The reference route needs at least one public picture; with none, attempt 1 is the text route.
H3_PRIMARY="minimax-h3/reference-to-video"
if [[ -z "$INFOGRAPHIC1_URL" && -z "$LOGO_URL" ]]; then
  H3_PRIMARY="minimax-h3/text-to-video"
  log "INFO" "no public reference image: first H3 attempt is $H3_PRIMARY"
fi
(( OVERRODE == 0 )) && MODEL="$H3_PRIMARY"
snap_duration "$MODEL"
PRIMARY_MODEL="$MODEL"

# ----------------------------------------------------------------------
# Request: Gemini Omni Video (default) or Veo 3.x (general-purpose fallback). Skill 74 runs it:
# validate against the model's live schema, submit to the path that schema declares, poll, save.
# ----------------------------------------------------------------------
# _ref_ok <url>: only a model-reachable http(s) URL is ever sent as a reference.
_ref_ok() { [[ "$1" == https://* || "$1" == http://* ]]; }

# _aspect16x9: 16:9 or 9:16 (validated); the H3 enum also carries "adaptive", unused here.
_aspect16x9() {
  local a="${ZHC_CELEBRATION_VIDEO_ASPECT:-16:9}"
  case "$a" in 16:9|9:16) printf '%s' "$a" ;;
    *) log "WARN" "ZHC_CELEBRATION_VIDEO_ASPECT='$a' not in [16:9, 9:16]; using 16:9"; printf '16:9' ;; esac
}

# build_request_h3 <reference-to-video|text-to-video>: the two H3 input shapes.
# reference carries reference_image_urls (org chart, then logo) and an optional audio clip;
# text is the prompt trio. Both send duration as a NUMBER and resolution 768P.
build_request_h3() {
  local route="$1" aspect imgs="[]" input_obj
  aspect="$(_aspect16x9)"
  PROMPT="$PROMPT_H3"
  if [[ "$route" == "reference-to-video" ]]; then
    _ref_ok "$INFOGRAPHIC1_URL" && imgs=$(jq -n --arg i "$INFOGRAPHIC1_URL" '[$i]')
    _ref_ok "$LOGO_URL" && imgs=$(printf '%s' "$imgs" | jq --arg l "$LOGO_URL" '. + [$l]')
    if [[ $(printf '%s' "$imgs" | jq 'length') -eq 0 ]]; then
      log "WARN" "submit: reference route needs a public picture and none is available"
      return 1
    fi
    if _ref_ok "$CELEBRATION_AUDIO_URL"; then
      input_obj=$(jq -n --arg prompt "$PROMPT" --argjson imgs "$imgs" --argjson auds "$(jq -n --arg a "$CELEBRATION_AUDIO_URL" '[$a]')" \
        --argjson dur "$DURATION" --arg aspect "$aspect" \
        '{prompt: $prompt, reference_image_urls: $imgs, reference_audio_urls: $auds,
          aspect_ratio: $aspect, duration: $dur, resolution: "768P"}')
    else
      input_obj=$(jq -n --arg prompt "$PROMPT" --argjson imgs "$imgs" --argjson dur "$DURATION" --arg aspect "$aspect" \
        '{prompt: $prompt, reference_image_urls: $imgs, aspect_ratio: $aspect, duration: $dur, resolution: "768P"}')
    fi
  else
    input_obj=$(jq -n --arg prompt "$PROMPT" --argjson dur "$DURATION" --arg aspect "$aspect" \
      '{prompt: $prompt, aspect_ratio: $aspect, duration: $dur, resolution: "768P"}')
  fi
  jq -n --arg model "minimax-h3/$route" --argjson input "$input_obj" '{model: $model, input: $input}'
}

build_request_gemini_omni() {
  # v10.X.4: KIE rejects requests without aspect_ratio with 422 "Aspect ratio
  # only supports [16:9, 9:16]". Always inject one. Env override is validated
  # to those two values to avoid round-tripping a 422 back to the operator.
  local aspect="${ZHC_CELEBRATION_VIDEO_ASPECT:-16:9}"
  case "$aspect" in
    16:9|9:16) ;;
    *)
      log "WARN" "ZHC_CELEBRATION_VIDEO_ASPECT='$aspect' not in [16:9, 9:16]; falling back to 16:9"
      aspect="16:9"
      ;;
  esac
  # KIE gemini-omni-video requires duration as a STRING ("8"), not an integer - returns error otherwise (verified 2026-05-27).
  # We use jq --arg (NOT --argjson) for duration so it is always emitted as a
  # quoted JSON string. aspect_ratio stays "16:9" (validated above).
  # PRD step 4: audio flag added to primary Gemini Omni body (was absent before,
  # only the Veo fallback had generate_audio). Logo URL composited when available.
  local input_obj
  # Build image_urls array: infographic first, then logo if available.
  # HARD RULE (Image-fetch fix): ONLY public http(s) URLs are ever placed here.
  # By this point ensure_public_url() has already converted file://, on-disk
  # paths, and flaky tempfile URLs into durable, model-reachable URLs (or emptied
  # them). This guard is belt-and-suspenders: any value that is not http(s) --
  # a file://, a bare path, an unknown scheme -- is NEVER sent to the model, so
  # the model can never be handed an unfetchable reference. (https is strongly
  # preferred; a plain-http public URL is still model-reachable, so we keep it
  # but warn.)
  local img_urls_arr="[]"
  PROMPT="$(build_prompt "$TEMPLATE")"
  if _ref_ok "$INFOGRAPHIC1_URL"; then
    [[ "$INFOGRAPHIC1_URL" == http://* ]] && log "WARN" "submit: infographic reference is plain http (https preferred): $INFOGRAPHIC1_URL"
    img_urls_arr=$(jq -n --arg img "$INFOGRAPHIC1_URL" '[$img]')
  elif [[ -n "$INFOGRAPHIC1_URL" && "$INFOGRAPHIC1_URL" != "null" ]]; then
    log "WARN" "submit: dropping non-public infographic reference '$INFOGRAPHIC1_URL' (model cannot fetch it)"
  fi
  if _ref_ok "$LOGO_URL"; then
    [[ "$LOGO_URL" == http://* ]] && log "WARN" "submit: logo reference is plain http (https preferred): $LOGO_URL"
    img_urls_arr=$(echo "$img_urls_arr" | jq --arg logo "$LOGO_URL" '. + [$logo]')
  elif [[ -n "$LOGO_URL" && "$LOGO_URL" != "null" ]]; then
    log "WARN" "submit: dropping non-public logo reference '$LOGO_URL' (model cannot fetch it)"
  fi
  if [[ $(echo "$img_urls_arr" | jq 'length') -gt 0 ]]; then
    input_obj=$(jq -n \
      --arg prompt "$PROMPT" \
      --argjson imgs "$img_urls_arr" \
      --arg dur "$DURATION" \
      --arg aspect "$aspect" \
      '{prompt: $prompt, image_urls: $imgs, duration: $dur, aspect_ratio: $aspect, generate_audio: true}')
  else
    input_obj=$(jq -n \
      --arg prompt "$PROMPT" \
      --arg dur "$DURATION" \
      --arg aspect "$aspect" \
      '{prompt: $prompt, duration: $dur, aspect_ratio: $aspect, generate_audio: true}')
  fi
  jq -n --arg model "$MODEL" --argjson input "$input_obj" '{model: $model, input: $input}'
}

build_request_veo() {
  PROMPT="$(build_prompt "$TEMPLATE")"
  jq -n \
    --arg model "$MODEL" \
    --arg prompt "$PROMPT" \
    --argjson duration "$DURATION" \
    '{model: $model, input: {prompt: $prompt, aspect_ratio: "9:16", duration: $duration, generate_audio: true}}'
}

# run_video_job <request_json>: Skill 74 `run` (submit, wait, save the MP4). Sets JOB_JSON and
# result_url / task_id. Returns 0 on success, 2 on a transient "image fetch failed" (caller re-hosts and
# re-submits), 1 otherwise.
run_video_job() {
  local req_file="$1" msg
  JOB_DIR="$(mktemp -d "${TMPDIR:-/tmp}/zhc-video-job.XXXXXX")"
  JOB_JSON=""
  if JOB_JSON=$(kie74_run "$req_file" "$JOB_DIR" "${ZHC_VIDEO_POLL_TIMEOUT_SEC:-1800}"); then
    return 0
  fi
  msg=$(_kie74_error "$JOB_JSON")
  # "Image fetch failed" (and kin) are TRANSIENT on the model side: the backend couldn't pull a reference
  # image this time. Signal the outer retry loop (rc=2) so it RE-SUBMITS -- the references are already
  # public and get re-hosted to a fresh KIE URL on the next ensure step.
  if echo "$msg" | grep -qiE 'image fetch failed|fetch.*image|failed to (fetch|download|load).*(image|url)|image.*(download|fetch).*fail'; then
    log "WARN" "$MODEL job: transient image-fetch failure ('$msg') -- signalling re-submit"
    return 2
  fi
  log "ERROR" "$MODEL job failed: $msg"
  return 1
}

# ----------------------------------------------------------------------
# Retry loop. Default order: H3 reference (or text), H3 text, Gemini Omni.
# Override order: the named model twice, then veo3_fast.
# ----------------------------------------------------------------------
# next_model <attempt>: pick this attempt's model.
next_model() {
  local a="$1"
  if (( OVERRODE == 1 )); then
    (( a == 3 )) && { MODEL="veo3_fast"; log "INFO" "attempt $a: falling back to $MODEL"; }
    return 0
  fi
  case "$a" in
    1) MODEL="$H3_PRIMARY" ;;
    2) MODEL="minimax-h3/text-to-video" ;;
    3) MODEL="gemini-omni-video" ;;
  esac
  log "INFO" "attempt $a: using $MODEL"
}
# Inter-attempt backoff base (seconds): sleep grows as BASE**attempt. Overridable
# so the test harness can run with no real waits; production keeps 4 (4s,16s,64s).
ZHC_VIDEO_RETRY_BACKOFF_BASE="${ZHC_VIDEO_RETRY_BACKOFF_BASE:-4}"
attempt=0
result_url=""
SAVED_MP4=""
while (( attempt < 3 )); do
  attempt=$((attempt + 1))
  next_model "$attempt"
  snap_duration "$MODEL"

  log "INFO" "attempt $attempt/3: submitting video job model=$MODEL duration=${DURATION}s (Skill 74)"
  REQ_FILE="$(mktemp "${TMPDIR:-/tmp}/zhc-video-req.XXXXXX")"
  case "$MODEL" in
    minimax-h3/reference-to-video) build_request_h3 reference-to-video > "$REQ_FILE" || { rm -f "$REQ_FILE"; REQ_FILE=""; } ;;
    minimax-h3/text-to-video)      build_request_h3 text-to-video      > "$REQ_FILE" ;;
    gemini-omni-video)             build_request_gemini_omni           > "$REQ_FILE" ;;
    veo3|veo3_fast)                build_request_veo                   > "$REQ_FILE" ;;
  esac
  if [[ -z "$REQ_FILE" ]]; then
    job_rc=1
  else
    run_video_job "$REQ_FILE"; job_rc=$?
    rm -f "$REQ_FILE"
  fi
  if (( job_rc == 0 )); then
    result_url=$(printf '%s' "$JOB_JSON" | jq -r '.result_urls[0] // empty' 2>/dev/null)
    SAVED_MP4=$(printf '%s' "$JOB_JSON" | jq -r '.saved_paths[0] // empty' 2>/dev/null)
  elif (( job_rc == 2 )); then
    # rc=2 -> transient "image fetch failed": the model couldn't pull a reference. Re-host the ORIGINAL
    # references to brand-new public KIE URLs so the next submit hands the model fresh, fetchable URLs.
    log "WARN" "attempt $attempt: image-fetch transient; re-hosting references to fresh public URLs before re-submit"
    if [[ -n "$INF1_SRC_ORIG" && "$INF1_SRC_ORIG" != "null" ]]; then
      if _pub=$(ensure_public_url "$INF1_SRC_ORIG"); then INFOGRAPHIC1_URL="$_pub"; else INFOGRAPHIC1_URL=""; fi
    fi
    if [[ -n "$LOGO_SRC_ORIG" && "$LOGO_SRC_ORIG" != "null" ]]; then
      if _pub=$(ensure_public_url "$LOGO_SRC_ORIG"); then LOGO_URL="$_pub"; else LOGO_URL=""; fi
    fi
  fi

  if [[ -n "$result_url" && "$result_url" != "null" && -s "$SAVED_MP4" ]]; then
    log "INFO" "attempt $attempt: success remote-url=$result_url"
    break
  fi
  log "WARN" "attempt $attempt: did not produce a usable video"
  result_url=""
  rm -rf "${JOB_DIR:-/nonexistent-zhc}" 2>/dev/null
  sleep $(( ZHC_VIDEO_RETRY_BACKOFF_BASE ** attempt ))
done

if [[ -z "$result_url" ]]; then
  log "ERROR" "all attempts exhausted; no celebration video produced"
  exit 1
fi

# ----------------------------------------------------------------------
# CRITICAL: the MP4 bytes must be on disk so the Telegram step can upload.
# (Telegram cannot inline-render a tempfile.aiquickdraw.com URL because the
# CDN serves it with content-disposition: attachment.) Skill 74 already saved the file; move it into place.
# ----------------------------------------------------------------------
log "INFO" "placing celebration video bytes at $LOCAL_MP4"
if ! mv -f "$SAVED_MP4" "$LOCAL_MP4"; then
  log "ERROR" "failed to place the saved celebration video at $LOCAL_MP4"
  exit 1
fi
rm -rf "${JOB_DIR:-/nonexistent-zhc}" 2>/dev/null
if [[ ! -s "$LOCAL_MP4" ]]; then
  log "ERROR" "downloaded video file is empty at $LOCAL_MP4"
  exit 1
fi

# ORDER 4: master the soundtrack to phone loudness on the bytes that are placed
# as celebrationVideoLocalPath (and later uploaded to GHL), so nothing downstream
# can carry a quiet video. A file that cannot be normalized or verified is NOT
# placed as the deliverable; the reason is on the box and the run exits non-zero.
# The PAID bytes are kept under their own name so the next resume retries the
# master on them instead of buying a new render (Trevor's rule: this step spends
# no kie.ai credit and never regenerates a video it already has).
_normalize_celebration_audio "$LOCAL_MP4" || {
  if [[ -s "$LOCAL_MP4" ]]; then
    _unnormalized="$LOCAL_MP4.unnormalized"
    mv -f "$LOCAL_MP4" "$_unnormalized" 2>/dev/null \
      && log "WARN" "audio: the paid render is kept at $_unnormalized for the next resume's master; it is never placed or sent as-is"
  fi
  exit 1
}

# Soft-verify it's actually MP4 / ISO Media. We don't fail hard on this
# because `file` may not be installed on every container - but we log it.
if command -v file >/dev/null 2>&1; then
  FTYPE=$(file -b "$LOCAL_MP4" 2>/dev/null || true)
  log "INFO" "downloaded file type: $FTYPE"
  case "$FTYPE" in
    *"ISO Media"*|*"MP4"*|*"mp4"*) ;;
    *) log "WARN" "downloaded file does not look like MP4: $FTYPE" ;;
  esac
fi

state_set ".celebrationVideoUrl = \"$result_url\" | .celebrationVideoLocalPath = \"$LOCAL_MP4\" | .celebrationVideoModel = \"$PRIMARY_MODEL\""
log "INFO" "wrote celebrationVideoUrl=$result_url + celebrationVideoLocalPath=$LOCAL_MP4 to state"
exit 0
