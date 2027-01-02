#!/usr/bin/env bash
#
# podbean_publish.sh
# Podcast Production Engine, Step 15: publish one produced episode to the
# client's Podbean channel (their show under BlackCEO's single host account)
# and capture the permalink.
#
# CREDENTIAL MODEL (read this first): BlackCEO HOSTS every client's show under
# his ONE Podbean account, so the Podbean OAuth app client_id/client_secret are
# BlackCEO's SINGLE shared app - never the client's, never asked from the client.
# The ONLY per-client Podbean value is the Channel ID (PODBEAN_PODCAST_ID), which
# selects the show and is not a secret. Three modes, selected per box
# (precedence PROXY, then BROKER, then LOCAL - S58-U14):
#   PROXY (new fleet default): PODBEAN_PUBLISH_WEBHOOK_URL + PODBEAN_PUBLISH_TOKEN
#     are set; n8n performs the ENTIRE publish server-side (download audio/image,
#     upload to Podbean, create the episode) and returns the permalink
#     synchronously. This box never holds a Podbean app secret, only the
#     shared publish-proxy token, which is a webhook credential, not a
#     Podbean credential.
#   BROKER (previous fleet default; still supported): PODBEAN_BROKER_WEBHOOK_URL +
#     PODBEAN_BROKER_TOKEN are set; this box holds NO Podbean app secret. The n8n
#     Podbean credential broker (config/n8n/podbean-broker.workflow.json) mints a
#     Channel-scoped access token server-side and returns it. Nothing to leak here.
#   LOCAL (operator's OWN box fallback only): PODBEAN_CLIENT_ID + PODBEAN_CLIENT_SECRET
#     resolve from the operator env and this script mints the token directly.
#
# Design references:
#   PRD.md Section 5, Step 15 (canonical 18-step pipeline)
#   35-social-media-planner/references/playbook.md Section 15 (the proven
#     Podbean flow, here productionized into direct Podbean API calls instead
#     of the legacy n8n webhook)
#   design/webhook-design.md Section 3.4 (double-publish guard: re-read the
#     ledger and skip when podbean_permalink is already set)
#   design/ghl-design.md Section (preconditions: publish precedes link-back;
#     the permalink written to contact.podcast_survey_episode_url is Step 16,
#     owned by the Convert and Flow field layer, NOT by this script)
#
# What this script does (and only this):
#   1. Idempotency guard. If the job ledger already holds a permalink, skip
#      the whole publish and re-emit the existing permalink.
#   2. Obtain a Channel-scoped OAuth access token: from the n8n Podbean broker
#      (broker mode, BlackCEO's shared app stays in n8n) or, on the operator's
#      own box only, via a local client_credentials mint.
#   3. Isolation check (local mode): confirm the target podcast_id belongs to the
#      host account (never commingle, never publish to another channel). In broker
#      mode the broker mints a token already scoped to the requested Channel ID.
#   4. Episode number = existing episode count + 1.
#   5. Authorize and upload the mastered MP3 (and the finalized cover) via
#      files/uploadAuthorize plus a presigned PUT.
#   6. Create the episode: title appends "Inspired by" plus the speaker name;
#      status publish, or scheduled (Podbean status future with a
#      publish_timestamp) when the release date is in the future.
#   7. Capture the permalink and record it through podcast_state.py (the sole
#      state writer) when available; always emit a machine-readable result.
#
# Verified Podbean API shapes (OpenAPI plus a working client_credentials
# reference client; live token-header and endpoint probe belongs to Wave 0.5
# and the canary where real client credentials exist):
#   POST https://api.podbean.com/v1/oauth/token          (HTTP Basic, form grant_type=client_credentials)
#   GET  https://api.podbean.com/v1/podcasts             (?access_token=...)
#   GET  https://api.podbean.com/v1/episodes             (?access_token=...&offset=0&limit=1 -> .count)
#   GET  https://api.podbean.com/v1/files/uploadAuthorize(?access_token=...&content_type=...&filename=...&filesize=...)
#        -> { presigned_url, file_key, expire_at }; then PUT the bytes to presigned_url
#   POST https://api.podbean.com/v1/episodes             (?access_token=...; form title,content,status,type,
#        media_key,logo_key,episode_number[,publish_timestamp]) -> { episode: { permalink_url, id, ... } }
#
# HARD RULES honored here:
#   - Never print, echo, or log a secret value. Credentials are referenced by
#     label only; access tokens and presigned URLs are passed to curl through
#     an in-memory config (process substitution with builtin printf), never in
#     argv (no ps exposure) and never on disk. Any diagnostic text is redacted.
#   - MOVE IN SILENCE: this script emits operator-facing diagnostics on stderr
#     and one machine-readable JSON result on stdout only. It sends zero
#     client-facing messages (no SMS, email, Telegram, or workflow enrollment).
#   - No em dash characters and no triple backtick fences anywhere, including
#     in the emitted JSON result.
#   - This script makes no language-model call at all, so it ships no build-time
#     model id, provider, package, key, or host; the runtime-model guard passes
#     by construction.
#
set -euo pipefail

# Production endpoint. PODBEAN_API_BASE exists only so the canary and the test
# harness can point the same code at a mock; unset in production it is the real
# Podbean API, so shipped behavior is unchanged.
readonly PODBEAN_API="${PODBEAN_API_BASE:-https://api.podbean.com/v1}"
readonly RETRIES=3
readonly CURL_MAX_TIME=180
# U036: bounded exponential backoff for transient Podbean API errors (429, 5xx,
# network timeout). Delay for attempt N is BACKOFF_BASE * 2^(N-1), capped at
# BACKOFF_CAP seconds: 2s, 4s, 8s by default - never unbounded.
# PODBEAN_RETRY_BASE_DELAY exists only so the test harness can shrink the
# sleeps; unset in production it is 2, so shipped behavior is unchanged.
readonly BACKOFF_BASE="${PODBEAN_RETRY_BASE_DELAY:-2}"
readonly BACKOFF_CAP=8
# publish-proxy mode (S58-U14): a distinct exit code for the ONE refusal reason
# that is a client-facing business state, not an error - so the caller can
# detect "not in good standing" without parsing JSON.
readonly EXIT_BLOCKED_STANDING=3
# U036: a distinct exit code for a TRANSIENT Podbean API failure (429, 5xx, or
# network timeout) that survived the full retry budget. Distinct from exit 1
# (terminal: bad credentials, rejected request, usage error) so the engine can
# re-queue the job instead of treating a Podbean outage as a permanent failure.
readonly EXIT_TRANSIENT=5
# A publish that reached Podbean but was never confirmed (readback failed, or
# the outcome is still unknown) is neither a success nor a transient error: it
# must never be re-queued or retried blindly, so it gets its own exit code.
readonly EXIT_UNKNOWN=6

# ------------------------------------------------------------------ logging --
# stderr is the operator channel. Secret values are never passed here.
log()  { printf '%s podbean_publish %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }
die()  { log "ERROR: $*"; exit 1; }
# U036: die with the distinct transient-failure exit code, so the engine can
# tell "Podbean is down / rate-limiting us, re-queue" from "this request is
# permanently wrong, do not retry".
die_transient() { log "ERROR (transient): $*"; exit "$EXIT_TRANSIENT"; }

# U036: is this HTTP status a TRANSIENT Podbean API error worth retrying?
# 429 (rate limit) and any 5xx (server error) are transient; 401/403/404 and
# every other 4xx are TERMINAL (a retry can never change the verdict). A blank
# or "000" code means curl never got a status line (network timeout / DNS /
# connection refused) - also transient.
is_transient_code() {
  case "$1" in
    ""|000)        return 0 ;;
    429)           return 0 ;;
    5[0-9][0-9])   return 0 ;;
    *)             return 1 ;;
  esac
}

# U036: bounded exponential backoff delay for a 1-based attempt number:
# BACKOFF_BASE * 2^(attempt-1), capped at BACKOFF_CAP. Default base 2 yields
# 2s, 4s, 8s for attempts 1, 2, 3 - never unbounded.
backoff_delay() {
  local attempt="$1" d
  d=$(( BACKOFF_BASE * (1 << (attempt - 1)) ))
  [ "$d" -gt "$BACKOFF_CAP" ] && d="$BACKOFF_CAP"
  printf '%s' "$d"
}

# Redact known secret substrings from any text before it is shown. The secret
# values themselves are only used as a replacement target, never printed.
redact() {
  local s="$1"
  [ -n "${PODBEAN_CLIENT_ID:-}" ]     && s="${s//${PODBEAN_CLIENT_ID}/[REDACTED_CLIENT_ID]}"
  [ -n "${PODBEAN_CLIENT_SECRET:-}" ] && s="${s//${PODBEAN_CLIENT_SECRET}/[REDACTED_CLIENT_SECRET]}"
  [ -n "${PODBEAN_BROKER_TOKEN:-}" ]  && s="${s//${PODBEAN_BROKER_TOKEN}/[REDACTED_BROKER_TOKEN]}"
  [ -n "${ACCESS_TOKEN:-}" ]          && s="${s//${ACCESS_TOKEN}/[REDACTED_TOKEN]}"
  [ -n "${PODBEAN_PUBLISH_TOKEN:-}" ] && s="${s//${PODBEAN_PUBLISH_TOKEN}/[REDACTED_PUBLISH_TOKEN]}"
  printf '%s' "$s"
}

# ------------------------------------------------------------------- helpers --
usage() {
  cat >&2 <<'USAGE'
Usage: podbean_publish.sh --audio <mp3> --title <base title> [options]

Required environment (values are never printed):
  PODBEAN_PODCAST_ID      the client's Podbean Channel ID (podcast_id) - the ONLY
                          per-client Podbean value; selects the show under
                          BlackCEO's single host account; not a secret. Required
                          in BOTH modes.
  Precedence when more than one mode's variables are set: PROXY, then BROKER,
  then LOCAL (S58-U14). PROXY is the new fleet default (Section 2 of the S58
  server-side-publish spec):
  PODBEAN_PUBLISH_WEBHOOK_URL  n8n publish-proxy webhook (non-secret; e.g.
                          https://main.blackceoautomations.com/webhook/podbean-publish)
  PODBEAN_PUBLISH_TOKEN   shared header token for the proxy (X-Podcast-Publish-Token)
  PODCAST_CLIENT_LAST_NAME  the client's last name (proxy identity tuple, with email)
  PODCAST_CLIENT_EMAIL      the client's email (proxy identity tuple, with last name)
  PODCAST_CLIENT_FIRST_NAME optional; display only, never used for authorization
  Then EITHER broker mode (fleet default; no Podbean secret on this box):
  PODBEAN_BROKER_WEBHOOK_URL  n8n Podbean broker webhook (e.g.
                          https://main.blackceoautomations.com/webhook/podbean-broker)
  PODBEAN_BROKER_TOKEN    low-privilege shared token for the broker (X-Podbean-Broker-Token)
  OR local mode (operator's OWN box fallback only - BlackCEO's SINGLE shared app):
  PODBEAN_CLIENT_ID       BlackCEO shared Podbean app client id
  PODBEAN_CLIENT_SECRET   BlackCEO shared Podbean app client secret

Required arguments:
  --audio <path>          mastered MP3 to publish (must exist)
  --title <text>          base episode title (immutable from the blueprint step)

Common options:
  --cover <path>          finalized cover image (jpeg or png); becomes logo_key
  --audio-url <url>       HTTPS URL to the mastered MP3 (Step 14 output). REQUIRED
                          in proxy mode only (n8n downloads from this URL); ignored
                          in broker/local mode.
  --image-url <url>       HTTPS URL to the cover (Step 14 output). REQUIRED in
                          proxy mode only; ignored in broker/local mode.
  --speaker <name>        speaker or guest name; appends "Inspired by <name>" to the title
  --description <text>    show notes (plain text or html, kept under 3000 chars).
                          REQUIRED for a real publish (>= PODBEAN_MIN_DESCRIPTION_LEN,
                          default 200 chars); Step 12.5 drafts it and records it in
                          the ledger. --status draft / --draft / --test fall back to
                          the title stub for verification only.
  --release-date <when>   contact.date_for_release (ISO 8601 or unix seconds);
                          a future value schedules the episode instead of publishing now
  --status <value>        force publish | draft | future (default derives from --release-date)
  --type <value>          public | premium | private (default public); refused
                          in proxy mode for private/premium (the v2 payload has
                          no type field and the proxy publishes public only)
  --draft                 U044: create a Podbean DRAFT episode (status=draft)
                          instead of publishing, for full end-to-end verification
                          without going live. The draft is verified (fetched back)
                          and then deleted so it never accumulates on the feed.
                          Wins over --status/--release-date. Refused in proxy mode
                          (the n8n v2 payload has no draft field, so n8n would
                          publish live; use --dry-run or --test instead).
  --episode-type <value>  full | trailer | bonus (default full); the Podbean
                          episode type. Pre-flight validated against the allowed
                          set (U037) before any API call.
  --explicit <value>      clean | explicit (default clean); the Podbean content
                          rating. Sent as explicit in the publish-proxy payload
                          and as content_explicit in broker/local create.
                          Refused with a clear reason when the value is
                          neither clean nor explicit.
  --mode <mode>           pick the show BY MODE instead of trusting a payload
                          podcast_id: personal_podcast_style selects
                          PODBEAN_PODCAST_ID (the personal show),
                          interview_style_podcast selects
                          PODBEAN_PODCAST_ID_<SHOW_SLUG>. Resolved from the box
                          env AFTER the secrets load and exported as
                          PODBEAN_PODCAST_ID for the rest of the run. Fails
                          closed when that mode's variable is unset (the
                          resolver never borrows the other show's channel).
                          Omit for unchanged behavior.
  --show-name <name>      the interview show name used to build
                          PODBEAN_PODCAST_ID_<SHOW_SLUG> for --mode
                          interview_style_podcast (ignored for personal mode).

Idempotency and state (Step 15 double-publish guard):
  --ledger <path>         job ledger json; if it already holds a non-null
                          podbean_permalink, this script skips and re-emits it
  --job-id <id>           records the permalink via podcast_state.py output ...
  --state-writer <path>   path to podcast_state.py (default: sibling in this dir)
  --out <path>            also write the json result to this file

Safety:
  --test                  test run: validate and short-circuit BEFORE any Podbean
                          call (matches the ledger `test` state; never touches Podbean)
  --dry-run               resolve token and episode number but do not upload or
                          create; prints the plan (used by the canary to prove wiring)
  -h, --help              this text
USAGE
}

# filesize in bytes, portable across BSD (macOS) and GNU stat.
filesize() {
  local f="$1"
  stat -f%z "$f" 2>/dev/null || stat -c%s "$f" 2>/dev/null || die "cannot stat $f"
}

# Convert an ISO 8601 string or a unix-seconds value to unix seconds.
# An explicit UTC offset (or trailing Z) is honored exactly, so the release
# moment does not shift with the box timezone or DST on BSD/macOS date. A naive
# timestamp is read in the box's local timezone, as before.
to_epoch() {
  local v="$1"
  if [[ "$v" =~ ^[0-9]+$ ]]; then printf '%s' "$v"; return 0; fi
  python3 -c '
import datetime, sys
s = sys.argv[1].strip()
if s.endswith(("Z", "z")):
    s = s[:-1] + "+00:00"
try:
    dt = datetime.datetime.fromisoformat(s)
except ValueError:
    sys.exit(1)
if dt.tzinfo is None:
    dt = dt.astimezone()
print(int(dt.timestamp()))
' "$v" 2>/dev/null
}

# URL-encode a single component (non-secret inputs only).
urlenc() { python3 -c 'import urllib.parse,sys; print(urllib.parse.quote(sys.argv[1], safe=""))' "$1"; }

# Content type from a filename extension.
content_type_for() {
  case "${1##*.}" in
    mp3|MP3)   printf 'audio/mpeg' ;;
    m4a|M4A)   printf 'audio/mp4' ;;
    wav|WAV)   printf 'audio/wav' ;;
    jpg|jpeg|JPG|JPEG) printf 'image/jpeg' ;;
    png|PNG)   printf 'image/png' ;;
    *)         printf 'application/octet-stream' ;;
  esac
}

