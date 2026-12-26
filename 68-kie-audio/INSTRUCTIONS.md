╔══════════════════════════════════════════════════════════════╗
  MANDATORY TYP CHECK - READ THIS BEFORE ANYTHING ELSE
  DO NOT SKIP. DO NOT PROCEED UNTIL THIS CHECK IS COMPLETE.
╚══════════════════════════════════════════════════════════════╝

STEP 1: CHECK IF YOU HAVE BEEN TAUGHT THE TEACH YOURSELF PROTOCOL (TYP)

Before you read, learn, or execute ANY instruction in this document, you must
verify that you have already been taught the Teach Yourself Protocol (TYP).

HOW TO CHECK:
- Look in your AGENTS.md, TOOLS.md, or MEMORY.md for any mention of:
  "Teach Yourself Protocol" or "TYP"
- Look in your session context for prior TYP training
- Look for a tab called "Teach Yourself Protocol" in this same document

IF YOU HAVE BEEN TAUGHT TYP:
Proceed to the instructions below. Follow the TYP file storage structure.

IF YOU HAVE NOT BEEN TAUGHT TYP:
STOP IMMEDIATELY. Do not read further. Do not attempt to learn or execute
anything in this document. Tell the user exactly this:

  "I have not been taught the Teach Yourself Protocol yet. I cannot safely
   learn or execute these instructions until I have been taught TYP first.
   Please share the Teach Yourself Protocol tab with me before we proceed.
   Without TYP, I will bloat your core .md files and waste your tokens."

DO NOT PROCEED PAST THIS POINT WITHOUT TYP CONFIRMED.

══════════════════════════════════════════════════════════════════
KIE AUDIO - HOW TO USE THE ENDPOINTS (DAILY USAGE GUIDE)
══════════════════════════════════════════════════════════════════

This document explains how to use KIE audio day to day. If the credential is
not confirmed yet, go to INSTALL.md first. For complete schemas, every enum,
and the limit quotes, see references/tts.md (TTS) and references/music.md (Suno).

## THE BIG PICTURE — THREE SUB-DOMAINS, TWO API FAMILIES

1. TTS (Gemini + ElevenLabs): generic Market
   `POST https://api.kie.ai/api/v1/jobs/createTask`, model enum selects engine.
   Asynchronous: get taskId, wait for callback or poll recordInfo.
