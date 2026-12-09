#!/usr/bin/env bash
# lib-celebration-loudness.sh -- normalize a celebration video's audio to normal
# phone loudness (EBU R128, -16 LUFS, -1.5 dBTP) before it is sent.
#
# DEC9 order 4 (Trevor): the MiniMax H3 celebration video had sound but it was too
# quiet (mean -40 dB). Every celebration video is normalized here before it is
# uploaded to GHL or sent to Telegram.
#
# Design:
#   - Measure first (loudnorm print_format=json on a null sink). If the program
#     loudness is already inside -18..-14 LUFS we do nothing: that is the
#     idempotence, and it means a second call never re-encodes.
#   - Two-pass loudnorm (measured_* values) for accuracy; single-pass dynamic as
#     fallback when the measurement cannot be parsed.
#   - The VIDEO stream is stream-copied (-c:v copy): picture bytes are untouched,
#     so this cannot reduce picture quality and is fast.
#   - Atomic replace: encode to a sibling temp file, mv over the original.
#   - Never fatal: no audio stream, no ffmpeg, silent track or an encode failure
#     log a WARN and leave the file as it was. A closeout is never blocked by
#     this step; the caller keeps a real video either way.
#
# Sourced by generate-celebration-video.sh (fresh render, before GHL upload and
# Telegram) and send-telegram-celebration.sh (slot 4, covers videos rendered
# before this fix and --redeliver). Safe to source twice.
# shellcheck disable=SC2034  # ZHC_LOUDNESS_* are read by the sourcing caller.

ZHC_LOUDNESS_TARGET_I="${ZHC_LOUDNESS_TARGET_I:--16}"
ZHC_LOUDNESS_TARGET_TP="${ZHC_LOUDNESS_TARGET_TP:--1.5}"
ZHC_LOUDNESS_TARGET_LRA="${ZHC_LOUDNESS_TARGET_LRA:-11}"
ZHC_LOUDNESS_OK_LOW="${ZHC_LOUDNESS_OK_LOW:--18}"
ZHC_LOUDNESS_OK_HIGH="${ZHC_LOUDNESS_OK_HIGH:--14}"

# _zc_loud_measure <file> -> echoes the loudnorm JSON block on stdout, rc 0 on success.
_zc_loud_measure() {
  local f="$1" out
  out=$(ffmpeg -hide_banner -nostats -i "$f" -map 0:a:0 -vn \
    -af "loudnorm=I=${ZHC_LOUDNESS_TARGET_I}:TP=${ZHC_LOUDNESS_TARGET_TP}:LRA=${ZHC_LOUDNESS_TARGET_LRA}:print_format=json" \
    -f null - 2>&1) || return 1
  # The JSON is the last {...} block on stderr; isolate it.
  printf '%s\n' "$out" | sed -n '/^{/,/^}/p' | tail -40
}

# _zc_loud_get <json> <key> -> field value (empty when absent).
_zc_loud_get() {
  printf '%s' "$1" | jq -r --arg k "$2" '.[$k] // empty' 2>/dev/null
}

# _zc_has_audio <file> -> 0 when the file carries at least one audio stream.
_zc_has_audio() {
  local n
  n=$(ffprobe -v error -select_streams a -show_entries stream=index -of csv=p=0 "$1" 2>/dev/null | wc -l | tr -d ' ')
  [[ "$n" =~ ^[0-9]+$ ]] && (( n > 0 ))
}

# _zc_in_band <measured_i> -> 0 when program loudness is already phone-normal.
_zc_in_band() {
  local i="$1"
  [[ -z "$i" || "$i" == "-inf" || "$i" == "inf" ]] && return 1
  awk -v a="$i" -v lo="$ZHC_LOUDNESS_OK_LOW" -v hi="$ZHC_LOUDNESS_OK_HIGH" 'BEGIN{exit !(a>=lo && a<=hi)}'
}