# U037: Podbean episode-metadata field limits. Pre-flight bounds so an
# over-length / invalid field is rejected HERE with a clear message, not by a
# cryptic API rejection after the upload. The show-notes limit matches the
# documented "kept under 3000 chars" contract (usage text, line ~150); the
# episode-type set is the Podbean episode type vocabulary.
readonly PODBEAN_MAX_DESCRIPTION_LEN="${PODBEAN_MAX_DESCRIPTION_LEN:-3000}"
# U048: minimum description floor. Step 12.5 (SHOW NOTES) drafts thorough show
# notes (800-2500 chars); a description shorter than this floor is a stub (the
# old silent title-substitution produced exactly a one-line description). A
# publish-proxy run must never send a stub to Podbean. Mirrors the >= 200-char
# rule in podcast_state.py MIN_EPISODE_DESCRIPTION_LEN so the state gate and the
# publish script enforce the same floor.
readonly PODBEAN_MIN_DESCRIPTION_LEN="${PODBEAN_MIN_DESCRIPTION_LEN:-200}"
readonly PODBEAN_MAX_TITLE_LEN="${PODBEAN_MAX_TITLE_LEN:-200}"
readonly PODBEAN_EPISODE_TYPES="full trailer bonus"

# validate_episode_metadata <title> <description> <episode_type> [stub_ok]
#   Pre-flight bounds/content checks run BEFORE any Podbean API call. Dies with
#   a clear message on:
#     - show notes (description) shorter than PODBEAN_MIN_DESCRIPTION_LEN when
#       stub_ok is not 1 (a stub description -- Step 12.5 produced the real show
#       notes, so a short one is an upstream defect, not a publishable input);
#     - show notes (description) longer than PODBEAN_MAX_DESCRIPTION_LEN;
#     - title longer than PODBEAN_MAX_TITLE_LEN;
#     - an episode type outside PODBEAN_EPISODE_TYPES (full/trailer/bonus).
#   stub_ok=1 (draft / --test / --status draft verification runs) permits a
#   short stub description; a real publish always enforces the minimum floor.
#   Returns 0 (proceeds) when every field is within bounds. Never makes a network
#   call. Lengths are counted in characters (wc -m), matching the "chars" contract.
validate_episode_metadata() {
  local title="$1" description="$2" episode_type="${3:-full}" stub_ok="${4:-0}"
  local desc_len title_len

  desc_len="$(printf '%s' "$description" | wc -m | tr -d ' ')"
  if [ "$stub_ok" != "1" ] && [ "$desc_len" -lt "$PODBEAN_MIN_DESCRIPTION_LEN" ]; then
    die "pre-flight: show notes are only ${desc_len} chars, below the minimum of ${PODBEAN_MIN_DESCRIPTION_LEN}; Step 12.5 produced a real description -- a stub (or the title fallback) must never be published"
  fi
  if [ "$desc_len" -gt "$PODBEAN_MAX_DESCRIPTION_LEN" ]; then
    die "pre-flight: show notes are ${desc_len} chars, over the Podbean limit of ${PODBEAN_MAX_DESCRIPTION_LEN}; shorten the --description before publishing (the API would reject this)"
  fi

  title_len="$(printf '%s' "$title" | wc -m | tr -d ' ')"
  if [ "$title_len" -gt "$PODBEAN_MAX_TITLE_LEN" ]; then
    die "pre-flight: episode title is ${title_len} chars, over the Podbean limit of ${PODBEAN_MAX_TITLE_LEN}; shorten the --title before publishing (the API would reject this)"
  fi

  case " $PODBEAN_EPISODE_TYPES " in
    *" $episode_type "*) : ;;  # allowed episode type
    *) die "pre-flight: episode type '${episode_type}' is not allowed; must be one of:$(printf ' %s' $PODBEAN_EPISODE_TYPES) (the API would reject this)" ;;
  esac

  return 0
}

# Extract a value from a JSON document supplied on stdin. Args are a key path
# walked through nested objects. Kept in-memory (no here-string temp file) so a
# token-bearing body never lands on disk.
json_field() {
  python3 -c '
import json,sys
try:
    d = json.load(sys.stdin)
except Exception:
    print(""); sys.exit(0)
for k in sys.argv[1:]:
    d = d.get(k) if isinstance(d, dict) else None
    if d is None:
        break
print("" if d is None else d)
' "$@"
}

# Read one field from a ledger file (safe to touch disk; the ledger is not a secret).
ledger_field() {
  local file="$1" key="$2"
  [ -f "$file" ] || { printf ''; return 0; }
  json_field "$key" < "$file"
}

# Look for the episode carrying this job's marker in an episodes list on stdin
# (arg1 = marker). Prints one tab-separated line: id, status, permalink_url,
# episode_number for the first match; prints nothing when none matches.
existing_job_episode() {
  python3 -c '
import json, sys
marker = sys.argv[1]
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(0)
eps = d.get("episodes") if isinstance(d, dict) else None
if not isinstance(eps, list):
    sys.exit(0)
for ep in eps:
    if not isinstance(ep, dict):
        continue
    blob = str(ep.get("content") or "") + "\n" + str(ep.get("title") or "")
    if marker not in blob:
        continue
    print("\t".join([str(ep.get("id") or ""), str(ep.get("status") or ""),
                     str(ep.get("permalink_url") or ""), str(ep.get("episode_number") or "")]))
    sys.exit(0)
sys.exit(0)
' "$1"
}

# U2.4 (2026-08-04, master plan unit 2.4): a job that was advanced with
# --force-waiver must NEVER trigger a publish webhook. The waiver is recorded as
# a podcast_job_events row with a note of the form
#   "required-outputs WAIVED via --force-waiver [reason: ...]"
# which podcast_state.py `get --job-id` returns (JSON, force_json=true). Returns 0
# (true) when ANY event carries a --force-waiver marker, 1 (false) otherwise.
# Fails LOUD on an unreadable state writer or an unresolvable job: an unverifiable
# waiver state must fail closed, never silently proceed.
job_was_waived() {
  local job_id="$1" sw="$2" out
  [ -n "$job_id" ] || return 1
  if [ ! -f "$sw" ]; then
    log "job_was_waived: state writer not found: $sw; FAILING CLOSED (waiver state unverifiable)"
    return 0
  fi
  out="$(python3 "$sw" get --job-id "$job_id" 2>/dev/null || true)"
  if [ -z "$out" ]; then
    log "job_was_waived: no job data for ${job_id}; FAILING CLOSED (waiver state unverifiable)"
    return 0
  fi
  # The `get` output is JSON with an events array. Look for a --force-waiver marker
  # in any event's note.
  printf '%s' "$out" | grep -q -- '--force-waiver' && return 0
  printf '%s' "$out" | grep -qi 'waived via' && return 0
  return 1
}

# U2.4 hard gate: refuse to assemble or send a publish payload when the job's
# ledger/state shows a --force-waiver was used. Waived jobs must never publish.
# Accepts --job-id, the state writer path, and a caller label for the error message.
assert_not_waived() {
  local job_id="$1" sw="$2" label="$3" waived
  [ -n "$job_id" ] || return 0   # no job id => nothing to check (test/dry-run callers)
  if job_was_waived "$job_id" "$sw"; then
    die "refusing to publish: job ${job_id} was advanced with --force-waiver (${label}). A waived job must never trigger a publish webhook. Re-run the pipeline without the waiver, or fix the required outputs before publishing."
  fi
  return 0
}

# U035: verify the integrity checksum embedded in a roster/ledger JSON record.
# Returns 0 (true) when the record passes verification or has no _checksum yet
# (backward-compatible with pre-U035 records that have never been written with
# the checksum). Returns 1 (false) on a checksum mismatch, which the caller
# must treat as a hard failure -- the record is corrupt or truncated.
verify_ledger_checksum() {
  local file="$1"
  [ -f "$file" ] || return 0
  python3 -c '
import hashlib, json, sys, hmac
try:
    with open(sys.argv[1], "r") as fh:
        raw = fh.read()
except Exception:
    sys.exit(1)
try:
    data = json.loads(raw)
except Exception:
    sys.exit(1)
cs = data.get("_checksum") if isinstance(data, dict) else None
if cs is None:
    # pre-U035 record: no checksum field yet, skip verification
    sys.exit(0)
# Recompute: drop _checksum, sort keys, SHA-256
obj = {k: v for k, v in data.items() if k != "_checksum"}
canonical = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
actual = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
if not hmac.compare_digest(cs, actual):
    sys.stderr.write("podbean_publish: ledger checksum MISMATCH for " + sys.argv[1] + ": expected " + cs[:16] + "... got " + actual[:16] + "... (corruption or truncation suspected)\n")
    sys.exit(1)
sys.exit(0)
' "$file"
}

# Print the podcast ids owned by the account, one per line. Reads a
# GET /v1/podcasts json body on stdin.
podcast_ids() {
  python3 -c '
import json,sys
try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
for p in d.get("podcasts", []):
    if isinstance(p, dict) and p.get("id") is not None:
        print(p["id"])
'
}

# Print the access token scoped to a target podcast id, tolerating both
# documented multiplePodcastsToken shapes (a list under podcast_tokens, or a
# map keyed by podcast id). Reads the json body on stdin; target id is arg 1.
scoped_token() {
  python3 -c '
import json,sys
tgt = sys.argv[1]
try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
tok = ""
node = d.get("podcast_tokens")
if isinstance(node, list):
    for t in node:
        if isinstance(t, dict) and str(t.get("podcast_id")) == tgt:
            tok = t.get("access_token", "")
if not tok:
    n = d.get(tgt)
    if isinstance(n, dict):
        tok = n.get("access_token", "")
    elif isinstance(n, str):
        tok = n
print(tok or "")
' "$1"
}

