#!/usr/bin/env bash
# test-celebration-video-minimax-h3.sh
#
# DEC6 FIN-C proof (offline, no credits spent, no network):
#  1. Each model request the script builds matches the KIE registry's field NAMES and TYPES
#     for that model (74-kie-live-adapter/references/kie-model-registry.json).
#  2. The H3 prompt passes the adapter's own length rule (kie_live_adapter.py prompt-budget,
#     which is policy_band at :611-626 applied by cmd_prompt_budget).
#  3. The attempt order is H3 reference -> H3 text -> HappyWan, and an operator override
#     keeps the old order.
#
# Every request is captured by a local mock of the KIE transport, reached through the
# adapter's localhost-only test hooks. Nothing here touches kie.ai.
#
# EXIT 0 = all PASS, 1 = any FAIL.

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TARGET="$REPO/37-zhc-closeout/scripts/generate-celebration-video.sh"
ADAPTER="$REPO/74-kie-live-adapter/scripts/kie_live_adapter.py"
REGISTRY="$REPO/74-kie-live-adapter/references/kie-model-registry.json"
POLICY_ROOT="$REPO"          # _policy_rows() reads 67-kie-video/models.json from here

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf 'PASS %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf 'FAIL %s\n' "$1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/fin-c-h3.XXXXXX")"
trap 'kill "${MOCK_PID:-}" 2>/dev/null; rm -rf "$WORK"' EXIT
export KIE_LIVE_MIN_SPACING=0 KIE_LIVE_POLL_INITIAL=0.1
export KIE_POLICY_ROOT="$POLICY_ROOT"

: > "$WORK/requests.jsonl"     # every createTask body
MODE_FILE="$WORK/mode"; echo success > "$MODE_FILE"
PORT=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()')

