## [2.0.4] - 2026-12-09 - O10: read the live version stamp, not the stale root copy

- `scripts/00-verify-prerequisites.sh`: when `openclaw` is not on PATH, read
  `<root>/skills/.onboarding-version` (the only stamp a completed update certifies)
  before `~/.openclaw/version`. The root file is written once by a full install and
  never restamped, so on a v28.0.1 box it still read v25.1.89 (September) and the
  check warned the box was older than the skill's own minimum. The root file stays
  as a last-resort fallback.

## [2.0.2] - 2026-10-12 - D05: core-file blocks go to the configured workspace

- `04-update-core-files.sh` resolves the workspace with skill 70 `pr_workspace` (the configured `agents.defaults.workspace`) instead of `$HOME/clawd`, so the AGENTS.md / MEMORY.md / TOOLS.md blocks land in the real workspace and no stray `.skill41.bak` copies are made. `$HOME/clawd` stays only for a box with no `openclaw.json`; an explicit `WORKSPACE_ROOT` wins.
- `lib-master-files.sh`: on Contabo (OpenClaw root is the only mount) the master-files default is `<root>/openclaw-master-files`, not `/data/openclaw-master-files`.

## [2.0.0] - 2026-08-03 — fix: the stale-block remover never ran on macOS, so every bump duplicated the rules

### Why
Two defects compounded. (1) The markers embedded the RUNTIME skill version and the
"already current" guard was `grep -qF "<begin marker with that version>"`, which only
protected against re-running the same version. (2) The stale-block remover was gated on
`grep -qP` — GNU-only. macOS BSD grep has no `-P`, so on every client Mac that branch
silently evaluated false and the old block was never stripped: the bump path ALWAYS left
two copies of the same rules in MEMORY.md.

### Changed
- **All three blocks use VERSION-FREE markers and a portable, pure-awk TRUE replace-in-place
  writer** that substitutes the block where it already sits (version-free marker OR legacy
  `<mid> vX.Y.Z` variant), drops duplicates, and appends at EOF only when genuinely absent.
  Re-runs are byte-identical. No `grep -P` anywhere.
- **MEMORY.md block is now a compact TYP pointer**, not the 7-rule corpus; the full text ships
  as `references/memory-design-rules.md` and is installed into the client's master-files folder.
- **Legacy markers swept:** the AGENTS.md `<!-- BEGIN SKILL41: BUILD_WITH_AI -->` block and the
  generic-installer stub `<!-- BEGIN skill:41-build-with-ai-playbook:memory -->` are removed on
  the next run (own namespace — a self-clean).
- **Backup discipline:** one `<file>.skill41.bak` per core file instead of a NEW timestamped
  backup of all three core files on every fleet roll.

## [1.5.7] - 2026-07-12 — P3-04 (c)1: Agent Browser preflight routed through the managed gateway

### Why
`06-verify-agent-browser.sh`'s headless-Chrome CDP probe spawned
`createBrowser({ headless: true })` directly via the `@vercel/agent-browser` Node
API in a bare backgrounded node process, with its own bespoke timeout/kill-tree
machinery — entirely OUTSIDE `06-ghl-install-pages/tools/browser_manager.sh`'s
singleton lock, TTL, guaranteed-teardown trap, pool-ceiling, and circuit-breaker.
That was exactly the shape of unmanaged spawn that caused the 2026-06-23
22-orphan/357MB leak in Skill 06 itself — the widened
`guard-agent-browser-managed.sh` (now auto-discovering every skill directory,
not a fixed 3-entry list) now catches it.

### Fixed
- `06-verify-agent-browser.sh` Step 3 now sources
  `06-ghl-install-pages/tools/browser_manager.sh` and drives the CLI
  `agent-browser` binary through `bm_ensure` + `AB()` — the same box-wide
  singleton (lock=1, TTL self-kill, EXIT/INT/TERM/HUP guaranteed-teardown trap,
  B1 headless-lock + guard-freshness gate) every other Skill-6 caller uses,
  instead of a second, uncoordinated browser lifecycle. `lib/browser-probe-
  timeout.sh`'s bespoke kill-tree machinery is no longer used by this script
  (the lib itself is untouched and still independently tested — other Skill-41
  probes that spawn a browser process directly may still need it).