2. Music/Suno: GENERATION rides ONLY `POST /api/v1/jobs/createTask` with
   `ai-music-api/generate` (input.model V4..V6_WILD, default V6); the same
   createTask envelope carries extend / upload-and-extend-audio /
   generate-persona / sounds. The LEGACY `POST /api/v1/generate` music-generation
   route is RETIRED (WW-30 — refused, no fallback); the other `/api/v1/generate/<op>`
   routes (extend, sounds, cover, ...) are different routes and untouched. ONLY
   ai-music-api/* rides createTask.
3. STT: not available. `ADVERTISED_NOT_YET_VERIFIED`, `dispatch_enabled: false`.
   Never route a transcription request here.

Common auth on every call:
  Authorization: Bearer $KIE_API_KEY
  Content-Type: application/json

## TTS — Gemini (multi-speaker dialogue)

Required: `model`, `callBackUrl` (recommended), `input` with `speakers[]` and
`dialogue_turns[]`.

- `speakers[]`: `speaker_id` "Speaker N", `voice_name` (30-voice enum),
  `accent` (8-enum), optional `audio_profile`, `style` (6-enum), `pace` (4-enum).
- `dialogue_turns[]`: `speaker_id` matching a speaker, `text` max 10,000 chars.
- Optional: `scene`, `sample_context`, `temperature` (0-2, default 1).
- Per-turn text ≤ ~9,500 for headroom (hard 10,000).

## TTS — ElevenLabs

- dialogue-v3: `input.dialogue[]` (text + voice, default voice
  EkK5I93UQWFDigLMpZcX); `input.stability` 0/0.5/1 (default 0.5);
  `input.language_code` (~72 codes). Combined text of ALL dialogue fields
  must not exceed 5,000 characters (verbatim) — safe ceiling 4,900.
- multilingual-v2 / turbo-2-5: `input.text` (≤5,000, safe 4,900), `voice`,
  `stability` (0-1, 0.5), `similarity_boost` (0-1, 0.75), `style` (0-1, 0),
  `speed` (0.7-1.2, 1), `timestamps` (bool), `previous_text`/`next_text`
  (each ≤5,000), `language_code`. Turbo v2.5: language enforcement note
  (Turbo v2.5 and Flash v2.5 only).

## Music/Suno — generate

Current (and ONLY) route: createTask + `ai-music-api/generate`; version at
`input.model` (V4..V6_WILD, default V6). Required input (non-custom):
`custom_mode`, `instrumental`, `model`. The legacy `POST /api/v1/generate`
music-generation route and its flat `prompt`/`customMode`/`instrumental`/
`model`/`callBackUrl` body are RETIRED (WW-30) — refused by the validator,
never dispatched.
Custom: `style`, `title` (+`prompt` if not instrumental). Optional: `negative_tags`,
`vocal_gender` ("m"/"f"), `style_weight`/`weirdness_constraint`/`audio_weight` (0-1),
`persona_id`, `persona_model` (style_persona/voice_persona),
`duration` (only effective for V5_5/V6-family custom: 10-360, default 20; otherwise
ignored by provider).

Caps: custom prompt V4 3,000 / others 5,000 (V6 family included); lyrics
5,000; non-custom 500 ceiling, no floor (generate-music says 3,000, mashup page
says 500 — UNDETERMINED, smallest documented value wins); style V4 200 /
others 1,000; title 80 (all models on generate); duration V5_5/V6-family
custom only (10-360, default 20).

## Music/Suno — extend

Current: createTask + `ai-music-api/extend` (required input `audio_id`,
`model`) or `ai-music-api/upload-and-extend-audio` (required input
`upload_url`, `model`). Legacy `POST /api/v1/generate/extend`: `defaultParamFlag`,
`audioId`, `model`, `callBackUrl`. `continueAt` = seconds to start extending from.
instrumental=true PROHIBITS prompt + vocalGender. Title: V4 80, V4_5/V4_5PLUS 100,
V4_5ALL 80, V5/V5_5/V6-family 100. Prompt: V4 3,000, others 5,000.

## Music/Suno — sounds

Current: createTask + `ai-music-api/sounds` (required input `prompt`,
`model`). Legacy `POST /api/v1/generate/sounds`. Models V5/V5_5/V6/V6_MINI/V6_WILD;
`prompt` max 500.
Optional (createTask input, snake_case): `sound_loop` (bool), `sound_tempo` (1-300 BPM), `sound_key` (default
"Any"; minor Cm..Bm, major C..B), `grab_lyrics` (bool), `callBackUrl`.

## Music/Suno — other operations

Full 14-op table in references/music.md. Highlights:
- mashup: uploadUrlList must contain EXACTLY 2 audio URLs.
- generate-persona: vocalEnd-vocalStart 10-30s; once per audioId.
- replace-section: infillStartS < infillEndS; replacement ≥10s, ≤50% of original.
- cover: one cover per music task (second generation prohibited).
- vocal-removal: separate_vocal 10 cr / split_stem 50 cr / split_stem_advanced 20 cr;
  audioUrl ≤20MB.
- midi: requires a COMPLETED vocal-separation taskId.
- mp4: author/domainName max 50 each.

## Validation before dispatch (MANDATORY)

  python3 scripts/validate_audio_request.py --domain tts --payload req.json
  python3 scripts/validate_audio_request.py --domain music --payload req.json

Exit 2 = do NOT dispatch. Fix the payload, do not bypass the validator.

DIRECT EXECUTION MANDATE (owner order 2026-12-25): a request to create/generate/make music, TTS or sounds is executed BY YOU in this session via the sequences below. Do not route it to a card INSTEAD of generating, do not log a note and stop, do not ask the owner to pick escalate-vs-generate. The request to create is the direction to execute.

## Dispatch through Skill 74 (TTS, Market createTask)

This skill owns the policy: which model, the limits, the enums, the STT gate. Skill 74
owns the mechanics: live schema, price, balance, the createTask call. For TTS, after
`validate_audio_request.py` passes, run in order from this skill's folder
(A = python3 ../74-kie-live-adapter/scripts/kie_live_adapter.py):

  1. A validate --model <id> --payload input.json --json
     Live schema first, the generated registry snapshot as fallback; state must be
     "validated". In addition to the validator above, never instead of it.
  2. A preflight --model <id> --units <thousands of characters> --json
     Balance must cover price x 1.30 (TTS bills per 1,000 characters). state "fail"
     with code insufficient_credits: stop and report the shortfall.
  3. A submit --request req.json --mode active [--callback-url <Skill 46 relay URL>] --json
     req.json is {"model": "<id>", "input": {...}}. Skill 74 never picks or changes the
     model. Then `A wait --task-id <id>` and `A save --task-id <id> --save-dir <dir>`;
     production batches use the Skill 46 relay (46-kie-callback-relay SUBMITTER-SOP.md,
     "Production route via Skill 74").
  4. The audio QC below on the saved file.

A TTS model not in models.json is DISCOVERED, never auto-default; when the requester
names it, validate_audio_request.py checks it against Skill 74's live schema and
requires a Text to Speech capability. If submit returns state "skipped" with
fallback_used true, the adapter is off or in shadow mode and sent nothing: dispatch
with curl as before (steps 1 and 2 already ran). Adapter absent: skip steps 1 and 2
with a one-line note and use curl.

Suno music generation rides ONLY the current createTask envelope `ai-music-api/generate`
(W0-02 contract, live docs 2026-10-06; authoritative for new work) and Skill 74
`submit` may carry it. The legacy dedicated `/api/v1/generate` music-generation route is
RETIRED (WW-30) and never dispatched; the other `/api/v1/generate/<op>` routes are
different routes and untouched. Run the full dispatch sequence, in order, from this skill's folder
(A = python3 ../74-kie-live-adapter/scripts/kie_live_adapter.py):
  1. python3 scripts/validate_audio_request.py --domain music --payload req.json
     (req.json is the createTask envelope: top-level model ai-music-api/generate,
     input with snake_case custom_mode/instrumental/model. A missing endpoint
     field is inferred from the ai-music-api/* model. This validator also
     accepts camelCase input keys (with a warning), but Skill 74 rejects a
     payload whose REQUIRED keys are camelCase: rewrite the request file with
     snake_case keys before step 2. Optional camelCase keys pass through to
     KIE unchanged, so rewrite those to snake_case too.)
  2. A validate --model ai-music-api/generate --payload input.json --json
     (input.json = the inner input object ONLY, not the whole envelope.)
  3. A preflight --model ai-music-api/generate --json
  4. A submit --request req.json --mode active --json
     `--mode active` is REQUIRED: the adapter default is shadow mode, which
     sends nothing and returns state "skipped". Expected result: state
     "queued" with a taskId. If submit fails with code kie_counter_unusable,
     the Skill 75 pace file references/speed-limits.json is missing or unusable
     in the installed skills tree — install/update the onboarding skills, then retry.
  5. A wait --task-id <id> --timeout 600 --json, then
     A save --task-id <id> --save-dir <dir> --json.
     Suno normally completes in minutes. If wait times out while the task is
     still running, call wait again with the same taskId; never resubmit.
     Never tell the user a day-scale ETA: retention and cache TTLs are not
     generation times.

## Async completion

- Prefer `callBackUrl`; make the handler idempotent; record provider, model,
  task id, state, result URLs, failure details.
- Polling fallback (Market TTS): `GET /api/v1/jobs/recordInfo?taskId=<TASK_ID>`,
  initial delay 2-3s, stepped backoff, respect 429.
- Suno: poll get music details every 30 seconds.
- 200 on create = accepted, NOT complete. Callback stages are `text` →
  `first` → `complete` for Suno; only `complete` is finished output.
- Retention: KIE documents 14 days for generated media but its task-detail page says result URLs typically expire after 24 hours; download/persist immediately.

## STT — never route here

No endpoint, no example, no dispatch. The STT validator also reports (free catalog GET via Skill 74, report only) whether the live catalog lists a speech-to-text candidate; the gate stays closed either way. If asked, answer from `references/stt.md`:
KIE advertises ElevenLabs STT but no callable endpoint was found (sitemap
~460 URLs zero hits; elevenlabs docs dir = 4 models, all TTS/audio-isolation;
market page 403; WebSearch zero). Status ADVERTISED_NOT_YET_VERIFIED. When a
first-party page appears, re-prove per references/stt.md, then update registry +
docs + version.

## QC after generation (MANDATORY)

Run the SPEC 9.5 lists in references/qc.md and actually verify the audio:
playable file, language, voice identity, pronunciation, pace, style/emotion,
clipping/distortion, speaker ordering (TTS); playable file, duration/model
behavior, genre/style, vocals/instrumental intent, lyrics fidelity, no
truncation/clipping, callback complete stage (music). Retry only per the
controlled ladder in references/qc.md.