# Build a curl config on stdout carrying the secret url and, optionally, basic
# auth. printf is a shell builtin, so the secret never appears in the process
# list; the config is consumed through process substitution, never a temp file.
cfg_lines() {
  local method="$1" url="$2"
  printf 'request = "%s"\n' "$method"
  printf 'url = "%s"\n' "$url"
  printf 'silent\n'
  printf 'show-error\n'
  printf 'location\n'
  printf 'max-redirs = 0\n'
  printf 'max-time = %s\n' "$CURL_MAX_TIME"
  if [ "${USE_BASIC:-0}" = "1" ]; then
    printf 'user = "%s:%s"\n' "$PODBEAN_CLIENT_ID" "$PODBEAN_CLIENT_SECRET"
  fi
}

# http_request METHOD URL [extra curl argv...]
# Sets RESP_BODY and RESP_CODE. Returns 0 on a 2xx.
# U036: retries ONLY transient errors (429, 5xx, network timeout / code 000),
# up to RETRIES attempts with BOUNDED exponential backoff (2s, 4s, 8s - capped
# at BACKOFF_CAP, never unbounded). Terminal errors (401/403/404 and every
# other 4xx) return 1 IMMEDIATELY with no retry - a retry can never change
# their verdict. After the retry budget is exhausted on a transient error it
# also returns 1; the caller inspects RESP_CODE with is_transient_code to
# choose the transient (exit 5) vs terminal (exit 1) verdict.
# URL (which may carry access_token) is passed via cfg_lines, not argv.
RESP_BODY=""; RESP_CODE=""
http_request() {
  local method="$1" url="$2"; shift 2
  local attempt=1 out delay
  while :; do
    out="$(curl -K <(cfg_lines "$method" "$url") "$@" -w $'\n%{http_code}' 2>/dev/null || true)"
    RESP_CODE="${out##*$'\n'}"
    RESP_BODY="${out%$'\n'*}"
    if [[ "$RESP_CODE" =~ ^2[0-9][0-9]$ ]]; then return 0; fi
    # Terminal error (401/403/404/other 4xx): fail immediately, never retry.
    if ! is_transient_code "$RESP_CODE"; then
      log "${method} $(redact "${url%%\?*}") returned HTTP ${RESP_CODE} (terminal); not retrying"
      return 1
    fi
    # Transient error (429/5xx/network): retry with bounded backoff until the
    # retry budget is exhausted. Callers that must never be retried (episode
    # create: a lost response is an unknown result that may have created the
    # episode already) set HTTP_MAX_ATTEMPTS=1 for the single call.
    if [ "$attempt" -ge "${HTTP_MAX_ATTEMPTS:-$RETRIES}" ]; then return 1; fi
    delay="$(backoff_delay "$attempt")"
    log "attempt ${attempt}/${RETRIES} for ${method} $(redact "${url%%\?*}") returned HTTP ${RESP_CODE:-000} (transient); retrying in ${delay}s"
    sleep "$delay"
    attempt=$(( attempt + 1 ))
  done
}

# ---------------------------------------------------------- n8n Podbean broker --
# Broker mode keeps BlackCEO's SINGLE Podbean app (client_id/secret) inside n8n.
# This box holds only the broker webhook URL, a low-privilege shared token, and
# the client's Channel ID. The broker mints a Podbean access token already SCOPED
# to that Channel ID and returns it; no Podbean app secret is ever on this box.
#
# The shared token goes in a curl config (a printf builtin via process
# substitution), never in argv (no ps exposure) and never on disk - mirroring the
# secret-handling contract used for basic auth above. The request body carries
# only the action and the Channel ID (not secrets) so it may ride in argv.
broker_cfg_lines() {
  printf 'request = "POST"\n'
  printf 'url = "%s"\n' "$PODBEAN_BROKER_WEBHOOK_URL"
  printf 'silent\n'
  printf 'show-error\n'
  printf 'location\n'
  printf 'max-redirs = 0\n'
  printf 'max-time = %s\n' "$CURL_MAX_TIME"
  printf 'header = "Content-Type: application/json"\n'
  printf 'header = "X-Podbean-Broker-Token: %s"\n' "$PODBEAN_BROKER_TOKEN"
}

# broker_mint_token: POST {action:"mint_token", podcast_id:<Channel ID>} to the
# broker. Sets RESP_BODY and RESP_CODE. Returns 0 on a 2xx.
# U036: same retry contract as http_request - retries ONLY transient errors
# (429, 5xx, network timeout) with bounded exponential backoff up to RETRIES
# attempts; a terminal 4xx (e.g. 401 bad broker token) fails immediately. The
# caller inspects RESP_CODE with is_transient_code for the exit-code verdict.
broker_mint_token() {
  local body attempt=1 out delay
  body="$(printf '{"action":"mint_token","podcast_id":"%s"}' "$PODBEAN_PODCAST_ID")"
  while :; do
    out="$(curl -K <(broker_cfg_lines) --data "$body" -w $'\n%{http_code}' 2>/dev/null || true)"
    RESP_CODE="${out##*$'\n'}"
    RESP_BODY="${out%$'\n'*}"
    if [[ "$RESP_CODE" =~ ^2[0-9][0-9]$ ]]; then return 0; fi
    if ! is_transient_code "$RESP_CODE"; then
      log "podbean broker returned HTTP ${RESP_CODE} (terminal); not retrying"
      return 1
    fi
    if [ "$attempt" -ge "$RETRIES" ]; then return 1; fi
    delay="$(backoff_delay "$attempt")"
    log "podbean broker attempt ${attempt}/${RETRIES} returned HTTP ${RESP_CODE:-000} (transient); retrying in ${delay}s"
    sleep "$delay"
    attempt=$(( attempt + 1 ))
  done
}

# ------------------------------------------------------------ publish-proxy --
# Proxy mode (S58-U14, precedence PROXY > BROKER > LOCAL): n8n performs the
# ENTIRE publish (download audio/image, upload to Podbean, create the
# episode). This box sends the webhook payload contract v2 (S58 spec Section
# 3) over HTTPS with the shared header token and gets back a synchronous JSON
# result carrying the permalink. Podbean's app credentials never touch this
# box in proxy mode either - only the shared publish-proxy token does, and
# that token is a webhook credential, never a Podbean credential.
#
# The auth token rides in a curl config header line (a printf builtin through
# process substitution), never in argv - the same secret-handling contract
# already used for basic auth and the broker token above. The JSON body itself
# carries no secret (client name/email/urls are not secrets), so it may ride
# in argv via --data-binary.
proxy_cfg_lines() {
  local url="$1"
  printf 'request = "POST"\n'
  printf 'url = "%s"\n' "$url"
  printf 'silent\n'
  printf 'show-error\n'
  printf 'location\n'
  printf 'max-redirs = 0\n'
  printf 'max-time = %s\n' "$CURL_MAX_TIME"
  printf 'header = "Content-Type: application/json"\n'
  printf 'header = "X-Podcast-Publish-Token: %s"\n' "$PODBEAN_PUBLISH_TOKEN"
}

# Extract one field from the JSON body on stdin, normalizing a JSON boolean to
# the lowercase strings "true"/"false" (python str(True) prints "True", which
# would silently defeat a plain [ "$v" = "true" ] comparison) and an absent
# field to "". Kept separate from json_field (used by the OAuth/local paths
# above) so existing call sites are untouched.
proxy_field() {
  python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
v = d.get(sys.argv[1]) if isinstance(d, dict) else None
if isinstance(v, bool):
    print("true" if v else "false")
elif v is None:
    print("")
else:
    print(v)
' "$1"
}

# proxy_media_probe URL KIND TMPDIR: download up to MAX_BYTES of media to a
# temp file and validate it with ffprobe before the publish payload is built.
# KIND is "audio" (expects decodable MP3 with duration >= min_duration) or
# "image" (expects JPEG/PNG with width and height both >= min_side).
# PODBEAN_SKIP_MEDIA_PROBE=1 skips the probe entirely, but ONLY with the
# operator flag PODBEAN_OPERATOR_FORCE=1 (the skip gate lives at the caller).
# ffprobe ABSENCE is a HARD FAIL in publish-proxy mode: the box that runs the
# publish pipeline must have ffmpeg/ffprobe. There is no HEAD-only degrade.
proxy_media_probe() {
  local url="$1" kind="$2" tmpdir="$3" probe_file max_bytes min_duration min_side

  max_bytes="${PODCAST_MEDIA_MAX_BYTES:-524288000}"      # 500 MiB default
  min_duration="${PODCAST_MEDIA_MIN_DURATION:-30}"       # seconds
  min_side="${PODCAST_MEDIA_MIN_SIDE:-1500}"             # pixels (Podbean safe higher bound)

  probe_file="$tmpdir/probe"
  log "media-probe: fetching ${kind} url head bytes (max ${max_bytes})"
  http_code="$(curl -sS -o "$probe_file" -w '%{http_code}' \
    --max-filesize "$max_bytes" -L --max-time 60 --connect-timeout 15 "$url")" || true

  if [ "$http_code" != "200" ]; then
    die "media-probe ${kind}: download failed (HTTP ${http_code:-000}) for ${url}"
  fi

  if command -v ffprobe >/dev/null 2>&1; then
    local probe_csv
    probe_csv="$(ffprobe -v quiet -show_entries stream=codec_type,width,height,duration \
      -of csv=p=0 "$probe_file" 2>/dev/null || true)"
    log "media-probe: ffprobe csv for ${kind} => [${probe_csv}]"

    case "$kind" in
      audio)
        if ! printf '%s' "$probe_csv" | grep -q 'audio'; then
          die "media-probe audio: no audio stream detected in ${url}"
        fi
        local dur
        dur="$(ffprobe -v quiet -show_entries stream=duration \
          -of csv=p=0 "$probe_file" 2>/dev/null || true)"
        dur="${dur%.*}"   # truncate decimal; pure-integer comparison
        dur="${dur:-0}"
        log "media-probe audio: duration=${dur}s (min=${min_duration}s)"
        if [ "$dur" -lt "$min_duration" ]; then
          die "media-probe audio: duration ${dur}s < minimum ${min_duration}s for ${url}"
        fi
        ;;
      image)
        if ! printf '%s' "$probe_csv" | grep -q 'video'; then
          die "media-probe image: no video/image stream detected in ${url}"
        fi
        local w h
        w="$(printf '%s' "$probe_csv" | grep 'video' | cut -d, -f2 2>/dev/null || true)"
        h="$(printf '%s' "$probe_csv" | grep 'video' | cut -d, -f3 2>/dev/null || true)"
        w="${w:-0}"; h="${h:-0}"
        log "media-probe image: ${w}x${h} (min ${min_side}x${min_side})"
        if [ "$w" -lt "$min_side" ] || [ "$h" -lt "$min_side" ]; then
          die "media-probe image: ${w}x${h} is below minimum ${min_side}x${min_side} for ${url}"
        fi
        ;;
    esac
  else
    die "ffprobe required for media-probe in publish-proxy mode: ffprobe not available for ${kind} ${url}"
  fi
  rm -f "$probe_file"
}

# Build the webhook payload contract v2 JSON body (S58 spec Section 3). Never
# sends a Podbean credential, a GHL token, an operator secret, or an episode
# number ("Never sent" list, Section 3) - n8n computes the episode number
# server-side from the roster-routed channel. When the request names a show
# (--show-name) the body also carries show_slug for the channel guard's show
# check; without a named show the field is omitted and older requests are
# unchanged.
build_proxy_payload() {
  python3 -c '
import json, re, sys
(podcast_id, last_name, email, first_name, title, description, audio_url,
 image_url, publish_date, idem_key, speaker, source, episode_type, show_name,
 explicit) = sys.argv[1:16]
d = {
    "contract_version": "2",
    "podcast_id": podcast_id,
    "client_last_name": last_name,
    "client_email": email,
    "title": title,
    "description": description,
    "audio_url": audio_url,
    "image_url": image_url,
    "publish_date": publish_date,
    "idempotency_key": idem_key,
    "episode_type": episode_type,
    "explicit": explicit,
    "source": source,
}
if first_name:
    d["client_first_name"] = first_name
if speaker:
    d["speaker"] = speaker
# Name the show so the publisher-side channel guard can verify the row binding;
# omitted when the request names no show (older requests keep working).
show_slug = re.sub(r"[^a-z0-9]+", "_", (show_name or "").strip().lower()).strip("_").upper()
if show_slug:
    d["show_slug"] = show_slug
print(json.dumps(d))
' "$PODBEAN_PODCAST_ID" "$PODCAST_CLIENT_LAST_NAME" "$PODCAST_CLIENT_EMAIL" \
  "${PODCAST_CLIENT_FIRST_NAME:-}" "$FINAL_TITLE" "$DESCRIPTION" "$AUDIO_URL" \
  "$IMAGE_URL" "$PROXY_PUBLISH_DATE" "$JOB_ID" "${SPEAKER:-}" "skill58-step15" \
  "${EPISODE_TYPE:-full}" "${CHANNEL_SHOW:-}" "${EXPLICIT:-clean}"
}