cat > "$WORK/mock.py" <<'PY'
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
WORK = os.environ["WORK"]; REQ = os.path.join(WORK, "requests.jsonl")
SCHEMA = json.load(open(os.environ["REGISTRY"]))
SCHEMAS = {m["id"]: m for m in SCHEMA["models"]}
def openapi_for(model):
    e = SCHEMAS.get(model) or {}
    props = dict(e.get("input_fields") or {})
    req = list(e.get("required") or [])
    inp = {"type": "object", "required": req, "properties": props}
    if e.get("branches"):
        inp["oneOf"] = [{"type": "object", "required": b.get("required") or [],
                         "properties": b.get("fields") or {}} for b in e["branches"]]
    return {"paths": {"/api/v1/jobs/createTask": {"post": {"requestBody": {"content": {
        "application/json": {"schema": {"type": "object", "properties": {"model": {"type": "string"},
                                                                        "input": inp}}}}}}}}}
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _j(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def _b(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        try: return json.loads(self.rfile.read(n) or b"{}")
        except Exception: return {}
    def do_POST(self):
        p = self.path.split("?")[0]; b = self._b()
        if p == "/api/file-base64-upload":
            fn = b.get("fileName", "ref.png")
            return self._j(200, {"success": True, "code": 200, "data": {
                "downloadUrl": "http://%s/hosted/%s" % (self.headers["Host"], fn)}})
        if p == "/api/file-url-upload":
            fn = b.get("fileName", "ref.png")
            return self._j(200, {"success": True, "code": 200, "data": {
                "downloadUrl": "http://%s/hosted/%s" % (self.headers["Host"], fn)}})
        if p == "/api/v1/jobs/createTask":
            with open(REQ, "a") as f: f.write(json.dumps(b) + "\n")
            return self._j(200, {"code": 200, "data": {"taskId": "task-%d" % (1 + sum(1 for _ in open(REQ)))}})
        return self._j(404, {"error": "no route"})
    def do_GET(self):
        p = self.path.split("?")[0]
        if p.startswith("/api/v1/models/") and p.endswith("/schema"):
            model = p[len("/api/v1/models/"):-len("/schema")]
            return self._j(200, {"code": 200, "data": {"model": model, "openapi": openapi_for(model)}})
        q = dict(kv.split("=", 1) for kv in self.path.split("?", 1)[1].split("&")) if "?" in self.path else {}
        if p == "/api/v1/jobs/recordInfo":
            mode = open(os.path.join(WORK, "mode")).read().strip()
            if mode == "hard-fail":
                return self._j(200, {"code": 200, "data": {"state": "fail", "failMsg": "content policy violation"}})
            return self._j(200, {"code": 200, "data": {"state": "success", "resultJson": json.dumps(
                {"resultUrls": ["http://%s/out/video.mp4" % self.headers["Host"]]})}})
        if p.startswith("/out/"):
            d = b"\x00\x00\x00\x18ftypmp42" + b"FAKEMP4" * 4
            self.send_response(200); self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d); return
        if p.startswith("/hosted/"):
            self.send_response(200); self.send_header("Content-Length", "3"); self.end_headers()
            self.wfile.write(b"png"); return
        return self._j(404, {"error": "no route"})
HTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
PY
WORK="$WORK" PORT="$PORT" REGISTRY="$REGISTRY" python3 "$WORK/mock.py" &
MOCK_PID=$!
BASE="http://127.0.0.1:$PORT"
for _ in $(seq 1 50); do curl -s "$BASE/api/v1/jobs/recordInfo?taskId=x" >/dev/null 2>&1 && break; sleep 0.1; done

# ---- fixture box ---------------------------------------------------------
BOX="$WORK/box"; mkdir -p "$BOX/.openclaw/workspace"
STATE="$BOX/.openclaw/workspace/.workforce-build-state.json"
LOG="$BOX/.openclaw/workspace/.zhc-closeout.log"
ORG="$BOX/.openclaw/workspace/.zhc-inf1-output.png"
printf '\x89PNG\r\n\x1a\nFAKEPNGDATA' > "$ORG"
AUDIO="$BOX/.openclaw/workspace/celebration.wav"
# 5 s of silence at 8 kHz mono, a real WAV so ffprobe can read a duration.
ffmpeg -v error -f lavfi -i anullsrc=r=8000:cl=mono -t 5 -y "$AUDIO" >/dev/null 2>&1 || printf 'RIFF' > "$AUDIO"

write_state() {  # <mode: refs|norefs|override>
  case "$1" in
    refs)     jq -n --arg i1 "file://$ORG" --arg l "$ORG" \
                '{companyName:"Acme Fixture",ownerName:"Pat Fixture",agentName:"Robo Fixture",
                  industry:"fixtures",infographic1Url:$i1,infographic1LocalPath:$i1,logoUrl:$l}' > "$STATE" ;;
    norefs)   jq -n '{companyName:"Acme Fixture",ownerName:"Pat Fixture",agentName:"Robo Fixture",
                      industry:"fixtures",infographic1Url:"",infographic1LocalPath:"",logoUrl:""}' > "$STATE" ;;
    override) jq -n --arg i1 "file://$ORG" \
                '{companyName:"Acme Fixture",ownerName:"Pat Fixture",agentName:"Robo Fixture",
                  industry:"fixtures",infographic1Url:$i1,infographic1LocalPath:$i1,logoUrl:""}' > "$STATE" ;;
  esac
}

run_script() {  # <extra env...>
  : > "$WORK/requests.jsonl"; rm -f "$BOX/.openclaw/workspace/"*.mp4
  env HOME="$BOX" ZHC_STATE_FILE="$STATE" ZHC_LOG_FILE="$LOG" \
      KIE_API_KEY="fixture-key-0000000000000000" KIE_API_BASE="$BASE" KIE_UPLOAD_BASE="$BASE" \
      ZHC_VIDEO_POLL_TIMEOUT_SEC=30 ZHC_VIDEO_RETRY_BACKOFF_BASE=0 \
      KIE_LIVE_CACHE_DIR="$WORK/cache" KIE_LIVE_RECEIPT_DIR="$WORK/receipts" \
      "$@" timeout 180 bash "$TARGET" > "$WORK/run.out" 2>&1
  echo $?
}

