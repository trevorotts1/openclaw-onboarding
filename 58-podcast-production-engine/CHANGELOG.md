# Changelog - 58 Podcast Production Engine (58-podcast-production-engine)
## v1.1.8 - 2026-12-28 - Bound the cover model lookup

- If Skill 74 takes more than 60 seconds, the cover step uses its existing fallback.

## v1.1.7 - 2026-12-28 - cover model and cover price read from Skill 74 (no default change)

- `scripts/skill74_bridge.py` (new): stdlib read-only bridge that loads Skill 74's `kie_live_adapter.py` and asks `latest-family` for the newest GPT Image text-to-image model and `cmd_default_price` (KIE's published per-picture reference table, medium quality, 2K tier; a per-picture priced model via `cmd_price`) for its USD price. Adapter absent, offline or failing returns None, so the caller keeps its pin and fallback table. `KIE_LIVE_ADAPTER_PATH` overrides or disables it. CLI: `cover-model`, `cover-price`.
- `scripts/generate_cover.sh`: `KIE_COVER_MODEL` still defaults to the N43 pin `gpt-image-2-6/sunburst-text-to-image`; when the caller sets no `KIE_COVER_MODEL`, the model comes from Skill 74 `latest-family` (the Skill 66 rule), so a KIE promotion needs no edit here. An explicit `KIE_COVER_MODEL` wins; no Skill 74 answer keeps the pin.
- `scripts/podcast-cost-ledger.py`: `--kind image` asks Skill 74 for one cover picture's USD first (`skill74_bridge.image_usd`); config/cost-model.json and the embedded 0.04 table stay the fallback. Commands, JSON keys, ceilings and the fallback constants are unchanged.
- `config/cost-model.json`: schema note names Skill 74 as the image price source; values unchanged. `SKILL.md`: Skill 74 row and Step 10 name the Skill 74 model and price read.
- Tests: new `scripts/tests/test_skill74_source.py` (8 offline tests with a fake Skill 74 adapter, no network, no key); `scripts/tests/test_generate_cover_kie74.sh` gains 5 checks (the Skill 74 model reaches receipt and createTask; explicit `KIE_COVER_MODEL` still wins), 21 passed.

## v1.1.3 - 2026-11-13 - fix(smoke-test): self-test deny-path check no longer depends on a non-empty shipped deny list

- `scripts/podcast-smoke-test.py --self-test`: the check "model_router refuses a denied id (exit 2)" ran `model_router.py deny-check vendor-opus-preview` against the shipped config and expected a refusal. The shipped deny list was emptied when the rule against Anthropic / Claude models was removed (865a16465), so the check failed and `podcast-engine-fail-closed-guard` (T0-23 hermetic self-test) has been red on main since 2026-10-30. The expectation was stale, not the router. The check now writes a fixture models.json that arms `deny_patterns` and proves the router refuses with exit 2 (the refusal path is still tested), and a second check proves the shipped list stays empty (exit 0). No router behaviour change.

## v1.1.2 - 2026-11-09 - G3 lockstep roll for the batch fold (no behaviour change)

- Version bumped so the folded content carries the version G3 requires above main. No functional change.

## v1.0.18 - 2026-10-13 - refactor(models): client-choice model selection, no prescribed models

