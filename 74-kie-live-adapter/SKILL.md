---
name: kie-live-adapter
description: >
  Live KIE.ai adapter. One Python 3 standard-library tool that reads KIE's live
  model catalog and per-model schema, validates a payload against that schema,
  uploads input files, submits a job to the path the schema declares, polls to a
  result, saves the files before the links expire, and reads the credit balance.
  v1.1 adds the model registry (limits and price of every KIE model), the single
  price authority, the prompt-budget enforcer (95-100 percent of a model's
  character max, never below 80 percent) and `latest-family` (the newest GPT
  Image generation becomes the fleet default). Ships in shadow mode by default:
  it observes and records drift but never dispatches a paid job. Submit never
  chooses or changes a model, except that Gemini Omni video runs as
  happywan/video (owner order 2026-12-29). Infrastructure skill for skills 66, 67 and 68;
  not a client-facing feature.
version: v1.1.42
priority: MEDIUM
---

# KIE Live Adapter (Skill 74)

KIE changes its model list and request shapes without notice. Skills 66, 67 and 68 hold static tables. This skill gives them a live way to check those tables, and a tested way to run a job when an operator turns dispatch on.

## What it is

`scripts/kie_live_adapter.py`, one entrypoint, Python 3 standard library only. Backend name: `native-live`. It is our own code that follows the contract in KIE's official `kie-models` instructions. KIE's published agent skills are instruction text only (no scripts), so there is nothing to install from them, and they are never a runtime dependency.

Commands (all print the same JSON shape, add `--json`; every command accepts `--mode off|shadow|active` for that call only): `health`, `discover`, `schema`, `validate`, `upload`, `submit`, `wait`, `run`, `credits`, `save`, and the v1.1 additions:

| Command | What it answers |
|---|---|
| `price --model ID [--units N] [request flags]` | The one price authority: credits from the live catalog `pricingDesc`, registry snapshot as fallback. Without request flags: `credits_estimate` is the highest listed tier; `preflight_required` is that x 1.30; every unit except per-job scales by `--units` (seconds, thousand characters, characters, images, million tokens); a duration price such as "A 5-second video costs 160 credits" is per-job for that clip. With request flags (or `quote`): the highest safe cost for that exact request (`price_basis: exact_request`). Unknown unit or tier, missing price, stale saved copy, incomplete request = `fail` with a plain reason; no paid request. |
| `quote --model ID [request flags]` | Exact-request price (K3): the highest safe cost for the model and request, or a refusal. Same `data` keys as `price` plus `price_basis`, `request`, `matched`, `billing_rule`. |
| `preflight --model ID [--units N] [request flags]` | Credit balance against `preflight_required`: `validated` with `ok`, or `fail` with `shortfall` credits. A price refusal (stale, unknown, missing) returns before the balance read. |

Request flags on `price`, `preflight` and `quote`: `--task-kind`, `--quality`, `--size`, `--length` / `--seconds`, `--quantity`, `--input-length`, `--output-length`, `--characters`, `--tokens`, `--input-tokens`, `--output-tokens`, `--cached-tokens`, `--audio` / `--no-audio`, `--video-input` / `--no-video-input`, and `--request FILE|JSON` for any other key (including the pricing mode name, since `--mode` is the adapter mode).
| `prompt-budget --model ID [--check --prompt-file F]` | The prompt field, its character max, floor (80 percent) and target (95 to 100 percent). With `--check`: exit 0 in range (warns below 95 percent), exit 3 below the floor (prints the exact characters to ADD), exit 4 above the max (prints the exact characters to CUT). `--prompt-file -` reads stdin. |
| `latest-family --family gpt-image [--capability "Text to Image,Image to Image"] [--current-default ID] [--refresh]` | Newest generation in the live catalog that has every capability route with a readable schema (registry fallback offline). 6 hour cache. |
| `success-rate --model ID` | Live 24 hour success rate (average of the non-empty 10 minute buckets). |
| `catalog [--model ID] [--refresh] [--snapshot-dir DIR]` | The one normalized catalog: exact model id, capability/task modes, endpoint and envelope, required inputs, allowed values, limits, price units, availability and `fetched_at` per model, plus `generated_at`, `age_seconds`, `ttl_seconds`, `stale`, `source` (live, cache, last-good, registry). `--refresh` forces a locked live read; `--snapshot-dir` writes a deterministic dated snapshot file. |
| `what-changed --old SNAPSHOT --new SNAPSHOT` | No-spend report comparing two saved catalog snapshots (raw registry rows or normalized rows): `added`, `removed`, `price_changes`, `capability_changes`, `schema_changes`, `availability_changes`. Reads files only; never touches the network. |