# proxy_request URL BODY: POST BODY to URL with the shared header token. Sets
# RESP_BODY / RESP_CODE. Retries ONCE, matching Section 3's box-side contract
# ("one retry on network error with the same idempotency_key"), but ONLY on a
# network-level failure (curl could not get a status line at all, code 000),
# an n8n-side HTTP 5xx, or an HTTP 429 rate-limit from the n8n gate (which is
# transient and will clear). A 2xx/403/409/422 is a deterministic verdict from
# the gate and is returned to the caller on the FIRST reply - retrying it can
# never change the answer (Section 8: 409/403 need a human or a different key,
# not a tight retry loop). Never returns non-zero; the caller inspects RESP_CODE.
RESP_BODY=""; RESP_CODE=""
proxy_request() {
  local url="$1" body="$2" attempt=1 out
  while :; do
    out="$(curl -K <(proxy_cfg_lines "$url") --data-binary "$body" -w $'\n%{http_code}' 2>/dev/null || true)"
    RESP_CODE="${out##*$'\n'}"
    RESP_BODY="${out%$'\n'*}"
    if [ -z "$RESP_CODE" ] || [ "$RESP_CODE" = "000" ] || [ "$RESP_CODE" = "429" ] || [[ "$RESP_CODE" =~ ^5[0-9][0-9]$ ]]; then
      # A publish that reached Podbean and then failed its read-back is an
      # UNKNOWN outcome. Never retry it blindly: a second request could create
      # a duplicate episode. Return the reply for the caller to report.
      if [ "$RESP_CODE" = "500" ]; then
        local unknown_reason
        unknown_reason="$(printf '%s' "$RESP_BODY" | proxy_field reason)"
        case "$unknown_reason" in
          publish_readback_failed|publish_outcome_unknown)
            log "publish-proxy returned HTTP 500 ${unknown_reason}: publish outcome is unknown; not retrying"
            return 0 ;;
        esac
      fi
      if [ "$attempt" -ge 2 ]; then return 0; fi
      log "publish-proxy attempt ${attempt} returned HTTP ${RESP_CODE:-000}; retrying once (same idempotency_key)"
      sleep 1
      attempt=$(( attempt + 1 ))
      continue
    fi
    return 0
  done
}

# ------------------------------------------------------------- argument parse --
AUDIO=""; TITLE=""; COVER=""; SPEAKER=""; DESCRIPTION=""
RELEASE_DATE=""; STATUS_OVERRIDE=""; EP_TYPE="public"
# Two-show channel selection: with --mode the channel is resolved BY MODE from
# the box env AFTER the secrets load (see below), never taken from the payload.
CHANNEL_MODE=""; CHANNEL_SHOW=""
EPISODE_TYPE="full"   # U037: Podbean episode type (full|trailer|bonus), pre-flight validated
EXPLICIT="clean"      # Podbean content rating (clean|explicit); the driver sends --explicit for explicit surveys
LEDGER=""; JOB_ID=""; STATE_WRITER=""; OUT=""
TEST_RUN=0; DRY_RUN=0; DRAFT_MODE=0
AUDIO_URL=""; IMAGE_URL=""   # publish-proxy only (S58-U14)
# U034: server-side episode-number idempotency guard. The caller passes the
# roster-tracked episode count so the script can verify it against the actual
# Podbean server count before publishing. --roster-episode-delta is the
# allowable difference (e.g., when the client had pre-existing Podbean episodes
# created outside this system). Without these flags the guard is inactive;
# backward-compatible with all existing callers.
ROSTER_EPISODE_COUNT=""; ROSTER_EPISODE_DELTA="0"

while [ $# -gt 0 ]; do
  case "$1" in
    --audio)         AUDIO="${2:-}"; shift 2 ;;
    --title)         TITLE="${2:-}"; shift 2 ;;
    --cover)         COVER="${2:-}"; shift 2 ;;
    --audio-url)     AUDIO_URL="${2:-}"; shift 2 ;;
    --image-url)     IMAGE_URL="${2:-}"; shift 2 ;;
    --speaker)       SPEAKER="${2:-}"; shift 2 ;;
    --description)   DESCRIPTION="${2:-}"; shift 2 ;;
    --release-date)  RELEASE_DATE="${2:-}"; shift 2 ;;
    --status)        STATUS_OVERRIDE="${2:-}"; shift 2 ;;
    --mode)          CHANNEL_MODE="${2:-}"; shift 2 ;;
    --show-name)     CHANNEL_SHOW="${2:-}"; shift 2 ;;
    --type)          EP_TYPE="${2:-}"; shift 2 ;;
    --episode-type)  EPISODE_TYPE="${2:-}"; shift 2 ;;
    --explicit)      EXPLICIT="${2:-}"; shift 2 ;;
    --ledger)        LEDGER="${2:-}"; shift 2 ;;
    --job-id)        JOB_ID="${2:-}"; shift 2 ;;
    --state-writer)  STATE_WRITER="${2:-}"; shift 2 ;;
    --out)           OUT="${2:-}"; shift 2 ;;
    --roster-episode-count) ROSTER_EPISODE_COUNT="${2:-}"; shift 2 ;;
    --roster-episode-delta) ROSTER_EPISODE_DELTA="${2:-}"; shift 2 ;;
    --test)          TEST_RUN=1; shift ;;
    --dry-run)       DRY_RUN=1; shift ;;
    --draft)         DRAFT_MODE=1; shift ;;
    -h|--help)       usage; exit 0 ;;
    *)               usage; die "unknown argument: $1" ;;
  esac
done

case "$EXPLICIT" in
  clean|explicit) : ;;
  *) die "--explicit '${EXPLICIT}' is not allowed; must be one of: clean explicit (--explicit must be clean or explicit)" ;;
esac

command -v curl    >/dev/null 2>&1 || die "curl is required"
command -v python3 >/dev/null 2>&1 || die "python3 is required"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Emit the final machine-readable result to stdout (and --out), no backticks.
emit_result() {
  local json="$1"
  if [ -n "$OUT" ]; then printf '%s\n' "$json" > "$OUT"; fi
  printf '%s\n' "$json"
}

# JSON string escaper for values we place into the emitted result.
jstr() { python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "${1:-}"; }

# Report an UNKNOWN publish outcome and stop. The episode may exist on the
# channel, so nothing is retried here: status is "unknown", retry is false and
# the distinct exit code tells callers not to re-queue it as transient.
emit_unknown_outcome() {
  local reason="$1" rolled="$2" episode_id="$3" episode_number="$4" detail="$5"
  local rolled_json=false num_json=null
  [ "$rolled" = "true" ] && rolled_json=true
  [[ "$episode_number" =~ ^[0-9]+$ ]] && num_json="$episode_number"
  if [ "$rolled_json" = "true" ]; then
    log "publish-proxy: publish outcome is UNKNOWN (${reason}): rollback to draft was confirmed; episode ${episode_id:-unknown} is not live; not retrying"
  else
    log "publish-proxy: publish outcome is UNKNOWN (${reason}): rollback was NOT confirmed; episode ${episode_id:-unknown} may still be public; not retrying"
  fi
  emit_result "{\"status\":\"unknown\",\"idempotent_skip\":false,\"reason\":$(jstr "$reason"),\"outcome\":\"unknown\",\"episode_id\":$(jstr "$episode_id"),\"episode_number\":${num_json},\"rolled_back\":${rolled_json},\"detail\":$(jstr "$detail"),\"retry\":false}"
  exit "$EXIT_UNKNOWN"
}

# ------------------------------------------------------- idempotency and test --
# Ledger-driven skip: the single most important guard for Step 15. A crash and
# resume inside one job must never create a second Podbean episode.
if [ -n "$LEDGER" ]; then
  # U035: verify the integrity checksum before trusting the ledger contents.
  # A corrupt or truncated ledger file must not be silently used.
  if ! verify_ledger_checksum "$LEDGER"; then
    log "LEDGER CHECKSUM VERIFICATION FAILED for ${LEDGER}: the roster file may be corrupted or truncated"
    emit_result "{\"status\":\"checksum_error\",\"reason\":\"ledger_checksum_mismatch\",\"idempotent_skip\":false,\"ledger\":$(jstr "$LEDGER")}"
    exit 1
  fi
  existing_permalink="$(ledger_field "$LEDGER" podbean_permalink || true)"
  ledger_state="$(ledger_field "$LEDGER" state || true)"
  if [ -n "$existing_permalink" ] && [ "$existing_permalink" != "None" ]; then
    log "ledger already holds a permalink for this job; skipping publish (idempotent)"
    emit_result "{\"status\":\"skipped\",\"reason\":\"permalink_present\",\"idempotent_skip\":true,\"permalink_url\":$(jstr "$existing_permalink")}"
    exit 0
  fi
  if [ "$ledger_state" = "test" ]; then
    TEST_RUN=1
  fi
fi

# Test records never touch Podbean (webhook-design test-flag contract).
if [ "$TEST_RUN" = "1" ]; then
  log "test run: validating inputs and short-circuiting before any Podbean call"
fi

# Load secrets env so PROXY/BROKER/LOCAL vars are available
if ! command -v resolve_platform_paths >/dev/null 2>&1; then
  resolve_platform_paths() {
    if [ -d "/data/.openclaw" ]; then
      export SECRETS_ENV="/data/.openclaw/secrets/.env" SKILLS_DIR_DEFAULT="/data/.openclaw/skills"
    else
      export SECRETS_ENV="$HOME/.openclaw/secrets/.env" SKILLS_DIR_DEFAULT="$HOME/.openclaw/skills"
    fi
  }
fi
resolve_platform_paths
if [ -f "$SECRETS_ENV" ]; then set +u; set -a; . "$SECRETS_ENV" 2>/dev/null || true; set +a; set -u; fi

# Two-show channel selection by mode. Runs AFTER the secrets load on purpose:
# the load above can overwrite a channel the caller exported, so the mode's own
# channel variable is the one resolved here and exported as PODBEAN_PODCAST_ID.
# There is no cross-show fallback - podcast_channel.py names the missing
# variable and exits nonzero, and that is a provisioning defect, not something
# to publish around. Without --mode this block is inert (unchanged behavior).
if [ -n "$CHANNEL_MODE" ]; then
  _ch="$(python3 "$SCRIPT_DIR/podcast_channel.py" --mode "$CHANNEL_MODE" --show-name "$CHANNEL_SHOW")" || die "channel resolution failed for --mode $CHANNEL_MODE (that mode's PODBEAN_PODCAST_ID variable is not set on this box); refusing to publish to a guessed show"
  [ -n "$_ch" ] || die "channel resolution returned empty for --mode $CHANNEL_MODE"
  PODBEAN_PODCAST_ID="$_ch"; export PODBEAN_PODCAST_ID; unset _ch
  log "channel selected by mode $CHANNEL_MODE (value not printed)"
fi

# Transport precedence (per box): PROXY, then BROKER, then LOCAL (S58-U14).
# PROXY wins when both PODBEAN_PUBLISH_WEBHOOK_URL and PODBEAN_PUBLISH_TOKEN
# resolve: n8n performs the entire publish and this box holds no Podbean
# credential at all (S58 spec Section 2). Detected BEFORE input validation so
# --audio can be gated to broker/local modes only (R-29 / onb-19).
PROXY_MODE=0
if [ -n "${PODBEAN_PUBLISH_WEBHOOK_URL:-}" ] && [ -n "${PODBEAN_PUBLISH_TOKEN:-}" ]; then
  PROXY_MODE=1
fi

# --------------------------------------------------------- validate the inputs --
[ -n "$TITLE" ] || { usage; die "--title is required"; }
if [ "$PROXY_MODE" = "1" ]; then
  # Proxy mode: n8n downloads from --audio-url, the local file is never used.
  # --audio is optional; warn when absent, never die (R-29 / onb-19).
  if [ -z "$AUDIO" ]; then
    log "--audio was not supplied (proxy mode uses --audio-url for the download; the local file is not needed)"
  fi
else
  [ -n "$AUDIO" ] || { usage; die "--audio is required in broker/local mode (the mastered MP3 to upload)"; }
  [ -f "$AUDIO" ] || die "audio file not found: $AUDIO"
fi
if [ -n "$COVER" ] && [ ! -f "$COVER" ]; then die "cover file not found: $COVER"; fi
case "$EP_TYPE" in public|premium|private) ;; *) die "--type must be public, premium, or private" ;; esac

# Credentials are checked for presence only; values are never printed.
# The Channel ID is the ONLY per-client Podbean value and is required in BOTH modes.
: "${PODBEAN_PODCAST_ID:?PODBEAN_PODCAST_ID is NOT SET (the client Podbean Channel ID / podcast_id)}"

# When PROXY is not configured, the BROKER/LOCAL selection below is unchanged
# and runs exactly as it did before this unit (byte-identical block, only gated).

