## [v7.2.17] - 2026-12-29 - the version checks read the shipped versions, no number typed in

- `tests/test_official_docs_port.py`: the typed-in `SKILL_VERSIONS` table went stale on every version bump (last: 7.2.15 against the shipped 7.2.16). The checks now read `skill-version.txt` and require the `SKILL.md` front matter and the newest `CHANGELOG.md` entry of Skills 07, 74, 66 and 68 to state the same version, and refuse a version older than one already in the changelog. New `test_planted_disagreements_trip`: each file changed on its own, a missing newest entry, and all three rolled back are each caught. Test-only change; no setup step changes.
- The missing v7.2.16 entry below is added; the new check found it.

## [v7.2.16] - 2026-12-27 - retired KIE video models out of the setup texts

- `INSTRUCTIONS.md`, `EXAMPLES.md`, `INSTALL.md`, `CORE_UPDATES.md`, `wire.sh`, `SKILL.md` and `kie-setup-full.md`: Runway, Veo 3.1 Fast and Quality, and the ByteDance video models KIE no longer sells are removed; the Veo example uses `veo3_lite` and its own request shape.

## [v7.2.15] - 2026-12-26 - docs-port test pins follow the shipped K7 versions (test pin only, no behaviour change)

- `tests/test_official_docs_port.py`: `SKILL_VERSIONS` now pins 07 7.2.15, 74 1.1.34 and 66 2.2.21 (was 7.2.14 / 1.1.33 / 2.2.20). Test-only change; G3 patch bump for touching a file inside this skill directory.

## [v7.2.14] - 2026-12-25 - one paid route explained, catalog facts pointer, rate wording

- `SKILL.md`: new "One paid route" bullet: Skill 74 `catalog` and `schema` give the vendor facts (ids, capabilities, endpoints, limits, price units, availability), `validate` and `prompt-budget` check the request, `quote` / `price` and `preflight` price it at price x 1.30, then `submit --mode active`, `wait`, `save`; KIE's own CLI and six-tool MCP (kie.ai/cli, 2026-12-25) are documented but not installed, and Skill 74 stays the one governed paid path.
- `SKILL.md`: createTask/recordInfo lines point at Skill 74 `catalog` for the live endpoint facts (HTTP 200 warning kept); Suno / Music line names the current `ai-music-api/*` createTask envelope and the retired legacy route; status-query rate corrected to "10 per second per taskId" to match `references/kie-common-rules.md` rule 3.
- `references/kie-official-agent-docs-digest.md`: 2026-12-25 update recording KIE's first-party CLI/MCP and why policy is unchanged (neither installed; rule 14 stands).
- `INSTRUCTIONS.md`: endpoint table marked as a worked example; live paths read from Skill 74 `catalog`; file-stream upload row named via the catalog pointer (the three upload routes live in Skill 74).
- `tests/test_official_docs_port.py`: `SKILL_VERSIONS` pins refreshed to the shipped versions (07 7.2.14, 74 1.1.33, 66 2.2.20, 68 2.3.13).
- Old price tables in `kie-setup-full.md` and the historical figures in `INSTRUCTIONS.md`/`EXAMPLES.md` are left in place: `kie-setup-full.md` still has named users (core reference pointer in `CORE_UPDATES.md`, `INSTALL.md`, `wire.sh`, and the Presentations decision record) and already carries the historical-snapshot notice pointing at Skill 74 `price`.

## [v7.2.12] - 2026-11-10 - repack kie-setup.skill from current source (no behaviour change)

- `kie-setup.skill` rebuilt so its SKILL.md and kie-setup-full.md members equal the files in this folder. G3 patch bump for the repack.

## [v7.2.11] - 2026-11-10 - official-docs port test pins 07 7.2.11 and 66 2.2.16 (test pin only, no behaviour change; INST-001 #21)

- `tests/test_official_docs_port.py` `SKILL_VERSIONS` now reads 07 7.2.11 and 66 2.2.16 (was 7.2.10 and 2.2.15) after the INST-001 #21 Skill 66 doc bump. Touching a file inside this skill directory requires the G3 patch bump, so 07 rolls with it; the G3 lockstep, nothing else in Skill 07 changed.