`validate` checks the payload against the K2 catalog record of the chosen model (see Request checks (K4) below) and falls back to the registry snapshot when the live schema is unreachable. Every previous JSON key is kept; `data.spec_gaps` is additive.

## One live catalog (K2)

`scripts/kie_live_adapter.py` keeps ONE normalized catalog record per model (`normalize_model`): exact model id, capability/task modes, modality, endpoint and envelope (`createTask` on `/api/v1/jobs/createTask`, or `sync` on the schema-declared path), required inputs, allowed values (enums), limits (type, min/max, maxLength, items), price units (`pricingDesc` parsed: per-job, per-second, per-1k-chars, per-image, per-1m-tokens), availability (`listed`, `unconfirmed_absent`, `retired`) and `fetched_at`. Endpoint, inputs, enums and limits come from the cached per-model schema, else the registry row; the live list read is one request.

- **Saved copy with date and age limit:** `<cache>/catalog.json` carries `fetched_at`, `generated_at`, `ttl_seconds` (default 6 hours, `CATALOG_TTL`), `good_reads`, `normalized`, `absent` and `retired`. A fresh saved copy answers with `catalog:cache` (no network).
- **Safe refresh:** a refresh takes `<cache>/refresh.lock` (atomic create; a lock older than 120 s is stale and broken). Concurrent callers coalesce: the waiters poll (bounded at 20 s) for the fresh copy and return `catalog:cache` without a second KIE read. The saved copy is always replaced atomically (`tmp` + `os.replace`), so two refreshes cannot corrupt it.
- **Bounded backoff:** after a failed refresh the adapter writes `<cache>/catalog-backoff.json` and does not call KIE again until `next_try_at` (30 s, 60 s, 120 s, ... capped at 15 minutes). A good read clears it. `--refresh` bypasses the window on purpose.
- **Last good copy with its age:** a failed read, 429, 5xx, empty list, short list (`< 4/5` of the last good count when that count is 5 or more) or broken list (rows that are not model dicts with a non-empty string `model`, duplicate ids, or a non-list `models`; error code `broken_list`, told apart from `short_list`) never overwrites the saved copy. Callers get the last good copy with `source: last-good`, `age_seconds`, `stale`, `last_refresh_error` and a warning naming `generated_at` and age.
- **Retirement rule:** a model is retired ONLY after more than one **good read** confirms it is gone (`RETIRE_AFTER_GOOD_READS = 2`). The first good read without a model keeps it (`availability: unconfirmed_absent`, `absent_good_reads: 1`); a failure, 429, missing schema (`openapi: null`), short list or broken list (`broken_list`) never counts and never retires. A reappearing model is listed again. Retired models stay visible in the catalog with `availability: retired`, `retired_at` and `last_seen_at`.
- **Dated snapshots from the one source:** every good live refresh writes `<cache>/snapshots/catalog-kie-YYYY-MM-DD.json` deterministically (`sort_keys`, sorted by id). `scripts/build_model_registry.py` writes `references/kie-model-registry.json` (legacy shape keys kept) plus `references/snapshots/kie-model-registry-YYYY-MM-DD.json` from the same normalized rows.
- **Live read needs the key by name only:** `scripts/refresh_catalog.sh` sources `~/.openclaw/secrets/.env` when present and tests `-n "$KIE_API_KEY"`; it runs `catalog --refresh` only when the name is set, prints SET / NOT-SET (never the value), and with no key runs `catalog` with no live read. Tests use fake transports only.

## Price engine (K3)

For one exact request and one catalog price text, `quote_price(raw, request)` (CLI `quote`, or `price`/`preflight` with request flags) computes the **highest safe cost**:

- **Units:** per-job, per-image, per-second (output length; when the catalog bills input plus output video duration, input length is added — "With video input: Price × (Input + Output)", "Generated Video Duration + Input Video Duration", "billing rule is (input video duration + output video duration) × unit price"), per-1k-chars (characters rounded up to the next 1,000), per-character, per-1m-tokens (input, output, cached and cache-write rates; a bare total count uses the highest listed rate) and free (0 credits).
- **Tiers:** quality/mode (medium/high, Turbo/Balanced/Quality, Lite/Fast/Quality/Standard/Pro), length (5s/10s/15s, paired resolution+duration lists such as "10s at 720p or 5s at 1080p"), size (1K/2K/4K/8K, lists `1K/2K`, ceilings `≤2K`, video resolutions, audio on/off, video-input on/off) and quantity ranges ("1-4 images … 5+ images …"). Optional add-on input-image charges are kept apart from the base price. Capability notes such as "up to 3 K resolution" or "generating 1 second of video costs" are not price tiers.
- **Highest safe:** every tier that matches the request (an untagged tier matches any request; an unspecified request tier does not narrow) is costed and the highest is taken; quantity multiplies the unit cost. A request that names a tier the price text does not list is refused, never rounded to another tier.
- **No paid request:** unknown unit (per megapixel/minute/model), missing credit figure (USD-only text or empty price), unknown tier, incomplete request (a per-second rate with no output length, per-character(s) with no characters, token rate with no tokens, video input billed with no input length), invalid request, and **stale price** all fail with a plain reason and no number. `price`/`quote` return `state: fail` (`price_unit_unknown`, `price_unavailable`, `price_tier_unknown`, `price_request_incomplete`, `price_request_invalid`, `price_stale`); `preflight` returns that refusal before any balance read.
- **Stale:** the catalog saved copy older than its age limit (`ttl_seconds`, default 6 h) or the registry snapshot older than `REGISTRY_STALE_DAYS` (30 days) or undated is stale. A model present in the live catalog with no price is refused (no registry fallback). No default price is ever used.
- **Kept unchanged:** the 1.30x balance check (`preflight_required = ceil(price × 1.30 to 0.01)`), the per-task and per-run caps and the spend ledger in Skill 75 (not modified here), the reference-evidence default price path (`cmd_default_price`, X-97/N43), and every existing command name, CLI flag and JSON output key. `price` and `preflight` `data` gain additive keys: `price_basis` (`highest_tier` or `exact_request`), `price_stale`, `price_age_seconds`, `price_age_limit_seconds`; the exact path adds `request`, `matched`, `billing_rule`. A price change in the live catalog reaches the next `price`/`quote`/`preflight` after a refresh (TTL or `--refresh`).

`tests/test_price_engine_k3.py` covers every unit and tier, highest safe cost, the refuse cases (unit, tier, missing, stale catalog, stale registry, incomplete, invalid), the 1.30x preflight and the Skill 75 ledger's `UNKNOWN_PRICE` / `BUDGET_EXCEEDED` gates, all offline.

## Request checks (K4)