BROKER_MODE=0
if [ "$PROXY_MODE" != "1" ]; then
# Mode selection (per box). BROKER if the n8n Podbean broker webhook URL and its
# shared token both resolve (fleet default; BlackCEO's app client_id/secret stay
# inside n8n and never touch this box). Otherwise LOCAL client_credentials, which
# is the operator's OWN box fallback and needs the shared app client_id/secret.
BROKER_MODE=0
if [ -n "${PODBEAN_BROKER_WEBHOOK_URL:-}" ] && [ -n "${PODBEAN_BROKER_TOKEN:-}" ]; then
  BROKER_MODE=1
else
  : "${PODBEAN_CLIENT_ID:?PODBEAN_CLIENT_ID is NOT SET. Configure PODBEAN_PUBLISH_WEBHOOK_URL + PODBEAN_PUBLISH_TOKEN (the fleet default, publish-proxy) on this box; the n8n Podbean broker (PODBEAN_BROKER_WEBHOOK_URL + PODBEAN_BROKER_TOKEN) is the fallback; or - on the operator OWN box only - set the BlackCEO shared Podbean app client id.}"
  : "${PODBEAN_CLIENT_SECRET:?PODBEAN_CLIENT_SECRET is NOT SET (the BlackCEO shared Podbean app secret; operator OWN box only - prefer the n8n broker so no secret sits on a client box).}"
fi
fi

# ------------------------------------------------------ title and publish plan --
# Title convention: append "Inspired by <speaker>" once, only when a speaker is
# supplied and the phrase is not already present (idempotent title building).
FINAL_TITLE="$TITLE"
if [ -n "$SPEAKER" ] && [[ "$FINAL_TITLE" != *"Inspired by ${SPEAKER}"* ]]; then
  FINAL_TITLE="${TITLE} Inspired by ${SPEAKER}"
fi

# Description is a hard publish input produced by Step 12.5 (SHOW NOTES). The
# OLD silent substitution of the episode title for missing show notes is what
# shipped the one-line "piss-poor" description -- it must never run in a real
# publish. Only explicit --status draft / --draft / test runs may fall back to
# the title stub, where a stub is intended for verification. Never inject an
# em dash or a code fence.
# 1.1.5: resolve the description from the Step 12.5 ledger BEFORE the hard
# refusal below. The ledger handoff in the publish-proxy branch resolves the
# media URLs; the description must be resolved here so a real publish with no
# --description but a valid ledger episode_description uses the ledger value by
# default. The old ordering died at the refusal before ever reaching the
# handoff, contradicting every doc's "Step 15 resolves it from the ledger by
# default" promise. Mirrors how AUDIO_URL/IMAGE_URL are resolved before their
# required-checks. Scoped to publish-proxy mode, matching the handoff block.
if [ "$PROXY_MODE" = "1" ] && [ -n "$LEDGER" ] && [ -n "$JOB_ID" ]; then
  ledger_description="$(ledger_field "$LEDGER" episode_description || true)"
  # CLI-vs-ledger conflict: the publish must use the show notes that Step 12.5
  # drafted and recorded. Die when both are present and differ.
  if [ -n "$DESCRIPTION" ] && [ -n "$ledger_description" ] && [ "$DESCRIPTION" != "$ledger_description" ]; then
    die "DESCRIPTION conflict: CLI flag (--description=...) differs from Step 12.5 ledger episode_description. Remove --description to use the ledger value, or fix the ledger if it is stale."
  fi
  # Default resolution: when --description is absent, use the ledger value.
  if [ -z "$DESCRIPTION" ] && [ -n "$ledger_description" ]; then
    DESCRIPTION="$ledger_description"
    log "DESCRIPTION resolved from Step 12.5 ledger (episode_description)"
  fi
fi

if [ -z "$DESCRIPTION" ]; then
  if [ "$DRAFT_MODE" = "1" ] || [ "$TEST_RUN" = "1" ] || [ "$DRY_RUN" = "1" ] || [ "$STATUS_OVERRIDE" = "draft" ]; then
    DESCRIPTION="$FINAL_TITLE"
  else
    die "--description is required in publish-proxy mode (Step 12.5 produced it; the empty title fallback silently degrades the episode)"
  fi
fi

# Status: publish now, or schedule for a future release date. A future date maps
# to Podbean status "future" plus a unix publish_timestamp.
PUBLISH_STATUS="publish"
PUBLISH_TIMESTAMP=""
if [ -n "$RELEASE_DATE" ]; then
  rel_epoch="$(to_epoch "$RELEASE_DATE" || true)"
  [ -n "$rel_epoch" ] || die "could not parse --release-date: $RELEASE_DATE"
  now_epoch="$(date +%s)"
  if [ "$rel_epoch" -gt "$now_epoch" ]; then
    PUBLISH_STATUS="future"
    PUBLISH_TIMESTAMP="$rel_epoch"
  fi
fi
# An explicit override wins, but a future status still needs a timestamp.
if [ -n "$STATUS_OVERRIDE" ]; then
  case "$STATUS_OVERRIDE" in
    publish|draft|future) PUBLISH_STATUS="$STATUS_OVERRIDE" ;;
    *) die "--status must be publish, draft, or future" ;;
  esac
  if [ "$PUBLISH_STATUS" = "future" ] && [ -z "$PUBLISH_TIMESTAMP" ]; then
    [ -n "$RELEASE_DATE" ] || die "status future requires --release-date"
    PUBLISH_TIMESTAMP="$(to_epoch "$RELEASE_DATE")"
  fi
  if [ "$PUBLISH_STATUS" != "future" ]; then PUBLISH_TIMESTAMP=""; fi
fi

# U044: --draft wins over --status / --release-date. A draft episode is created
# with status=draft and no publish_timestamp, so it can never go live. This
# enables full end-to-end verification (upload + create + fetch-back + delete)
# without ever touching the live feed.
if [ "$DRAFT_MODE" = "1" ]; then
  PUBLISH_STATUS="draft"
  PUBLISH_TIMESTAMP=""
fi

log "plan: status=${PUBLISH_STATUS} type=${EP_TYPE} title=$(jstr "$FINAL_TITLE")"

# U037: PRE-FLIGHT METADATA BOUNDS CHECK. Validates the episode metadata against
# Podbean's field limits BEFORE any API call (proxy or broker/local), so an
# over-length show-notes/title or an invalid episode type is rejected HERE with a
# clear message instead of a cryptic API rejection after the upload. Dies on a
# violation; proceeds silently when every field is within bounds.
# stub_ok=1 for explicit --status draft / --draft / test verification runs where
# a short title stub is intended; a real publish enforces the minimum floor.
STUB_OK=0
if [ "$DRAFT_MODE" = "1" ] || [ "$TEST_RUN" = "1" ] || [ "$DRY_RUN" = "1" ] || [ "$STATUS_OVERRIDE" = "draft" ]; then
  STUB_OK=1
fi
validate_episode_metadata "$FINAL_TITLE" "$DESCRIPTION" "$EPISODE_TYPE" "$STUB_OK"

if [ "$TEST_RUN" = "1" ]; then
  emit_result "{\"status\":\"test-skipped\",\"reason\":\"test_flag\",\"idempotent_skip\":false,\"episode_title\":$(jstr "$FINAL_TITLE"),\"publish_status\":$(jstr "$PUBLISH_STATUS")}"
  exit 0
fi

if [ "$PROXY_MODE" = "1" ]; then
  # Fail closed on a draft request: the publish-proxy contract v2 payload has
  # NO status field, so n8n would publish LIVE no matter what was asked here.
  # Refusing beats silently going live; use --dry-run or --test instead.
  if [ "$DRAFT_MODE" = "1" ] || [ "$STATUS_OVERRIDE" = "draft" ]; then die "--draft / --status draft are refused in publish-proxy mode: the n8n proxy has no draft field and would publish live; use --dry-run or --test"; fi
  # Fail closed on a private or premium request: the publish-proxy contract v2
  # payload has no type field and the workflow creates every episode as
  # type=public, so a non-public request would silently publish publicly.
  if [ "$EP_TYPE" != "public" ]; then die "--type ${EP_TYPE} is refused in publish-proxy mode: the n8n proxy publishes every episode as public; use broker or local mode for a private episode"; fi
  # -------------------------------------------------------- publish-proxy ----
  # Identity comes from the per-box env set by S58-U15 (never a CLI flag - the
  # operator provisions these once per box from the roster; the skill never
  # guesses them). Both halves of the identity tuple are required even for
  # --dry-run, since the standing pre-check (U13) needs them to look up the
  # roster row.
  : "${PODCAST_CLIENT_LAST_NAME:?PODCAST_CLIENT_LAST_NAME is NOT SET (required in publish-proxy mode; half of the roster identity tuple, with email).}"
  : "${PODCAST_CLIENT_EMAIL:?PODCAST_CLIENT_EMAIL is NOT SET (required in publish-proxy mode; half of the roster identity tuple, with last name).}"

  # Standing-check endpoint (U13), derived from the publish webhook URL unless
  # explicitly overridden. Both endpoints share the same header credential.
  if [ -z "${PODBEAN_STANDING_CHECK_URL:-}" ]; then
    case "${PODBEAN_PUBLISH_WEBHOOK_URL:-}" in
      */webhook/podbean-publish)
        if ! printf '%s\n' "$PODBEAN_PUBLISH_WEBHOOK_URL" | grep -q '/webhook/'; then
          printf 'PODBEAN_STANDING_CHECK_URL is not set and PODBEAN_PUBLISH_WEBHOOK_URL (%s) does not contain "/webhook/"; cannot derive the standing-check endpoint. Set PODBEAN_STANDING_CHECK_URL explicitly.\n' "$PODBEAN_PUBLISH_WEBHOOK_URL" >&2
          exit 1
        fi
        ;;
      *)
        printf 'PODBEAN_STANDING_CHECK_URL is not set and PODBEAN_PUBLISH_WEBHOOK_URL (%s) does not end with /webhook/podbean-publish; cannot derive the standing-check endpoint. Set PODBEAN_STANDING_CHECK_URL explicitly.\n' "$PODBEAN_PUBLISH_WEBHOOK_URL" >&2
        exit 1
        ;;
    esac
    PODBEAN_STANDING_CHECK_URL="${PODBEAN_PUBLISH_WEBHOOK_URL%/webhook/podbean-publish}/webhook/podcast-standing-check"
  fi

  if [ "$DRY_RUN" = "1" ]; then
    log "dry-run (publish-proxy): probing the standing-check endpoint for reachability; no publish call"
    precheck_body="$(python3 -c '
import json, sys
d = {"client_last_name": sys.argv[1], "client_email": sys.argv[2]}
if sys.argv[3]:
    d["podcast_id"] = sys.argv[3]
