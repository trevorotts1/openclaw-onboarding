# Changelog - kie-audio

All notable changes to this skill are documented here.

---
## [2.3.13] - 2026-12-25 - K5: kept contract pinned by tests; new abilities stay off

- `tests/test_kept_contract.py`: 5 offline tests with a fake Skill 74 CLI (no network, no key): retired legacy `/api/v1/generate` music route refused (WW-30); current `ai-music-api/*` createTask envelope still rides createTask; a TTS model missing from `models.json` is checked by Skill 74 `validate`; a Speech to Text model named as TTS is refused; STT dispatch stays refused even when the catalog lists a candidate.
- `SKILL.md`: registry role note names Skill 74 `validate` for TTS models missing from `models.json` (Text to Speech capability only) and restates that new abilities stay off (STT fail-closed, retired music route refused). No validator limit, enum, voice, timing, text/lyrics or file check changed.

## [2.3.12] - 2026-12-25 - DIRECT EXECUTION MANDATE: owner music/TTS/sound requests are generated in this session, never routed to a card

- `SKILL.md` / `INSTRUCTIONS.md`: owner order of 2026-12-25 - when the owner asks to create/generate/make music, TTS or sounds, generate it yourself in this session through the dispatch sequence; never substitute a board/card note, an escalation offer or an escalate-vs-generate choice for generation. Every spend approval, cap and owner yes the skill requires stays as it is.
## [2.3.11] - 2026-12-25 - fix: Suno createTask payloads without endpoint or with camelCase input validate; music dispatch sequence documented

- `scripts/validate_audio_request.py`: `ai-music-api/*` model with no endpoint field now infers `/api/v1/jobs/createTask` instead of falling through to the legacy model check; camelCase input keys are normalized to snake_case for validation with a warning that the request file must be rewritten snake_case before Skill 74 submit (live schema rejects camelCase at dispatch). Two self-test cases added (no-endpoint, camelCase), both exit 0; full self-test green.
- `SKILL.md` / `INSTRUCTIONS.md`: explicit music dispatch sequence (validator, Skill 74 validate/preflight/submit --mode active/wait --timeout 600/save), shadow-mode warning, wait-again-never-resubmit rule, minutes-not-days timing note. No behavior change for TTS or legacy routes.
## [2.3.8] - 2026-11-09 - fix: retired image house band no longer governs audio prose (INST-001 #21)

- `SKILL.md` Prompt sizing + `references/tts.md` house-band section: the 5,000/9,000/19,000 image band is retired for audio; sizing states KIE prompt rule 12 (95-100% target, 80% floor, model cap wins). Per-route safe ceilings unchanged. Self-test 58 green.

## [2.3.7] - 2026-11-09 - G3 lockstep roll for the batch fold (no behaviour change)

- Version bumped so the folded content carries the version G3 requires above main. No functional change.

## [2.3.6] - 2026-11-08 - G3 lockstep roll (PR 2868)

- `SKILL.md` frontmatter and `skill-version.txt` rolled 2.3.5 -> 2.3.6 so the changelog entries added to this skill carry the required version bump. No behavior change; audio-request validation is unchanged.

## [2.3.5] - 2026-11-08 - G3 lockstep roll (CI clear)

- `SKILL.md` frontmatter and `skill-version.txt` rolled 2.3.4 -> 2.3.5 by the PR 2864 CI-clear roll (2026-11-08): audio-request validation carries forward, no new behavior in this entry. Entry added so the Skill 07 docs-port changelog gate pins the shipped version.

## [2.3.4] - 2026-11-07 - G3 lockstep roll (F18 touch)

- `SKILL.md` frontmatter and `skill-version.txt` rolled 2.3.3 -> 2.3.4 by the F18 version bump: audio-request validation carries forward, no new behavior in this entry. Entry added so the Skill 07 docs-port changelog gate pins the shipped version.

## [2.3.3] - 2026-10-11 - DOC68-EX: EXAMPLES.md music examples point at createTask; the legacy /api/v1/generate music-generation route is marked RETIRED everywhere

