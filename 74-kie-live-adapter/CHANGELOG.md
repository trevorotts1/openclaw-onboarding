# Changelog - Skill 74 KIE Live Adapter
## [1.1.42] - 2026-12-29 - a Gemini Omni video request runs as happywan/video

- Owner order 2026-12-29: Gemini Omni is no longer used; HappyWan at 480P, 720P at most. `scripts/kie_live_adapter.py`: `submit`, `run` and `validate` turn any Gemini Omni video id (`gemini-omni-video`, `google/gemini-omni-flash-1-1`, `-1-2`, `-1-2-extend`, with or without `google/`) into a `happywan/video` request and say so in one line of `warnings`. `_dispatch`, the last step before a paid call, refuses the old id outright.
- Size: 480P when none or a smaller one is asked for, 720P for 720p and anything larger (the line says so when it was brought down). The size and length must have a listed price, checked before the job is sent.
- Fields: `image_urls` goes as `reference_image_urls`, `generate_audio` as `audio`, a text length `"8"` as the number 8, `aspect_ratio` `auto` as `adaptive`. `seed` has no match and is left out, which the line names.
- Refused before any spend, in plain words: `character_ids`, `audio_ids`, `video_list`, `task_id` (extend), reference videos (their seconds are billed too, so the price is not known), a first or last picture together with reference pictures, a missing length or one outside 2 to 45 whole seconds, an unknown size, and any other field HappyWan does not have.
- `price`, `quote` and `preflight` for an old id give the price of the `happywan/video` job that would really run.
- Not changed: the voice and character endpoints (`gemini-omni-audio`, `gemini-omni-character`), and `references/kie-model-registry.json`, which is a saved copy of KIE's own list.
- `tests/test_omni_is_happywan.py` (10 tests, offline, no key, no paid call); `qc-74-kie-live-adapter.sh` present list adds it. Version v1.1.42.

## [1.1.41] - 2026-12-28 - K-proof 11: several outputs kept, no expiring link called finished

- `tests/test_kproof11_download_outputs.py` (5 tests): two valid result URLs both saved on disk as distinct files (`T1_0.png`/`T1_1.png`, distinct bytes); a 410 expired link driven through a full `cmd_run` ends `fail`/`download_failed` with no file and no output dir; a refresh returning no link is `bad_response`; two URLs where one is expired refresh once and keep both files. Existing `save` already handled this; no adapter behaviour changed.
- `qc-74-kie-live-adapter.sh` present list adds `tests/test_kproof11_download_outputs.py`. Version v1.1.41.

## [1.1.40] - 2026-12-28 - K-proof 13: existing guards still pass (one named offline test)