print(json.dumps(d))
' "$PODCAST_CLIENT_LAST_NAME" "$PODCAST_CLIENT_EMAIL" "${PODBEAN_PODCAST_ID:-}")"
    proxy_request "$PODBEAN_STANDING_CHECK_URL" "$precheck_body"
    if [[ "$RESP_CODE" =~ ^2[0-9][0-9]$ ]]; then
      GOOD_STANDING="$(printf '%s' "$RESP_BODY" | proxy_field good_standing)"
      GOOD_STANDING_JSON="null"
      case "$GOOD_STANDING" in
        true)  GOOD_STANDING_JSON="true" ;;
        false) GOOD_STANDING_JSON="false" ;;
      esac
      log "dry-run (publish-proxy): standing-check endpoint reachable (good_standing=${GOOD_STANDING:-unknown})"
      emit_result "{\"status\":\"dry-run\",\"idempotent_skip\":false,\"reachable\":true,\"good_standing\":${GOOD_STANDING_JSON}}"
      exit 0
    fi
    die "publish-proxy dry-run: standing-check endpoint unreachable (HTTP ${RESP_CODE:-000}): $(redact "$RESP_BODY")"
  fi

  # ----- Step 14 ledger handoff (GHL storage enforcement) -----
  # The publish step MUST resolve its media URLs from the job ledger
  # (mp3_media_url / cover_image_url) that Step 14's upload_media.py
  # recorded via podcast_state.py. If the ledger supplies a URL and
  # the CLI flag was not passed, use the ledger URL transparently.
  # If both are present and differ (CLI flag vs ledger), die -- the
  # publish must use the GHL URL that Step 14 stored.
  if [ -n "$LEDGER" ] && [ -n "$JOB_ID" ]; then
    ledger_audio="$(ledger_field "$LEDGER" mp3_media_url)"
    ledger_image="$(ledger_field "$LEDGER" cover_image_url)"
    # Step 12.5 (SHOW NOTES) recorded episode_description via
    # `podcast_state.py output --field episode_description`; the default
    # resolution and CLI-vs-ledger conflict check now run in the SHARED
    # section BEFORE the hard description refusal (see the block above), so a
    # real publish with no --description but a valid ledger value uses the
    # ledger by default. Nothing to do for DESCRIPTION here.

    # Resolve AUDIO_URL from ledger when CLI flag was NOT passed.
    if [ -z "$AUDIO_URL" ] && [ -n "$ledger_audio" ]; then
      AUDIO_URL="$ledger_audio"
      log "AUDIO_URL resolved from Step 14 ledger (mp3_media_url)"
    fi

    # Resolve IMAGE_URL from ledger when CLI flag was NOT passed.
    if [ -z "$IMAGE_URL" ] && [ -n "$ledger_image" ]; then
      IMAGE_URL="$ledger_image"
      log "IMAGE_URL resolved from Step 14 ledger (cover_image_url)"
    fi

    # If BOTH the CLI flag and the ledger supply a value and they DIFFER,
    # refuse to proceed -- the publish must use the GHL URL that Step 14
    # recorded. The operator must re-run without the conflicting flag, or
    # fix the ledger.
    if [ -n "$AUDIO_URL" ] && [ -n "$ledger_audio" ] && [ "$AUDIO_URL" != "$ledger_audio" ]; then
      die "AUDIO_URL conflict: CLI flag (--audio-url=$AUDIO_URL) differs from Step 14 ledger mp3_media_url ($ledger_audio). Remove --audio-url to use the ledger value, or fix the ledger if it is stale."
    fi
    if [ -n "$IMAGE_URL" ] && [ -n "$ledger_image" ] && [ "$IMAGE_URL" != "$ledger_image" ]; then
      die "IMAGE_URL conflict: CLI flag (--image-url=$IMAGE_URL) differs from Step 14 ledger cover_image_url ($ledger_image). Remove --image-url to use the ledger value, or fix the ledger if it is stale."
    fi
    # DESCRIPTION conflict already handled in the shared section above.
  fi

  [ -n "$AUDIO_URL" ] || die "--audio-url is required in publish-proxy mode (n8n downloads the audio from this URL; Step 14 already produced it and recorded mp3_media_url in the ledger)"
  [ -n "$IMAGE_URL" ] || die "--image-url is required in publish-proxy mode (n8n downloads the cover from this URL; Step 14 already produced it and recorded cover_image_url in the ledger)"
  [ -n "$JOB_ID" ]    || die "--job-id is required in publish-proxy mode (its value becomes the required idempotency_key)"

  # U2.4 (2026-08-04): a job advanced with --force-waiver must never reach the
  # publish webhook. Refuse to assemble or send the payload when the job's ledger/
  # state carries a waiver event. Runs BEFORE the media probe and payload build.
  assert_not_waived "$JOB_ID" "${STATE_WRITER:-$SCRIPT_DIR/podcast_state.py}" "publish-proxy"

  # Media content probe: validate audio + image before building the v2 payload.
  # PODBEAN_SKIP_MEDIA_PROBE=1 is the escape hatch -- but only for the OPERATOR.
  # A client-box env var must NEVER defeat all content validation, so the skip
  # is refused in publish-proxy mode unless PODBEAN_OPERATOR_FORCE=1 is ALSO
  # set (master-plan 1.8). The box that runs the publish must have ffprobe.
  if [ "${PODBEAN_SKIP_MEDIA_PROBE:-0}" = "1" ]; then
    if [ "${PODBEAN_OPERATOR_FORCE:-0}" != "1" ]; then
      die "PODBEAN_SKIP_MEDIA_PROBE=1 refuses to run in publish-proxy mode unless the operator flag PODBEAN_OPERATOR_FORCE=1 is also set (a client-box env var must not defeat media content validation)"
    fi
    log "media-probe: PODBEAN_SKIP_MEDIA_PROBE=1 + PODBEAN_OPERATOR_FORCE=1 - operator-sanctioned skip of content validation"
  else
    MEDIA_TMP="$(mktemp -d "${TMPDIR:-/tmp}/podbean-media-probe-XXXXXX")" || die "media-probe: cannot create temp dir"
    proxy_media_probe "$AUDIO_URL" audio "$MEDIA_TMP"
    proxy_media_probe "$IMAGE_URL" image "$MEDIA_TMP"
    rm -rf "$MEDIA_TMP"
  fi

  if [ -n "$RELEASE_DATE" ]; then
    rel_epoch="$(to_epoch "$RELEASE_DATE" || true)"
    [ -n "$rel_epoch" ] || die "could not parse --release-date: $RELEASE_DATE"
    PROXY_PUBLISH_DATE="$(date -u -r "$rel_epoch" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -d "@${rel_epoch}" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || die "could not format release date from epoch $rel_epoch")"
  else
    PROXY_PUBLISH_DATE="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  fi

  log "publish-proxy: sending the v2 payload to n8n (identity and urls only; no Podbean or n8n secret in the body)"
  PROXY_PAYLOAD="$(build_proxy_payload)"
  proxy_request "$PODBEAN_PUBLISH_WEBHOOK_URL" "$PROXY_PAYLOAD"
  PROXY_PAYLOAD=""

  if [[ "$RESP_CODE" =~ ^2[0-9][0-9]$ ]]; then
    PROXY_OK="$(printf '%s' "$RESP_BODY" | proxy_field ok)"
    if [ "$PROXY_OK" != "true" ]; then
      die "publish-proxy returned HTTP ${RESP_CODE} but ok was not true: $(redact "$RESP_BODY")"
    fi
    PROXY_IDEMPOTENT="$(printf '%s' "$RESP_BODY" | proxy_field idempotent_replay)"
    PERMALINK="$(printf '%s' "$RESP_BODY" | proxy_field permalink_url)"
    EPISODE_ID="$(printf '%s' "$RESP_BODY" | proxy_field episode_id)"
    EPISODE_NUMBER="$(printf '%s' "$RESP_BODY" | proxy_field episode_number)"
    PROXY_SCHEDULED="$(printf '%s' "$RESP_BODY" | proxy_field scheduled)"
    # R-29 / onb-19: extract durable media keys from the proxy reply when present.
    # The n8n proxy may return mp3_media_key / cover_image_key alongside the
    # permalink. Absent fields simply skip (forward-compatible).
    PROXY_MP3_KEY="$(printf '%s' "$RESP_BODY" | proxy_field mp3_media_key)"
    PROXY_COVER_KEY="$(printf '%s' "$RESP_BODY" | proxy_field cover_image_key)"
    RESP_BODY=""
    [ -n "$PERMALINK" ] || die "publish-proxy replied ok:true but carried no permalink_url"

    SW="${STATE_WRITER:-$SCRIPT_DIR/podcast_state.py}"
    if [ -n "$JOB_ID" ] && [ -f "$SW" ]; then
      if python3 "$SW" output --job-id "$JOB_ID" --field podbean_permalink --value "$PERMALINK" >&2; then
        log "permalink recorded via podcast_state.py for job ${JOB_ID}"
      else
        log "warning: podcast_state.py did not record the permalink; caller must persist it"
      fi
      # The real confirmed publish time travels with the episode link: the
      # scheduled live time for a future release, else the moment this publish
      # was confirmed. The guest-sample delete clock counts a job live only
      # when both the link and this time are on the row.
      PUBLISH_TIME_ISO="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
      if [ "$PROXY_SCHEDULED" = "true" ] && [ -n "${PROXY_PUBLISH_DATE:-}" ]; then
        PUBLISH_TIME_ISO="$PROXY_PUBLISH_DATE"
      fi
      if python3 "$SW" output --job-id "$JOB_ID" --field publish_timestamp --value "$PUBLISH_TIME_ISO" >&2; then
        log "publish time recorded via podcast_state.py for job ${JOB_ID}"
      else
        log "warning: podcast_state.py did not record the publish time; caller must persist it"
      fi
      # R-29 / onb-19: record durable media keys from the proxy reply, exactly like
      # the broker/local branch does. Best-effort: warnings, never fatal (the
      # permalink already landed and the episode is live). Forward-compatible:
      # absent fields from the proxy just skip.
      if [ -n "$PROXY_MP3_KEY" ]; then
        if python3 "$SW" output --job-id "$JOB_ID" --field mp3_media_key --value "$PROXY_MP3_KEY" >&2; then
          log "mp3 media key recorded via podcast_state.py for job ${JOB_ID}"
        else
          log "warning: podcast_state.py did not record the mp3 media key; caller must persist it"
        fi
      fi
      if [ -n "$PROXY_COVER_KEY" ]; then
        if python3 "$SW" output --job-id "$JOB_ID" --field cover_image_key --value "$PROXY_COVER_KEY" >&2; then
          log "cover media key recorded via podcast_state.py for job ${JOB_ID}"
        else
          log "warning: podcast_state.py did not record the cover media key; caller must persist it"
        fi
      fi
    fi

    if [ "$PROXY_IDEMPOTENT" = "true" ]; then
      log "publish-proxy: idempotent replay (episode already existed for this idempotency_key)"
      emit_result "{\"status\":\"skipped\",\"reason\":\"idempotent_replay\",\"idempotent_skip\":true,\"permalink_url\":$(jstr "$PERMALINK")}"
    else
      log "publish-proxy: episode published"
      EPISODE_NUMBER_JSON="null"
      [[ "$EPISODE_NUMBER" =~ ^[0-9]+$ ]] && EPISODE_NUMBER_JSON="$EPISODE_NUMBER"
      PUBLISH_STATUS_JSON='"publish"'
      [ "$PROXY_SCHEDULED" = "true" ] && PUBLISH_STATUS_JSON='"future"'
      emit_result "{\"status\":\"published\",\"idempotent_skip\":false,\"permalink_url\":$(jstr "$PERMALINK"),\"episode_id\":$(jstr "$EPISODE_ID"),\"episode_number\":${EPISODE_NUMBER_JSON},\"episode_title\":$(jstr "$FINAL_TITLE"),\"publish_status\":${PUBLISH_STATUS_JSON},\"publish_timestamp\":null}"
    fi
    exit 0
  fi

  PROXY_REASON="$(printf '%s' "$RESP_BODY" | proxy_field reason)"
  PROXY_OUTCOME="$(printf '%s' "$RESP_BODY" | proxy_field outcome)"
  if [ "$PROXY_REASON" = "publish_readback_failed" ] || [ "$PROXY_REASON" = "publish_outcome_unknown" ] || [ "$PROXY_OUTCOME" = "unknown" ]; then
    emit_unknown_outcome "${PROXY_REASON:-publish_outcome_unknown}" \
      "$(printf '%s' "$RESP_BODY" | proxy_field rolled_back)" \
      "$(printf '%s' "$RESP_BODY" | proxy_field episode_id)" \
      "$(printf '%s' "$RESP_BODY" | proxy_field episode_number)" \
      "$(printf '%s' "$RESP_BODY" | proxy_field detail)"
  fi

  if [ "$RESP_CODE" = "403" ]; then
    if [ "$PROXY_REASON" = "not_in_good_standing" ]; then
      log "publish-proxy refused: not in good standing"
      emit_result "{\"status\":\"blocked\",\"reason\":\"not_in_good_standing\"}"
      exit "$EXIT_BLOCKED_STANDING"
    fi
    die "publish-proxy refused (${PROXY_REASON:-unknown_403}): $(redact "$RESP_BODY")"
  fi

  if [ "$RESP_CODE" = "409" ]; then
    if [ "$PROXY_REASON" = "in_flight" ]; then
      die "publish-proxy: another request for this idempotency_key is already in_flight (HTTP 409); retry later with the same --job-id"
    fi
    die "publish-proxy refused (HTTP 409: ${PROXY_REASON:-unknown_409}): $(redact "$RESP_BODY")"
  fi

  if [ "$RESP_CODE" = "422" ]; then
    die "publish-proxy rejected the payload (HTTP 422): $(redact "$RESP_BODY")"
  fi

  die "publish-proxy failed (HTTP ${RESP_CODE:-000}): $(redact "$RESP_BODY")"
else
# --------------------------------------------------------------- OAuth 2.0 ----
ACCESS_TOKEN=""
# T0-19: set to 1 only on a path that has PROVEN the token can reach the target
# channel and nothing else. The episode-create call refuses to run without it, so
# a future edit that adds a new token path cannot silently publish unscoped.
CHANNEL_SCOPE_PROVEN=0
if [ "$BROKER_MODE" = "1" ]; then
  # Broker mode: BlackCEO's single Podbean app lives only inside n8n. Ask the
  # broker for a token already SCOPED to this client's Channel ID. No Podbean app
  # secret is present on this box; the isolation guard lives in the broker (it
  # only mints tokens for channels on the host account).
  log "requesting a Channel-scoped Podbean token from the n8n broker (app credentials never leave n8n)"
  if ! broker_mint_token; then
    if is_transient_code "$RESP_CODE"; then
      die_transient "podbean broker token request failed after ${RETRIES} attempts (HTTP ${RESP_CODE:-000}): $(redact "$RESP_BODY")"
    fi
    die "podbean broker token request failed (HTTP ${RESP_CODE:-000}): $(redact "$RESP_BODY")"
  fi
  broker_ok="$(printf '%s' "$RESP_BODY" | json_field ok)"
  ACCESS_TOKEN="$(printf '%s' "$RESP_BODY" | json_field access_token)"
  RESP_BODY=""   # drop the token-bearing body from memory as soon as possible
  [ -n "$ACCESS_TOKEN" ] || die "podbean broker returned no access_token (ok=${broker_ok:-unknown}); check PODBEAN_BROKER_TOKEN and that the broker workflow is active"
  # The broker mints per-Channel tokens and refuses channels that are not on the
  # host account, so a token returned here is scoped by construction.
  CHANNEL_SCOPE_PROVEN=1
  log "Channel-scoped access token acquired from broker (value not shown)"