- Model selection doctrine applied: this skill no longer prescribes any model by name. Runtime model selection resolves as (1) the client's explicit choice for the task, (2) the client's configured default model, (3) a stop with a clear ask-the-client message. Where an old prescription carried a real rationale, it is kept as a recommendation with its reason, as guidance the client can override, never wired as a fallback value.
- `config/models.json` (now v2.0.0): the named tier chains are replaced by the `selection` policy block, `client_defaults` (shipped unset), and a `providers` capability registry (provider lanes, base urls, credential labels only; no model names). The `deny_patterns` refusal list is unchanged and still armed.
- `scripts/model_router.py`: new resolution order (client choice via route context or the PODCAST_MODEL_CHOICE / PODCAST_CONTENT_MODEL / PODCAST_QC_JUDGE_MODEL env labels, then the client's configured defaults, then ClientChoiceRequired, new exit 5). A client-owned config carrying its own per-tier chain is honored as that client's configured default set. The embedded self-test's chain mechanics now run against a synthetic client fixture with example ids.
- `scripts/guard-no-anthropic-runtime.py` JOB 2: routing assertions rewritten for the selection policy (selection block present with the ask-the-client stop, deny list armed and complete, configured entries deny-clean, judge default distinct from the content default). The old named-cascade assertions are removed with the cascade.
- `scripts/tests/test_model_router.py`: the tests that asserted the old named-model doctrine are updated alongside the router (the shipped config resolves nothing and asks the client; a client choice beats the configured default); chain mechanics run against the same synthetic client fixture.
- `config/cost-model.json` (v1.0.1): the schema note now describes a per-model reference price registry keyed by model id, with a note that the operator adds a row for a client-configured model that has none. All price values are unchanged.
- Prose and config notes across SKILL.md, the modes, the modules, presets, questionnaires, the payload schema, and the smoke-endpoint placeholder now state the client-choice pattern instead of the old named cascade.

## v1.0.17 - 2026-10-14 - fix(podcast): intake-bridge ledger checksum ordering

- repo-91 (`scripts/webhook/ledger.py`): `_persist_record` re-stamps `_checksum` as the last write to a ledger record, using `podcast_state.py`'s documented formula (SHA-256 over the canonical JSON of every other field). The webhook layer writes the bridge note, the flow binding, a duplicate redelivery and an operator retry onto the same record that `podcast_state.py` already stamped, so the stored stamp went stale and the next transition was refused with "ledger checksum MISMATCH" and rolled back. The formula is unchanged, a record that carries no checksum yet is written unchanged, and no existing record is rewritten.
- repo-91 (`scripts/tests/test_intake_bridge_checksum.py`): regression test that bridges a `_test` payload through `intake_handler._bridge_and_record`, then closes it with `podcast_state.py fail`, and asserts the close is accepted and the record verifies. A designated test intake keeps its terminal ledger "test" state (the merged test-state rule), so the test asserts the close is accepted at the SQLite layer and the record still verifies, not that the ledger record's own state moves to `failed`. Discrimination control: 3 of 3 fail on the merged tree with the exact live error when the ordering fix is reverted, and 3 of 3 fail on pinned base `37344f5`.
- repo-14: `skill-version.txt` and the SKILL.md frontmatter move to v1.0.17 together, with this entry. One writer owns the Skill 58 version files; the root version file is left to the merge train.

## v1.0.16 - 2026-10-14 - fix(podcast): fourteen QC-passed engine fixes in one batch

Nine QC-passed fix branches merged in one batch, plus the single-writer Skill 58 version bump.

- repo-01 (`scripts/podbean_publish.sh`): the publish script picks the Podbean show by production mode after loading the box secrets, and refuses a draft show in proxy mode.
- repo-02 (`scripts/podcast_step_driver.py`): the step driver emits runnable Step 10, 15, 16 and 17 plus the content commands, carrying mode, show, release date, cover prompt and the default directories.
- repo-03 (`scripts/webhook/mapper.py`): the intake mapper carries `visual_description` through and rejects an unfilled `SET_AT_PROVISIONING` placeholder instead of publishing it.
- repo-04 (`scripts/webhook/intake_handler.py`): the duplicate-guest guard runs for Interview mode only, so a Personal re-run is never blocked by it.
- repo-05 (`scripts/podcast_step_driver.py`, `modes/personal.md`): Personal mode skips the Step 16 link-back, so the episode URL field never fires workflow 04.
- repo-06 (`scripts/caf/enrollment/enroll.py`): enrollment resolves workflows 04 and 06 to the single PUBLISHED workflow carrying that exact name.
- repo-07 (`scripts/ghl_credential_gate.py`): the Step 0 credential gate reads the box secrets files.
- repo-08 (`wire.sh`): `wire.sh` loads `PODCAST_INTAKE_INBOUND_SECRET`, so activation health check B5 can pass.
- repo-09 (`scripts/alert-dedup.py`): founder alerts fall back to the fleet operator escalation chat when the primary destination is not configured.
- repo-10 (`scripts/provision-podcast-client.sh`): the provisioner pushes the snapshot to an explicit client location, keeps a truthful ledger, and installs a working idempotent smoke cron.
- repo-11 (`scripts/activate-podcast-fb-workflows.py`, `scripts/verify-podcast-ghl-workflows.py`): the internal-rail workflow readers match the exact current template names, page past the 200-item cap, and prefer the copy carrying the expected status.
- repo-12 (`PODCAST-SNAPSHOT-BUILD-MANIFEST.md`, `config/podcast-snapshot-registry.json`): SOP-02 carries the per-client 04/06 publish step, and manifest Section J plus the registry state what is actually live.
- n8n-02 (`config/n8n/`): the checked-in n8n exports match the deployed publish rail and standing-check, with two behavior tests pinning them.
- box lane 01 (`scripts/podcast-smoke-test.py`, `scripts/podcast_state.py`, `scripts/webhook/intake_handler.py`): the intake bridge writes its ledger to the right directory, preserves test state, and isolates its own self-test.
- repo-14: `skill-version.txt` and the SKILL.md frontmatter move to v1.0.16 together, with this entry. One writer owns the Skill 58 version files; the root version file is left to the merge train.

## v1.0.14 - 2026-10-06 - feat(kie): one KIE path through the Skill 74 transport

- `scripts/generate_cover.sh` (Step 10) now calls Skill 74's CLI (`kie_live_adapter.py submit`, `wait`, `save`, `--mode active --json`) for the cover job, found as a sibling skill folder. If Skill 74 is not installed the step exits 2 with a clear message; there is no fallback to a second client.
- Policy stays in this script: model `gpt-image-2-5-sunburst-text-to-image`, the cover prompt, the one-shot resolution fallback, the typed exit codes (3 createTask, 4 bounded poll timeout, 5 task failed, 6 download), the image content probe and the ffmpeg finalize chain (square JPEG, 1500 to 3000 pixels, under 512 kilobytes), and the receipt.
- Removed (duplicate KIE client): the own `curl` createTask call and its retry loop, the own recordInfo polling loop with its backoff table, the own result download, and the `KIE_API_BASE` default. The first poll is still never faster than 5 seconds (first value of `KIE_BACKOFF_SCHEDULE`, floor 5); Skill 74 then backs off up to 15 seconds inside the same 600 second budget. `KIE_API_BASE` remains a test hook (localhost mock only).
- Tests: new `scripts/tests/test_generate_cover_kie74.sh` (mock KIE through Skill 74: success and receipt, auth failure not retried, task failure, bounded timeout, download failure, missing Skill 74, no second client in the script).

## v1.0.13 - 2026-10-05 - fix(image consumers): sunburst-first order, unified model ids and credit preflight

- `scripts/podcast-smoke-test.py`: the KIE credit probe now also requires the BODY `code` to be 200 (`body_code_ok` in `config/smoke-endpoints.json`); HTTP 200 alone no longer passes. New `scripts/tests/test_smoke_body_code.py`.
- `config/cost-model.json`: image prices are runtime fallback constants naming the price authority (`kie_live_adapter.py price`), same values as Skill 47. SKILL.md Step 10 names the Skill 66 id.

## [1.0.6] - 2026-09-17 - Step 12 document delivery gains a Notion fallback, so a box without Google Workspace still delivers

Google Drive delivery (v1.0.5) only helps a box that has Skill 14 installed. Nearly every client box already has Notion connected, so document delivery is now a two-tier chain and a box without Google Workspace stops falling through to intent-only.

### The chain
- **Tier 1, Google Drive** through the client's own Skill 14 credentials, unchanged from v1.0.5.
- **Tier 2, Notion** in the client's OWN workspace, tried when Skill 14 is not configured on the box or the Drive call delivered nothing. A permission that fails AFTER a successful upload is partial, not a fallback trigger: the documents are already in the client's Drive.
- **Tier 3, intent only** when neither is configured, with ONE log line naming BOTH prerequisites instead of one line per tier.
- `plan["delivery"]` is now the chain summary (`channel`, `performed`, `status`, `documents`, `errors`, `log`) with each tier's own record under `plan["delivery"].tiers`. No tier can fail the episode or change the exit code, and `render --no-deliver` still forces the intent-only path.

### The Notion tier reuses the repo's convention and invents none
- Token `NOTION_API_TOKEN` (also accepted: `NOTION_API_KEY`, `NOTION_TOKEN`); parent page `NOTION_PODCAST_PARENT`, else `NOTION_PARENT_PAGE_ID`, else `NOTION_WORKSPACE_ROOT_ID`; API version `NOTION_API_VERSION` defaulting to `2022-06-28`. These are the names and the default `37-zhc-closeout/scripts/ensure-notion-parent-page.sh` and `create-notion-closeout.sh` already use.
- **Client ownership is binding**, exactly as Skill 37 enforces it: an EXPLICIT parent page is required because ownership is never inferred from a workspace-wide search, and the agency token (`ZHC_AGENCY_NOTION_TOKEN`) and agency parent (`ZHC_AGENCY_NOTION_PARENT_PAGE_ID`) are both refused. Page discovery uses the direct block-children listing, which is authoritative for direct children, so a search can never match a foreign page.
- One `Podcast Episodes` page under the client's parent, created once, then one page per episode beneath it keyed by the episode title. **Idempotent:** re-running Step 12 for the same episode clears that page's children and rewrites them; it never creates a second page.
- Blocks come from the same manifest the HTML renderer uses, through the new `render_package_markdown` and `markdown_to_notion_blocks` (headings, paragraphs, bulleted items, inline links), appended in chunks of 100, the API's children-per-request limit. Rich text is split into runs at 1900 characters so a long paragraph is carried whole rather than truncated.
- Each page opens with an episode properties block carrying title, date, style, mode, runtime, spoken words and guest. A page parented by a page cannot carry arbitrary Notion properties, so these are page BLOCKS, which is what the API allows.
- **No file upload.** The Notion API cannot upload a file, so the published audio URL from Step 15 is carried as a LINK. The rendered HTML and text files on disk remain the durable base.
- The page id and url land in `delivery.tiers.notion.documents.episode_page` and `plan["links"].episode_page`, the same way the Drive ids are recorded. When the plan's primary destination was already Notion, its `notion.create_page` intents are stamped `performed: true, channel: notion` with that page id and url.

### Verification
- New `scripts/tests/test_render_documents_notion_fallback.py`, 28 stdlib tests, fully offline with the Notion HTTP layer injected: neither tier configured gives intent-only plus one combined line; Drive absent with Notion present creates the episode page with its properties and blocks and records the url; Drive present means the Notion transport is never even constructed; a Notion API error leaves the exit code at 0 with the error recorded and the local deliverables intact. Also covers idempotent re-runs, the 100-block chunking, the markdown converter, and the client-ownership refusals.
- `scripts/tests/test_render_documents_drive_delivery.py` updated to read each tier's record from the chain; 29 tests, all passing.
- Skill 58 suite: 458 passing before, 487 after, no regressions.
- `render_documents.py detect` now prints a `tier 1 drive delivery:` line and a `tier 2 notion delivery:` line. New `58-podcast-production-engine/INSTALL.md` documents both tiers; `modules/documents.md`, `SKILL.md` Step 12, SOP-PODCAST-02 section 2.10 and the repo README all carry the two-tier chain.

## [1.0.5] - 2026-09-17 - Step 12 performs the Google Drive delivery it has only ever described (ISSUE-15)

### Drive delivery was an intent nothing executed
- `scripts/render_documents.py` Step 12 emitted `drive.upload_convert` and `drive.set_permission` as ACTION INTENTS carrying a `cli_hint` of "gws drive files upload (LIVE-VERIFY ...)", and read no Drive configuration at all. Nothing anywhere performed the upload, so a client box with Skill 14 fully installed still finished an episode with its documents sitting on local disk and Drive delivery logged as not provisioned. Step 16 LINK BACK then had no Episode Package link or Speech Script link to write into GHL.
- Step 12 now RESOLVES the client's own Skill 14 credentials and, when they are present, PERFORMS the plan: it uploads each rendered document to Drive converted to a Google Doc, applies the anyone-with-the-link-can-edit permission the intent describes, stamps every executed intent `performed: true` with its `file_id` and `link`, and records both links under `plan["links"].package_doc` and `plan["links"].speech_doc` plus `plan["delivery"].documents`, which is what Steps 16 and 17 read. The intents themselves are kept, not replaced.

### Credential resolution follows Skill 14 and invents no names
- Service-account key: `GOOGLE_APPLICATION_CREDENTIALS`, else `GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE` (Skill 14 INSTALL.md Section 3 Option B), else Skill 14's documented default location `~/clawd/secrets/gcp-service-account.json`. Impersonated Workspace user: `GCP_IMPERSONATE_USER`, else `GWS_ACCOUNT`. Both halves are required. The one new name is the optional destination folder `PODCAST_DRIVE_ROOT_FOLDER_ID`; unset, the documents land in the impersonated user's own Drive root. Every value stays per box, so a client box uses only its own client's Workspace.
- Only the full Drive scope is requested. Domain-wide delegation rejects drive.file and drive.readonly for this grant with `unauthorized_client`.
- An anyone-with-link grant inherited from a parent folder cannot be re-applied at the file level; Drive answers 403 `cannotModifyInheritedPermission` and the document already carries the access, so that answer is recorded as inherited rather than treated as a failure.

### The gws binary is never invoked
- Delivery speaks the Drive REST API directly with the client's service account. It does not shell out to `gws`, not even to test for credentials. A bare `gws` call in a headless shell cannot unlock its keyring and gws's own failure mode then rewrites `~/.config/gws/credentials.enc` to `credential_source: "none"`, wiping every account on the box. Step 12 runs headless by definition. `scripts/tests/test_render_documents_drive_delivery.py` parses the module's syntax tree and fails if any call would execute a binary named gws, or if the bare string reaches anything but `shutil.which`.

### Fail soft, always
- No credentials: the plan stays intent-only and exactly one line is logged, `drive delivery skipped: Skill 14 Google Workspace credentials not configured on this box (see 14-google-workspace-integration/INSTALL.md)`.
- A Drive API error, an unreachable endpoint, or a missing signing tool: the failure is recorded on the plan under `delivery.errors` and each failed intent's `error`, and the episode carries on. Uploads that did succeed keep their recorded ids.
- Neither path changes the exit code. `render --no-deliver` forces the intent-only path. Credentials are reported by label and SET or NOT SET only; the key contents, the private key, the minted token and the impersonated address never reach the plan file, stdout or stderr.
- Step 12 still writes NO engine state. `podcast_state.py` remains the sole writer; the documents plan file on disk is Step 12's own record of what it delivered.

### Verification
- New `scripts/tests/test_render_documents_drive_delivery.py`, 28 stdlib tests, fully offline with the Drive transport injected: credentials absent gives intents only plus exactly one skip line; credentials present gives both documents uploaded and converted, both shared writer/anyone, intents stamped with ids, and links recorded; a Drive error leaves the exit code at 0 with the error recorded and the local deliverables intact. Also covers the root-folder env, `--no-deliver`, inherited permissions, and that no secret reaches the plan or the logs.
- Skill 58 suite: 430 passing before, 458 after, no regressions.
- `render_documents.py detect` gained a `drive delivery:` readiness line. `modules/documents.md`, `SKILL.md` Step 12 and SOP-PODCAST-02 section 2.10 document the Skill 14 prerequisite and the folder env.
## [1.0.4] - 2026-09-17 - re-pin the webhook layer's schema verification to the installed OpenClaw 2026.9.4

The three files in `scripts/webhook/` that carry a LIVE-VERIFIED stamp still named OpenClaw 2026.6.11 while the fleet runs 2026.9.4. A stale stamp on a schema-drift note is worse than no stamp: it tells the next reader the contract was checked against a version that is no longer on any box. Re-verified against the installed package and re-pinned:

- `flow_client.py`: `createFlowRequestSchema` is unchanged at 2026.9.4, still a `strictObject` of `{action, controllerId?, goal(req), status?, notifyPolicy?, currentStep?, stateJson?, waitJson?}`. Its handler still only calls `taskFlow.tryCreateManaged`, and that function is a pure store insert. The route CREATES a queued flow and dispatches NOTHING; the string `autoAdvance` appears nowhere in the installed package. That is recorded in the header now, because it is the reason the gateway hook mapping exists at all.
- `route-template.json5` and `README.md`: route config schema unchanged, stamps moved to 2026.9.4.

Also hardened the template-syntax note in `register-podcast-hook.sh`. The claim that `{{payload}}` embeds the whole body is wrong and the failure it causes is silent, so the note now records the EXECUTED proof rather than a reading: importing the installed `dist/hooks-*.mjs` and calling its exported `applyHookMappings` with a flat survey body returns `BODY=` for `{{payload}}` and the full JSON object for `{{.}}`. `resolveTemplateExpr` does not special-case the bare word `payload`, so it falls through to `getByPath(ctx.payload, "payload")` and looks for a key literally named `payload` inside the body. Anyone "correcting" `{{.}}` to the more natural-looking `{{payload}}` ships a hook that wakes the agent with an empty payload block.

No behavior change: the shipped mapping already used `{{.}}`.

## [1.0.3] - 2026-09-17 - activation train: the engine now turns itself on, and the GHL contract points at a surface that answers

Four defects that together meant a fully provisioned box could accept an intake and never produce an episode.

### Activation never ran on any client box (ISSUE-01)
- `provision-podcast-client.sh` verified each activation helper by re-running it as `$helper --check <the same install args>`. Neither shipped helper has ever accepted `--check`; both reject an unknown flag with exit 2. Every provision therefore died at `activation:department` with exit 22 AFTER the department install had already succeeded, so the fleet guarantee (provision implies processor active) was never actually met.
- `activation_step` now takes install arguments and verify arguments separately, split by a `--` separator, and refuses to report a piece ACTIVE when no verify surface was declared. The department step runs `--client-slug <slug> --prime-session` and is verified with `install-podcast-department.sh --verify --client-slug <slug>`; the hook step is verified with the new `register-podcast-hook.sh --verify --client-slug <slug>`.
- `PODCAST_CLIENT_SLUG` is exported once at provision so the helpers' documented env fallback is real.
- New `scripts/tests/test_activation_step_contract.sh` drives the real `activation_step` against fake helpers that reject `--check` exactly as the shipped ones do. It fails 8 assertions against the pre-fix code.

### Nothing on a client box ever ACTIVATED the engine (ISSUE-01)
- `install.sh` only copied the activation files; `update-skills.sh` had no podcast branch at all, and its per-skill wiring loop runs `wire.sh` / `install.sh` / `scripts/install.sh` / `setup-*.sh`, none of which this skill shipped. New `wire.sh` is that entry point: it resolves the client slug (env, else the slug already recorded in the box's registered intake route, else `PODCAST_INTAKE_ROUTE_ID`) and the intake secret, runs the department installer, the hook registrar and `guard-activation-health.py`, refuses to run as root, and never restarts the gateway. With no podcast client on the box it prints a loud WARN naming SOP-PODCAST-07 and exits 0. `install.sh` gained a matching guarded call.

### The queued flow had no trigger, and the shipped GHL contract could not reach one (ISSUE-02, ISSUE-03)
- `register-podcast-hook.sh` now also writes a GATEWAY HOOK MAPPING: `hooks.mappings[]` id `podcast-intake-<slug>`, `match.path` `podcast-intake-<slug>`, `action: agent`, `agentId` the podcast agent, `sessionKey podcast:intake:<slug>`, `sessionMode: persistent`, `wakeMode: now`, `deliver: false`, `allowUnsafeExternalContent: false`, plus a deterministic `messageTemplate` that runs the intake handler in `trigger-flow` mode and then the step driver. That mapping is what converts an inbound survey POST into a podcast agent turn; the plugin route never did, because it accepts only the `{"action":"create_flow"}` envelope.
- The whole request body reaches the template as `{{.}}`, verified against the installed platform's resolver. `{{payload}}` renders empty; there is no whole-body alias.
- The registrar enables the hooks ingress, and when the box has no `hooks.token` it points it at the SAME env label as the route SecretRef (`${PODCAST_INTAKE_HOOK_SECRET}`), so onboarding manages one secret for both surfaces. An existing token owned by another integration is never overwritten. It adds the `hook:` session-key prefix when `hooks.defaultSessionKey` is unset, which the installed gateway requires or it refuses to start. The mapping is prepended so a pre-existing catch-all mapping cannot shadow it, and it fails closed when `hooks.enabled` is explicitly false or the secret label is unset.
- The GHL snapshot contract now matches: custom value 4 is `https://SET-AT-PROVISIONING/hooks/podcast-intake-<client-slug>` and custom value 5 travels as the `Authorization: Bearer` HEADER. The gateway reads the token from `Authorization: Bearer` or `x-openclaw-token` and nowhere else, so the old "header if supported, else payload field" fallback does not work for this endpoint and is documented as such. SOP-PODCAST-02 sections 2.2 and 2.8, `webhook-design.md` sections 1, 7 and 8, `scripts/webhook/README.md`, `route-template.json5` and the SKILL.md trigger contradiction were all corrected to the same contract.
- New assertions in `scripts/tests/test_register_podcast_hook.sh` cover the mapping fields, the template, the token custody rules, `--verify`, and symmetric removal.

### Dead scheduler slice pruned (ISSUE-03)
- Deleted `SCHEDULER.md`, `scripts/podcast_scheduler_runner.sh`, `scripts/install-podcast-scheduler.sh`, `config/launchd/com.openclaw.podcast-scheduler.plist.template`, the repo `config/cron.d/podcast-scheduler` entry and `tests/unit/podcast-scheduler.test.sh`. They polled for a `podcast_controller.py` that exists nowhere in this engine.
- `guard-cron-inventory.py` no longer RECOGNIZES a `podcast-scheduler` cron as a lawful box tick. It contradicted `guard-activation-health.py`, which has always failed a cron naming either dead daemon. A cron naming `podcast-scheduler` or `podcast-controller` is now reported as `AF-PPE-POLLER` and counts against the per-client census.
- `revoke-podcast-client.sh` no longer calls a scheduler installer that does not ship; step 9d scans for dead-daemon cron residue instead.

### Podcast SOPs reach the Command Center library (ISSUE-12)
- `32-command-center-setup/scripts/ingest-sop-library.py --craft-clusters` ingests `universal-sops/<cluster>/SOP-*.md` into the SOP library, mapping `podcast-craft` to department `podcast`. Idempotent by slug, no download, no embedding call, no cost. Carried by `update-skills.sh` step U6c1b, which runs unconditionally, so an already-populated box gets the rows too. `ingest-sop-library.sh` is deliberately NOT touched: its already-populated skip gate is contractually a no-write path and `tests/unit/sop-library-update-path-ingest.test.sh` asserts the database is left byte-identical there.

### Also
- `scripts/provision-podcast-client.sh` gained the bash 3.2 re-exec guard.

## [1.0.0] - 2026-09-03 - v23 major generation bump: no behavior change, version roll only

No functional changes. Version advanced to the next major generation alongside the v23.0.0 repo release.