- `EXAMPLES.md` EXAMPLE 4 (custom song) and EXAMPLE 5 (non-custom prompt-only) now dispatch the ONE music-generation contract: `POST /api/v1/jobs/createTask` with top-level `"model": "ai-music-api/generate"`, a top-level camelCase `callBackUrl`, and every direction nested under snake_case `input` (`custom_mode`, `instrumental`, `model`, `title`, `style`, `lyrics`/`prompt`, `negative_tags`, `duration`) -- matching `references/music.md` and Skill 75's `suno_recipe.check_envelope`. Neither curls `POST /api/v1/generate` any more.
- The legacy `/api/v1/generate` music-GENERATION route is now named RETIRED (never "warned" or "kept") in `SKILL.md`, `INSTRUCTIONS.md`, `CORE_UPDATES.md` (and the mirrored `wire.sh` payloads), `QC.md`, `references/PROVIDER-DISCREPANCIES.md` section 4, and `EXAMPLES.md` MISTAKE 1. The other `/api/v1/generate/<op>` routes (extend, sounds, cover, ...) stay documented as separate, untouched routes.
- Version roll to v2.3.3 (`SKILL.md` frontmatter, `skill-version.txt`). No behavior, credential, ledger, callback or reconciliation change; no live transport ran.

---

## [2.3.2] - 2026-10-11 - WW-30: the legacy `/api/v1/generate` music-generation route is RETIRED

- `validate_audio_request.py --domain music`: a payload on `/api/v1/generate` (the flat
  `prompt`/`customMode`/`instrumental`/`model`/`callBackUrl` contract) is now a HARD violation
  (exit 2) and must NOT be dispatched — it was a warning before. There is no legacy fallback
  and no silent switch-back. The other `/api/v1/generate/<op>` routes (extend, sounds, cover,
  add-vocals, ...) are DIFFERENT routes and are untouched.
- `models.json` (`suno-generate`): `create_endpoint` is `/api/v1/jobs/createTask`,
  `legacy_create_endpoint` records the retired path, `route_models.legacy_endpoint_status` is
  `RETIRED (WW-30)`, the query endpoint is the documented
  `GET /api/v1/jobs/recordInfo?taskId=<taskId> -> data.response.data[].audio_url`.
- Self-test re-cut (58 checks, still green): the retired route's fixtures now assert exit 2,
  and the rule-12 style band and the non-custom description caps are measured on the CURRENT
  createTask envelope.
- No credential, ownership, ledger, callback or reconciliation change.

## [2.3.1] - 2026-10-09 - vendor note: createTask Suno tasks poll through recordInfo

- `SKILL.md` async completion: added the vendor note from KIE's official kie-models text (2026-10-09) that newer Suno tasks sent through the generic createTask envelope are polled with the normal `recordInfo` call, with tracks at `response.data[].audio_url` and text/analysis tasks at `response.resultObject`. Marked as vendor text, not a live test. The legacy `/api/v1/generate` family's record path stays UNVERIFIED.
- No behavior change. Version roll to v2.3.1 (`SKILL.md`, `skill-version.txt`).

---

## [v2.2.0] - 2026-10-06 - feat: Suno reconciled to the current KIE envelope (W0-02 contract)