`validate` — and the `submit` / `run` gate before any paid request — checks the payload against the K2 catalog record of the chosen model (`record_input_schema`, from KIE's live schema cached by `schema`, else the registry row). No rule is hard-coded in the adapter:

- **Required** inputs must all be present (each named in the error).
- **Allowed values** (enum), **type** (string, number, integer, boolean, array, object; `format: uri` is a URL; `type: url|file` if a spec ever states it), **range** (minimum, maximum, multipleOf), **length** (minLength, maxLength, minItems, maxItems), nested objects and oneOf/anyOf branch rules are enforced exactly as the spec states them, including `additionalProperties: false` when the spec declares it (request object, nested object and branch).
- **Missing spec says so, never invents:** a model with no readable live spec and no spec in its registry row fails `schema_not_synced` with "KIE live spec is missing ... no fields or call path invented" and sends nothing. A field the spec gives no rule for, a payload field not declared on an open object, and a length stated only in a field description appear in `data.spec_gaps` and in `warnings` and are accepted without a rule; a described length is never turned into a hard `maxLength` (prompt-budget owns it).
- **Proven overrides kept:** the owner prompt cap (Trevor 2026-11-08) still outranks the live `maxLength` at the paid boundary (`_prompt_gate`); the owner band, ceiling-only fields and word-for-word verbatim fields (no floor, never rewritten) are unchanged.
- **Special endpoints stay special:** the catalog's `endpoint.path` and `envelope` decide the body shape and route — a schema-declared `sync` endpoint validates its body with `model` inside and dispatches to that path, never `createTask`.
- A failed check returns `state: fail` (`validation_failed`) with plain reasons and makes no request; a valid request reaches the submit step. `data.spec_gaps` is additive; every previous command, flag and JSON key is unchanged.

`tests/test_request_checks_k4.py` (20 tests) covers all of this offline with fake catalog/spec fixtures.

## Consumers (one KIE path)

Skills 25, 37, 58 and 59 call this CLI for every createTask, recordInfo, upload, download and balance check; they keep their own policy (model choice via 66, 67 and 68, fallback order, receipts, output paths) and carry no second KIE client. Options added for them in v1.1.1, all on `save` and `run`:

| Option | What it does |
|---|---|
| `--user-agent TEXT` | Replaces the User-Agent on the result download only. The default is a plain product agent (`Mozilla/5.0 (compatible; OpenClaw-KIE-Live-Adapter/1.1)`) because the result CDN returns 403 to urllib's default agent; Skill 59 passes a full browser agent. Never sent to the API host and never with the key. |
| `--allow-host HOST` | Repeatable. Only result URLs on that host or its subdomains are fetched; others are skipped with a warning, and none left is `host_not_allowed`. |

A synchronous endpoint (a model whose schema declares its own path, for example Runway or Veo) that answers with a result link in `data.resultUrls` or `data.response.resultUrls` is saved by `run` like any other result.

## Registry

`references/kie-model-registry.json` is generated by `scripts/build_model_registry.py` from KIE's live API (catalog once, one schema call per model, spaced 1.1 seconds, key through shared-utils `key_resolver`); with no key it reads KIE's public docs and records prices as `unavailable-without-key`. Per model: id, provider, taskType, family, numeric version, variant, schema paths (createTask or sync), every input field with type, required, minLength, maxLength, enum, minimum, maximum and default (`$ref` resolved, oneOf branches kept), the descriptive prompt field and its maxLength, verbatim-content fields (TTS text, lyrics), raw `pricingDesc` and parsed credits, `generated_at`, and `source`. It is a dated snapshot and the offline fallback only; the live schema wins whenever it can be read. Each row also carries the K2 normalized catalog fields (`capability`, `endpoint`, `envelope`, `required_inputs`, `allowed_values`, `limits`, `price_units`, `availability`, `fetched_at`, `schema_source`). The generator writes a deterministic dated copy to `references/snapshots/kie-model-registry-YYYY-MM-DD.json` from the same source; compare two snapshots with `what-changed` (no network, no spend). Rebuild it after KIE adds models (`python3 scripts/build_model_registry.py`; one live read per model schema, spaced 1.1 s).

## Prompt budget (owner order 2026-10-05)

Descriptive prompt fields (image prompt, video prompt, music style) use 95 to 100 percent of the model max and never fall below 80 percent. Verbatim fields (spoken text, lyrics) have no floor and a ceiling only. Limit order: live schema `maxLength`, then the figure stated in the field description, then the policy owner (66, 67, 68 `models.json`), else `UNKNOWN` (warning, exit 0, no floor). When the schema lists several per-version limits the most common one is used and a warning names all of them.

## GPT Image auto-latest (owner order 2026-10-05)

`latest-family --family gpt-image` returns the newest generation by numeric version (2.5 is newer than 2, which is newer than 1.5) that has both text-to-image and image-to-image with a readable schema. Several variants of one generation: the variant with the same name as the current default first (sunburst today), then the highest live 24 hour success rate, then the lower price. When the answer changes it writes a promotion receipt (`<cache>/receipts/promotions/`) and warns. Skill 66 calls it; department pins and explicit requests still win. This is a resolver for the policy owner: `submit` and `run` still never pick a model.

## Default image model: GPT Image Sunburst at medium quality (owner order 2026-11-10, rule N43)

`Adapter.default_model("gpt-image", edit=False)` is the newest Sunburst generation in the live catalog that has a per-picture price (a per-picture catalog price, or a row in `references/kie-default-price-evidence.json`), never a Flare or other variant. The fallback pin is GPT Image 2.6 Sunburst: `gpt-image-2-6/sunburst-text-to-image`, and `gpt-image-2-6/sunburst-image-to-image` when an edit (a source image) is given; slash form, a hyphenated `gpt-image-2-6-sunburst-*` is HTTP 422. The KIE request field is `quality` (`low`, `medium`, `high`, `xhigh`, `max`, `auto`); the default is `medium` when the caller names none, and a caller-named model or quality is never replaced.

2.6 is billed by tokens. `Adapter.cmd_default_price(family, quality, edit, units)` returns KIE's published per-picture reference price (the "Credits per Image" table, image output only, 1:1) as a per-image price at that quality and size (medium: 1K 7.82, 2K 15.90, 4K 26.43 credits), marked "estimate; actual billed by tokens"; add about 0.1 credit per prompt and about 2.2 per reference image. Skill 83's image plan reads it when no model is named. A token-priced model with no reference row (and `auto`, which has no row) has no picture price and is refused; a model the caller names is priced from its own catalog text as before. `scripts/check_default_image_model.py` requires a gpt-image Sunburst default, medium default quality, and a reference price for 1K, 2K and 4K at that quality; it runs in `qc-74-kie-live-adapter.sh` and in CI.

## Modes

Set `KIE_LIVE_ADAPTER_MODE` to `off`, `shadow` or `active`. If the variable is unset the adapter reads the first word of `kie-live-adapter-mode.conf` (one-word store style, same as `decision-engine-mode.conf`) from the first of these locations that has the file: `$OC_CONFIG` (its parent when it names openclaw.json), `/data/.openclaw` (Docker/VPS OpenClaw home), `${CLAUDE_CONFIG_DIR:-~/.claude}` (Claude Code machines), then `~/.openclaw` (plain OpenClaw default). If no location has the file the mode is `shadow`.

| Mode | What happens |
|---|---|
| off | Diagnostics (health, discover, schema, validate) work. submit and run return `skipped` with "adapter off: use static path". |
| shadow (default) | Diagnostics run and write drift receipts. submit and run refuse paid dispatch: `skipped`, `fallback_used: true`, "shadow: dispatch via existing static path". No duplicate generation, no double charge. |
| active | Full mechanics: validate, createTask, poll, download. |

## Hard rules

1. `submit` and `run` never pick a different model and never override a pinned model. The caller decides the model and the fallback. The one exception is the owner order of 2026-10-05: the advisory `latest-family` resolver lets Skill 66 follow the newest GPT Image generation (AGENTS.md N43); explicit requests and department pins still win. The other is the owner order of 2026-12-29: Gemini Omni video is no longer used, so a request that names any video id of it (`gemini-omni-video`, `google/gemini-omni-flash-*`, with or without `google/`) runs as `happywan/video` with one plain line in `warnings`: 480P unless more is asked for, 720P at most, and only at a size with a listed price. What HappyWan can not do (`character_ids`, `audio_ids`, `video_list`, `task_id`, a first or last picture together with reference pictures, no length or one outside 2 to 45 seconds) is refused before any spend. `price` and `preflight` answer for `happywan/video` too. The voice and character endpoints (`gemini-omni-audio`, `gemini-omni-character`) are unchanged, and `discover`, `schema` and `catalog` still show KIE's own list.
2. Never print or log the key. Receipts and errors are redacted. Presence checks print SET or NOT-SET only.
3. One attempt on a 401 or 403, no retry. The adapter stops and reports.
4. Check the `code` in the response body. HTTP 200 can carry 401, 402, 404, 422, 429, 433 or 455.
5. createTask is never retried after a network error (that could charge twice).
6. Never copy `scripts/kie_live_adapter.py` into a Presentations deck run directory. The deck render guard blocks scripts there that mention the KIE API. Run it from this skill folder only.
7. Nothing writes inside the skill folder at run time. Run data lives outside every replaceable
   skill tree, at ONE root resolved by `shared-utils/durable-data-root.sh` (Skill 46 executes the
   same file, so both modules of the callback route agree):
   - receipts are EVIDENCE: `<root>/data/kie-jobs/kie-live-adapter/receipts/YYYYMMDD.jsonl`;
   - the catalog/schema cache is re-fetchable: `<root>/cache/kie-live-adapter/`.
   Root precedence: `$OPENCLAW_DATA_ROOT`, else `$OPENCLAW_ROOT`/`$OC_ROOT`, else
   `/data/.openclaw`, else `$HOME/.openclaw`. A root that cannot be resolved is reported by
   `health` (`data_root_warning`) instead of being guessed; receipts that already exist at the
   old `~/.openclaw/cache/kie-live-adapter/receipts` path are NOT moved (that preserving
   migration is F24's) and `health` reports it as `data_migration_note`.

See INSTRUCTIONS.md for usage and references/ for the contract, trust policy, research receipt and decision log.
