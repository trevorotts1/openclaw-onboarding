# Adapter contract

Source of truth for the vendor side: KIE's official kie-models instructions (see vendor-research.md). This file states what the adapter promises.

## Result shape (every command)

provider "kie"; adapter "74-kie-live-adapter"; adapter_mode off|shadow|active; backend "native-live"; model_id; capability; schema_source ("schema:live", "schema:cache", "catalog:live", "catalog:cache"); schema_fetched_at; task_id; state validated|queued|running|success|fail|skipped; result_urls []; saved_paths []; credits_consumed null or number; warnings []; fallback_used bool; raw_family market|sync|other; error null or {code, msg}; data {}.

## Endpoints used

| Purpose | Call |
|---|---|
| Catalog | GET https://api.kie.ai/api/v1/models (fetched once unfiltered, filtered locally) |
| Schema | GET /api/v1/models/<model>/schema (slash not encoded) |
| Submit (market) | POST /api/v1/jobs/createTask {model, input, callBackUrl?} -> data.taskId |
| Submit (sync) | POST to the path the schema declares |
| Poll | GET /api/v1/jobs/recordInfo?taskId= (waiting, queuing, generating are running; success, fail are final) |
| Refresh link | POST /api/v1/common/download-url {url} -> data is a bare URL, 20 minutes, KIE-hosted URLs only |
| Credits | GET /api/v1/chat/credit -> data is a number |
| Upload | https://kieai.redpandaai.co /api/file-base64-upload (10 MB or less), /api/file-stream-upload (larger), /api/file-url-upload |

Auth is `Authorization: Bearer` only. A header named apikey returns 401. Dead (404): /api/v1/account/balance, /api/v1/user/credits, /api/v1/jobs/create, /api/v1/veo/task.

## Behavior promises

- The body `code` is checked on every response. Body code 429 is retried (rejected requests never enter the queue), up to two retries. 401, 402, 404, 422, 433, 455 are never retried.
- createTask is not retried after a network error.
- `openapi: null` returns state fail, code schema_not_synced; no path is invented.
- $ref is resolved locally: segments are percent-decoded and matched literally, trailing spaces kept.
- oneOf: at least one branch must validate and fields may not be mixed across branches.
- Results: `response.resultUrls`; Suno audio at `response.data[].audio_url`; Suno text at `response.resultObject` (kept in data.result_object). `resultJson` is parsed when `response` is absent.
- Polling starts at 3 seconds, backs off by 1.5 up to 15 seconds, and stops at a configurable deadline (default 300). A deadline returns state running with error code timeout and keeps the task id.
- Saving: result files are fetched without the API key. On 403, 404 or 410 the link is refreshed once through download-url and retried once.
- Uploads: realpath resolved, must be a regular readable file, 1 byte to 512 MB, mime image, video, audio or pdf. expiresAt is honored if returned, otherwise assume 24 hours.
- Drift receipts: one JSON line per catalog, schema or validate event in `<receipts>/YYYYMMDD.jsonl`, with a digest and a drift flag against the last digest seen. Redacted.
- Durable data root (F21 item 11): `<root>` comes from `shared-utils/durable-data-root.sh` ($OPENCLAW_DATA_ROOT, else $OPENCLAW_ROOT/$OC_ROOT, else /data/.openclaw, else $HOME/.openclaw). `<root>/data/kie-jobs/kie-live-adapter` holds receipts; `<root>/cache/kie-live-adapter` holds the re-fetchable cache. `health` reports both, plus `data_root_warning` when no root could be resolved and `data_migration_note` when older receipts still sit at the previous path (never moved by this skill).
- Environment hooks (tests only): KIE_LIVE_API_BASE and KIE_LIVE_UPLOAD_BASE are honored only when they point at localhost. KIE_LIVE_MIN_SPACING and KIE_LIVE_POLL_INITIAL tune timing.

## v1.1.2 consumer options

- `save` and `run` accept `--user-agent` (replaces the default product agent `DOWNLOAD_UA`; header on the result download and its refreshed link only; the API host never receives it) and repeatable `--allow-host` (exact host or subdomain match; others are skipped with a warning, none left fails `host_not_allowed`).
- `run` on a synchronous endpoint: when the response carries `resultUrls` in `data` or `data.response`, the files are saved and `saved_paths` is filled; with no link the response is returned in `data.response` as before.