- LAYERED routes (directive §9.2 hard gate; `planning/provider-contracts.md` §§1-4): CURRENT `POST /api/v1/jobs/createTask` with top-level model `ai-music-api/*` (generate, extend, upload-and-extend-audio, generate-persona, sounds; version at `input.model`, default V6) is authoritative for new work. LEGACY dedicated `/api/v1/generate` family stayed valid for V4..V5_5 (live-marked Discontinued — validator warns, never drops). ONLY `ai-music-api/*` rides createTask; any other model on createTask is still exit 2. (SUPERSEDED by v2.3.2/WW-30: the bare `/api/v1/generate` music-generation route is now RETIRED — refused by the validator, no fallback; the other `/api/v1/generate/<op>` routes remain valid.)
- Validator: new `_validate_ai_music_envelope` normalizes snake_case envelope keys and delegates caps to the existing validators (one transport, one set of caps). Enums extended from the live Skill 74 registry snapshot: sounds `V5/V5_5/V6/V6_MINI/V6_WILD`; extend title/prompt and generate caps cover the V6 family; duration effective for V5_5/V6/V6_MINI/V6_WILD custom (10-360, default 20); generate checks lyrics ≤5000 (verbatim) and personaModel enum. Self-test 42 became 58 checks (current-envelope pass/reject, legacy-Discontinued warning, sounds/persona/extend/upload-and-extend coverage).
- `models.json`: Suno entries carry `model_enum` with the V6 family, `model_default: V6` (generate), `route_models` current+legacy, `discontinued: [V4..V5_5]`, lyrics 5000 / persona enum / variety 0-4 caps; last_verified_at 2026-10-06. TTS/STT entries untouched; STT gate unchanged and fail-closed.
- Docs (`SKILL.md`, `references/music.md`, `INSTRUCTIONS.md`, `EXAMPLES.md`, `INSTALL.md`, `CORE_UPDATES.md`+`wire.sh` payloads, `QC.md`, `references/qc.md`) describe the layered routes; `skill-version.txt` rolled to v2.2.0.
- New `PROVIDER-DISCREPANCIES.md` (directive §9.2 item 7): V4-example-vs-V6-text, sounds 422-in-200, task-detail 404s (record path UNVERIFIED — poll/recordInfo wording kept generic until an authorized live smoke proves a path).
- No live smoke ran here (docs + registry only); no paid transport added; Skill 74 `submit` may carry the current envelope, legacy curl path unchanged.

## [2.1.2] - 2026-10-06 - feat: descriptive music fields use rule 12; the unresolved non-custom limit has no floor

- Suno `style`, the sounds prompt, add-vocals `style` and add-instrumental `tags` use the band. KIE prompt rule 12 (owner order 2026-10-05): prompt length is 95 to 100 percent of the model maxLength, hard floor 80 percent, hard ceiling 100 percent, measured by the one shared enforcer `shared-utils/kie_prompt_enforcer.py` (wraps Skill 74 `prompt-budget --check`); the gate keeps no band of its own and its rejection names the exact characters to add or cut. Verbatim fields (TTS text, custom-mode lyrics) are exempt from the floor.
- The non-custom song description limit is UNDETERMINED (generate-music says 3000, generate-mashup says 500): no floor, ceiling 500, the smallest documented value. A 500-character description passes; the self-test pins 20, 500 and 501.

## [v2.1.1] - 2026-10-06 - fix: speech to text cannot pass the TTS path

- `_validate_tts_via_adapter` accepted any capability containing "speech", so a named "Speech to Text" model would pass the tts domain and bypass the closed STT gate. It now accepts only a capability matching `text[ -]to[ -]speech` and refuses anything matching `speech[ -]to[ -]text` (including a mixed list) or an unknown capability. Three new self-test cases (Speech to Text, mixed, none) all exit 2; self-test 28 became 31 checks. The STT gate is unchanged. Version roll to v2.1.1 (`SKILL.md`, `QC.md`, `skill-version.txt`).

---

## [v2.1.0] - 2026-10-06 - feat: TTS dispatch runs through Skill 74; STT stays gated

- `INSTRUCTIONS.md` and `SKILL.md`: TTS (Market createTask) first runs `kie_live_adapter.py validate` and `preflight --units <thousands of characters>` (balance must cover price x 1.30), then `submit --mode active` (production batches add `--callback-url` of the Skill 46 relay), then audio QC. `skipped` falls back to curl. Suno keeps its curated dedicated route.
- `validate_audio_request.py` (same wiring Skill 66 got in v1.1): a TTS model NOT in `models.json` is validated by Skill 74 against its live schema and must report a Text to Speech capability; otherwise (or adapter absent) the old "unknown or unsupported model" rejection stands. New `scripts/adapter_bridge.py`. Self-test 21 became 28 checks.
- STT gate unchanged and fail-closed: `--domain stt` now also asks Skill 74 `discover` (a free, read-only catalog GET) whether the live catalog lists a speech-to-text candidate and REPORTS it; any dispatch attempt still exits 2 and `dispatch_enabled` stays false until the re-proof in `references/stt.md` passes. Tested: candidate listed, still gated.
- `models.json` is described as the CURATED POLICY and verified-override registry (`registry_policy.role`). No auto-latest for audio.

