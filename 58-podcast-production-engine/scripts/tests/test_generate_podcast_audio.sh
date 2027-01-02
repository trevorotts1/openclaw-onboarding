#!/usr/bin/env bash
# =============================================================================
# U028 :: generate_podcast_audio.sh loudness-gate tests
#
# The audio gate must treat an UNMEASURED master as a hard failure, not a
# warning: exit 0 is contracted to mean duration AND loudness are both sane.
# These tests mock curl/ffmpeg/ffprobe (temp PATH shim, no network, no real
# ffmpeg, no secrets) and assert:
#   1. happy path: a measured, in-band master exits 0 and logs success
#   2. ffmpeg -af ebur128 fails: the script exits non-zero (UNMEASURED), the
#      success line is never reached
#   3. the R128 summary is unparseable (MEASURED_LUFS=NA): the script exits
#      non-zero, the success line is never reached
# =============================================================================
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_UNDER_TEST="$HERE/../generate_podcast_audio.sh"

bash -n "$SCRIPT_UNDER_TEST" || { echo "FAIL: bash -n"; exit 1; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

MOCK_BIN="$WORK/bin"
mkdir -p "$MOCK_BIN"

# --- mock curl: write fake segment bytes to -o <file>, report HTTP 200 ---
cat > "$MOCK_BIN/curl" <<'EOF'
#!/usr/bin/env bash
out=""
prev=""
for a in "$@"; do
  if [[ "$prev" == "-o" ]]; then out="$a"; fi
  if [[ "$prev" == "-d" && "$a" == @* && -n "${FAKE_CURL_CAPTURE:-}" ]]; then
    n=$(( $(ls "$FAKE_CURL_CAPTURE" 2>/dev/null | wc -l | tr -d ' ') + 1 ))
    cp "${a#@}" "$FAKE_CURL_CAPTURE/payload-$n.json"
  fi
  prev="$a"
done
if [[ "${FAKE_CURL_402:-0}" == "1" ]]; then
  [[ -n "$out" ]] && printf '{"message":"payment required"}' > "$out"
  printf '402'
  exit 0
fi
[[ -n "$out" ]] && printf 'FAKE_MP3_BYTES' > "$out"
printf '200'
EOF

# --- mock ffprobe: report a sane duration (above PODCAST_MIN_DURATION=30) ---
cat > "$MOCK_BIN/ffprobe" <<'EOF'
#!/usr/bin/env bash
echo "45.0"
EOF

# --- mock ffmpeg: dispatch on the call shape ---
#   -f concat           -> join pass: create the output (last arg)
#   loudnorm + -f null  -> measurement pass: emit the loudnorm JSON on stderr
#   libmp3lame          -> mastering pass: create the output mp3
#   ebur128             -> verify pass: emit an R128 summary on stderr, or
#                         fail / emit no summary per the FAKE_FFMPEG_* knobs
cat > "$MOCK_BIN/ffmpeg" <<'EOF'
#!/usr/bin/env bash
args="$*"
last="${@: -1}"
if [[ "$args" == *"-f concat"* ]]; then
  printf 'FAKE_WAV' > "$last"
  exit 0
fi
if [[ "$args" == *"loudnorm="* && "$args" == *"-f null"* ]]; then
  cat >&2 <<'JSON'
[Parsed_loudnorm_0]
{
	"input_i" : "-23.50",
	"input_lra" : "1.20",
	"input_tp" : "-3.50",
	"input_thresh" : "-33.50",
	"target_offset" : "0.50"
}
JSON
  exit 0
fi
if [[ "$args" == *"libmp3lame"* ]]; then
  printf 'FAKE_MASTERED_MP3' > "$last"
  exit 0
fi
if [[ "$args" == *"ebur128"* ]]; then
  if [[ "${FAKE_FFMPEG_R128_FAIL:-0}" == "1" ]]; then
    echo "mock ebur128 failure" >&2
    exit 1
  fi
  if [[ "${FAKE_FFMPEG_R128_NO_SUMMARY:-0}" == "1" ]]; then
    echo "no summary here" >&2
    exit 0
  fi
  cat >&2 <<'SUMMARY'
[Parsed_ebur128_0] Summary:

  Integrated loudness:
    I:         -15.0 LUFS
    Threshold: -25.1 LUFS
SUMMARY
  exit 0
fi
exit 0
EOF
chmod +x "$MOCK_BIN/curl" "$MOCK_BIN/ffprobe" "$MOCK_BIN/ffmpeg"

SCRIPT_FILE="$WORK/script.txt"
printf 'Hello and welcome to the show.\n\nThis is the second beat of the episode.\n' > "$SCRIPT_FILE"

run_script() {
  # env knobs: mock PATH, fake key (never printed), temp HOME so the secret-store
  # scan finds nothing. Returns the script's exit code; captures stdout+stderr.
  local outfile="$1"; shift
  env PATH="$MOCK_BIN:$PATH" \
      FISH_AUDIO_API_KEY="fake-key-for-tests" \
      FISH_AUDIO_VOICE_ID="fake-reference-id" \
      HOME="$WORK/home" \
      "$@" \
      bash "$SCRIPT_UNDER_TEST" "${RUN_SCRIPT_FILE:-$SCRIPT_FILE}" "fake-reference-id" "drama-3" "$outfile" \
      > "$WORK/out.log" 2>&1
}

fail=0

# --- Test 1: happy path — measured, in-band master exits 0 ---
if run_script "$WORK/happy.mp3"; then
  if grep -q "SUCCESS, mastered audio verified" "$WORK/out.log"; then
    echo "PASS: happy path exits 0 and reports success"
  else
    echo "FAIL: happy path exited 0 but never logged the success line"
    fail=1
  fi
else
  echo "FAIL: happy path exited non-zero"
  sed 's/^/    /' "$WORK/out.log"
  fail=1
fi

# --- Test 2: ebur128 measurement fails — hard failure, no success line ---
if run_script "$WORK/r128fail.mp3" FAKE_FFMPEG_R128_FAIL=1; then
  echo "FAIL: script exited 0 when the loudness measurement failed"
  fail=1
else
  if grep -q "SUCCESS, mastered audio verified" "$WORK/out.log"; then
    echo "FAIL: success line reached despite a failed measurement"
    fail=1
  elif grep -q "UNMEASURED" "$WORK/out.log"; then
    echo "PASS: failed measurement exits non-zero (UNMEASURED, success line never reached)"
  else
    echo "FAIL: exited non-zero but without the UNMEASURED diagnostic"
    sed 's/^/    /' "$WORK/out.log"
    fail=1
  fi
fi

# --- Test 3: unparseable R128 summary (MEASURED_LUFS=NA) — hard failure ---
if run_script "$WORK/r128na.mp3" FAKE_FFMPEG_R128_NO_SUMMARY=1; then
  echo "FAIL: script exited 0 when the loudness summary was unparseable (NA)"
  fail=1
else
  if grep -q "SUCCESS, mastered audio verified" "$WORK/out.log"; then
    echo "FAIL: success line reached despite an unparseable loudness summary"
    fail=1
  elif grep -q "UNMEASURED" "$WORK/out.log"; then
    echo "PASS: unparseable summary (NA) exits non-zero (success line never reached)"
  else
    echo "FAIL: exited non-zero but without the UNMEASURED diagnostic"
    sed 's/^/    /' "$WORK/out.log"
    fail=1
  fi
fi

# --- Test 4: the approved host voice setting is accepted under another name ---
if run_script "$WORK/alias.mp3" FISH_AUDIO_VOICE_ID="" FISH_AUDIO_REFERENCE_ID="fake-reference-id"; then
  if grep -q "SUCCESS, mastered audio verified" "$WORK/out.log"; then
    echo "PASS: approved host voice alias accepted"
  else
    echo "FAIL: alias run exited 0 without the success line"
    fail=1
  fi
else
  echo "FAIL: approved host voice alias was refused"
  sed 's/^/    /' "$WORK/out.log"
  fail=1
fi

# --- Test 5: a host reference that differs from the approved voice is refused ---
if run_script "$WORK/mismatch.mp3" FISH_AUDIO_VOICE_ID="other-voice"; then
  echo "FAIL: script exited 0 for a host reference that differs from the approved voice"
  fail=1
else
  if grep -q "SUCCESS, mastered audio verified" "$WORK/out.log"; then
    echo "FAIL: success line reached for a mismatched host voice"
    fail=1
  elif grep -q "does not match the approved host voice" "$WORK/out.log"; then
    echo "PASS: mismatched host voice refused before any request"
  else
    echo "FAIL: mismatched host voice exited non-zero without the refusal diagnostic"
    sed 's/^/    /' "$WORK/out.log"
    fail=1
  fi
fi

# --- Test 6: HTTP 402 stops at once with its own exit code, no retry, and
# FISH_TTS_ATTEMPTS_MAX=10 is clamped to the 2-try limit ---
CREDIT_RC=0
run_script "$WORK/credit.mp3" FAKE_CURL_402=1 FISH_TTS_ATTEMPTS_MAX=10 || CREDIT_RC=$?
if [[ "$CREDIT_RC" -eq 6 ]]; then
  if grep -q "FISH AUDIO CREDIT EXHAUSTED" "$WORK/out.log" \
      && grep -q "attempt 1 of 2" "$WORK/out.log" \
      && [[ "$(grep -c 'attempt 1 of 2' "$WORK/out.log")" -eq 1 ]] \
      && [[ "$(grep -c 'attempt 2 of 2' "$WORK/out.log")" -eq 0 ]] \
      && ! grep -q "of 10" "$WORK/out.log"; then
    echo "PASS: 402 exits 6 at once without a retry and the retry env is clamped to 2"
  else
    echo "FAIL: 402 exit code was 6 but a retry, unclamped limit or wrong message was logged"
    sed 's/^/    /' "$WORK/out.log"
    fail=1
  fi
else
  echo "FAIL: 402 credit-out exited ${CREDIT_RC}, expected 6"
  sed 's/^/    /' "$WORK/out.log"
  fail=1
fi

# --- Test 7: a long sentence over the byte cap splits outside emotion tags ---
CAP="$WORK/captured"
mkdir -p "$CAP"
LONG_FILE="$WORK/long-sentence.txt"
python3 - "$LONG_FILE" <<'PYEOF'
import sys
tag = "[warm and steady, like a friend telling a story]"
body = " ".join("word%d" % i for i in range(40))
text = ("%s Starting the long sentence %s <soft>quiet words inside the tag</soft>"
        " and more words follow here without a full stop" % (tag, body))
open(sys.argv[1], "w", encoding="utf-8").write(text + "\n")
PYEOF
SEG_RC=0
RUN_SCRIPT_FILE="$LONG_FILE" run_script "$WORK/long.mp3" FAKE_CURL_CAPTURE="$CAP" FISH_MAX_SEGMENT_BYTES=100 || SEG_RC=$?
if [[ "$SEG_RC" -ne 0 ]]; then
  echo "FAIL: long sentence render exited $SEG_RC"
  sed 's/^/    /' "$WORK/out.log"
  fail=1
elif python3 - "$CAP" <<'PYEOF'
import json, os, sys
d = sys.argv[1]
files = sorted(os.listdir(d))
assert len(files) > 1, files
whole_tag_seen = False
for name in files:
    text = json.load(open(os.path.join(d, name), encoding="utf-8"))["text"]
    assert len(text.encode("utf-8")) <= 100, (name, len(text.encode("utf-8")))
    depth = 0
    for ch in text:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        assert depth >= 0, (name, text)
    assert depth == 0, (name, text)
    assert text.count("<soft>") == text.count("</soft>"), (name, text)
    if "[warm and steady, like a friend telling a story]" in text:
        whole_tag_seen = True
assert whole_tag_seen, "the direction tag was broken across segments"
PYEOF
then
  echo "PASS: long sentence splits under the byte cap without breaking emotion tags"
else
  echo "FAIL: long sentence split broke an emotion tag or the byte cap"
  fail=1
fi

# --- Test 8: spend is recorded through the ledger at the real 50 dollars per
# million bytes price ---
LEDGER_STATE="$WORK/ledger-state"
mkdir -p "$LEDGER_STATE"
LEDGER_RC=0
run_script "$WORK/ledger.mp3" PODCAST_CLIENT_ID="fixture-client" \
  PODCAST_ENGINE_STATE_DIR="$LEDGER_STATE" || LEDGER_RC=$?
if [[ "$LEDGER_RC" -ne 0 ]]; then
  echo "FAIL: ledger metering run exited $LEDGER_RC"
  sed 's/^/    /' "$WORK/out.log"
  fail=1
elif python3 - "$LEDGER_STATE" "$SCRIPT_FILE" <<'PYEOF'
import glob, json, os, sys
state, script_file = sys.argv[1], sys.argv[2]
files = glob.glob(os.path.join(state, "ledger", "*.json"))
assert files, "no daily ledger written"
total = 0.0
for path in files:
    daily = json.load(open(path, encoding="utf-8"))
    total += float(daily["clients"]["fixture-client"]["usd_total"])
text = open(script_file, encoding="utf-8").read().strip()
expected = len(text.encode("utf-8")) * 0.00005
assert abs(total - expected) < 1e-9, (total, expected)
PYEOF
then
  echo "PASS: Basic render spend is recorded at the real price"
else
  echo "FAIL: Basic render spend was not recorded at the real price"
  fail=1
fi

if [[ "$fail" -ne 0 ]]; then
  echo "== test_generate_podcast_audio: FAIL =="
  exit 1
fi
echo "== test_generate_podcast_audio: PASS =="
