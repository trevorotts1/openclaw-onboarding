# Changelog - Skill 76 Local Embedder

## [1.3.2] - 2026-12-01
- Fix: on OpenClaw 2026.11.x the per-agent re-index (`openclaw memory status --index`) is refused while the gateway is running ("requires exclusive offline state ownership. No local mutation was attempted."). That made the installer exit 1 and withhold the `.wired` sentinel on every roll. When that refusal is seen AND the gateway answers `/healthz` (override `LOCAL_EMBEDDER_GATEWAY_HEALTH_URL`), the agent is now logged as "reindex deferred: gateway live", a receipt is written to `~/.openclaw/local-embedder/reindex-deferred-gateway-live`, no per-agent marker is written, and the run exits 0. The gateway is never stopped. The same refusal with no live gateway is still a failure.
- Tests: T23 (deferred with live gateway; still fails without one); mutation-proven against the old wire.sh.

## [1.3.0] - 2026-10-07
- Fix (a client roll): agents with a per-agent `memory.search.multimodal.enabled=true` that INHERIT the local provider (department and cc-* agents) made the re-index fail with `memory.search.multimodal requires a provider adapter...` once the top-level provider became local ollama. The same atomic, fingerprinted config write now sets that one key to false for those agents only. An agent with its own provider/model/remote is reported and left alone; no provider or model override is ever changed. The chat-config fingerprint exempts exactly `memory.search.multimodal.enabled` (and the legacy `memorySearch` spelling) per agent; every other per-agent key is still hashed.
- Fix: a transient SQLite re-index error ("did not stabilize", busy, locked) is retried up to 2 more times with a backoff (20 s, 40 s; `LOCAL_EMBEDDER_REINDEX_RETRIES`, `LOCAL_EMBEDDER_REINDEX_BACKOFF`) before the agent is left for the next roll. Timeouts and other errors are not retried.
- Fix: step 5c was skipped when the Command Center was updated after skill 76 ran in the same roll. New `--sop-fallback-only` mode (5c alone, idempotent); update-skills.sh now calls it right after the Command Center refresh. Chosen over reordering the wiring loop, which would move a 2-hour-budget skill past ~2000 unrelated lines and break the generic per-skill sentinel flow. The 5c helpers moved above step 1 so the mode can run them alone.
- Tests: T20 (inherit-local multimodal disabled, own-provider agent untouched, other per-agent keys still fingerprinted), T21 (transient error retried then succeeds, bounded, non-transient not retried), T22 (5c after a CC update, update-skills.sh ordering); T20 and T21 mutation-proven (disable step removed, retries set to 0).

## [1.2.0] - 2026-10-07
- New step 5c: provisions the Gemini fallback SOP set (table `sop_embeddings_gemini_fallback`) by running the Command Center's own `scripts/provision-gemini-fallback-sop-set.ts` from the box's CC dir. Only when the box has its own Google key and a CC at v7.6.108 or newer; skipped cleanly otherwise. The script downloads the sha256-pinned shared asset (zero embedding API calls), so the key is needed only at query time. It uses a node that loads better-sqlite3 (the CC's serving process, Homebrew node 22/20, then PATH), is bounded (600 s, `LOCAL_EMBEDDER_SOPFB_TIMEOUT`), never fatal, and re-runs only when the manifest sha256 or the box's sops count changes (`~/.openclaw/local-embedder/gemini-sop-fallback.done`). The local `sop_embeddings` table is never touched.
- Tests: T19 (provision, skip with no key / old CC / no CC, timeout and failure non-fatal, idempotent, node selection); mutation-proven against the version gate and the sentinel write.

## [1.1.0] - 2026-10-07
- New step 5b: provisions the Gemini persona fallback copy (`gemini-fallback-index.sqlite`, via `provision_gemini_fallback_index`) when the box has its own Google key; skipped cleanly otherwise, never fatal. Persona selection uses it when local Ollama is down. `memory.search.fallback` is unchanged.

## [1.0.1] - 2026-10-07
- Fix (QC): a fresh install no longer fails after the config write. The first `ollama serve` creates `~/.ollama/id_ed25519*`; keys may now go from absent to present only when this run started our own daemon, pre-existing keys must stay identical. Every guard now passes BEFORE `memory.search` is written, and the write is the last mutating step before the re-index.
- Time limits: per-agent re-index (900 s), every brew call (1800 s), `ollama show`/`create`; bash 3.2 safe (perl alarm, background-and-kill fallback). update-skills.sh bounds the whole skill run (7200 s).
- `memory.search.fallback` defaults to `none` (knob `LOCAL_EMBEDDER_FALLBACK`), so no query runs in another vector space.
- The Ollama app is stopped with SIGTERM, never osascript; still running after the wait means the upgrade is deferred and the bundle is never replaced.
- Per-agent `memory.search` / `memorySearch` overrides are reported, skipped and never rewritten; the fingerprint now covers the whole `agents` block.
- The write keeps key order and indentation and re-reads the file right before the atomic replace (one retry).
- Tests: 65 checks, now executing the fresh-install path; mutation-proven against a no-op checksum, a removed `/api/show` verify, write-before-guards ordering, fresh-key acceptance, the re-index timeout and the fallback default.

## [1.0.0] - 2026-10-06
- New skill. Client Macs get a free local embedder for OpenClaw memory search: Ollama 0.36.0 or newer (reused, upgraded in place when idle, or the headless CLI 0.40.0 under the LaunchAgent `com.blackceo.ollama-serve`), `embeddinggemma-2:740m` with `num_ctx 8192` pinned on its own tag, `memory.search` switched to it, one resumable re-index per agent.
- Ollama Cloud protection: key files, sign-in status, cloud tags, `OLLAMA_*` env and the chat-model config are compared before and after; any change fails the run.
- Tests: `tests/test-local-embedder.sh` (mocks only; no install, no model load).