- Fixed a `$?`-after-negation bug in the new code (`if ! bm_ensure; then ...`
  would have made `$?` inside the then-block reflect the negation's own status,
  not `bm_ensure`'s real refusal code) — calls `bm_ensure` un-negated and checks
  `$?` directly.

## [1.5.5] - 2026-07-05 — FIX-XC-03f + FIX-S36-18: real-output prompt gate, harness board-wiring, bash-3.2 + concurrency fixes

### Why
Two July-5 merge-train fixes closing gaps where machine gates could not bite on real work:
- `qc-prompt-completeness.sh` only ever grepped the shipped TEMPLATE, so it could never fail on a
  thin or fabricated generated prompt. `INSTRUCTIONS.md` also miscredited the non-fabrication floor
  to this gate instead of `qc-no-fabrication.sh`.
- The L1-L5 browser harness (the publish/escalate gate) and the `cc_move_task` Command Center helper
  were prose-only — no build-path script called them — and the runner used a bash-4.3 negative array
  subscript that errors on stock macOS bash 3.2. `11-run-qc-checklist.sh` wrote a fixed
  `/tmp/skill41-qc.out` that concurrent runs clobber.

### Fixed
- **FIX-XC-03f:** `scripts/qc-prompt-completeness.sh` gains a `--prompt <file>` mode that asserts the 8
  required sections **plus minimum content** (word floor + no unfilled `[ ]` template placeholders) on
  the REAL generated prompt; default template-mode behavior is unchanged. `INSTRUCTIONS.md` Step 6 wires
  the `--prompt` gate against the prompt about to be pasted, and line 7 now names `qc-no-fabrication.sh`
  as the non-fabrication enforcer. Test extended to cover the new mode (thin stub, unfilled placeholder,
  missing section, absent file all bite).
- **FIX-S36-18 (i):** `scripts/12-run-browser-harness.sh` now sources `lib-command-center.sh` (the single
  shared column-list/move lib) and reflects the publish decision onto the board — `review` on PASS,
  `blocked` on ESCALATED — fail-soft (silent no-op with no `TASK_ID`/Command Center).
- **FIX-S36-18 (ii):** replaced the bash-4.3 `RESULTS[-1]=` negative subscript with
  `RESULTS[$((${#RESULTS[@]}-1))]=` so the runner works on stock macOS bash 3.2.
- **FIX-S36-18 (iii):** `INSTRUCTIONS.md` Step 6 now instructs running `12-run-browser-harness.sh`;
  a `publish=ESCALATED` result is documented as a BLOCKED build (do not publish; card → `blocked`).
- **FIX-S36-18 (iv):** `scripts/11-run-qc-checklist.sh` uses `OUT="$(mktemp)"` + an EXIT trap instead of
  the fixed `/tmp/skill41-qc.out`, so concurrent QC runs no longer clobber each other.

## [1.5.4] - 2026-07-01 — docs: pipeline diagram Step 5 shows CAF-direct (Option 1, PRIMARY) vs manual paste (Option 2, fallback)

### Changed
- `SKILL.md` "How Skill 41 fits in the pipeline" diagram: Step 5 rewritten from a single "operator pastes into
  GHL Workflow AI Builder" line into a branching Option 1 — CAF direct (PRIMARY): Skill 44
  (convert-and-flow-operator) receives this skill's 8-section structure and `caf workflows build` sends it to
  the GHL internal Build API directly / Option 2 — manual paste (FALLBACK): operator pastes the generated
  prompt into GHL Workflow AI Builder, used only when the Firebase token is absent or expired. Wording matches
  `INSTRUCTIONS.md` lines 155-178 exactly; added cross-reference lines to `INSTRUCTIONS.md` and
  `GHL_AI_LAYERS.md`.

## [1.5.3] - 2026-07-01 — executor-model SHAPE-BUG fix: write the REAL key, heal fabricated keys, validate-before-commit

### Why (fleet-critical)
`scripts/05-configure-executor-model.sh` wrote two FABRICATED config keys — top-level `models.available`
and `agents.defaults.subagents.executorModel` — that NO OpenClaw schema accepts. When `wire.sh` (added
in 1.5.2) began re-running this step on every fleet update, it flipped a VALID `openclaw.json` INVALID on
2026.5.22 / 2026.6.8 (closed `additionalProperties:false` objects → `× models: Invalid input` /
`× agents.defaults.subagents: Invalid input`) and forced a safety rollback on every valid box.

### Fixed
- **Correct key:** now writes `agents.defaults.subagents.model` (the documented OpenClaw key that selects a
  sub-agent's model). Verified against docs.openclaw.ai; models are addressable by `provider/model-id`
  (no `models.available` exists).
- **Client sovereignty (preserve-if-present / seed-if-missing, mirrors install.sh):** only SEEDS MiniMax as
  the sub-agent primary when NONE is set; an existing client primary is PRESERVED and never demoted.
- **Heal — exactly two keys, no collateral:** deletes ONLY the fabricated `models.available` /
  `subagents.executorModel`. The previous forced `agents.list[].subagents.allowAgents=['*']` write (which
  destroyed restrictive client ACLs) is REMOVED. A corrupted/rolled-back box self-repairs to VALID + active.
- **Tiered validate-before-commit + no false-success:** tries `{primary, fallbacks}` then the documented
  bare-string; commits the first `openclaw config validate` accepts; restores exact prior bytes on failure.
  Candidate-writer exit code, `cp` rcs, and backup creation are all checked, and the live config is
  positively confirmed to carry the intended primary before "committed" is reported. Proven ACTIVE + valid
  on 2026.5.22 / 2026.6.8 / newer; sovereignty + bad-write + heal cases all proven; idempotent.



### Why
The GHL dependency review found the skill does real multi-step work (creates
GHL tags/fields/values, builds + verifies a workflow) but never moved a Command Center Kanban
card, so the operator board showed no progress (P0). It also flagged that dependency-creation.sh
under-implemented its own protocol (no timeouts, no retry/backoff, no HTTP-status capture, no
GET-back verify) (P1), that a version bump that wipes-and-recopies the skill re-ran no install
steps because no root wire.sh existed (P1), and that append_jsonl could silently drop events if
MASTER_FILES_DIR was missing (#7).

### Added
- **scripts/lib-command-center.sh** — best-effort, health-gated Command Center reflection.
  `cc_url` / `cc_available` / `cc_move_task <id> <status> <agent_id>`. Moves a Kanban card via
  `PATCH /api/tasks/{id}` (HTTP only — never writes the CC database) with the bearer token sent
  ONLY in the Authorization header (never logged). Fail-soft: empty id -> no-op; invalid column ->
  rc 2; `done` refused (review->done is owned by the CC QC scorer, not the builder) -> rc 3; CC
  unreachable -> silent no-op rc 0; PATCH/transport error -> operator-only stderr WARNING, rc 0.
- **wire.sh (skill root)** — idempotent, fail-soft post-update self-heal that re-runs install
  steps 03->06 (each guarded; always exits 0) so a version-bump wipe-and-recopy re-applies the
  jsonl sinks, core-file blocks, executor-model config, and agent-browser preflight.

### Changed
- **dependency-creation.sh durability (P1)** — new `ghl_request` helper wraps every GHL REST call
  with `--connect-timeout`/`--max-time`, exponential-backoff retry on transport errors / HTTP 429 /
  HTTP 5xx, and HTTP-status capture via `curl -w` (stops immediately on a non-retryable 4xx). All
  three creators now POST through it and run a **GET-back verification** (retry once after 2s, then
  surface a non-fatal operator WARNING) per dependency-creation-protocol.md. Existing injection
  safety (jq-built bodies), paginated existence checks, ZHC-/ZHC_ prefix enforcement, and the
  jsonl schema are unchanged.
- **lib-master-files.sh append_jsonl (#7)** — `mkdir -p` the resolved sink dir and guard the
  append; a missing/read-only MASTER_FILES_DIR now surfaces a loud operator WARNING and returns 0
  instead of silently dropping the event or aborting a `set -e` caller mid-create.
- **INSTRUCTIONS.md** — new "Command Center reflection (best-effort, silent when absent)" section
  plus one best-effort transition line each at Steps 1/5/6/7 (brainstorm->planning,
  build_initiated->in_progress, build_completed->review, verification_failed->blocked). Both build
  paths and the jsonl schema are explicitly unchanged.

### Meta
- `skill-version.txt` bumped 1.5.1 -> 1.5.2.
- SKILL.md / INSTALL.md file inventories updated for the two new scripts.
- Executor model unchanged: it remains MiniMax M3 (Ollama Cloud primary / OpenRouter fallback),
  the correct stack for browser-control / tool-call execution. The model fallback ladder stays
  Ollama Cloud -> OpenRouter; no other model provider is recommended, defaulted, or introduced
  anywhere in this skill.

## [1.5.0] - 2026-06-11 — CAF-first (Option 1 primary), GHL_AI_LAYERS cross-reference, human=final-verifier explicit

### Why
Skill 44 engine v2.1.0 (`beb43e35`) is verified in main. CAF direct-build is now the
reliable Option 1 primary path. Step 5 previously described Option 1 and Option 2 but
blurred the routing decision. The human-is-final-verifier rule and the in-builder
Test-button caveat were absent.

### Changes
- INSTRUCTIONS.md Step 5 rewritten as "Option 1 (CAF direct — PRIMARY) / Option 2
  (manual paste — FALLBACK)" with explicit decision criteria (Firebase token present/absent).
  CAF engine v2.1.0 fixes called out (`link_steps()` pre-save + non-zero exit on reject).
  Human-is-final-verifier and Test-button-sends-empty-fields caveat added.
- Cross-reference block added to Step 5 pointing to
  `38-conversational-ai-system/references/GHL_AI_LAYERS.md` as the authoritative 3-layer
  architecture doc (Layer 0 / Layer 1 / Layer 2).

## [1.4.0] - 2026-06-10 — Skill 44 era: paste-step becomes fallback, dependency-first hard contract, 12-point checklist path-agnostic

### Why
Skill 44 ships an internal-API build path. Without these edits, skill 41's INSTRUCTIONS.md implied the paste step was always required and did not communicate the dependency-first contract to skill 44.

### Changes
- INSTRUCTIONS.md Step 5 gains a skill-44-era lead paragraph: when skill 44 is installed AND Firebase token is healthy, skill 44 builds directly; manual paste is the FALLBACK.
- INSTRUCTIONS.md Step 2 dependency-first contract documented as a HARD INPUT CONTRACT on skill 44: skill 44 will REFUSE to build if dependencies do not exist; GET-back verification + ZHC- standing approval bind skill 44's writes identically.
- INSTRUCTIONS.md Step 6 12-point checklist annotated as path-agnostic: skill 44 runs the same checklist after an internal-API build.
- Non-fabrication floor + GET-back + ZHC standing approval each gain a one-line cross-reference noting the rule extends to skill 44.

## [1.3.0] - 2026-06-03 - Executor stack + live L1-L5 browser-execution harness + version-marker reconciliation

### Added
- **Gap #4 -- MiniMax executor preflight** -- `scripts/05-configure-executor-model.sh`: detects
  Ollama Cloud and/or OpenRouter providers in `openclaw.json`, discovers the newest MiniMax M3
  model live (with fallback), and writes `agents.defaults.subagents.executorModel`
  (Ollama `ollama/minimax-m3:cloud` primary @ 512K ctx / OpenRouter `openrouter/minimax/minimax-m3`
  fallback @ 1M ctx). Removes stale `minimax-m2*` / `minimax-2.*` entries, sets `allowAgents:["*"]`,
  is platform-aware (Mac `$HOME/.openclaw` / VPS `/data/.openclaw` + `chown node:node`), idempotent,
  and validates with `openclaw config validate` (no silent corruption). `--dry-run` supported.
- **Gap #5 -- Agent Browser preflight** -- `scripts/06-verify-agent-browser.sh` +
  `protocols/agent-browser-preflight-protocol.md`: six hard-gate steps (Node>=18, npm, conditional
  platform-aware install, real headless Chrome CDP probe asserting `1+1==2`, encrypted auth-vault
  check, result record `skill-41-agent-browser-preflight.json`). Never fails silently -- every
  failure prints a loud banner + human-escalation directive. Exit 0 pass / 1 fail / 2 unsupported OS.
- **Gap #6 -- Live L1-L5 browser-execution harness** -- executable proof that build/browser
  execution works end-to-end, not docs-only. `scripts/12-run-browser-harness.sh` runs five levels
  (L1 auth/session fail-closed, L2 build-execution of the shipped `dependency-creation.sh`,
  L3 seeded-defect Big-Brother core, L4 safety/allowlist/headless-silent/PII-free logging,
  L5 forced-failure -> escalation), tallies results, computes the publish decision, and emits the
  f52 `qc_result` event (`--no-emit` in CI). Ships `scripts/test/lib-harness.sh`, the five `L*.sh`
  levels, seeded-defect fixtures (clean control + D1-D7 + INDEX), the L0 static gate
  `scripts/qc-browser-harness.sh` (auto-run by `11-run-qc-checklist.sh`'s `qc-*.sh` glob -> L0 goes
  6/6 -> 7/7), and negative self-tests for both the runner and the static gate. Safe: loopback mock
  GHL server only, no real credentials, no live external calls.
- **Gap #3 -- f52 `qc_result` event** -- `references/f52-data-contract.md`: added the `qc_result`
  event schema (counts + publish decision), PII-compliant (counts + boolean only).

### Changed
- **Gap #2 -- version-marker reconciliation** -- `CORE_UPDATES.md`: title + MEMORY.md / TOOLS.md
  block markers rolled `v1.2.1` -> `v1.3.0`.
- `SKILL.md`, `INSTALL.md`: install sequence extended 00--04 -> 00--06; new files added to the
  Files-in-This-Folder table and install order.
- `.github/workflows/qc-static.yml`: added a Skill 41 CI block (L0 checklist + browser-harness
  static gate & negative test + dynamic L1-L5 runner & negative test).

### Meta
- `skill-version.txt` bumped to `1.3.0`.
- Gap #1 (v1.2.2 injection hardening) confirmed present in main and preserved unchanged.

## [1.2.2] - 2026-06-01 - Hardening: injection safety, macOS compat, pagination, idempotency, prefix enforcement

### Fixed
- **Fix 1 (HIGH) Shell/JSON injection** -- `dependency-creation.sh`: all three `curl -d` bodies
  (tag, field, value) are now built with `jq -nc --arg` instead of direct shell interpolation.
  `lib-master-files.sh` `append_jsonl`: JSONL line is now assembled by `jq` from discrete
  `--arg` fields; callers pass a jq object expression + named `--arg` pairs, never a raw
  concatenated string.
- **Fix 2 (HIGH) `date +%s%N` macOS breakage** -- `lib-master-files.sh` `append_jsonl`:
  `session_ref` fallback now branches on `uname -s`; Darwin path uses
  `python3 -c 'import time;print(int(time.time()*1000)%1000000)'` with a `$RANDOM$RANDOM`
  fallback; Linux keeps `date +%s%N | tail -c 6`.
- **Fix 3 (HIGH) Pagination blind spot** -- `dependency-creation.sh`: all three existence-check
  GETs now loop incrementing `?page=N` until a page returns fewer than `limit` results before
  concluding the object does not exist. A single 100-item page no longer hides objects beyond it.
- **Fix 4 (MED) Stale idempotency marker** -- `scripts/04-update-core-files.sh`: MEMORY.md and
  TOOLS.md block markers are now built from `skill-version.txt` at runtime. On re-run with an
  older marker in the file, the stale block is removed and the current-version block is appended;
  if the current-version marker is already present the script skips (idempotent).
- **Fix 5 (MED) ZHC prefix not enforced at runtime** -- `dependency-creation.sh`: `create_tag`
  now rejects (exit 1) any name not starting with `ZHC-`; `create_field` rejects any name not
  starting with `ZHC_`. The logged `zhc_prefixed` field is now computed dynamically from the
  actual name instead of being hardcoded `true`. Custom values carry no prefix requirement and
  keep `zhc_prefixed:false` unchanged.

### Meta
- `skill-version.txt` bumped to `1.2.2`.
- `SKILL.md`: corrected "(00--05)" → "(00--04)" and version table cell `1.2.0` → `1.2.2`.

## [1.2.1] - 2026-06-01 - GHL accuracy pass (web-confirmed)

### Fixed
- If/Else reference: Select/Dropdown fields compared via Dynamic Values must use the stored option ID,
  not the display name (confirmed against the GHL If/Else help article).
- If/Else reference: noted Scenario Recipes ship about 10 prebuilt recipe types, and added the
  time-comparison operators (current day of week, day of month, month, year, hour).
- Trigger-filters protocol: corrected the removed-tag guidance to use the Contact Tag trigger with the
  Removed filter (the Contact Tag trigger fires on both add and remove), and added GHL's own
  no-filters warning as confirmation that an unfiltered trigger fires for everyone.

## [1.2.0] - 2026-05-31 - Trigger/action use cases, deep If/Else, trigger filters

### Added
- Every trigger and every action in the catalogs now carries a concise use case (Use when) so the
  agent knows what each one is for and when to reach for it. Triggers also list their own filters.
- references/ghl-conditions-reference.md rewritten as a deep If/Else treatment: Build My Own vs Scenario
  Recipe, Add Segment, AND/OR grouping, Add Branch, the auto-created None fallback branch, dynamic
  custom values and supported field types, the one-appointment-filter-per-condition rule, naming
  branches as questions, and concrete filtering use cases.
- protocols/trigger-filters-protocol.md: how trigger filters work and how to set them correctly per
  trigger type, Any of / None of tag operators, multiple-filter AND behavior, and re-fire guards. The
  build protocol and prompt template now require filters to be stated explicitly.
- references/platform-differences.md: Mac mini vs VPS Docker (paths handled by uname, the headless TTY
  consideration for 01-locate, and /data persistence).
- ADD-TO-REPO.md handoff file for the Cowork agent.
- qc-catalog-usecases.sh gate plus its negative test, enforcing the use cases and the If/Else and
  trigger-filter depth.

## [v2.0.0] - 2026-09-03 - v23 major generation bump: no behavior change, version roll only

No functional changes. Version advanced to the next major generation alongside the v23.0.0 repo release.