# ---- 1. requests match the registry: names and types ---------------------
# Compares each captured body's input against the registry row for that model:
#  - every field the body sends must exist in the row's input_fields
#  - the JSON type must equal the declared type ("integer" is int and not bool)
#  - enum fields must hold a declared member
check_requests_against_registry() {
  python3 - "$REGISTRY" "$WORK/requests.jsonl" <<'PY'
import json, sys
reg, reqf = sys.argv[1], sys.argv[2]
rows = {m["id"]: m for m in json.load(open(reg))["models"]}
TYPE = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}
bad = 0; seen = []
for line in open(reqf):
    if not line.strip():
        continue
    b = json.loads(line); model = b.get("model"); inp = b.get("input") or {}
    seen.append(model)
    row = rows.get(model)
    if not row:
        print("FAIL %s: not a registry model" % model); bad += 1; continue
    fields = row.get("input_fields") or {}
    for k, v in inp.items():
        if k not in fields:
            print("FAIL %s: field %r is not declared (declared: %s)" % (model, k, sorted(fields))); bad += 1; continue
        want = fields[k].get("type")
        if want:
            exp = TYPE[want]
            ok = isinstance(v, exp) and not (want == "integer" and isinstance(v, bool))
            if not ok:
                print("FAIL %s: field %r is %s, registry says %s" % (model, k, type(v).__name__, want)); bad += 1
        if "enum" in fields[k] and v not in fields[k]["enum"]:
            print("FAIL %s: field %r value %r not in enum %s" % (model, k, v, fields[k]["enum"])); bad += 1
    for r in row.get("required") or []:
        if r not in inp:
            print("FAIL %s: required field %r missing" % (model, r)); bad += 1
print("SEEN %s" % ",".join(seen))
sys.exit(1 if bad else 0)
PY
}

echo "=== 1. default ladder: H3 reference -> requests match the registry ==="
write_state refs
rc=$(run_script ZHC_CELEBRATION_AUDIO_URL="$AUDIO")
[[ "$rc" == "0" ]] && pass "default run exits 0" || { fail "default run exited $rc"; tail -6 "$WORK/run.out"; }
first_model=$(head -1 "$WORK/requests.jsonl" | jq -r '.model // empty')
[[ "$first_model" == "minimax-h3/reference-to-video" ]] && pass "first request is minimax-h3/reference-to-video" \
  || fail "first request model was '$first_model'"
if check_requests_against_registry > "$WORK/reg.out" 2>&1; then pass "every request field name and type matches the registry"
else fail "a request field did not match the registry"; cat "$WORK/reg.out"; fi
# The reference request must carry the pictures in order (org chart, then logo) and an audio URL.
jq -e '.input.reference_image_urls | length == 2' "$WORK/requests.jsonl" >/dev/null 2>&1 \
  && pass "reference_image_urls carries both pictures (org chart, then logo)" \
  || fail "reference_image_urls did not carry two pictures: $(head -1 "$WORK/requests.jsonl" | jq -c '.input.reference_image_urls')"
jq -e '.input.reference_audio_urls | length == 1' "$WORK/requests.jsonl" >/dev/null 2>&1 \
  && pass "reference_audio_urls carries the supplied celebration clip" \
  || fail "reference_audio_urls missing"
jq -e '.input.aspect_ratio == "16:9" and .input.resolution == "768P"' "$WORK/requests.jsonl" >/dev/null 2>&1 \
  && pass "aspect_ratio 16:9 and resolution 768P" || fail "aspect/resolution wrong"
jq -e '.input.duration | type == "number"' "$WORK/requests.jsonl" >/dev/null 2>&1 \
  && pass "duration is a whole number, not a string" || fail "duration is not numeric"

echo "=== 2. no public picture: first attempt is the H3 text route ==="
write_state norefs
rc=$(run_script)
[[ "$rc" == "0" ]] && pass "no-reference run exits 0" || { fail "no-reference run exited $rc"; tail -6 "$WORK/run.out"; }
first_model=$(head -1 "$WORK/requests.jsonl" | jq -r '.model // empty')
[[ "$first_model" == "minimax-h3/text-to-video" ]] && pass "first request is minimax-h3/text-to-video" \
  || fail "first request model was '$first_model'"