## v1.1 commands

- `price`: `data.pricing_desc`, `credits_min`, `credits_max`, `unit` (per-job, per-second, per-1k-chars, per-character, per-image, per-1m-tokens; "free" parses as 0 credits per-job), `units`, `credits_estimate` (highest tier, x units for every unit except per-job), `preflight_required` (estimate x 1.30, rounded up to 0.01), `price_source` (catalog:live, catalog:cache, catalog:last-good, registry), plus K3 additive `price_basis` (`highest_tier`), `price_stale`, `price_age_seconds`, `price_age_limit_seconds`. No numeric price, unknown unit or stale saved copy: fail (see K3 below). Unknown model everywhere: fail `price_unavailable`.
- `preflight`: price, then `GET /api/v1/chat/credit`. `validated` with `data.ok`, or `fail` code `insufficient_credits` with `data.shortfall`. No numeric price: fail `price_unestimable`. A price refusal (stale, unknown, missing) returns before the balance call.
- `success-rate`: `GET /api/v1/models/<id>/success-rate`; `data.avg_success_rate` is the mean of non-null `successRate` buckets, null (with a warning) when there is no monitoring data. Shares the 1 request per second discovery budget.
- `prompt-budget`: `data` has `field`, `max`, `floor` (ceil 80 percent), `target_min` (ceil 95 percent), `target_max`, `verbatim`, `limit_source`, `status` (OK, BELOW_TARGET, BELOW_FLOOR, ABOVE_MAX, VERBATIM, UNKNOWN, NO_PROMPT_FIELD), `exit_code`. With `--check` also `chars` (surrounding whitespace stripped), `percent_of_max`, `add_to_floor`, `add_to_target`, `cut`. Process exit: 0, 3 (state fail, code prompt_below_floor), 4 (state fail, code prompt_above_max).
- `latest-family`: `data.family`, `version`, `variant`, `routes` (capability to model id), `default`, `chosen_by` (variant-match, only-candidate, success-rate, price), `previous_default`, `changed`, `source` (live, cache, registry), `candidates`. A live change writes a promotion receipt and updates `<cache>/promotion-state.json`; a registry answer never promotes. No eligible generation: fail `latest_unavailable` (callers fall back to their own default).
- `submit` and `run` take `--callback-url URL`, which sets `callBackUrl` in the request (overriding the file value) before the normal http(s) check; the result records `data.callback_url` and `data.callback_sent`. Skill 46 `adoptAdapterTask` reads `task_id`, `model_id` and `data.callback_url` from this result.
- `validate` registry fallback: result `schema_source` is `registry` with a warning naming the snapshot; unknown models still return the live error.
- `validate` request checks (K4): the payload is checked against the K2 catalog record of the model (`record_input_schema`: required inputs, allowed values, type, `format: uri` URL, minimum/maximum/multipleOf, minLength/maxLength, minItems/maxItems, nested objects, oneOf branches and `additionalProperties: false` where the spec states it). `data` keeps `valid`, `errors`, `path`, `method` (live) / `source: registry` and adds `spec_gaps`. Every field the spec gives no rule for, undeclared field on an open object, or length stated only in a description is named in `data.spec_gaps` and `warnings`; nothing is invented. Missing spec (no readable live schema and no registry spec) fails `schema_not_synced` naming the missing spec and sends nothing. A failed check is `validation_failed` with `state: fail` and no request; `submit` data also carries `spec_gaps`.
- Environment hooks (tests only): KIE_LIVE_REGISTRY (registry path), KIE_POLICY_ROOT (where policy-owner skills are read).

## K2 single live catalog

- One normalized record per model (`normalize_model`): `id`, `title`, `provider`, `capability` (task modes), `modality`, `endpoint` `{path, method, envelope}` (`envelope` createTask on `/api/v1/jobs/createTask`, else sync), `required_inputs`, `allowed_values` (enums), `limits` (type, min/max, multipleOf, lengths, items), `input_fields`, `branches`, `prompt_field`, `schema_source` (`cache` | `registry` | `none`), `schema_fetched_at`, `price_units` `{raw, unit, credits_min, credits_max, credits_estimate}`, `pricing`, `availability` (`listed` | `unconfirmed_absent` | `retired`), `absent_good_reads`, `fetched_at`, plus additive `additionalProperties` when the live spec declares it.