else
  # LOCAL MODE GUARD: the BlackCEO shared Podbean app secret must never be used
  # on a client box. Require an explicit operator flag (PODBEAN_LOCAL_MODE_OK=1)
  # to prove the operator has knowingly placed the secret on this box. Without
  # it, refuse to proceed and direct the caller to the proxy fleet default.
  if [ "${PODBEAN_LOCAL_MODE_OK:-0}" != "1" ]; then
    echo "HARD STOP: LOCAL Podbean mode requires PODBEAN_LOCAL_MODE_OK=1 to confirm this is the operator's OWN box. The fleet default is the publish-proxy: configure PODBEAN_PUBLISH_WEBHOOK_URL + PODBEAN_PUBLISH_TOKEN, which require NO Podbean app secret on this box." >&2
    exit 1
  fi
  echo "WARNING: LOCAL MODE: Podbean app secret is on this box - operator box only" >&2
  log "requesting a client_credentials access token from BlackCEO's shared Podbean app (local fallback, operator box only)"
  if ! USE_BASIC=1 http_request POST "$PODBEAN_API/oauth/token" \
    --data-urlencode "grant_type=client_credentials"; then
    if is_transient_code "$RESP_CODE"; then
      die_transient "oauth token request failed after ${RETRIES} attempts (HTTP ${RESP_CODE:-000}): $(redact "$RESP_BODY")"
    fi
    die "oauth token request failed (HTTP ${RESP_CODE:-000}): $(redact "$RESP_BODY")"
  fi
  ACCESS_TOKEN="$(printf '%s' "$RESP_BODY" | json_field access_token)"
  [ -n "$ACCESS_TOKEN" ] || die "oauth response carried no access_token (HTTP ${RESP_CODE}): $(redact "$RESP_BODY")"
  RESP_BODY=""   # drop the token-bearing body from memory as soon as possible
  log "access token acquired (value not shown)"

  # ---------------------------------------------- isolation: own channel only ---
  # Confirm the configured podcast_id belongs to this account. This is the anti
  # commingling guard: refuse to publish to any channel that is not the target channel.
  # T0-19: EVERY scoping failure is fatal. This block had exactly one hard stop:
  # the configured channel not appearing on the account; and three paths that
  # logged a warning and carried on holding the ACCOUNT-WIDE token: the listing
  # call failing, the identifier list parsing empty, and the scoped-token request
  # failing or returning nothing. On a shared account hosting several channels,
  # any of those three placed a client-facing episode on a channel that was never
  # proven to be the target. Targeting must never be a function of which token
  # happened to survive.
  #
  # Note on transients: http_request already retries a non-2xx up to $RETRIES with
  # quadratic backoff, so a network blip is retried BEFORE it becomes a verdict
  # here. What reaches these die() calls is a failure that survived the retries.
  if ! http_request GET "$PODBEAN_API/podcasts?access_token=${ACCESS_TOKEN}&offset=0&limit=100"; then
    if is_transient_code "$RESP_CODE"; then
      die_transient "could not list podcasts on this account (HTTP ${RESP_CODE:-000}) after ${RETRIES} attempt(s); refusing to publish with an unscoped token (isolation guard)"
    fi
    die "could not list podcasts on this account (HTTP ${RESP_CODE:-000}); refusing to publish with an unscoped token (isolation guard)"
  fi
  account_ids="$(printf '%s' "$RESP_BODY" | podcast_ids)"
  RESP_BODY=""
  if [ -z "$account_ids" ]; then
    die "podcast listing returned no channel identifiers; the target channel could not be confirmed, refusing to publish (isolation guard)"
  fi
  if ! printf '%s\n' "$account_ids" | grep -qxF "$PODBEAN_PODCAST_ID"; then
    die "configured PODBEAN_PODCAST_ID is not present on this Podbean account; refusing to publish (isolation guard)"
  fi
  # More than one podcast on the account: a token scoped to the target is
  # MANDATORY. Without it the base token can write to any channel on the account.
  if [ "$(printf '%s\n' "$account_ids" | grep -c .)" -gt 1 ]; then
    log "account hosts multiple podcasts; requesting a token scoped to the target channel"
    if ! USE_BASIC=1 http_request POST "$PODBEAN_API/oauth/multiplePodcastsToken" \
         --data-urlencode "grant_type=client_credentials" \
         --data-urlencode "podcast_id=${PODBEAN_PODCAST_ID}"; then
      if is_transient_code "$RESP_CODE"; then
        die_transient "multiplePodcastsToken unavailable (HTTP ${RESP_CODE:-000}) after ${RETRIES} attempt(s) on a multi-channel account; refusing to publish with the account-wide token (isolation guard)"
      fi
      die "multiplePodcastsToken unavailable (HTTP ${RESP_CODE:-000}) on a multi-channel account; refusing to publish with the account-wide token (isolation guard)"
    fi
    scoped="$(printf '%s' "$RESP_BODY" | scoped_token "$PODBEAN_PODCAST_ID")"
    RESP_BODY=""
    if [ -z "$scoped" ]; then
      die "multiplePodcastsToken returned no token for the target channel on a multi-channel account; refusing to publish with the account-wide token (isolation guard)"
    fi
    ACCESS_TOKEN="$scoped"
    CHANNEL_SCOPE_PROVEN=1
    log "scoped token acquired for target channel (value not shown)"
  else
    # Single channel on the account: the base token cannot reach another channel.
    CHANNEL_SCOPE_PROVEN=1
    log "account hosts exactly one podcast; the base token is already scoped to it"
  fi
fi

# ------------------------------------------------------- episode numbering ----
# ID53: a stable job marker goes into the episode description at create time,
# so a retry after a lost create response can find the same job's episode in
# the channel before creating another one. No marker without a job id.
EPISODE_JOB_MARKER=""
if [ -n "$JOB_ID" ] && [ "$DRAFT_MODE" != "1" ]; then EPISODE_JOB_MARKER="podcast-job:${JOB_ID}"; fi
log "reading current episode count for numbering"
# Fetch a page of recent episodes once: it gives the total for numbering and
# the rows the before-create job-marker lookup scans.
if ! http_request GET "$PODBEAN_API/episodes?access_token=${ACCESS_TOKEN}&offset=0&limit=${PODBEAN_EPISODE_LOOKUP_LIMIT:-50}"; then
  if is_transient_code "$RESP_CODE"; then
    die_transient "could not list episodes for numbering (HTTP ${RESP_CODE:-000}) after ${RETRIES} attempts: $(redact "$RESP_BODY")"
  fi
  die "could not list episodes for numbering (HTTP ${RESP_CODE:-000}): $(redact "$RESP_BODY")"
fi
EPISODES_JSON="$RESP_BODY"
# The n8n publish workflow reads .total from this endpoint -- Podbean's API
# returns the total episode count under 'total' (count is the page size).
EPISODE_COUNT="$(printf '%s' "$RESP_BODY" | json_field total)"
if ! [[ "$EPISODE_COUNT" =~ ^[0-9]+$ ]]; then
  EPISODE_COUNT="$(printf '%s' "$RESP_BODY" | json_field count)"
fi
[[ "$EPISODE_COUNT" =~ ^[0-9]+$ ]] || EPISODE_COUNT=0
# Sanity: if the resolved count is 0, verify the response did not actually
# carry episodes (would indicate .count was the page size, not the total).
if [ "$EPISODE_COUNT" -eq 0 ]; then
  _has_eps="$(printf '%s' "$RESP_BODY" | json_field episodes)"
  if [ -n "$_has_eps" ] && [ "$_has_eps" != "[]" ]; then
    log "WARNING: resolved episode count is 0 but the response carries episodes; count may be page-size, not total"
  fi
fi
EPISODE_NUMBER=$(( EPISODE_COUNT + 1 ))
log "existing episode count ${EPISODE_COUNT}; this episode is number ${EPISODE_NUMBER}"

# ------------------------------ U034: server-side episode-number guard --
# If the caller passes a roster-tracked episode count, verify it against the
# server-side count before publishing. A disagreement means the local roster
# is out of sync, and publishing would create a duplicate episode number.
# The guard is active ONLY when --roster-episode-count is supplied; without
# it the script operates as it did before U034 (backward compatible).
if [ -n "$ROSTER_EPISODE_COUNT" ]; then
  [[ "$ROSTER_EPISODE_COUNT" =~ ^[0-9]+$ ]] || die "--roster-episode-count must be a non-negative integer, got: ${ROSTER_EPISODE_COUNT}"
  [[ "$ROSTER_EPISODE_DELTA"    =~ ^[0-9]+$ ]] || die "--roster-episode-delta must be a non-negative integer, got: ${ROSTER_EPISODE_DELTA}"
  _diff=$(( EPISODE_COUNT - ROSTER_EPISODE_COUNT ))
  _abs_diff=${_diff#-}
  if [ "$_abs_diff" -gt "$ROSTER_EPISODE_DELTA" ]; then
    log "EPISODE-NUMBER CONFLICT: server reports ${EPISODE_COUNT} episode(s), but the local roster expects ${ROSTER_EPISODE_COUNT} (discrepancy ${_diff}, allowed delta ${ROSTER_EPISODE_DELTA}). Refusing to publish -- a duplicate episode number would result."
    exit 2
  fi
  if [ "$_abs_diff" -gt 0 ]; then
    log "episode-number guard: discrepancy of ${_diff} is within tolerance (delta=${ROSTER_EPISODE_DELTA}); proceeding with server-side episode number ${EPISODE_NUMBER}"
  else
    log "episode-number guard: server (${EPISODE_COUNT}) agrees with local roster (${ROSTER_EPISODE_COUNT}); proceeding"
  fi
fi

# ------------------------------------- ID53: look for the same job's episode --
# Before creating anything, look in the channel for an episode carrying this
# job's marker (an earlier run that reached Podbean but lost its response). A
# live or scheduled match is reused instead of creating a duplicate; a match
# that is not live is refused. Never runs for --draft verification.
FOUND_EXISTING_EPISODE=0
if [ "$DRAFT_MODE" != "1" ] && [ -n "$EPISODE_JOB_MARKER" ]; then
  _existing="$(printf '%s' "$EPISODES_JSON" | existing_job_episode "$EPISODE_JOB_MARKER")"
  if [ -n "$_existing" ]; then
    IFS=$'\t' read -r _ex_id _ex_status _ex_permalink _ex_number <<< "$_existing"
    case "$_ex_status" in
      publish|future)
        [ -n "$_ex_permalink" ] || die "the same job's episode already exists (episode ${_ex_id}) but carries no permalink; refusing to create another episode"
        log "same job episode already exists in the channel (episode ${_ex_id}, status ${_ex_status}); reusing its permalink instead of creating a duplicate"
        PERMALINK="$_ex_permalink"
        EPISODE_ID="$_ex_id"
        [[ "$_ex_number" =~ ^[0-9]+$ ]] && EPISODE_NUMBER="$_ex_number"
        FOUND_EXISTING_EPISODE=1
        ;;
      *)
        die "the same job's episode already exists (episode ${_ex_id}, status ${_ex_status:-unknown}) but is not live; refusing to create another episode. Resolve the existing episode first."
        ;;
    esac
  fi
fi
EPISODES_JSON=""

# ------------------------------------------------- authorize and upload media --
# uploadAuthorize returns a presigned url plus the file_key that becomes the
# media_key (audio) or logo_key (cover). The bytes are PUT to the presigned url.
upload_file() {
  # $1 = local path, $2 = content type; echoes the file_key on success.
  local path="$1" ct="$2" fn size url presigned key
  fn="$(basename "$path")"
  size="$(filesize "$path")"
  url="$PODBEAN_API/files/uploadAuthorize?access_token=${ACCESS_TOKEN}&content_type=$(urlenc "$ct")&filename=$(urlenc "$fn")&filesize=${size}"
  http_request GET "$url" \
    || { log "uploadAuthorize failed for ${fn} (HTTP ${RESP_CODE:-000}): $(redact "$RESP_BODY")"; return 1; }
  presigned="$(printf '%s' "$RESP_BODY" | json_field presigned_url)"
  key="$(printf '%s' "$RESP_BODY" | json_field file_key)"
  [ -n "$presigned" ] && [ -n "$key" ] || { log "uploadAuthorize returned no presigned_url or file_key"; return 1; }
  # PUT the bytes to the presigned url; Content-Type must match the signed one.
  http_request PUT "$presigned" -T "$path" -H "Content-Type: ${ct}" \
    || { log "presigned upload failed for ${fn} (HTTP ${RESP_CODE:-000})"; return 1; }
  printf '%s' "$key"
}