if check_requests_against_registry > "$WORK/reg2.out" 2>&1; then pass "text route fields match the registry"
else fail "text route fields did not match"; cat "$WORK/reg2.out"; fi

echo "=== 3. operator override keeps the old order (2x named model, then H3_PRIMARY) ==="
# Overriding to an H3 route must skip the reference route even when pictures exist,
# and the ladder must still end on H3_PRIMARY: with every job failing, the script walks
# all three attempts (override, override, H3_PRIMARY) and the log names the third.
write_state override
: > "$LOG"
echo hard-fail > "$MODE_FILE"
rc=$(run_script ZHC_CELEBRATION_VIDEO_MODEL=minimax-h3/text-to-video)
echo success > "$MODE_FILE"
[[ "$rc" != "0" ]] && pass "override run with every job failing exits non-zero (soft-fail kept)" \
  || fail "override run exited 0 despite every job failing"
first_model=$(head -1 "$WORK/requests.jsonl" | jq -r '.model // empty')
[[ "$first_model" == "minimax-h3/text-to-video" ]] && pass "override is honoured on attempt 1 (reference route skipped)" \
  || fail "override ignored: '$first_model'"
grep -q 'attempt 3: falling back to minimax-h3/reference-to-video' "$LOG" \
  && pass "override keeps H3_PRIMARY (minimax-h3/reference-to-video) as the last attempt" \
  || fail "override no longer falls back to H3_PRIMARY: $(grep -c 'attempt' "$LOG") attempt lines"
# Field TYPES per builder: both builders pass duration as a JSON number.
h3_builder=$(sed -n '/^build_request_h3()/,/^}/p' "$TARGET")
hw_builder=$(sed -n '/^build_request_happywan()/,/^}/p' "$TARGET")
printf '%s' "$h3_builder" | grep -q -- '--argjson dur' \
  && pass "H3 builder passes duration as a number (--argjson)" \
  || fail "H3 builder no longer passes duration as a number"
printf '%s' "$hw_builder" | grep -q -- '--argjson dur' \
  && pass "HappyWan builder passes duration as a number (--argjson)" \
  || fail "HappyWan builder no longer passes duration as a number"

echo "=== 3b. HappyWan: a saved Gemini Omni setting runs as happywan/video at 480P, with the pictures and the sound ==="
# KIE_PROMPT_POLICY_TEST_OFF is Skill 74's transport-test hook: it lets this mock see the body. The
# prompt itself is under HappyWan's floor; section 4 proves the real rule still refuses it.
for old in gemini-omni-video google/gemini-omni-flash-1-2 "Gemini Omni"; do
  write_state refs; : > "$LOG"
  rc=$(run_script ZHC_CELEBRATION_VIDEO_MODEL="$old" ZHC_CELEBRATION_AUDIO_URL="$AUDIO" KIE_PROMPT_POLICY_TEST_OFF=1)
  [[ "$rc" == "0" ]] && pass "setting '$old' exits 0" || { fail "setting '$old' exited $rc"; tail -6 "$WORK/run.out"; }
  jq -e -s 'length == 1 and .[0].model == "happywan/video" and (.[0].input | del(.prompt, .reference_image_urls, .reference_audio_urls)
      == {aspect_ratio: "16:9", duration: 8, resolution: "480P", audio: true}
      and (.reference_image_urls | length) == 2 and (.reference_audio_urls | length) == 1)' "$WORK/requests.jsonl" >/dev/null 2>&1 \
    && pass "setting '$old' sent one happywan/video job: 480P, 8 s, both pictures, the clip" \
    || fail "setting '$old' sent: $(jq -c 'del(.input.prompt)' "$WORK/requests.jsonl")"
  grep -q "$old is no longer used" "$LOG" && pass "setting '$old' is named in the log" || fail "no notice for '$old'"
  if check_requests_against_registry > "$WORK/reg3.out" 2>&1; then pass "HappyWan field names, types and values match the registry"
  else fail "HappyWan fields did not match"; cat "$WORK/reg3.out"; fi