# normalize_celebration_loudness <file> [log_fn]
#   log_fn (optional) receives "<LEVEL> <message>". Returns 0 when the file is
#   usable afterwards (normalized, already in band, or deliberately left alone);
#   always 0 -- this helper never fails a closeout. Its actions are reported via
#   ZHC_LOUDNESS_RESULT (normalized|in-band|no-audio|no-ffmpeg|failed) and
#   ZHC_LOUDNESS_BEFORE / ZHC_LOUDNESS_AFTER (LUFS strings).
normalize_celebration_loudness() {
  local f="$1" logfn="${2:-}"
  ZHC_LOUDNESS_RESULT=""; ZHC_LOUDNESS_BEFORE=""; ZHC_LOUDNESS_AFTER=""
  _l() { [[ -n "$logfn" ]] && "$logfn" "$1" "$2"; }

  [[ -f "$f" && -s "$f" ]] || { ZHC_LOUDNESS_RESULT="no-file"; _l WARN "loudness: no such file to normalize ('$f')"; return 0; }
  if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
    ZHC_LOUDNESS_RESULT="no-ffmpeg"
    _l WARN "loudness: ffmpeg/ffprobe not installed -- video sent as-is (may be quiet)"
    return 0
  fi
  if ! _zc_has_audio "$f"; then
    ZHC_LOUDNESS_RESULT="no-audio"
    _l INFO "loudness: no audio stream -- nothing to normalize"
    return 0
  fi

  local json before
  json="$(_zc_loud_measure "$f" 2>/dev/null)" || json=""
  before="$(_zc_loud_get "$json" input_i)"
  ZHC_LOUDNESS_BEFORE="$before"
  if _zc_in_band "$before"; then
    ZHC_LOUDNESS_RESULT="in-band"
    _l INFO "loudness: already ${before} LUFS (band ${ZHC_LOUDNESS_OK_LOW}..${ZHC_LOUDNESS_OK_HIGH}) -- no re-encode"
    return 0
  fi
  # A silent track (loudnorm reports -inf or an absurdly low level) must not be
  # amplified into hiss: leave it, loudly.
  if [[ -z "$before" || "$before" == "-inf" ]] || awk -v a="$before" 'BEGIN{exit !(a<-70)}'; then
    ZHC_LOUDNESS_RESULT="silent"
    _l WARN "loudness: track reads '${before:-unmeasurable}' LUFS (effectively silent) -- not amplifying; video sent as-is"
    return 0
  fi

  local tmp="${f%.*}.loudnorm.$$.mp4" af
  local mi mtp mlra mth moff
  mi="$(_zc_loud_get "$json" input_i)"; mtp="$(_zc_loud_get "$json" input_tp)"
  mlra="$(_zc_loud_get "$json" input_lra)"; mth="$(_zc_loud_get "$json" input_thresh)"
  moff="$(_zc_loud_get "$json" target_offset)"
  if [[ -n "$mi" && -n "$mtp" && -n "$mlra" && -n "$mth" && -n "$moff" ]]; then
    af="loudnorm=I=${ZHC_LOUDNESS_TARGET_I}:TP=${ZHC_LOUDNESS_TARGET_TP}:LRA=${ZHC_LOUDNESS_TARGET_LRA}:measured_I=${mi}:measured_TP=${mtp}:measured_LRA=${mlra}:measured_thresh=${mth}:offset=${moff}:linear=true"
  else
    # Measurement unparseable -> single-pass dynamic loudnorm is still far better than -40 LUFS.
    af="loudnorm=I=${ZHC_LOUDNESS_TARGET_I}:TP=${ZHC_LOUDNESS_TARGET_TP}:LRA=${ZHC_LOUDNESS_TARGET_LRA}"
    _l WARN "loudness: first-pass measurement unparseable -- falling back to single-pass loudnorm"
  fi

  local err
  if ! err=$(ffmpeg -hide_banner -nostats -y -i "$f" -map 0:v -map 0:a -c:v copy \
      -af "$af" -c:a aac -b:a 192k -ar 48000 "$tmp" 2>&1); then
    rm -f "$tmp" 2>/dev/null
    ZHC_LOUDNESS_RESULT="failed"
    _l WARN "loudness: re-encode failed ($(printf '%s' "$err" | tail -1)) -- video sent as-is (may be quiet)"
    return 0
  fi
  if [[ ! -s "$tmp" ]]; then
    rm -f "$tmp" 2>/dev/null
    ZHC_LOUDNESS_RESULT="failed"
    _l WARN "loudness: re-encode produced no bytes -- video sent as-is (may be quiet)"
    return 0
  fi
  mv -f "$tmp" "$f" || { rm -f "$tmp" 2>/dev/null; ZHC_LOUDNESS_RESULT="failed"; _l WARN "loudness: could not replace '$f' -- video sent as-is"; return 0; }

  local after
  after="$(_zc_loud_get "$(_zc_loud_measure "$f" 2>/dev/null)" input_i)"
  ZHC_LOUDNESS_AFTER="$after"
  ZHC_LOUDNESS_RESULT="normalized"
  if _zc_in_band "$after"; then
    _l INFO "loudness: normalized ${before} LUFS -> ${after} LUFS (target ${ZHC_LOUDNESS_TARGET_I})"
  else
    _l WARN "loudness: normalized ${before} LUFS -> ${after:-unmeasured} LUFS (outside ${ZHC_LOUDNESS_OK_LOW}..${ZHC_LOUDNESS_OK_HIGH}); video still sent"
  fi
  return 0
}