### Open item (owner decision, not changed here)
- KIE's live catalog (Skill 74 registry snapshot, 2026-10-06) lists `ai-music-api/*` whose schema declares `/api/v1/jobs/createTask`, while this skill's curated route is the dedicated `/api/v1/generate` family. This change keeps the curated route as the dispatch route and only adds `price` and `preflight` for the matching catalog id. Which route is authoritative is the owner's call.
- Version roll to v2.1.0 (`SKILL.md`, `QC.md`, `skill-version.txt`).

---

## [v2.0.3] - 2026-10-05 - fix: dead credit endpoint, version drift, registry and test counts, retention prose

### Fixed
- Dead credit endpoint: `INSTALL.md` (Test 2 and checklist) and `QC.md` used `GET /api/v1/account/balance`. They now use `GET https://api.kie.ai/api/v1/chat/credit`, response `{code,msg,data:<number>}`, and say to check the body `code` (401 key wrong, 402 zero credits), not only the HTTP status. Live probe 2026-10-05 (known-good and fake-path controls): GET /api/v1/chat/credit, POST /api/v1/jobs/createTask, GET /api/v1/models and GET /api/v1/veo/record-info answered; /api/v1/account/balance, /api/v1/user/credits, /api/v1/jobs/create and /api/v1/veo/task returned HTTP 404.
- Version drift: `SKILL.md` carried a nested `metadata.version` of 1.0.0 and `QC.md` asserted v1.0.0 while `skill-version.txt` said v2.0.2. `SKILL.md` now has top-level `version: v2.0.3` (nested rolled) and `QC.md` asserts v2.0.3.
- Registry count: the 2.0.0 entry said `models.json` has 9 entries; it has 10 (TTS 5, Suno 4, STT 1). Prose corrected. `QC.md` and the 2.0.0 entry said the validator self-test has 13 checks; it runs 21. Corrected.
- Retention: Result retention prose now reads: KIE documents 14 days for generated media but its task-detail page says result URLs typically expire after 24 hours; download/persist immediately. Edited in `SKILL.md`, `INSTRUCTIONS.md`, `QC.md`, `references/music.md`, `references/qc.md`. `EXAMPLES.md` notes that `data.response.resultUrls` is the parsed copy of `resultJson`.
- The speech-to-text safety gate is untouched and stays fail-closed (`dispatch_enabled: false`, validator exit 2).

### Migration Notes
- No core-file block changed; no re-wire needed.
- The prebuilt `68-kie-audio.skill` archive was not regenerated here.
- Risk level: LOW.

---

## [2.0.0] - 2026-08-26