if [ "$DRY_RUN" = "1" ]; then
  log "dry-run: token, isolation, and numbering resolved; skipping upload and create"
  emit_result "{\"status\":\"dry-run\",\"idempotent_skip\":false,\"episode_number\":${EPISODE_NUMBER},\"episode_title\":$(jstr "$FINAL_TITLE"),\"publish_status\":$(jstr "$PUBLISH_STATUS")}"
  exit 0
fi

MEDIA_KEY=""; LOGO_KEY=""
if [ "$FOUND_EXISTING_EPISODE" != "1" ]; then
AUDIO_CT="$(content_type_for "$AUDIO")"
log "authorizing and uploading audio (${AUDIO_CT})"
MEDIA_KEY="$(upload_file "$AUDIO" "$AUDIO_CT")" || die "audio upload to Podbean failed"
[ -n "$MEDIA_KEY" ] || die "audio upload returned no media_key"

# Cover is REQUIRED in broker/local mode: a cover-less publish is a fail-open
# that violates the fail-closed doctrine (incomplete payloads must never publish).
# Proxy mode enforces the cover earlier via --image-url; this matches that.
[ -n "$COVER" ] || die "--cover is required in broker/local mode (the finalized cover image; Step 10 produced it - a cover-less publish would ship an episode with no artwork)"
[ -f "$COVER" ] || die "cover file not found: $COVER"
LOGO_KEY=""
COVER_CT="$(content_type_for "$COVER")"
log "authorizing and uploading cover (${COVER_CT})"
LOGO_KEY="$(upload_file "$COVER" "$COVER_CT")" || die "cover upload to Podbean failed"
[ -n "$LOGO_KEY" ] || die "cover upload returned no logo_key"

# ---------------------------------------------------------- create episode ----
# T0-19: refuse to create an episode on a token whose channel scope was never
# proven. Every path above either proves it or dies; this is the belt that makes
# a future token path fail closed instead of publishing account-wide.
[ "${CHANNEL_SCOPE_PROVEN:-0}" = "1" ] \
  || die "channel scope was never proven for this token; refusing to create an episode (isolation guard)"

# U2.4 (2026-08-04): a job advanced with --force-waiver must never publish.
# Refuse to assemble the create payload when the job's state carries a waiver event.
assert_not_waived "$JOB_ID" "${STATE_WRITER:-$SCRIPT_DIR/podcast_state.py}" "broker/local publish"

log "creating episode ${EPISODE_NUMBER} on the client's channel (Channel ID ${PODBEAN_PODCAST_ID})"
# The job marker rides in an invisible HTML comment at the end of the show
# notes so a later run can find this job's episode before creating another.
CREATE_CONTENT="$DESCRIPTION"
if [ -n "$EPISODE_JOB_MARKER" ]; then
  CREATE_CONTENT="${DESCRIPTION}

<!-- ${EPISODE_JOB_MARKER} -->"
fi
create_args=(
  --data-urlencode "podcast_id=${PODBEAN_PODCAST_ID}"
  --data-urlencode "title=${FINAL_TITLE}"
  --data-urlencode "content=${CREATE_CONTENT}"
  --data-urlencode "status=${PUBLISH_STATUS}"
  --data-urlencode "type=${EP_TYPE}"
  --data-urlencode "content_explicit=${EXPLICIT}"
  --data-urlencode "apple_episode_type=${EPISODE_TYPE}"
  --data-urlencode "media_key=${MEDIA_KEY}"
  --data-urlencode "episode_number=${EPISODE_NUMBER}"
)
[ -n "$LOGO_KEY" ]         && create_args+=( --data-urlencode "logo_key=${LOGO_KEY}" )
[ -n "$PUBLISH_TIMESTAMP" ] && create_args+=( --data-urlencode "publish_timestamp=${PUBLISH_TIMESTAMP}" )

# Single attempt: an episode create is never retried blindly inside this call.
# A lost response is an unknown result; the next run looks for the job marker
# in the channel first (see the ID53 lookup above) instead of duplicating.
if ! HTTP_MAX_ATTEMPTS=1 http_request POST "$PODBEAN_API/episodes?access_token=${ACCESS_TOKEN}" "${create_args[@]}"; then
  if is_transient_code "$RESP_CODE"; then
    die_transient "episode create failed or its response was lost (HTTP ${RESP_CODE:-000}); not retried to avoid a duplicate episode. Re-run to look for the existing episode first: $(redact "$RESP_BODY")"
  fi
  die "episode create failed (HTTP ${RESP_CODE:-000}): $(redact "$RESP_BODY")"
fi

PERMALINK="$(printf '%s' "$RESP_BODY" | json_field episode permalink_url)"
EPISODE_ID="$(printf '%s' "$RESP_BODY" | json_field episode id)"
fi

# U044: draft mode - the episode was created with status=draft, so it is NOT on
# the live feed. Verify it (fetch it back to prove the full upload+create path
# worked end-to-end) and then delete it, so a verification draft never
# accumulates on the client's channel. The draft's episode id (not its
# permalink) is the handle we need for both steps.
if [ "$DRAFT_MODE" = "1" ]; then
  [ -n "$EPISODE_ID" ] || die "draft episode created but no episode id returned; cannot verify or delete (HTTP ${RESP_CODE}): $(redact "$RESP_BODY")"
  RESP_BODY=""
  log "draft mode: verifying draft episode ${EPISODE_ID} (fetch-back) before deletion"
  DRAFT_STATUS=""
  DRAFT_VERIFIED=false
  if http_request GET "$PODBEAN_API/episodes/${EPISODE_ID}?access_token=${ACCESS_TOKEN}"; then
    DRAFT_STATUS="$(printf '%s' "$RESP_BODY" | json_field episode status)"
    if [ "$DRAFT_STATUS" = "draft" ]; then
      DRAFT_VERIFIED=true
      log "draft verified: episode ${EPISODE_ID} status=draft"
    else
      log "warning: draft fetch-back returned status=${DRAFT_STATUS:-unknown}, not draft"
    fi
  else
    log "warning: draft fetch-back failed (HTTP ${RESP_CODE:-000}); proceeding to delete"
  fi
  RESP_BODY=""
  DRAFT_DELETED=false
  if http_request DELETE "$PODBEAN_API/episodes/${EPISODE_ID}?access_token=${ACCESS_TOKEN}"; then
    DRAFT_DELETED=true
    log "draft episode ${EPISODE_ID} deleted after verification"
  else
    log "warning: draft episode ${EPISODE_ID} could not be deleted (HTTP ${RESP_CODE:-000}); manual cleanup may be needed"
  fi
  RESP_BODY=""
  if [ "$DRAFT_VERIFIED" = "true" ] && [ "$DRAFT_DELETED" = "true" ]; then
    emit_result "{\"status\":\"draft-verified\",\"idempotent_skip\":false,\"draft\":true,\"episode_id\":$(jstr "$EPISODE_ID"),\"episode_number\":${EPISODE_NUMBER},\"episode_title\":$(jstr "$FINAL_TITLE"),\"publish_status\":\"draft\",\"draft_status\":$(jstr "$DRAFT_STATUS"),\"deleted\":${DRAFT_DELETED}}"
    exit 0
  fi
  # A draft run that could not prove the draft or could not delete it is not a
  # verified run: report it truthfully and exit nonzero so no caller reads a
  # false pass.
  DRAFT_REASON=""
  [ "$DRAFT_VERIFIED" = "true" ] || DRAFT_REASON="draft_not_verified"
  if [ "$DRAFT_DELETED" != "true" ]; then
    [ -n "$DRAFT_REASON" ] && DRAFT_REASON="${DRAFT_REASON}_and_delete_failed" || DRAFT_REASON="draft_delete_failed"
  fi
  log "ERROR: draft verification failed (${DRAFT_REASON}) for episode ${EPISODE_ID} (status=${DRAFT_STATUS:-unknown}, deleted=${DRAFT_DELETED})"
  emit_result "{\"status\":\"draft-failed\",\"idempotent_skip\":false,\"draft\":true,\"reason\":$(jstr "$DRAFT_REASON"),\"episode_id\":$(jstr "$EPISODE_ID"),\"episode_number\":${EPISODE_NUMBER},\"episode_title\":$(jstr "$FINAL_TITLE"),\"publish_status\":\"draft\",\"draft_status\":$(jstr "$DRAFT_STATUS"),\"deleted\":${DRAFT_DELETED}}"
  exit 1
fi

[ -n "$PERMALINK" ] || die "episode created but no permalink_url returned (HTTP ${RESP_CODE}): $(redact "$RESP_BODY")"
RESP_BODY=""
log "episode published; permalink captured"

# ---------------------------------------------- record via the sole writer ----
# podcast_state.py is the single state writer (dashboard-design Section 5.4). It
# records podbean_permalink into the ledger and SQLite in lockstep. The Convert
# and Flow custom-field write (Step 16) is a separate slice and is NOT done here.
#
# U039: ALSO record the Podbean MEDIA KEY (mp3_media_key / cover_image_key) as the
# DURABLE reference. The *_media_url values are ephemeral presigned URLs that
# expire; the key never expires and can be re-resolved to a fresh URL on demand
# via `podcast_state.py resolve-media-key`. The key is the primary reference the
# roster should carry forward.
SW="${STATE_WRITER:-$SCRIPT_DIR/podcast_state.py}"
if [ -n "$JOB_ID" ] && [ -f "$SW" ]; then
  if python3 "$SW" output --job-id "$JOB_ID" --field podbean_permalink --value "$PERMALINK" >&2; then
    log "permalink recorded via podcast_state.py for job ${JOB_ID}"
  else
    log "warning: podcast_state.py did not record the permalink; caller must persist it"
  fi
  # The real confirmed publish time travels with the episode link: the
  # scheduled live time for a future release, else the moment this publish was
  # confirmed. The guest-sample delete clock counts a job live only when both
  # the link and this time are on the row.
  PUBLISH_TIME_ISO="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  if [ "$PUBLISH_STATUS" = "future" ] && [ -n "$PUBLISH_TIMESTAMP" ]; then
    PUBLISH_TIME_ISO="$(date -u -r "$PUBLISH_TIMESTAMP" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -d "@${PUBLISH_TIMESTAMP}" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || true)"
    [ -n "$PUBLISH_TIME_ISO" ] || PUBLISH_TIME_ISO="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  fi
  if python3 "$SW" output --job-id "$JOB_ID" --field publish_timestamp --value "$PUBLISH_TIME_ISO" >&2; then
    log "publish time recorded via podcast_state.py for job ${JOB_ID}"
  else
    log "warning: podcast_state.py did not record the publish time; caller must persist it"
  fi
  # Record the durable media key(s). Best-effort: a failure to persist the key is
  # a warning, never fatal (the permalink already landed and the episode is live).
  if [ -n "$MEDIA_KEY" ]; then
    if python3 "$SW" output --job-id "$JOB_ID" --field mp3_media_key --value "$MEDIA_KEY" >&2; then
      log "mp3 media key recorded via podcast_state.py for job ${JOB_ID}"
    else
      log "warning: podcast_state.py did not record the mp3 media key; caller must persist it"
    fi
  fi
  if [ -n "$LOGO_KEY" ]; then
    if python3 "$SW" output --job-id "$JOB_ID" --field cover_image_key --value "$LOGO_KEY" >&2; then
      log "cover media key recorded via podcast_state.py for job ${JOB_ID}"
    else
      log "warning: podcast_state.py did not record the cover media key; caller must persist it"
    fi
  fi
elif [ -n "$JOB_ID" ]; then
  log "podcast_state.py not found at ${SW}; emitting result for the caller to persist"
fi

# ------------------------------------------------------------------- result ----
IDEMPOTENT_SKIP_JSON=false
[ "$FOUND_EXISTING_EPISODE" = "1" ] && IDEMPOTENT_SKIP_JSON=true
emit_result "{\"status\":\"published\",\"idempotent_skip\":${IDEMPOTENT_SKIP_JSON},\"permalink_url\":$(jstr "$PERMALINK"),\"episode_id\":$(jstr "$EPISODE_ID"),\"episode_number\":${EPISODE_NUMBER},\"episode_title\":$(jstr "$FINAL_TITLE"),\"publish_status\":$(jstr "$PUBLISH_STATUS"),\"publish_timestamp\":$( [ -n "$PUBLISH_TIMESTAMP" ] && printf '%s' "$PUBLISH_TIMESTAMP" || printf 'null' ),\"mp3_media_key\":$(jstr "${MEDIA_KEY:-}"),\"cover_image_key\":$(jstr "${LOGO_KEY:-}")}"
exit 0
fi