## [v7.2.10] - 2026-11-10 - official-docs port test pins the shipped versions (test pin only, no behaviour change)

- `tests/test_official_docs_port.py` `SKILL_VERSIONS` now reads the versions this merge train ships: 07 7.2.10, 74 1.1.17, 66 2.2.15, 68 2.3.8 (was 74 1.1.14, 66 2.2.11, 68 2.3.7, so two version tests failed on main). G3 patch bump for that test-only change (merge-train integration, GAP-RES3).

## [v7.2.9] - 2026-11-09 - official-docs port test reads Skill 66 at v2.2.11 (test-pin only, no behaviour change)

- `tests/test_official_docs_port.py` `SKILL_VERSIONS` still pinned 66 at 2.2.9 after Skill 66 moved to 2.2.11 (merge #2985 landed one second after the FAST-001 pin fix #2976), so `test_skill_version_files` and `test_skill_md_frontmatter` failed on main. It now reads 07 7.2.9 / 74 1.1.14 / 66 2.2.11 / 68 2.3.7, the versions main ships. Test-only change; the skill-version bump is the G3 lockstep for touching a file inside this skill directory.

## [v7.2.8] - 2026-11-09 - official-docs port test reads the shipped versions (no behaviour change)

- `tests/test_official_docs_port.py` `SKILL_VERSIONS` pinned 07 7.2.4 / 74 1.1.12 / 66 2.2.6 / 68 2.3.6, so two version tests failed on main. It now reads 07 7.2.8 / 74 1.1.14 / 66 2.2.9 / 68 2.3.7, the versions main ships. Test-only change.

## [v7.2.7] - 2026-11-09 - GPT Image 2.6 named as the Presentations pin (2.5 claim corrected)

- `SKILL.md` line 90 named GPT-Image-2.5 as the Presentations-pinned model; Presentations pins `gpt-image-2-6/sunburst-*`, so the sentence now names GPT-Image-2.6. Text only, no behaviour change.

## [v7.2.6] - 2026-11-09 - G3 lockstep roll for the batch fold (no behaviour change)

- Version bumped so the folded content carries the version G3 requires above main. No functional change.

## [v7.2.5] - 2026-11-08 - batch merge: W26 fold content landed; version stamped above main for G3

Version stamped above `main` (v7.2.4) so G3 sees the bump for the folded content in the same batch. No change beyond the folded content itself.

# Changelog - kie-setup

All notable changes to this skill wrapper are documented here.

---

## [v7.2.4] - 2026-11-08 - pin moves with Skill 74 v1.1.11

- `tests/test_official_docs_port.py`: `SKILL_VERSIONS["74-kie-live-adapter"]` follows Skill 74's durable-data-root patch from 1.1.9 to 1.1.11. The pin was already stale at 1.1.9 against the shipped 1.1.10, so this removes a pre-existing red gate rather than adding one. The skill's own pin moves to 7.2.4 with this version roll. No setup step changes.

---

## [v7.2.3] - 2026-10-20 - pin moves with Skill 74 v1.1.9

- `tests/test_official_docs_port.py`: `SKILL_VERSIONS["74-kie-live-adapter"]` follows Skill 74's music-stage patch from 1.1.8 to 1.1.9 (sync createTask answers dispatchable; URL-less save persists the payload). The skill's own pin moves to 7.2.3 with this version roll. No setup step changes.

---

## [v7.2.2] - 2026-10-14 - Presentations callback doctrine settled: decks poll, Skill 46 scoped to the Skill 74 route

- `SKILL.md`: the Critical Things to Know bullet no longer orders decks onto Skill 46 callbacks. Presentations deck runs poll `recordInfo` through the department's canonical engine and never dispatch through Skill 74. Item 4 (callback vs polling policy), the Skill 74 paragraph, and the Skill 46 Companion section carry the same scoping.
- `references/kie-common-rules.md` rule 4: the callback sentence now names the route it governs (production batches dispatched through the Skill 74 production route); the department-ladder sentence names the Presentations decision of 2026-10-14 (poll, never `callBackUrl`, never the Skill 46 relay).
- Decision record: `DECISION-2026-10-14-KIE-COMPLETION-POLLING.md` in the Presentations department home (FIX-PLAN Item 33d); department doctrine conformed in SOP-IMG-01 section 1B. Skill 46's own files are unchanged: the conflict's presentations-facing order lived in this skill's texts, not in Skill 46's doctrine.
- `kie-setup.skill` rebuilt from the fixed files.
- Version roll to v7.2.2 (`SKILL.md`, `skill-version.txt`).

---

## [v7.2.1] - 2026-10-10 - settings.json rule 14 sharpened (env.KIE_API_KEY exception), 24-hour retention text, policy fixtures a-g

- `references/kie-common-rules.md` rule 14 rewritten: no `ANTHROPIC_*` key (`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`) and no KIE base URL (`ANTHROPIC_BASE_URL=https://api.kie.ai/anthropic`) may be written into `settings.json`; the one settings.json write the rule allows is `env.KIE_API_KEY`, the variable name KIE's own docs prescribe (docs.kie.ai/ai-agent/overview, 2026-10-09).
- `references/kie-official-agent-docs-digest.md`: the matching never-line carries the same `env.KIE_API_KEY` exception.
- Retention wording: `EXAMPLES.md` and `kie-setup-full.md` now say uploaded files are deleted after 24 hours; the stale longer-window claim is gone.
- `tests/test_official_docs_port.py`: new `TestSettingsJsonKeyPolicy` with negative fixtures a-g (old phrase trips, ANTHROPIC settings allowance trips, clean text passes, digest fingerprints still equal the vendor archiveDigests, PREREQS parses and names `env.KIE_API_KEY`, a capitalized-only plant trips, the documents' own backticked bullet style trips); the clean-tree retention scan is widened to every text file in the skill.
- `kie-setup.skill` rebuilt from the fixed files.
- Version roll to v7.2.1 (`SKILL.md`, `skill-version.txt`).

---

## [v7.2.0] - 2026-10-09 - feat: KIE official agent docs absorbed; rule 14; retention fix; report-only QC

- New `references/kie-official-agent-docs-digest.md`: names every source URL (the nine docs.kie.ai/ai-agent pages), the fetch date 2026-10-09, and both vendor archive sha256 fingerprints (kie-models f6247b73..., kie-chat-agents f1cbf185...); carries the absorbed rules table, the plain-English troubleshooting table, the never-on-client-machines list, and a recognition-only reference for how coding agents connect to KIE.
- `references/kie-common-rules.md`: new rule 14 (never install the vendor skills; never offer KIE as a chat provider for a coding agent; report, do not remove). Rule 8 gains the kie.ai/logs line. Rule 6 gains the 402 top-up line (kie.ai/pricing). The Sources line names the nine ai-agent addresses.
- `INSTRUCTIONS.md`: the stale "deleted after 3 days" upload line corrected to 24 hours (official kie-models text). ERROR CODES gains the kie.ai/logs line.
- `CORE_UPDATES.md` TOOLS block and `wire.sh` TOOLS_BODY: one never-line each (skill 74 is the only paid door; never install vendor skills; never point a coding agent at api.kie.ai/anthropic) plus the kie.ai/logs and 402 lines. **Existing boxes must re-run `bash wire.sh`** (idempotent, replace-in-place) to pick up the new TOOLS block.
- `qc-kie-setup.sh`: two report-only box findings added (vendor skill folders under the four skills roots; settings.json env with ANTHROPIC_BASE_URL containing api.kie.ai). They print and never mutate; positive controls live in the unit tests. Also checks the digest file is present.
- Version roll to v7.2.0 (`SKILL.md`, `skill-version.txt`).

---

## [v7.1.1] - 2026-10-06 - QC reads every credential store

- `qc-kie-setup.sh` finds KIE_API_KEY in secrets/.env, .env and openclaw.json env.vars (lib-shared `oc_fill_from_env_stores`).

## [v7.1.0] - 2026-10-06 - feat: Skill 74 dependency, adapter health in QC, common rules pointers

- `PREREQS.json` (Rule 16 shape): new `skill-74-kie-live-adapter` entry, severity optional (Skill 74 itself requires Skill 07, so a required entry here would be circular; 66, 67 and 68 fall back to static tables when it is absent).
- `qc-kie-setup.sh`: checks the adapter is present and that `health --json` runs and names `74-kie-live-adapter`, hermetically (placeholder key, dead localhost port, nothing leaves the machine); checks `references/kie-common-rules.md` exists; `KIE_QC_OFFLINE=1` skips the live credit probe.
- `SKILL.md`, `INSTRUCTIONS.md`, `QC.md` point to `references/kie-common-rules.md` as the single source of truth and describe the 66/67/68 flow (validate, preflight, submit via Skill 74, then QC).
- `references/kie-common-rules.md`: removed the "lands in a follow-up change" notes (Skill 74 v1.1 is in this branch's base).
- Merged PR #1497 (common rules); its v7.0.5 entry is kept below under a distinct heading. Version roll to v7.1.0.

---

## [v7.0.7] - 2026-10-05 - fix: price figures marked as historical snapshots; kie-setup-full.md sweep

### Fixed
- Swept `kie-setup-full.md` (all 6,447 lines read in chunks) for: a dashed Seedream model id used as a model id (none; the file uses `seedream/4.5-edit` and `seedream/4.5-text-to-image`), the dead endpoints `/api/v1/account/balance`, `/api/v1/user/credits`, `/api/v1/jobs/create`, `/api/v1/veo/task`, `/api/v1/video/generate` (none remain; the one `veo/task` was fixed in v7.0.4), and hard-coded prices presented as authoritative (many). The file carries dozens of per-model dollar figures from the 2026-08 research pass. Rather than rewrite each vendor quote, a notice was added under "FULL API REFERENCE BELOW" saying every dollar figure is a historical snapshot and giving the live sources: `GET /api/v1/models` (`pricingDesc` per model) and, when the KIE live adapter (Skill 74) is installed, `kie_live_adapter.py price <model>`. The Veo pricing note and the closing "model pricing" section carry the same caveat. Skill 74 is not in this repository yet, so the adapter reference is conditional; the `/api/v1/models` source is live today.
- `INSTRUCTIONS.md`, `EXAMPLES.md` and `CORE_UPDATES.md` per-clip and per-credit figures are labelled historical and point to the same live sources.

### Migration Notes
- `CORE_UPDATES.md` changed (the pricing line); `wire.sh` bodies did not, so no re-wire is needed for the core-file blocks.
- Risk level: LOW (documentation only).

---

## [v7.0.6] - 2026-10-05 - fix: credit check in qc-kie-setup.sh no longer depends on shell quote stripping

### Fixed
- `qc-kie-setup.sh` passed its credit check only by accident: the inner `'"code" *: *200'` lost its quotes inside the outer double-quoted eval string, so the grep that ran was `code *: *200`. The response is now tested with a plain `case "$RESP" in *'"code":200'*|*'"code": 200'*)` outside the eval, and the check reads that flag. Proven offline with a stub `curl`: body `{"code":200,...}` and `{"code": 200,...}` pass; body `{"code":401,...}` fails (warning).
- The prebuilt `kie-setup.skill` archive is not rebuilt: no packaging script exists in `scripts/` (checked by listing), the archive was already out of date with its source before this change, and the updater copies skill folders wholesale.

---

## [v7.0.5] - 2026-10-05 - Canonical KIE common rules

### Added
- Synchronous-model note, price and success-rate endpoints, N40 citation and full N43 restatement in the common rules.
- `references/kie-common-rules.md`: single source of truth for KIE authority order, endpoints, rate limits, polling, prompt caps, credit preflight, prices, retention, keys, model ids and the N43 image pin.
- Rule 13, GPT Image auto-latest default: the fleet image default follows the newest GPT Image generation (today 2.5 sunburst); rule 11 reworded to match.
- Rule 12, prompt length budget: write descriptive prompts at 95 to 100 percent of the model maxLength, never below 80 percent; supersedes the 9,000 to 19,000 house band.

---

## [v7.0.4] - 2026-10-05 - fix: dead KIE endpoints, key printing, version drift, retention prose

### Fixed
- Dead Veo status path: `GET /api/v1/veo/task` replaced by `GET /api/v1/veo/record-info` in `INSTRUCTIONS.md` (table, Veo section, status section; added a note that Veo status uses numeric flags 0 generating / 1 success / 2 or 3 failed), `EXAMPLES.md` (Example 4 and Common Mistake 2) and `kie-setup-full.md` (endpoint table). Live probe 2026-10-05 (known-good and fake-path controls): GET /api/v1/chat/credit, POST /api/v1/jobs/createTask, GET /api/v1/models and GET /api/v1/veo/record-info answered; /api/v1/account/balance, /api/v1/user/credits, /api/v1/jobs/create and /api/v1/veo/task returned HTTP 404.
- Dead credit endpoint: `PREREQS.json` (`kie-credits` manual note) named `GET /api/v1/account/balance`; it now names `GET https://api.kie.ai/api/v1/chat/credit` and tells the checker to read the response BODY (`{code,msg,data:<number>}`), not just the HTTP status. `INSTALL.md` Test 2, `INSTRUCTIONS.md` and `QC.md` now also say to check the body `code`. `qc-kie-setup.sh` previously treated any JSON containing `code` or `data` as "kie.ai API responds" (a 401 body qualified); it now requires `"code":200`.
- Secret printing: `QC.md` told the agent to mask-print the first 10 characters of `KIE_API_KEY`. It now uses the presence-only SET / NOT-SET check already used by `INSTALL.md` and `qc-kie-setup.sh`, and says never to print any character of the key.
- Version drift: `SKILL.md` carried only a nested `metadata.version` of 6.7.0 while `skill-version.txt` said v7.0.3, and the repo frontmatter gate skipped it. `SKILL.md` now has a top-level `version: v7.0.4` (nested value rolled to 7.0.4), so the gate checks it.
- Retention: Result retention prose now reads: KIE documents 14 days for generated media but its task-detail page says result URLs typically expire after 24 hours; download/persist immediately. Edited in `SKILL.md`, `INSTALL.md`, `INSTRUCTIONS.md`, `EXAMPLES.md`, `CORE_UPDATES.md`, `wire.sh` and `kie-setup-full.md`.

### Migration Notes
- `CORE_UPDATES.md` and the `wire.sh` TOOLS block changed (retention line). Existing boxes should re-run `bash wire.sh` (idempotent, replace-in-place).
- The prebuilt `kie-setup.skill` archive was not regenerated here.
- Risk level: LOW (documentation, one QC check, one prereq note).

---

## [7.0.0] - 2026-08-26 - Modernize KIE provider router, callback policy, and core wiring

### Changed
- Narrowed 07-kie-setup to canonical KIE provider/setup/router skill (credential management, generic Market API rules, dedicated API families, callback/polling policy, rate limits, retention).
- Removed stale 5-model table from INSTRUCTIONS.md; routing and model matrices now owned by dedicated modality skills 66-kie-image (image), 67-kie-video (video), 68-kie-audio (audio).
- Removed hardcoded model counts from CORE_UPDATES.md ("19 video, 19 image").
- Added idempotent `wire.sh` matching Skill 63/64 marker pattern (`<!-- BEGIN/END skill:07-kie-setup:<target> -->` and sentinel `<!-- skill:07-kie-setup:core-update-applied -->`). Existing boxes should re-run wiring (core-file block changed).
- Updated SKILL.md version metadata to 6.7.0 and skill-version.txt to v6.7.0.

---

## [v6.6.2] - July 10, 2026

### Changed
- Model-default guidance now scopes Nano Banana Pro to GENERAL/standalone image
  work and states explicitly that DEPARTMENT pipelines override it and pin their
  own model. Calls out the Presentations department as GPT-Image-2 ONLY
  (`gpt-image-2-text-to-image` / `gpt-image-2-image-to-image`), so the cross-skill
  model collision that caused deck renders to substitute Nano Banana Pro
  (AF-MODEL-SOVEREIGNTY) can no longer be read as sanctioned.

---

## [v1.5.0] - March 7, 2026

### Changed
- Converted INSTALL.md to agent-executable, autonomous execution format.
- Ensured TYP guardrails are present: MANDATORY TYP CHECK, CONFLICT RULE, and TYP file storage instructions.

## [v7.0.0] - 2026-09-03 - v23 major generation bump: no behavior change, version roll only

No functional changes. Version advanced to the next major generation alongside the v23.0.0 repo release.