### Added
- Initial release: KIE.ai audio skill (Skill 68) covering three sub-domains with
  DISTINCT API families:
  - **TTS** via the generic Market route
    `POST https://api.kie.ai/api/v1/jobs/createTask` (query
    `GET /api/v1/jobs/recordInfo`): `google/gemini-3-1-flash-tts` and
    `google/gemini-2-5-pro-tts` (30-voice enum, 8 accents, 6 styles, 4 paces,
    per-turn text max 10,000, `speakers[]` + `dialogue_turns[]` schema), and the
    three ElevenLabs routes `elevenlabs/text-to-dialogue-v3` (combined text of
    all dialogue fields max 5,000 — verbatim), `text-to-speech-multilingual-v2`
    and `text-to-speech-turbo-2-5` (text max 5,000; turbo v2.5 language
    enforcement note; failure `failCode: GENERATION_FAILED`).
  - **Music** — Suno DEDICATED API family (SPEC 6.5; NEVER routed through
    createTask): `POST /api/v1/generate`, `/generate/extend`, `/generate/sounds`,
    plus the 14 documented operations (upload-cover, upload-extend,
    add-instrumental, add-vocals, cover, replace-section, generate-persona,
    mashup, lyrics, get-timestamped-lyrics, wav, vocal-removal, midi, mp4) with
    verbatim limits (models V4/V4_5/V4_5PLUS/V4_5ALL/V5/V5_5; custom prompt V4
    3,000 / others 5,000; non-custom 3,000; style V4 200 / others 1,000; title
    80 generate; duration effective ONLY for V5_5 custom 10-360 default 20;
    sounds prompt 500; mashup exactly 2 URLs; persona vocal window 10-30s;
    replace-section min 10s max 50%; lyrics 200; mp4 author/domain 50).
  - **STT** — `ADVERTISED_NOT_YET_VERIFIED`, `dispatch_enabled: false`: the
    skill ships NO endpoint and refuses to invent one. The full negative-result
    trail (2026-08-26) is documented in `references/stt.md`: docs sitemap (EN+CN,
    ~460 URLs) zero matches for stt/asr/transcribe/transcription/whisper/
    speech-to-text/deepgram/google/speech; the KIE docs elevenlabs directory
    holds exactly 4 models, all TTS or audio isolation; `kie.ai/market` returned
    HTTP 403 to WebFetch; WebSearch variants returned zero results.
- Machine-readable capability registry `models.json` (SPEC 12): 10 entries —
  TTS 5, Suno 4 families (generate, extend, sounds, other-operations with a
  14-operation records table), STT 1 special entry. Every entry carries
  source_url from the first-party docs page verified 2026-08-26.
- Deterministic validator `scripts/validate_audio_request.py` (SPEC 14) with
  `--self-test` (13 checks at release; 21 now): per-turn 10,000/combined 5,000 caps, enum checks,
  Suno family guard (never createTask), duration advisory, sounds 500, mashup
  exactly 2 URLs, persona window, replace-section bounds, instrumental-true
  prohibition, STT dispatch hard-rejected with the negative-result reference.
- Alias normalizer `scripts/normalize_alias.py` (SPEC 13): shared image/video
  alias map; audio terms resolve FAMILY_OF = None (no audio aliases exist).
- `references/tts.md`, `references/music.md`, `references/stt.md`,
  `references/qc.md` (SPEC 9.5 verbatim TTS/music audio QC lists + file-level
  checks + retry ladder 15).
- `wire.sh` idempotent marker-based installer (63 pattern): writes AGENTS/TOOLS/
  MEMORY pointer blocks REPLACE-IN-PLACE behind
  `<!-- BEGIN/END skill:68-kie-audio:<target> -->`, resolves
  `[MASTER_FILES_FOLDER]` to an absolute path, stamps
  `<!-- skill:68-kie-audio:core-update-applied -->`, backs up only on change.
- `PREREQS.json` (Skills 01/02 + required credential `kie-api-key` KIE_API_KEY),
  `INSTALL.md`, `INSTRUCTIONS.md`, `EXAMPLES.md`, `QC.md`, `skill-version.txt`.

### Notes
- NOT published by KIE docs: numeric rate limits/concurrency (429 handled live),
  pricing (no numbers invented), a dedicated `/api/v1/elevenlabs/*` route, and
  the KIE `KIE_API_KEY` environment name (docs use `YOUR_API_KEY`; repo
  convention wins).
- UNDETERMINED (both verbatim, conflict not resolved): Suno non-custom prompt
  limit — generate-music page says 3,000, mashup page says 500.
- `kie.ai/market` (source of the STT advertisement) is 403-blocked; the claim
  text itself was never read on-page.

## [v2.0.0] - 2026-09-03 - v23 major generation bump: no behavior change, version roll only

No functional changes. Version advanced to the next major generation alongside the v23.0.0 repo release.