- `tests/test_kproof13_guards.py` (2 tests): runs the deterministic offline Kie-related guards as subprocesses and fails if any one fails - 46 qc-kie-callback-relay, 75 qc-no-direct-kie, 75 kie_dispatch, kie-owner-cap-2-6, kie-prompt-enforcer-embedded-lock, kie-prompt-adapter-resolution, check-kie-image-defaults, check-owner-prompt-cap, check_default_image_model, embed-kie-prompt-enforcer --check, and qc-74 (the whole class skips when already inside a unittest discover so qc-74's own discover cannot recurse). No Docker, no network, no key, no paid call.
- Not covered, named in the test: kie-prompt-enforcer-and-gates.test.py and 07 test_official_docs_port.py are pre-existing red on main (K8-PREP.md) and fixed on other branches; fast-guards.d shells that pip install are not offline-deterministic.
- `qc-74-kie-live-adapter.sh` present list adds `tests/test_kproof13_guards.py`. No adapter behaviour changed.
- `scripts/check_default_image_model.py`: `sys.dont_write_bytecode = True` so `python3 -I` (which ignores `PYTHONDONTWRITEBYTECODE`) no longer leaves `scripts/__pycache__/kie_live_adapter...pyc` and trips qc-74's "skill folder unchanged" check on a pristine checkout.

## [1.1.39] - 2026-12-28 - K-proof 12: fake full runs (image, video, speech, special route, lip-sync, long task, downstream skill)

- `tests/test_kproof12_fake_full_runs.py` (7 tests, offline fake transport / loopback stub, no paid call): a fake full run (validate -> submit -> recordInfo poll -> save) for image (gpt-image-2-6/sunburst-text-to-image), video (wan/3-0-video), speech (elevenlabs/text-to-speech-turbo-2-5), the special sync route (gemini-omni-audio, /api/v1/omni/audio/create, never createTask, registry and catalog name the endpoint), lip-sync (volcengine/video-to-video-lip-sync), a long task (8 generating polls with backoff 3, 3, 4.5, 6.75, 10.125, 15... and one submit only), and Skill 59 cover_render driving the real Skill 74 CLI submit/wait/save against a loopback stub (portrait 1024x1536 PNG read back, Bearer-only auth).
- `qc-74-kie-live-adapter.sh` present list adds `tests/test_kproof12_fake_full_runs.py`. No adapter behaviour changed.

## [1.1.36] - 2026-12-26 - live price snapshot refreshed from the KIE API (generated_at 2026-12-26T22:18:51Z)

- `scripts/kie_live_adapter.py`: exact-request price takes the request field `max_mode` (CLI `--max-mode` / `--no-max-mode`, or `--request` JSON). `max_mode: false` excludes the "Max Mode" price tier (ai-music-api/generate quotes 12 credits, the plain request); `true` or absent keeps today's answer (24, highest tier). A price line without a Max Mode tier is unchanged. Tests: `tests/test_price_parse_bare_figures.py` `MaxModeRequest` (4).
- `references/kie-model-registry.json` rebuilt with `scripts/build_model_registry.py --source live` (operator key through shared-utils `key_resolver`; GET only, no paid call): `generated_at` 2026-10-06T04:28:00Z -> 2026-12-26T22:18:51Z, 222 -> 282 models, `source` live-api; dated copy `references/snapshots/kie-model-registry-2026-12-26.json`. The bundled snapshot is no longer older than the 30-day `REGISTRY_STALE_DAYS` limit, so `price` reads it again.
- Price text changed for 73 common models (43 with a changed parsed figure or unit); 22 old ids gone (KIE's live list no longer carries any Seedance model, nor `kling/v2-1-master-*`, `runway`, several GPT/Gemini ids), 82 added, 1 became unreadable (`gpt-6-astra`; live `pricingDesc` is "Astra flagship model"), 2 became readable (`happywan/video-prime` 8.16-118 credits/s, `grok-imagine-image-2-0/image-edit` 4 credits/image). No model row, price, date or limit hand-edited.
- `scripts/kie_live_adapter.py` `parse_pricing`: when the unit is per-1m-tokens, bare `$`-suffixed token figures ("cached text input 225 ($1.125)", "image output 5,400 ($27.00)") now count toward min/max/estimate (`_TOKEN_BARE_FIG_RE`, the same rule `parse_price_entries` already used). The four `gpt-image-2-6/*` rows now read 36..5,400 credits/1M tokens instead of 36..900; every other row unchanged (282-row rebuild: exactly 4 rows differed). Tests: `tests/test_price_parse_bare_figures.py`.
## [1.1.35] - 2026-12-26 - MAIN RED FIX: cmd_price keeps its old answer keys; catalog first again

- `scripts/kie_live_adapter.py`: `_price_source` reads the catalog through `self.catalog()` again (one live read, cache TTL, registry fallback), so the old `price` path is reachable without a stale-catalog refusal the old code never returned. `cmd_price` keeps its pre-K3 answer keys on every fail (missing model, stale, unknown unit, no credit figure, refused exact request): `credits_estimate` is present and `None` when unknown (`no price` and `preflight_required` also `None`). `preflight` and `cmd_preflight` still refuse with `price_unestimable` on `None`.
- Restores the two runner tests red on c968570f: U14 `test_the_live_price_of_one_picture_reaches_the_money_guards_reader` (BANANA 2K reads 6 credits from KIE's own text) and U3 `test_model_lists.py` line 147 (`cmd_price(PRIME)["data"]["credits_estimate"] is None`).

## [1.1.34] - 2026-12-26 - broken catalog list never retires a model (K7)

- `scripts/kie_live_adapter.py`: `catalog_good(models, last_count)` now checks that the live list is a real list of model rows: a non-list `models`, a row that is not a dict with a non-empty string `model` id, or duplicate model ids is refused as `broken_list` (told apart from `short_list`), and `refresh_catalog` raises the code `catalog_good` returns. A broken list keeps the last good saved copy (`source: last-good`, `last_refresh_error.code: broken_list`) and never increments `absent_good_reads` or retires a model. Retirement still needs `RETIRE_AFTER_GOOD_READS = 2` good reads; 429 retry/backoff, short-list floor, lock/coalescing and the last-good age warning are unchanged.
- `tests/test_k7_proof.py` (11 tests): the nine K7 proof statements named one by one - new model from the fake KIE list with no code change (66/67/68 consumers), explicit pick wins and missing pinned model refused with no substitute (Skill 74 and 66/67), GPT Image promotion receipt/record (Sunburst only), schema change honoured with bad request stopped before send, missing spec/outage/old copy/429/broken list/short list told apart and broken list never retires, two concurrent refreshes keep a valid copy, every price unit and consumer price change, no price/low balance/over cap/key problem with no paid request, timeout after send keeps the task and never resends.
- Docs: `SKILL.md`, `references/adapter-contract.md`, `references/integration-policy.md`; `qc-74-kie-live-adapter.sh` present list adds `tests/test_k7_proof.py`.

## [1.1.33] - 2026-12-25 - request checks from the live spec: record-driven required/allowed/type/range/length, missing spec named, never invented (K4)

- `scripts/kie_live_adapter.py`: `validate` (and the `submit`/`run` gate before any paid request) now checks the payload against the K2 catalog record of the chosen model (`record_input_schema`, from KIE's live schema cached by `schema`, else the registry row): required inputs, allowed values (enum), type (string/number/integer/boolean/array/object, `format: uri` = URL, `type: url|file` if stated), range (minimum/maximum, multipleOf), length (minLength/maxLength, minItems/maxItems), nested objects and oneOf/anyOf/allOf branches, and the spec's own closed-object rule (`additionalProperties: false`) at the request object, nested object and branch.
- Missing spec says so, never invents: a model with no readable live spec (and no registry spec) fails `schema_not_synced` with "KIE live spec is missing ... no fields or call path invented" and sends nothing; a payload field the spec gives no rule for, an undeclared field on an open object, or a length stated only in a field description is named in `data.spec_gaps` and warnings and accepted without a rule (a described length is not turned into a hard `maxLength`; prompt-budget owns it).
- Kept unchanged: every command name, CLI flag and JSON key (`validate` and `submit` data add `spec_gaps`); the K2 catalog record fields plus additive `additionalProperties` when the spec declares it and `limits.multipleOf`; the proven overrides (owner prompt cap outranks the live `maxLength` at the paid boundary, owner band, verbatim/word-for-word fields have no floor and are never rewritten, ceiling-only fields); special endpoints validate and dispatch through the schema-declared path and envelope (a `sync` body carries `model` inside) exactly as the catalog names them.
- `tests/test_request_checks_k4.py` (20 tests): required, enum, type, URL format, range, multipleOf, string and array length, closed objects, missing model spec, field with no rule, undeclared field, prose-only limit, live spec change after cache TTL, the record carries the spec, owner cap and verbatim fields still win before send, special endpoint routing, a valid request reaches the fake submit, CLI exit codes and keys. All offline fake transports; no paid call.
- Docs: `SKILL.md`, `INSTRUCTIONS.md`, `references/adapter-contract.md`, `references/integration-policy.md`, `qc-74-kie-live-adapter.sh` (present check for the new test file).

## [1.1.32] - 2026-12-25 - price engine: every price unit and tier, highest safe cost for one exact request, unknown or stale price refuses a paid request (K3)

- `scripts/kie_live_adapter.py`: new price engine (`parse_price_entries`, `quote_price`, `catalog_record_price`) for one exact request (model id, task kind, quality/mode, length/seconds, size, quantity, input/output length, characters, tokens, audio, video input) against a catalog price text. Units: per-job, per-image, per-second (input + output duration when the catalog bills both; per-video-input rates), per-1k-chars (ceil to next 1,000), per-character, per-1m-tokens (input/output/cached/cache-write roles; bare total tokens at the highest rate) and free. Tiers by quality/mode, length, size (including `≤2K`, `1K/2K`, video resolution, audio on/off, video-input on/off and `With/Without video input` sections) and quantity ranges; paired `10s at 720p or 5s at 1080p` combos; capability notes such as "up to 3 K" are not tiers. Highest safe cost = highest cost among matching tiers x quantity.
- No paid request: unknown unit (`per-megapixel`, `per-minute`, `per-model`), missing credit figure (USD-only or empty), unknown tier, incomplete or invalid request, and **stale** saved copy (catalog older than its TTL; registry older than 30 days or undated) fail with `price_unit_unknown`, `price_unavailable`, `price_tier_unknown`, `price_request_incomplete`, `price_request_invalid` or `price_stale` and a plain reason. `preflight` returns that refusal before the balance call. A model present in the catalog with no price is refused without registry fallback.
- `price` and `preflight` gain additive request flags (`--quality`, `--size`, `--length`/`--seconds`, `--quantity`, `--input-length`, `--output-length`, `--characters`, `--tokens`, `--input-tokens`, `--output-tokens`, `--cached-tokens`, `--audio`/`--no-audio`, `--video-input`/`--no-video-input`, `--request FILE|JSON`) and additive `data` keys (`price_basis`, `price_stale`, `price_age_seconds`, `price_age_limit_seconds`, and on the exact path `request`, `matched`, `billing_rule`). New read-only command `quote`. Every existing command name, flag and JSON key unchanged; without request flags `price`/`preflight` keep the highest-tier + `--units` behaviour. Token figures written as bare numbers after a role ("cached text input 225 ($1.125)") are read too.
- Kept unchanged: `PREFLIGHT_MULT = 1.30` and the balance check, the GPT Image default reference price path (X-97/N43), and Skill 75's per-task/per-run caps and spend ledger (not modified).
- `tests/test_price_engine_k3.py` (34 tests): every unit and tier, highest safe cost, unknown/missing/stale/tier/incomplete refusals with no balance call, 1.30x preflight and shortfall, price change after refresh, catalog-record input, the Skill 75 ledger's `UNKNOWN_PRICE` / `BUDGET_EXCEEDED` gates, CLI flags, and all distinct live catalog pricing texts parsed or refused cleanly.
- Docs: `SKILL.md`, `INSTRUCTIONS.md`, `references/adapter-contract.md`, `references/integration-policy.md`, `qc-74-kie-live-adapter.sh` (present check for the new test file).

## [1.1.31] - 2026-12-25 - one live catalog: dated saved copy, locked refresh, last-good age and a no-spend what-changed report (K2)

- `scripts/kie_live_adapter.py`: one normalized catalog record per model (`normalize_model`: exact model id, capability/task modes, endpoint and envelope, required inputs, allowed values, limits, price units, availability, `fetched_at`). The saved copy `<cache>/catalog.json` carries `generated_at`, `fetched_at` and `ttl_seconds` (6 hours); a refresh takes an atomic lock file with coalescing for concurrent callers and bounded backoff (30 s doubling, cap 15 minutes); a failed read, 429, missing schema or short list never overwrites the saved copy and returns the last good copy with its age (`source: last-good`); a model is retired only after more than one good read (`RETIRE_AFTER_GOOD_READS = 2`, earlier missing reads are `unconfirmed_absent`); a good refresh writes the deterministic dated snapshot `<cache>/snapshots/catalog-kie-YYYY-MM-DD.json`. New read-only commands `catalog` and `what-changed`; every existing command name, flag and JSON key unchanged; `health` gains additive catalog age fields.
- `scripts/build_model_registry.py`: rows carry the normalized catalog fields and the generator writes a deterministic dated snapshot `references/snapshots/kie-model-registry-YYYY-MM-DD.json` from the same source (legacy shape keys kept for 66/67/68 fallbacks and tests); `--snapshot-dir`.
- `scripts/refresh_catalog.sh`: live catalog read only (no paid call); sources `~/.openclaw/secrets/.env` when present and tests `-n "$KIE_API_KEY"` by name, never prints or stores a value; no key = no live read, saved copy left as is.
- `tests/test_catalog_single_source.py` (16 tests): normalized record shape; TTL, last-good age and bounded backoff; stale-lock break and coalescing; two real concurrent refreshes make one KIE read and keep a valid saved copy; 429, failed read, missing schema and short list never retire a model (only two good reads do); deterministic dated registry and catalog snapshots; no-spend what-changed report; price-unit parsing unchanged; key-name-only refresh script.
- Docs: `SKILL.md`, `INSTRUCTIONS.md`, `references/adapter-contract.md`, `references/integration-policy.md`, `qc-74-kie-live-adapter.sh` (present + syntax checks for the refresh script).

## [1.1.30] - 2026-12-25 - keyed calls never follow a redirect; result downloads still do

- `scripts/kie_live_adapter.py`: `UrllibTransport.request` sends requests that carry Authorization through shared-utils/safe_http.py `open_keyed` (every redirect becomes the HTTP answer, no request to the new address). Result downloads carry no key and keep following redirects under the existing allow-list guard.

## [1.1.22] - 2026-12-08 - QC names the failing unit test

- `qc-74-kie-live-adapter.sh` kept only the last 4 lines of the unit-test output, so a failing run printed "1 failed" and never which test or why (the 2026-12-07 8:50 PM roll on the operator Mac left skill 74 NOT verified with no cause on disk). It now keeps the whole output and prints the FAIL/ERROR lines. No adapter behaviour changed; the 216 tests pass here.
## [1.1.20] - 2026-11-23 - Skill 74 registry: omnihuman-2-0 entry (N-114, section 8.6)

- references/kie-model-registry.json gains the omnihuman-2-0 row: image_urls (exactly one picture, under 30 MB, 300 to 6000 pixels a side, width over height 0.4 to 2.5), audio_url (wav or mp3, under 15 MB, 4 to 300 seconds), prompt up to 300 characters (never sent), enable_watermark false; 14 credits per rounded-up second, measured (KIE's page states no price). Counts recomputed with the builder helper.
- Version roll to v1.1.20 (SKILL.md, skill-version.txt).

## [1.1.19] - 2026-11-11 - Harmony-95 Batch R: X-97 follow-up tests and the cmd_default_price signature in SKILL.md

- Tests pin the echoed units, the image-to-image default route, the qc file list, the smallest-first credit range, an integer price cell and the missing-evidence fallback of the 2.6 Sunburst default. `SKILL.md` documents `cmd_default_price` as `(family, quality, edit, units)`. No script behaviour changed. Version bump so the Batch R pull request carries a version above main (G3).

## [1.1.18] - 2026-11-10 - Harmony-95 Batch P: the default image model is GPT Image 2.6 Sunburst at medium quality, with a published per-picture price (X-97)

- `scripts/kie_live_adapter.py` resolves the default GPT image model as the newest Sunburst generation in the live catalog that has a picture price (pinned fallback `gpt-image-2-6/sunburst-text-to-image`, and `gpt-image-2-6/sunburst-image-to-image` for an edit), the request `quality` defaults to medium, and `cmd_default_price` returns KIE's published per-picture reference price for 1K, 2K and 4K; `scripts/check_default_image_model.py` with `references/kie-default-price-evidence.json` refuses a default that is not a Sunburst model at medium quality with a reference price for every size, and exits 2 when it cannot run; tests `test_default_image_model.py` and `test_registry_commands.py`; `qc-74-kie-live-adapter.sh` runs the check.
- Version bump so the Batch P pull request carries a version above main (G3).

## [1.1.17] - 2026-11-10 - G3 patch bump for the PRMPT-001 submit-path prompt-gate test (test only, no behaviour change)

- `tests/test_prompt_gate_submit.py` (merge-train integration of PR 3064, A3) locks the Kie submit path's pre-HTTP prompt band: 25,000 characters refused with zero createTask calls, 19,500 passes and submits once, and the 20,000 owner cap governs over the vendor schema's 32,000. No adapter code changed.

## [1.1.16] - 2026-11-09 - G3 lockstep bump for the GPT Image 2.6 owner-cap change (no behaviour change)

- `SKILL.md` frontmatter and `skill-version.txt` rolled 1.1.15 -> 1.1.16 so this pull request's skill content change carries a version above main. No functional change.

## [1.1.15] - 2026-11-09 - G3 lockstep bump for the GPT Image 2.6 owner-cap change (no behaviour change)

- `SKILL.md` frontmatter and `skill-version.txt` rolled 1.1.14 -> 1.1.15 so this pull request's skill content change carries a version above main. No functional change.

## [1.1.14] - 2026-11-09 - G3 lockstep roll for the batch fold (no behaviour change)

- Version bumped so the folded content carries the version G3 requires above main. No functional change.

## [1.1.12] - 2026-11-08 - G3 bookkeeping: markers rolled 1.1.11 -> 1.1.12

- `SKILL.md` frontmatter and `skill-version.txt` rolled 1.1.11 -> 1.1.12 alongside the post-main-merge bookkeeping (no behavior change; the F21 durable-data-root work is the 1.1.11 entry below).

## [1.1.11] - 2026-11-08 - F21 item 11: one durable data root

- The adapter built its cache and receipts from `os.path.join(home, ".openclaw", ...)` while a separate `DATA_OC_ROOT` constant named `/data/.openclaw`. Two computations, one run: on a Docker/VPS box HOME is the image's temporary layer, so paid-job receipts landed somewhere a recreate wipes, and the mode file was looked for in a different root than the state was written to.
- Both paths now come from ONE resolver, `shared-utils/durable-data-root.sh` — the same file Skill 46's `data-root.js` executes. New `resolve_durable_layout(env, scope)` runs it once and returns `{root, scope, state_dir, registry, index, done, receipts, cache}`. Root precedence: `$OPENCLAW_DATA_ROOT`, else `$OPENCLAW_ROOT`/`$OC_ROOT`, else `/data/.openclaw`, else `$HOME/.openclaw`; state is `<root>/data/kie-jobs/kie-live-adapter`, cache is `<root>/cache/kie-live-adapter`.
- Receipts are evidence and now live under the durable root, not the prunable cache. Existing receipts at the old `~/.openclaw/cache/kie-live-adapter/receipts` path are NOT moved and NOT read twice: the adapter reports the condition once as `data_migration_note` (preserving migration is F24's).
- Unresolvable root: `data_root` is `None`, `data_root_warning` names the reason, and receipts fall back to the previous location — a guess is never presented as the root. `health` now reports `data_root`, `receipts_dir`, `data_root_resolver`, `data_root_warning` and `data_migration_note` (paths only, never a secret).
- `DATA_OC_ROOT` is gone; the mode-file lookup uses the resolved root, so no constant sits beside the resolver.
- New `tests/test_durable_data_root.py` (7 tests, hermetic): layout comes from the resolver, scope traversal refused, receipts written under the durable root, `health` reports both paths, unresolvable root named not guessed, legacy receipts reported and untouched, and the removed constant stays removed. The existing suite (126 tests, including the mode-lookup and no-chat-mutation proves) stays green.
- `07-kie-setup/tests/test_official_docs_port.py`'s `SKILL_VERSIONS` pin moved 1.1.9 -> 1.1.11 (it was already stale at 1.1.9 against the shipped 1.1.10), so the docs-port gate stops pinning a superseded version. The `47-movie-producer` embedded client remains STALE exactly as it was on the base branch: that re-embed is not part of this change.

## [1.1.9] - 2026-10-20 - sync createTask models are dispatchable; URL-less save persists the payload

- `_dispatch` no longer reports a SYNCHRONOUS createTask answer as `bad_response`. `ai-music-api/timeStamped-lyrics` returns its finished payload in `data` (the aligned words under `data.data`, `startS`/`endS`) with no `taskId`; the adapter called that "createTask returned no taskId" and those models could never be dispatched. Such an answer now returns `state=success` with `data={"response": data, "sync": true}` and a warning. Proven live on a client's box (her takes and word timings came back after the same patch; `~/scratch/dsf-stall-fix/client/skill74/box-local-74.diff`).
- A genuinely empty createTask answer (`{}`, a null `data`, no taskId and nothing else) still fails `bad_response`. The failure code is not weakened into a success; the check only yields to an answer that actually carries a payload.
- `cmd_save` persists a URL-less sync payload as `<save_dir>/<task>_0.json`. Before this, the save step re-queried the local `sync-<hex>` id at KIE, found no such task and wrote zero files, so the aligned words were unreadable. A market task carries no `data.response`, so this never fires for one and no document is invented.
- CLI `save --info <file>`: accepts the submit envelope (as `kie_dispatch` writes to `sync-info.json`) and saves from `data.response` instead of re-querying the task. Without `--info` the old contract is unchanged: the task is looked up.
- Redaction, `--allow-host` and the existing failure codes (`bad_response`, `host_not_allowed`, `bad_url`, `no_key`, ...) are untouched.
- New `tests/test_sync_createtask.py` (9 tests, hermetic, fake transport): sync submit -> success, URL-less save writes `<task>_0.json`, CLI `save --info`, and a genuinely empty answer still fails `bad_response`. Five of the nine fail against the e8be6fe control adapter.
- Version roll to v1.1.9 (`SKILL.md`, `skill-version.txt`). This branch is scoped to `74-kie-live-adapter/` only, so two mechanical dependents of the bump are NOT in it and are red until they move: `07-kie-setup/tests/test_official_docs_port.py` (`SKILL_VERSIONS["74-kie-live-adapter"]` still pins 1.1.8) and the embedded client block in `47-movie-producer/kie-adapters/tools/graphics/kie_image.py` (`embed_kie_client.py --check` reports STALE). Repair: bump the pin and run `python3 47-movie-producer/scripts/embed_kie_client.py`.

## [1.1.8] - 2026-10-10 - setup-kie-live-adapter.sh: byte-minimal env.KIE_API_KEY insert, no backup

- New `setup-kie-live-adapter.sh`: installs THIS CLIENT'S OWN `env.KIE_API_KEY` into each Claude config root's `settings.json`. Owner order 2026-10-10.
  - Inserts exactly one key, `env.KIE_API_KEY`. Never an `ANTHROPIC_*` key, never another key, never a base URL (`07-kie-setup/references/kie-common-rules.md` rule 14).
  - Byte-minimal in-place edit: the writer scans the document for byte offsets only and inserts one line, so every pre-existing line keeps its bytes, key order, indentation and trailing-newline style. Dropping the inserted line restores the input byte for byte — the script asserts that before it writes.
  - No backup file of any kind: no `settings.json.bak-kie-*`, no `.bak`, no `.orig`. The write goes through a same-directory temp file that is renamed away and removed on any failure.
  - The key value is never printed to stdout, stderr or any log (SET/NOT SET only) and travels by environment, never by argv. The result is `chmod 600`.
  - The api.kie.ai base URL is printed as copyable text and is never written into `settings.json`.
- New `tests/test_setup_kie_live_adapter.py` (11 tests, hermetic): a reformat plant trips `test_b_pre_existing_lines_stay_byte_identical` (rc 1), a `.bak*` plant trips `test_c_no_backup_file_of_any_kind` (rc 1), the clean edit passes (rc 0).
- Version roll to v1.1.8 (`SKILL.md`, `skill-version.txt`) — the skill 07 docs-port version pin moved with it.

## [1.1.7] - 2026-10-10 - PREREQS names the one allowed settings.json write (env.KIE_API_KEY)

- `PREREQS.json` `kie-api-key` satisfy text: on Claude Code the only settings.json write allowed is `env.KIE_API_KEY` — never an `ANTHROPIC_*` key and never a KIE base URL (`07-kie-setup/references/kie-common-rules.md` rule 14). Presence check only; the value is never printed.
- Version roll to v1.1.7 (`SKILL.md`, `skill-version.txt`) — PREREQS.json and the shared skill 07 docs-port tests changed.

## [1.1.6] - 2026-10-09 - KIE official agent docs absorbed; research row 18 closed; mode-file text corrected

- Research receipt row 18 closed: `https://docs.kie.ai/ai-agent/troubleshooting.md` loads (2026-10-09). The official table (401, key missing, failed task, not enough credits, link expired) is digested at `07-kie-setup/references/kie-official-agent-docs-digest.md`.
- 2026-10-09 re-check line: both vendor archive digests still match the 2026-10-05 approval (kie-models f6247b73..., kie-chat-agents f1cbf185...).
- `references/integration-policy.md`: KIE as a chat provider for coding agents (`kie-chat-agents`) is out of scope; skill 74 never writes settings files.
- `SKILL.md` Modes text corrected to the real mode-file lookup order the code uses: `$OC_CONFIG`, `/data/.openclaw`, `${CLAUDE_CONFIG_DIR:-~/.claude}`, `~/.openclaw`. The code was already right (H7 + M8); the text was behind.
- `PREREQS.json` key entry corrected: the official variable is `KIE_API_KEY` (docs.kie.ai/ai-agent/overview); OpenClaw stores it in `~/.openclaw/secrets/.env` (Mac) or `/data/.openclaw/secrets/.env` (VPS); Claude Code machines read the live environment variable.
- No code change. Version roll to v1.1.6 (`SKILL.md`, `skill-version.txt`).

## [1.1.5] - 2026-10-09 - G3 gate bump (batch MGB010)

- `skill-version.txt` rolled v1.1.4 -> v1.1.5 by the batch MGB010 CI fix (skill 47 embedded KIE client regenerated from this skill's source). No behavior change in this skill; the CHANGELOG entry was missing until now.

## [1.1.4] - 2026-10-08 - INF002

- Install QC reads the version from skill-version.txt instead of a hardcoded v1.1.2 that failed on every box after a bump (INF002 D).

## [1.1.2] - 2026-10-06
- `--allow-host` now also governs the download-url refresh link and every redirect (a handler re-checks each Location: allow-listed host and https), ignores blank values (blank-only fails closed), and any result URL with no hostname is refused.
- Consumer options for the one-KIE-path consolidation of Skills 25, 37, 58 and 59: result downloads send a product User-Agent by default (urllib's default is 403-blocked by the result CDN); `save` and `run` take `--user-agent` (replaces it, result download only) and a repeatable `--allow-host`; `run` saves a direct result link returned by a synchronous endpoint (data.resultUrls or data.response.resultUrls). Tests: `tests/test_consumer_options.py`.

## [1.1.1] - 2026-10-06
- `submit` and `run` accept `--callback-url URL` (overrides `callBackUrl` in the request file; still http or https only). This is the production route for Skill 46 (`kie-callback-relay`): the relay's signed URL is passed on the command line and the normalized result (`task_id`, `model_id`, `data.callback_url`) is what Skill 46 `adoptAdapterTask` consumes. New test `test_callback_url_flag_overrides_request_file`.

## [1.1.0] - 2026-10-05
- Model registry: `scripts/build_model_registry.py` writes `references/kie-model-registry.json` for every model in KIE's live catalog (limits, enums, required fields, prompt field and max, verbatim fields, raw and parsed price). Source live-api, or public-docs when no key resolves.
- One price authority: `price` and `preflight` (balance against price x 1.30). The unit parser is built from every real video, audio and image `pricingDesc` phrasing in the live catalog (credits/s, credits / sec, credits per video second, per 1,000 characters, per image, duration prices such as "A 5-second video costs N credits" stay per-job); registry-wide tests keep per-second models from being labeled per-job.
- Limits authority and prompt budget: `prompt-budget` (80 percent floor, 95 to 100 percent target, exit 3 below the floor, exit 4 above the max); `validate` falls back to the registry and enforces maxLength, enum, minimum, maximum and required.
- GPT Image auto-latest: `latest-family` returns the newest generation with both text-to-image and image-to-image (numeric version order, variant then success rate then price, 6 hour cache, promotion receipt on change). `success-rate` added.
- `callBackUrl` (Skill 46) is recorded in the submit and run result; per-call `--mode off|shadow|active`; default mode unchanged (shadow).

## [1.0.0] - 2026-10-05
- New skill. One standard-library Python entrypoint (scripts/kie_live_adapter.py) that implements the contract KIE documents in its official kie-models skill: live catalog, live schema, schema validation, file upload, createTask, recordInfo polling, result download with link refresh, and credit balance.
- Default mode is shadow: discovery, schema and validation run and write drift receipts, but paid dispatch is refused so nothing is generated twice or charged twice. Modes: off, shadow, active.
- Never picks, rewrites or auto-routes a model. Pinned models (for example the fleet image pin) pass through unchanged.
- Vendor drift probe (probe box only) (scripts/vendor_skill_probe.sh) with an approved fingerprint in vendor-approval.json. The vendor package is never installed on client boxes.
- Hermetic offline tests (qc-74-kie-live-adapter.sh). Live checks are a separate opt-in script (scripts/live_smoke.sh).