## K4 request checks

- `record_input_schema(record)` is the one checkable request schema built from a K2 catalog record: `required_inputs`, `input_fields` (merged with the normalized `allowed_values`/`limits`), and oneOf branches, including `additionalProperties: false` from the spec at request, nested-object and branch level. `check()` enforces type (with `format: uri` as http(s) URL, `type: url|uri|file` if a spec states it), enum, minLength/maxLength, minimum/maximum/multipleOf, minItems/maxItems, required, oneOf/anyOf/allOf and closed objects.
- `record_spec_gaps(record, payload, label)` reports without inventing: undeclared fields on an open object, fields the spec gives no rule for, and `maxLength_described` prose limits (not enforced as schema `maxLength`). Gaps go in `data.spec_gaps` and `warnings`.
- Missing spec: no readable live schema (`openapi: null`) and no record spec -> fail `schema_not_synced`, message "KIE live spec is missing for <model>: schema not synced (openapi is null); no fields or call path invented", and no request. A 404 or other live error for an unknown model is returned unchanged.
- Failures: `state: fail`, code `validation_failed`, no request sent. `submit`/`run` validate through the same record before `_dispatch`; `data.spec_gaps` added to validate and submit dry-run/result data.
- Proven overrides unchanged: owner prompt cap (`owner_prompt_cap_chars`) outranks the live `maxLength` in `_prompt_gate` after validation; owner band, ceiling-only and verbatim (word-for-word) fields are untouched.
- Special endpoints: the record's `endpoint.path`/`envelope` drive validation and dispatch; a `sync` endpoint validates its body (with `model` added when absent) and posts to that path, never `createTask`.
- Saved copy `<cache>/catalog.json`: `schema_version`, `fetched_at`, `generated_at`, `ttl_seconds` (default `CATALOG_TTL` 6 h), `source`, `live_count`, `good_reads`, `models` (raw rows), `normalized`, `absent`, `retired`, `last_good_at`. An older two-key copy (`fetched_at`, `models`) is normalized on read.
- Refresh: atomic lock file `<cache>/refresh.lock` (`O_CREAT|O_EXCL`; stale after 120 s is broken); waiters coalesce up to 20 s and return the fresh copy (`catalog:cache`) without another KIE read; the saved copy is replaced atomically. Failed refresh records `<cache>/catalog-backoff.json` (`failures`, `last_error`, `next_try_at`; 30 s doubling, cap 900 s); `--refresh` bypasses TTL and backoff. A good read clears the backoff file and writes `<cache>/snapshots/catalog-kie-YYYY-MM-DD.json` (`sort_keys`, sorted by id).
- Good read: a list of model dicts each with a non-empty string `model` and unique ids (`catalog_good(models, last_count)`); a non-list, a row without a usable `model` id or duplicate ids fails `broken_list`; when the last good `live_count` was 5 or more the list must be at least ceil(4/5 × last count) (`short_list`). A failed read, 429, 5xx, empty, short or broken list keeps the last good copy and returns `catalog:last-good` with `age_seconds`, `stale`, `last_refresh_error` and a warning naming the age. It never retires a model and never replaces `catalog.json`.
- Retirement: only a good read increments `absent_good_reads`; a model is retired at `RETIRE_AFTER_GOOD_READS = 2` (more than one good read), moves from `models` to `retired` (`retired_at`, `last_seen_at`, `last_known`) and stays visible as `availability: retired`. Missing schema (`openapi: null`) never retires. A model that reappears in a good read is `listed` again.
- `catalog` command `data`: `generated_at`, `fetched_at`, `age_seconds`, `ttl_seconds`, `stale`, `source` (live | cache | last-good), `good_reads`, `count`, `retired_ids`, `absent_ids`, `last_refresh_error`, `models` (normalized; one model with `--model`), optional `snapshot_path`. `health` adds `catalog_generated_at`, `catalog_age_seconds`, `catalog_ttl_seconds`, `catalog_stale`, and (after a failure) `catalog_last_refresh_error`, `catalog_next_try_at`.
- `what-changed --old FILE --new FILE`: `data` has `old_generated_at`, `new_generated_at`, `old_count`, `new_count`, `added`, `removed`, `price_changes` (`{id, old, new}`), `capability_changes`, `schema_changes` (`changed` keys, `old`, `new`, `fields` diff), `availability_changes`, `changed`, `spend_credits: 0`, `network_used: false`. Reads files only.
- `scripts/refresh_catalog.sh`: sources `$OPENCLAW_SECRETS_ENV` (default `~/.openclaw/secrets/.env`) when present and tests `-n "$KIE_API_KEY"`; SET -> `catalog --refresh`; NOT-SET -> `catalog` with no live read; never prints the value.

