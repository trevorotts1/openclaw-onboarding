# KIE Live Adapter - Instructions

Run everything from the skill 74 folder. Do not copy `scripts/kie_live_adapter.py` anywhere else, and never into a Presentations deck run directory (the render guard blocks scripts there that mention the KIE API).

All commands print one JSON object with the same keys: provider, adapter, adapter_mode, backend, model_id, capability, schema_source, schema_fetched_at, task_id, state (validated, queued, running, success, fail, skipped), result_urls, saved_paths, credits_consumed, warnings, fallback_used, raw_family (market, sync, other), error. Extra detail sits under `data`. Exit code 1 only when state is fail.

## Commands

```
python3 scripts/kie_live_adapter.py health --json
python3 scripts/kie_live_adapter.py credits --json
python3 scripts/kie_live_adapter.py discover --modality image --json        (image, video, audio, any; --query, --provider, --task-type)
python3 scripts/kie_live_adapter.py schema --model MODEL_ID --json
python3 scripts/kie_live_adapter.py validate --model MODEL_ID --payload input.json --json
python3 scripts/kie_live_adapter.py upload --file PATH [--upload-path images/in] --json   (or --url https://...)
python3 scripts/kie_live_adapter.py submit --request req.json [--dry-run] [--callback-url https://<46 relay>/cb?...] --json
python3 scripts/kie_live_adapter.py wait --task-id ID [--timeout 300] --json
python3 scripts/kie_live_adapter.py run --request req.json --save-dir DIR [--callback-url URL] --json
python3 scripts/kie_live_adapter.py save --task-id ID --save-dir DIR --json
python3 scripts/kie_live_adapter.py price --model ID [--units N] [request flags] --json
python3 scripts/kie_live_adapter.py preflight --model ID [--units N] [request flags] --json
python3 scripts/kie_live_adapter.py quote --model ID [request flags] --json
    request flags: --task-kind --quality --size --length|--seconds --quantity --input-length --output-length
                   --characters --tokens --input-tokens --output-tokens --cached-tokens --audio|--no-audio
                   --video-input|--no-video-input --request FILE|JSON   (mode, length etc. go in --request JSON)
python3 scripts/kie_live_adapter.py success-rate --model ID --json
python3 scripts/kie_live_adapter.py prompt-budget --model ID [--check --prompt-file F] --json
python3 scripts/kie_live_adapter.py latest-family --family gpt-image [--capability "Text to Image,Image to Image"] --json
python3 scripts/kie_live_adapter.py catalog [--model ID] [--refresh] [--snapshot-dir DIR] --json
python3 scripts/kie_live_adapter.py what-changed --old OLD.json --new NEW.json --json
bash scripts/refresh_catalog.sh [--snapshot-dir DIR]  (live read only; reads KIE_API_KEY by name, never prints it)
python3 scripts/build_model_registry.py            (rebuild references/kie-model-registry.json + dated snapshot)
```

Any command takes `--mode off|shadow|active` to override the mode for that call only (default unchanged: shadow).

Exit codes: 0 ok, 1 state fail. `prompt-budget --check` only: 3 below the 80 percent floor (message gives the exact characters to add), 4 above the max (exact characters to cut).

`req.json` is `{"model": "<exact id>", "input": {...}, "callBackUrl": "optional", "timeout": 300}`. `--callback-url URL` on `submit` and `run` sets (overrides) the request's `callBackUrl`; the Skill 46 production route mints that URL first (46-kie-callback-relay SUBMITTER-SOP.md, "Production route via Skill 74"). A `callBackUrl` (Skill 46 relay, http or https) is sent on createTask and recorded in the result as `data.callback_url` and `data.callback_sent`; synchronous endpoints have no callback, so it is not sent and a warning says so. For models whose schema declares a path other than `/api/v1/jobs/createTask` (the synchronous chat and Gemini models), `input` is the request body and the result comes back in `data.response`.

## Typical flow (operator turned on active mode)

1. `discover` to see what exists. Never type a model id from memory.
2. `schema --model ID`, then `upload` any input file and put `data.download_url` into the field the schema names.
3. `validate` the payload. Fix every listed error. Checks come from the K2 catalog record of the model (KIE's live spec): required, allowed values, type (URL for `format: uri`), range, length, oneOf branches and `additionalProperties: false` where the spec states it. `data.spec_gaps` and `warnings` name any field the spec gives no rule for (nothing is invented); a model with no spec fails `schema_not_synced` and sends nothing. Pick exactly one oneOf branch; do not mix fields. The owner prompt cap and verbatim fields stay as before.
3b. `price` and `preflight` before a paid run: the balance must cover price x 1.30. Pass the exact request (quality, size, length/seconds, quantity, input/output length, characters, tokens, audio, video input) or call `quote` to get the highest safe cost for that request. Unknown unit or tier, missing price, a stale saved copy (catalog older than its 6 h TTL; registry older than 30 days) or an incomplete request is refused with a plain reason and `state: fail` — that is no paid request; preflight returns before reading the balance. `prompt-budget --check` on the prompt: fix exit 3 (too short) or 4 (too long) before dispatch.
4. `submit --dry-run`, then `run`. Use a longer `--timeout` for video and music (image default is 300 seconds).
5. The files are saved before the links expire (media may vanish within 24 hours to 14 days; the docs disagree).

## Modes and fallback

Default mode is shadow, so `submit` and `run` return `skipped` with `fallback_used: true`. The caller then uses its existing static path. The adapter never chooses another model on failure. The caller decides fallback. Details: SKILL.md.

## Credentials and limits

Key lookup: environment KIE_API_KEY first, then the shared resolver in shared-utils (secret_names.json canon). Values are never printed. 401 or 403: one attempt, no retry; report and do not loop. Catalog, schema, price and success-rate share one request per second per account, so the adapter caches (catalog 6 hours plus saved-copy TTL, schema 24 hours), spaces discovery calls at least 1.1 seconds apart, refresh under a lock with coalescing and bounded backoff, and keeps the last good catalog copy with its age. A failed read, 429, missing schema or short list never retires a model; removal needs more than one good read. `what-changed` compares two saved snapshots and never touches the network.

## Where things live

Every path is under the ONE durable root resolved by `shared-utils/durable-data-root.sh` (`$OPENCLAW_DATA_ROOT`, else `$OPENCLAW_ROOT`/`$OC_ROOT`, else `/data/.openclaw`, else `$HOME/.openclaw`): receipts are evidence at `<root>/data/kie-jobs/kie-live-adapter/receipts/YYYYMMDD.jsonl`; the re-fetchable cache (catalog saved copy, dated snapshots, schemas, backoff and lock files) is `<root>/cache/kie-live-adapter/`. Override with KIE_LIVE_CACHE_DIR / KIE_LIVE_RECEIPT_DIR. `health` reports both paths, the catalog age/stale flag and any last refresh error. Nothing is written in the skill folder.

## Rollback

Set `KIE_LIVE_ADAPTER_MODE=off` (or write `off` in `$OC_CONFIG/kie-live-adapter-mode.conf`), or remove the skill folder. Nothing else depends on it.