done
for pair in 2:2 45:45 46:8 1:8 08:8 ten:8; do
  write_state norefs
  rc=$(run_script ZHC_CELEBRATION_VIDEO_MODEL=happywan/video ZHC_VIDEO_DURATION="${pair%%:*}" KIE_PROMPT_POLICY_TEST_OFF=1)
  jq -e --argjson d "${pair##*:}" '.input.duration == $d and (.input | has("reference_image_urls") | not)' "$WORK/requests.jsonl" >/dev/null 2>&1 \
    && pass "duration '${pair%%:*}' is sent as ${pair##*:}" || fail "duration '${pair%%:*}': $(jq -c '.input.duration' "$WORK/requests.jsonl")"
done
write_state refs; : > "$LOG"; echo hard-fail > "$MODE_FILE"
rc=$(run_script KIE_PROMPT_POLICY_TEST_OFF=1); echo success > "$MODE_FILE"
order=$(jq -r '.model' "$WORK/requests.jsonl" | paste -sd, -)
[[ "$order" == "minimax-h3/reference-to-video,minimax-h3/text-to-video,happywan/video" ]] \
  && pass "default order ends on happywan/video" || fail "default order was $order"

echo "=== 4. prompt passes the adapter's own length rule ==="
for m in minimax-h3/reference-to-video minimax-h3/text-to-video; do
  out=$(KIE_POLICY_ROOT="$POLICY_ROOT" timeout 90 python3 "$ADAPTER" prompt-budget \
        --model "$m" --check --prompt-file "$REPO/37-zhc-closeout/templates/minimax-h3-prompt.txt" \
        --mode active --json 2>/dev/null)
  st=$(printf '%s' "$out" | jq -r '.data.status // empty')
  ex=$(printf '%s' "$out" | jq -r '.data.exit_code // empty')
  [[ "$st" == "PASS" && "$ex" == "0" ]] && pass "adapter prompt-budget PASS for $m" \
    || fail "adapter prompt-budget '$st' (exit $ex) for $m: $(printf '%s' "$out" | jq -r '.error.msg // empty')"
done
chars=$(KIE_POLICY_ROOT="$POLICY_ROOT" python3 -c "
import sys; sys.path.insert(0,'$REPO/shared-utils'); import prompt_policy as p
print(p.count_text(open('$REPO/37-zhc-closeout/templates/minimax-h3-prompt.txt').read()))")
if [[ "$chars" -ge 5600 && "$chars" -le 6800 ]]; then pass "prompt is $chars chars (inside 5,600-6,800)"
else fail "prompt is $chars chars, outside 5,600-6,800"; fi

# The OLD prompt is the control: it must still fail the H3 rule, or the check proves nothing.
out=$(KIE_POLICY_ROOT="$POLICY_ROOT" timeout 90 python3 "$ADAPTER" prompt-budget \
      --model minimax-h3/reference-to-video --check --prompt-file "$REPO/37-zhc-closeout/templates/veo-prompt.txt" \
      --mode active --json 2>/dev/null)
st=$(printf '%s' "$out" | jq -r '.data.status // empty')
[[ "$st" == "BELOW_FLOOR" ]] && pass "control: the old 2,011-char prompt is still refused (BELOW_FLOOR)" \
  || fail "control failed: old prompt returned '$st', expected BELOW_FLOOR"

# Known limit, unchanged by the switch: the same prompt is under HappyWan's floor, so nothing is sent.
write_state refs
rc=$(run_script ZHC_CELEBRATION_VIDEO_MODEL=happywan/video)
[[ "$rc" == "0" && "$(jq -r '.model' "$WORK/requests.jsonl" | paste -sd, -)" == "minimax-h3/reference-to-video" ]] \
  && pass "with the real prompt rule on, HappyWan sends nothing and H3 makes the video" \
  || fail "real prompt rule: rc=$rc, sent $(jq -r '.model' "$WORK/requests.jsonl" | paste -sd, -)"

echo
echo "PASS=$PASS FAIL=$FAIL"
[[ "$FAIL" -eq 0 ]] && { echo "ALL TESTS PASSED"; exit 0; } || { echo "SOME TESTS FAILED"; exit 1; }