## K3 price engine

- `quote_price(raw, request)` / `catalog_record_price(record, request)`: one exact request -> the highest safe cost, or a refusal `{ok: false, credits: null, unit: null, code, reason, request}`. Request fields: `task_kind`, `quality`, `mode`, `size`/`resolution`, `length`/`seconds`/`output_length`/`output_seconds`/`duration`, `input_length`/`input_seconds`, `quantity`, `characters`/`chars`, `tokens`, `input_tokens`, `output_tokens`, `cached_tokens`, `audio`, `video_input`.
- Units: `per-job`, `per-image`, `per-second` (output seconds; plus input seconds when the catalog bills input + output video duration, including the per-input-video rate tiers), `per-1k-chars` (ceil to the next 1,000), `per-character`, `per-1m-tokens` (input, output, cached-input, cache-write rates; bare total tokens use the highest listed rate), free = 0. Unknown units (`per-megapixel`, `per-minute`, `per-model`) refuse `price_unit_unknown`.
- Tiers: quality/mode label (low/medium/high/xhigh/max, Turbo/Balanced/Quality, Lite/Fast/Quality/Standard/Pro, Max mode), size (1K/2K/4K/8K, lists `1K/2K`, ceiling `≤2K`, video resolutions, audio on/off, video-input on/off, "no/with audio" = both), length (5s/10s/15s, slash value lists, paired resolution+duration `10s at 720p or 5s at 1080p`, section headers `With/Without video input`), quantity ranges (`1-4 images`, `5+ images`). Capability notes ("up to 3 K resolution", "1 second of video costs") are not tiers. Optional add-on input-image charges are kept out of the base price.
- Matching: untagged tiers match any request; an unspecified request tier does not narrow (so the highest safe matching tier wins); a request tier the price text does not list refuses `price_tier_unknown`; a missing quantity the matched unit needs refuses `price_request_incomplete`; a non-positive/non-boolean-invalid value refuses `price_request_invalid`.
- `price`/`preflight` accept the same request fields as CLI flags or `--request FILE|JSON`; `quote --model ID ...` always uses the exact path. `price`/`preflight` without request fields keep the legacy highest-tier + `--units` behaviour.
- Staleness: catalog saved copy age >= `ttl_seconds` (6 h) or registry snapshot older than `REGISTRY_STALE_DAYS` (30 days, or undated) -> fail `price_stale` with age, limit and "no paid request". A model present in the catalog with no credit price is refused without registry fallback.
- `price`/`preflight` exact-request `data` keeps every legacy key and adds `price_basis: exact_request`, `request`, `matched` (credits, unit, cost, tiers), `billing_rule: {input_plus_output}`.
- Untouched: `PREFLIGHT_MULT = 1.30` and `preflight_amount`; `cmd_default_price` reference evidence (X-97/N43); Skill 75's per-task/per-run caps and spend ledger (`can_spend` still refuses `None` price as `UNKNOWN_PRICE` and over-ceiling as `BUDGET_EXCEEDED`).

## Registry file

`references/kie-model-registry.json`: `schema_version`, `generated_at`, `source` (live-api or public-docs), `dated_snapshot`, `counts`, `models[]`. Model row: `id`, `provider`, `title`, `taskType`, `capability`, `family`, `version`, `variant`, `schema` (`readable`, `kind`, `submit_path`, or `error`), `schema_paths`, `callback_supported`, `required`, `required_inputs`, `input_fields`, `branches`, `prompt_field` (`name`, `maxLength`, `max_source`, `verbatim`, `limits_listed`), `verbatim_fields`, `endpoint`, `envelope`, `allowed_values`, `limits`, `price_units`, `availability`, `fetched_at`, `schema_source`, `schema_fetched_at`, `pricing` (`raw`, `status`, `credits_min`, `credits_max`, `unit`, `credits_estimate`). The generator also writes the deterministic dated copy `references/snapshots/kie-model-registry-YYYY-MM-DD.json`.
