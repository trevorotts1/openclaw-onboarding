<!-- canonical-floor: 30 -->
<!-- ^ Standing current-floor sentinel enforced by scripts/check-floor-count-consistency.py (OQ-7 drift-guard): this number MUST equal the floor derived live from department-naming-map.json (24 mandatory + 6 universal-primary = 30). Historical, version-scoped floor entries below are FROZEN and intentionally NOT rewritten. -->
`scripts/check-floor-count-consistency.py`'s `DOC_FLOOR_REGISTRY` is extended

## 28.0.28 - 2026-12-21 - fix(convert): move every job that resolves to a retiring agent before agents.delete (item 43)

`core-company-convert.py` `_move_jobs` and `_fold_one` now treat a job with no agentId as owned by the agent OpenClaw resolves it to (agent field, else its session key's agent, else the box default agent), so the retire step moves those jobs to the head and refuses `agents.delete` while any still resolve to the agent; one refused job no longer stops the rest in the pass (item 34). Pinned by `scripts/test_i43_jobs_before_delete.py`.

## 28.0.20 - 2026-12-19 - fix(roll): IDENTITY digest heals after a legitimate writer changed it

`core_files.py` re-records a moved department IDENTITY.md digest when the file minus our own ROLE-CARD / CORE-05 spans still hashes to the recorded digest; hand edits still fail the proof. Pinned by `tests/unit/dec19-fable-updater-fixes.test.py`.

<<<<<<< HEAD
## 28.0.18 - 2026-12-19 - fix(gemini): updates no longer check for a Gemini key

Trevor's order: a missing/failing Gemini key or a Gemini-related embedding mismatch never fails, stops, rolls back or holds an update. `embedding_health.run_embedding_health(update_mode=True)` skips persona_gemini and moves Gemini key/mismatch errors to warnings; `fleet_refresh_runner.step_embedding_health` uses update mode and UPDATED is kept; `update-skills.sh` embeddings step runs with `--update-mode` and records warn as ok; the departments migration's default health command runs with `--update-mode`.

## 28.0.16 - 2026-12-18 - fix(library-gate): a client's own department warns, never fails

`scripts/health/library-gate-check.sh` now judges a client's own department (top-level name outside the shipped `__known__` set from `department-groups.json`; an unreadable map makes nothing custom) by the client: a missing director and thin files are named warnings, never failures, and `update-skills.sh` no longer exits 2 on a custom department such as `00-risk-manager`. A shipped department with no director still fails, and a thin copy of one of OUR roles stays a FAIL that names the refresh queue that did not replace it. The placeholder-text rule and the gate's exit codes (0 pass, 1 failed, 5 cannot tell) are unchanged. Pinned by the F2 cases in `tests/unit/library-gate-check.test.sh` and the custom-department control in `tests/unit/gate-repair-empty-department.test.sh`.
=======
## 28.0.16 - 2026-12-18 - fix(convert): every departments tree, not only the first

`core-company-convert.py` resolves every department folder across every departments tree on the box (`departments_trees()`: the converter's candidates plus the folder mover's `resolve_departments_trees()`); `head_folder()` takes a tree list and a head registers at the folder where it really is. `departments_root()` stays the first tree. Custom agents/departments are never folded or written. `core_ceo_repair.py` homes/gap/reindex run per tree so client SOPs land in the right department everywhere. Pinned by `scripts/test_wfc_f1_multi_tree.py`.
>>>>>>> origin/main

## 28.0.15 - 2026-12-17 - fix(board-join): the join agrees with a consolidated interview-not-finished box

`prove-board-join.py` keys all three layers to the eleven departments on a box that carries `rosterModel: core-v1`: an old specialty (chosen, on disk, or an old board row) resolves to the department that owns its work via `department_groups.owner_of`, so the department group rows the converter adds and the prebuilt tree join instead of drifting. A row or tree no department owns still drifts; without the marker the join is unchanged. `prove-zhe.py`'s `check_standard_ready_board_join` passes the same flag. Pinned by `scripts/test_wfc_d2_consolidated_board_join.py`.

## 28.0.14 - 2026-12-17 - fix(core-files): a moved IDENTITY.md keeps its converter digest after the ROLE-CARD rewrite

When `core_files.py --apply` rewrites a file the converter recorded in the moved-file proof (`moved_hashes`), it updates the recorded digest in the same step; only a file whose bytes still matched the record before the write is updated, so a change by another writer still fails the proof. Pinned by `scripts/test_wfc_c3_identity_digest.py`.

## 28.0.13 - 2026-12-17 - fix(convert): an interview-not-finished box gets the same consolidation

`preconditions()` no longer refuses a box whose `interviewComplete` is not true; the converter folds and adds heads exactly as on a finished box. `"interview not complete"` is removed from the not-applicable checks in `do_check`, `do_add`, `_do_convert` and `do_status`; only `"departments tree missing"` is still not-applicable, and the other preconditions (not root, no build running, tree in the new layout) stay. Pinned by `scripts/test_wfc_d1_interview_not_finished.py`.

## 28.0.10 - 2026-12-16 - fix(consolidation): the repair no longer picks a side-channel bot as the CEO, and six operator-box defects are closed

Brings back PR 4628 (reverted in 4630) with the defects its operator-box run found fixed: the CEO is `main` or the wildcard channel binding (route-type and named-account bindings are skipped); the repair validates the candidate settings with `openclaw config validate` before writing and refuses what it rejects, and never writes a default marker into `agents.entries`; the CEO's AGENTS.md routing table names the eleven heads; the gateway agent list is read through notice lines and falls back to the settings roster; the Command Center env is found beside the app and none is not a failure; a workspace shared by two agents is unified once; custom team heads are counted apart from the eleven. Pinned by `scripts/test_core_ceo_operator_box.py`.

- The routing table is also fixed where it is generated: the template in `apply-fleet-standards.sh` names the eleven heads (so updates no longer put retired names back), and the consistency check rejects a retired name there. A settings change the validator refuses now counts toward the three-run flag, clears once a run succeeds, and with no validator available a default marker in `agents.entries` is still refused.

## 28.0.9 - 2026-12-15 - fix(consolidation): the CEO is the channel-bound agent, a failed convert step never undoes what worked, and half-converted boxes repair themselves

Fable's read of the Dec 15 fleet: routing was broken on half-converted boxes, but the converter never deleted the CEO. The supersede of the earlier "restore main from backups" attempt (PR 4618), built on a wrong premise.

- **The CEO is a role, not the id `main`.** `core_roster.resolve_ceo_id` picks the agent the owner's channel reaches: an owner-channel binding first (Telegram, no peer filter), then the `default: true` entry, then `main`, then `dept-master-orchestrator` or `dept-ceo`. The planner, the converter (`_bind_ceo`) and `core_files.py` all read it, so a box with no `main` (Telegram bound to dept-master-orchestrator, or a client-named default agent) converts to the CEO plus exactly the eleven heads instead of expecting an agent it never had. The CEO is named "CEO / Master Orchestrator" and made the default when nobody holds that flag. `department-groups.json` gains a top-level `ceo` block above the eleven groups.
- **The CEO's folder is never moved or linked.** `migrate-departments-to-ten.py` skips any folder that is, or holds, a workspace a channel binding (or the CEO) points at, and records it under `preservedInPlace` with the reason "channel-bound agent workspace".
- **A failed convert step never undoes the steps that worked (Trevor's decision, Dec 15 2026: not all-or-nothing).** The converter checks first, folds one department at a time, and writes each one on the receipt right away. A failed step is retried up to 3 times in the same run; if it still fails, only that one step is undone (that department's old agent stays live with its own channel, jobs and folder) and every other department stays converted. After the folds, at every ending (done, work left, a failed memory proof, a consistency blocker, or an error of any kind raised mid-run, which is counted as a failed step), every department is walked and must reach a live agent (its new head or its still-live old agent); the walk covers only the departments this box has (its receipted old agents and their heads, plus the board's groups), so shipped departments it never had cannot block the switch; a department with none gets one receipted old agent brought back live (its folder first, then its entry, the same order as rollback); and when the walk is whole the routing switch (`rosterModel`) goes on even while one department waits or the receipt is unfinished (the sweep stays gated by the receipt). A Command Center row with no live agent is repaired the same way: the group's head is re-registered from its receipt `added` entry when its folder and own files are present, otherwise every folded old agent of that group comes back live. Only when a repair cannot be done does the switch stay off, and the run says which. A fold failing the same way for a second agent (compared by failure kind, ignoring agent ids and numbers), or an unreadable gateway, stops further folds for that run (the next run finishes), so retries cannot run for hours. The next run reads the receipt and does only what is left, and a step failing 3 runs in a row prints a loud flag for Trevor and carries it (with any `settings_proof_failure`) on the one operator status line. The settings proof ignores the sections the gateway writes (`meta`, `hooks`, `wizard`); a proof failure in any other section is recorded on the receipt as `settings_proof_failure` and nothing is written back and nothing is rolled back. The converter never writes an old saved copy of the settings over the live file. A full rollback is never automatic: it stays the manual `--rollback`, run only on Trevor's order. The marker (`rosterModel`) is written whenever every department reaches a live agent, even if a consistency blocker (CEO name, two shipped agents on one name, allowAgents on a head) is still listed; the blockers are reported and the next run repairs them.
- **Round 14 fixes (decision rules 5, 6, 8, 1).** Rule 6 holds however the run ends: an exception that leaves the convert after the first fold or head add (a settings write that does not read back, a strict reload error, a disk error) still runs the routing walk and switch before the run reports `failed`, and a live head with unbound board rows gets the rows bound to it. A fold or head add that raises is treated as a failed step: retried up to 3 times, only that step undone, the other departments go on, and it counts toward the 3-runs-in-a-row flag. A group whose Command Center row someone else archived is held: its old agents are not folded again (no fold-then-restore churn each run) and the run says they are held. Accepted exception to rule 1, older than this change: the retiring-row and phantom-head repairs run before the gateway, openclaw and cap checks; they only touch rows for already-configured agents and workspace-`None` phantom entries.
- **Round 6 fixes.** The manual `--rollback` moves each folded folder out of `agents-retired` before its entry is registered again (the protected-id guard refused every folder once the entry was live), so no registered agent keeps its folder parked. The Command Center reconcile leaves exactly one agent row per head runtime id (legacy rows bound to a retired specialty are cleared, not stacked) and stamps `head_agent_id` only on the group's own workspace, so the ingest resolver gets one answer per rank instead of holding the task; the board check now replays those three ranks and counts a group answered twice as unresolved.
- **One display name per agent.** `materialize-dept-agents.sh` and the kept agents get distinct specialist labels ("Presentations Specialist (Creative & Media)", "Podcast Specialist (Creative & Media)", "Master Orchestrator Desk (Leadership & Planning)"), so a clean convert no longer reproduces the three "Head Of Creative & Media" and two "Head Of Leadership & Planning". A name the client set is never changed.
- **A kept agent left named "CEO / Master Orchestrator" by the older build is relabelled.** `desired_names` now renames any kept non-CEO agent whose name is a shipped default (not only "Head Of ..." or blank), so the duplicate-name problem no longer blocks the marker. Tests also pin the CEO's three files listing all eleven heads and the deleted "routing role" sentence staying gone.
- **A box converted by the old converter (main was the CEO, owner channel on `dept-master-orchestrator`) ends with one CEO name.** `main` is now an owned id: when it is not the CEO and still carries the shipped CEO name it is relabelled "Main Agent" (an owner's `- <given name>` suffix is kept), and `problems()` reports a resolved CEO that carries a non-CEO shipped label ("Head Of ...", the desk label) as `ceo-label`, so `--repair-due` says yes. Fixture `test_e_...` covers all three starting names.
- **Shared files, Trevor's decision (Dec 15 2026, final): symlinks.** AGENTS.md, TOOLS.md and USER.md are ONE canonical file each (the CEO workspace's); every other shipped agent workspace (the eleven heads and the kept three) holds a symlink to it, never a copy, and MEMORY.md, SOUL.md and IDENTITY.md stay real per-agent files (`unify_shared`, which covers every registered agent that has a workspace, client agents and subagents included, and uses the same canonical source as `core_files.py`: the CEO entry's workspace, then `agents.defaults.workspace`, then `<root>/workspace`). It re-links on every updater run (a copy, a wrong link or a broken link becomes the link again) and drift after the marker lands makes `--repair-due` say yes (`shared-drift:`, receipt `repair.shared_drift`, `repair.shared_mode`). The workspace guard is probed, not assumed (`guard_accepts_links` calls the installed gateway's own `openRootFile`): on OpenClaw 2026.12.8 it rejects EVERY final-component symlink, even one inside the workspace, and any out-of-workspace directory alias, so a link would leave the agent reading its AGENTS.md as missing. When the probe says reject (or cannot run) the same call keeps byte-identical real copies and turns any existing link back into a copy; the day a gateway accepts links the next run switches to links on its own. Tested with the guard forced both ways plus a live probe of the installed gateway.
- **Idempotent repair** (`core_ceo_repair.py`, run by every convert and by `--apply --phase repair`; `--repair-due` tells the updater a converted box still needs it, so the "already converted" skip yields). It finishes a half-converted box without registering a retired agent again: CEO name, labels, delegation for every head, folded agents' memory carried into the right head's MEMORY.md (hash-marked CARRIED blocks), per-head IDENTITY/SOUL/MEMORY scope blocks (folded departments, owned SOPs and libraries, hand-offs, reports to the CEO) and the CEO's three files listing all eleven heads, one canonical AGENTS.md/TOOLS.md/USER.md (the CEO workspace) linked into every registered agent workspace (see the shared-files bullet above: symlinks, with byte-identical real copies only while the installed workspace guard rejects links), a differing copy kept beside as `.bak-unify-*`, re-synced on every updater run and drift-checked after the marker lands, one home per specialty (duplicates and the `billing`/`legal-compliance` aliases merged without losing a byte, the emptied duplicate moved to `workspace/.consolidated-duplicates`), and the Command Center board (group rows, `department_group`, a head row and `head_agent_id` per group, runtime ids, legacy persona assignments re-keyed to their group, the CEO card named).
- **The 48-hour agents-retired sweep** never runs on a failed or partial receipt and never deletes a folder whose memory is not already in its head's MEMORY.md.
- **The "routing role" sentence is deleted.** Leadership & Planning's boundary no longer promises a routing role the master orchestrator never had; the CEO owns routing. The CEO's SOUL block no longer claims a spawn tool the CEO's allow list lacks (it says `sessions_send`).
- **Review round 5.** The repair finds the Command Center board with the shared resolver (`shared-utils/resolve_db.py`: environment, `.env.local` DATABASE_PATH, `~/data/mission-control.db`), never a 0-byte decoy file. A box with no `main` whose owner channel was bound to a folding specialty (so the binding moved to a head) gets that binding pointed back at the CEO by the repair, and "no owner-channel binding reaches the CEO" now blocks the marker. Pinned by `test_f_no_main_owner_channel_bound_to_folding_specialty_reaches_ceo` and a decoy board in `make_cc_db`.
- **Review round 1.** The frozen before-copy of a half-converted box keeps only its owned sections (roster, bindings, tools) and takes every other section from the live file (`_rebase_unowned`), so drift since the first run (`agents.defaults`, models, plugins) no longer fails the proof on every repair run; a failed proof's write-back never registers a folded agent whose folder is in agents-retired again. Shared files are written into each registered agent's own workspace (a head with none gets one), so `core_files.py --check` reports no `not_shared` pair for a registered agent. `completion_messages` models a head's completion as one message into the CEO session and one owner message. Moved or merged SOP folders trigger a re-index (`reindex_after_moves`, retried next run while pending) and `sop_placement_gap` is empty. The repair writes the persona context for every company id the board uses, including `default`.
- **Review round 6.** `unify_shared` and `core_files.canonical_shared` agree on the canonical copy and cover client agents (a drifted `dept-zebra` workspace is re-linked and `--check` reports `not_shared=0`); `build-workforce.py` registers the kept agents under their distinct specialist labels and the plan's CEO id (not the literal `main`), so a new build never writes two agents with one name.

Pinned by `scripts/test_core_ceo_routing.py` (a clean box, a half-converted box, a box with Telegram bound to dept-master-orchestrator, a box with no `main`). Not changed in the Command Center repository: it already resolves a head from `department_group` once `rosterModel: core-v1` is on the box.

## 28.0.7 - 2026-12-14 - fix(interview): the transcript reader falls back to the legacy key

`_interview_transcript.py` returned the v2 key whenever `.interview-key-salt.v2` existed and never tried the legacy key (SHA-256 of hostname plus `.interview-key-salt`). A transcript encrypted before a v2 salt was generated on a fleet box showed "undecryptable: decrypt-failed" in `qc-interview-completion.py`, so `update-interview-state.sh --complete` refused with exit 87 forever. The reader now tries v2 (or the env secret) first, then the legacy key, in the same order and with the same derivation as the Command Center's `decryptEnvelope()`. It stays read-only: nothing is re-encrypted or written. Every caller routes through `decrypt_envelope()`, so there is one place for the rule. Pinned by `scripts/test-interview-key-legacy-fallback.py` (legacy key with v2 salt present, v2 key, wrong key everywhere).

## Unreleased - 2026-11-10

- fix(update-interview-state): the internal build kick is never sent to the client's own chat, even when the operator chat setting points there. The send is skipped with a warning and the resume cron drives the build.

## [Unreleased] - 2026-10-28 - fix(interview): finishing the interview through the script path now sets the Command Center's interview flag

`update-interview-state.sh --complete` now calls `shared-utils/ensure_cc_interview_flag.py` right after it writes `interviewComplete=true`, so `clients.interview_complete` (is_self=1) in the Command Center database follows the build state. Before this only the Command Center interview web page set it, and task ingest read the flag as "not provisioned" and parked every task in General Task. The call is idempotent, never fatal, and never sets the flag when the build state is not exactly true (a refused completion, exit 87, never reaches it). Pinned by R8a/R8b in `scripts/test-interview-completion-evidence-gate.sh`.

## [Unreleased] - 2026-10-13 - refactor(models): named-model prescriptions replaced with client choice, configured defaults, and recommendations

Skill 23 no longer prescribes specific models by name in its doctrine, role library, or builders. Everywhere the old text pinned a named model, the pattern is now: the client selects their model, or their configured default model is used, and the system may recommend with the reason stated, as overridable guidance. A recommendation is never a prescription, a hidden default, or a fallback value in code or config.

- **Doctrine and roles.** SKILL.md, QC-ROLES-MASTER.md, INSTALL.md, INSTRUCTIONS.md, the role-library templates (including the healer census boilerplate and the worked examples), the model selection framework, and the role prompts now resolve every model by client choice or configured default, with the old performance rationales kept as recommendations (heavy reasoning and high thinking for orchestration, legal and HR; a different model family for second opinions; search grounding for research).
- **Builders (functional resolution).** build-workforce.py (specialist, dept-head and MSF terminal fallbacks, the QC independence override, and the research model), populate-sops-from-manifest.py, and generate-role-library.py (spawn specs and preflight) resolve in the same order: the client's explicit choice, then the client's configured default model, then a stop with a clear ask-the-client message. No silent named substitute remains.
- **Presentations catalog (D2).** model_catalog.json keeps its registry and capability data, but the text.strong alias carries no pinned model: model_catalog.py resolves it to the client's choice (PRESENTATION_MODEL_TEXT_STRONG) or the client's configured default model, failing with an ask-the-client error when neither exists, on the rollback path as well. model_router.py gains the configured-default rung between the client's declared plan and the capability recommendation, and every routing decision now names its source (client-plan, configured-default, or recommendation); a parked phase carries the capability recommendation and an ask-the-client reason. deck-intake-driver.py records the client's own selected model for the DeepSeek variant answer by resolving the variant word against the client's wired inventory, never by translating it into a pinned id.
- **Scoring helper.** The vendored llm_score.py chain resolves from the client's explicit scoring choices or their configured default model; an unconfigured box fails loudly with an ask-the-client message instead of silently scoring on a named default (the failure mode behind the 2026-08-17 incident its comments record).

Version: `27.1.26` -> `27.1.27`.

## [Unreleased] - 2026-10-11 - docs(sop): drama-song SOP checks delivery against the twelve canonical arc beats and makes three labelled versions on a Yes

The video SOP `templates/role-library/video/sops/SOP--drama-song-ad-pipeline.md` no longer states a fifteen-beat arc scaled by length or that one generation covers every length.

- **DS-4 step 1.** The fifteen-stage source method stays the authoring method; the delivered song is checked against the twelve canonical arc beats, with an explicit named mapping between the two counts. A summary count may never stand in for a performed beat.
- **DS-5 step 1.** One generation covers the chosen length for a single song. When the card's SONG APPROVAL answer is Yes the music stage makes three labelled versions of the same approved sheet, and the rap-versus-sung budget, the story-start ceiling and the pace direction are checked on the returned audio before any later spend.

Version: `27.1.9` -> `27.1.10`.

## [Unreleased] - 2026-10-06 - feat(kie): Presentations department integrated with Skill 74

Every Presentations role, SOP and tool document now describes the deck image chain exactly as the shipped code runs it, and agrees with `07-kie-setup/references/kie-common-rules.md`.

#### The chain, as documented now
- **Authoring.** The Prompt Author writes each slide prompt to the prompt budget of the pinned model (rule 12; read with `kie_live_adapter.py prompt-budget --check`). While the renderer gate stands (9,000 to 18,000 characters in `build_deck.py` and `prompt_gate.py`) the window that passes both is 16,000 to 18,000 characters. Band migration in code belongs to the code lane; the documents follow rule 12 and name the interim window.
- **Pin.** `presentation_job/model_catalog.json` is a department pin that outranks Skill 74 (rule 1). It follows the newest GPT Image generation (rule 13) only by an operator catalog bump, never silently. Catalog 1.3.1 adds that note to the two image aliases.
- **Transport and receipts.** One command renders (`presentation-canonical-entry.sh`). The renderer submits every slide once, 0.6 seconds apart, under the provider governor; a 429 on submit sleeps 20 seconds (at most 15 in a row); it polls every 10 seconds with a 900-second cap and downloads with an authenticated GET. Receipts are `pending_tasks.json`, the per-slide `.ocr.json` sidecars and the process manifest render record.
- **Guard.** `canonical_render_guard.py` blocks a Skill 74 file copied into a run directory; new test `tests/test_skill74_blocked_in_run_dir.py` pins that behaviour.

#### Contradictions fixed
- **Slide Submitter** rewritten: no hand-typed calls, manual waves, five-minute waits, 60-second polls, 100-poll caps or hand-run smoke tests; it supervises the one command and reads the receipts.
- **SOP-IMG-05** no longer promises a Pillow logo composite, a lower-right chip or `logo_composite_log.json`. It describes the two real logo mechanisms (URL logo image-to-image; local logo file placed top-right by `assemble_pptx`) and keeps the ban on Pillow creating slide images.
- **Overlay fallbacks removed** from the QC, assembly and Slide Image Creator roles (Decision 5C): the AF-I1, AF-F4 and AF-F7 remedies are re-prompt and re-seed, then human escalation.
- **Stale hook-band prose** deleted from the Slide Image Creator; SOUL, IDENTITY, TOOLS and BUILDER-PROMPT no longer tell agents to run `build_deck.py` directly or that the renderer retries three times per slide; the PPTX Assembly role uses the renderer's 10 x 5.625 inch slides and no per-deck assembler; style-probe wording in SOP-IMG-03 matches the nine-sample style preview and the A, B or C pick.
- **Suggested-roles roster** updated for the Slide Submitter, Slide Image Creator, PPTX Assembly Specialist and Capacity Engineer; the generated how-to-use guide is regenerated.

#### Follow-up after QC of #1526 (logo command and nits)
- **The canonical command has no `--logo`.** `presentation-canonical-entry.sh` rejects it ("unknown argument") and the runner does not forward one. Slide Submitter (SOP 9.1, 9.2, Gate 1, KPI, Common Mistake 5, Edge 17.4, anti-patterns, escalation row, Example A), SOP-IMG-05, TOOLS.md, Brand Steward and Image QC now all say the same: the logo is a LOCAL PNG named in `intake.json` `brand.logo_image_path` (a URL there makes the renderer exit 2), the render stays text-to-image, and `assemble_pptx` places the file top-right. A logo that exists only as a hosted URL is downloaded to a local PNG first, or the Submitter escalates to the Director. The URL image-to-image mode exists only in a direct `build_deck.py --logo` run and needs lane D to plumb it. A local path is valid for the placement mechanism and invalid only as an image-to-image `input_urls` value.
- SOP-IMG-05 Rule B no longer names a model id; Slide Submitter Example A prices are placeholders pointing at `kie_live_adapter.py price`; `model_catalog.json` 1.3.2 notes that `prefer_latest` is inert without a candidates list; the stray `working/checkpoints/read_slice_truncations.json` runtime counter is removed from the tree.

- **Round-2 QC leftovers (zero contradictions).** Slide Submitter API table row on reference images now matches `build_deck.py` (none on the canonical command; one only on a direct `--logo <https URL>` run). SOP 9.1 step 4 drops the image-to-image-era "place, do not redraw" sentence and the 30 MB cap (the renderer checks only that the logo file exists and is a PNG). The Slide Image Creator logo lines (element 10, SOP 9.1 step 2, the logo-directive note) say the URL image-to-image mode is not reachable through the canonical command and the Submitter never passes a logo URL; its mirror no longer promises a PIL image composite. QC mirror says "the composed image from the pinned model". Stray duplicate rule at the end of the Slide Submitter mirror removed.

- **AF-P15 follows the renderer (round 3).** `build_deck.py` sends the authored prompt verbatim and never edits it for a logo, and on the canonical command a local logo PNG is placed top-right by `assemble_pptx` after generation. So AF-P15 now requires the prompt directive that matches the logo mechanism in use: canonical command, the prompt draws, describes and names no logo, declares no reference image, keeps the top-right corner clear and carries the negative twin "Do not draw, invent, redesign or place any logo, monogram, icon or brand mark anywhere on the slide; the real logo is added after generation"; URL image-to-image mode (a direct `build_deck.py --logo <https URL>` run or the standalone `kie_generate.py` flow), the existing image-to-image declaration, LOGO_URL first reference and "place, do not redraw". One rule, worded the same in AF-P15 (QC and prompt QC), Slide Submitter SOP 9.1 step 4, SOP-IMG-05, SOP-IMG-01, the Slide Image Creator, the Prompt Author and the Brand Steward STYLE BLOCK logo rule (canonical: top-right about 13 percent, no chip). SOP-IMG-01 no longer tells the reader to composite with Pillow.
- **One product name.** Every remaining "gpt-image-2.5" mention in the Presentations markdown (roles, mirrors, SOPs, builder SOPs, templates, roster, universal-sops presentation clusters) now reads "GPT Image 2.5 Sunburst"; model ids stay `gpt-image-2-5-sunburst-*`. Code comments and error strings in the scripts are unchanged.

- **One meaning per AF-P code (round 4).** The QC role used AF-P9 to AF-P15 twice. The code (`prompt_gate.py`, `build_deck.py`, `phase_verifiers.py`, the manifest and tests) owns AF-P1, AF-P2, AF-P13 (eight-class negative block) and AF-P14 (spelling-lock); the department docs cite AF-P9 (grounding), AF-P10 (designed typography), AF-P11 (standalone art), AF-P12 (hook over-stamping) and AF-P15 (logo directive) far more widely. Those keep their numbers; the density-floor additions that collided with them are renumbered: logo as text-to-image in URL mode AF-P9 to AF-P17, references not named AF-P10 to AF-P18, missing "place, do not redraw" AF-P11 to AF-P19, style-frame directive AF-P12 to AF-P20, archetype or word-block position not declared AF-P13 to AF-P21, weight-ladder or price-type or hero-weight missing AF-P14 to AF-P22, hook-anchor not pure-type AF-P15 to AF-P23. The Prompt QC role's archetype checks now cite AF-P21. No code or test changed.

- **Round 5: Pillow promises and URL-mode leftovers removed.** The statements that the only Pillow step is a locked-logo composite (SOP-IMG-01 department and universal copies, SOP-SLIDE-00, the universal MASTER-QC-AUTOFAIL-RULESET, the PIPELINE-MANIFEST AF-LOCAL-CANVAS trigger text, the QC AF-I1 mirror row, the Slide Image Creator garble remedy) now say what SOP-IMG-05 says: the only logo step is `assemble_pptx` placing a local logo file, and Pillow never writes or edits a slide PNG. The SOP-IMG-01 I6 row escalates to the Director instead of compositing. The Prompt QC SOP step 1 now matches the role (AF-P15 per-mechanism directive). The Slide Image Creator and Brand Steward roles and mirrors carry a logo-mechanism note and label every chip, `LOGO_URL`, `input_urls` and MODE line as URL image-to-image mode, with the canonical counterpart (no drawn logo, clear top-right zone, "do not draw any logo" twin) beside the per-mechanism negative and positive twins. SOP-IMG-01 Mode B is labelled URL mode. Remaining "GPT-Image-2.5" mentions in the how-to-use generator, the PIPELINE-MANIFEST prose, connection-manifest, both slides.schema.json descriptions and the model_catalog notes now read "GPT Image 2.5 Sunburst" (prose fields only; no model id or machine-read value changed); the slides.schema.json description no longer says the renderer composes a prompt. AF-P1..AF-P16 ranges updated to AF-P23.

- **Round 6.** QC SOP 9.5 step 1f (role and mirror) now checks the logo against SOP-IMG-05 Rule A (canonical command: a local PNG placed by `assemble_pptx`; URL mode: `input_urls` with "place, do not redraw") and says never to composite or edit a PNG. The copy-verbatim negative-block logo line in the Slide Image Creator SOP 9.8 and 9.9 templates (role and mirror) is per-mechanism. SOP-IMG-01 "never uses Mode A", the Mode B default row and the Mode A "use only when" line (both copies) are scoped to URL image-to-image mode. The Slide Image Creator mirror's SOP-IMG-05 pointer reads "logo mechanisms, gradient ban".

#### Not changed
No code, price table, band threshold or renderer pin changed (`build_deck.py`, `run_signature_deck.py` and `CANONICAL-RENDERER-PIN.sha256` untouched). No client box, credential, model or provider setting is touched. Open owner items found while reading are listed in the pull request.

## [Unreleased] - 2026-10-06 - fix(graphics, audio, video): QC follow-up on the Skill 74 integration

Band figures removed from prose (rule 12 pointer only); Video and Audio Skill 74 sequences now run
`prompt-budget --check` after `validate` (verbatim TTS script text exempt); example dollar figures replaced with
placeholders; Likeness Rights Officer uses modes A-F and the 14-day expiry flag-and-continue rule from SOP-DIU-608.

## [Unreleased] - 2026-10-06 - fix(graphics, audio, video): every Kie path runs on Skill 74 with one ownership model

Graphics department: the Generation Operator is the sole `createTask` caller and receipt creator
(Skill 74: validate, preflight at price x 1.30, prompt-budget, `submit --mode active`); the Render
Dispatcher polls, runs postflight, and recovers orphans; the Asset Provenance Librarian only persists
post-postflight files. Producing roles reach the Operator through the Prompt Author, Prompt QC, and the
Dispatcher. Band numbers are restated nowhere in role prose; every role points at rule 12 of
`07-kie-setup/references/kie-common-rules.md`. healer-graphics now carries 13 SOPs (mirror reconciled).
Rights manifest layout follows SOP-DIU-610 (`RIGHTS-MANIFEST.md` plus `disclosure-table.json`, Photo Shoot
Director sole writer, Likeness Rights Officer verifier). The Style Librarian is the single INDEX writer.
Video and Audio: AI Video Generator, Movie Producer role and SOPs, and AI Voice Specialist submit through
Skill 74 instead of hand-rolled endpoints. `_index.json` re-stamped.

## [v25.2.16] - 2026-09-29 - SOP-00 NEW INTAKE goes through the decision engine (mc-route.sh auto)

`SOP-00-Owner-Task-Routing.md` carries the CEO_EXECUTION_POLICY_V3 mirror, so its
NEW INTAKE bullet changes with the canonical policy in
`shared-utils/ceo_execution_policy.py`: each new owner message goes once through
`mc-route.sh auto "<owner message verbatim>"`; `JEV_ANSWER_DIRECTLY` means answer
and create nothing, `ROUTED` means one card exists in the department the decision
engine chose (General Task when nothing fits). If the helper fails or the engine is
off, the old path applies (answer questions, route work with
`department_slug: "general-task"`). The NO UNIVERSAL DECISION-CALL clause is
unchanged. `tests/unit/test_ceo_execution_policy.py` checks every V3 carrier is
identical to the canonical policy.

## [Unreleased] - 2026-09-21 - fix(departments): a department's own slug beats the map key it is filed under

A client artifact keys its department map `<name>-dept` while each entry names
its real folder. v25.1.61 folded on the KEY, slugging all 34 departments
`…-dept` while readers that take the slug off the entry produced the bare name
— one department with two identities, and a duplicate workspace row for each.

`shared-utils/departments_payload.py` now resolves entry identity by
precedence `id` -> `slug` -> `folder` -> the map key, using the key only when
the entry carries none of the three, and stripping a trailing `-dept` only
from a key-derived slug. An entry's own value is never rewritten. Mirrored
byte for byte with blackceo-command-center at f73ae663 (CC v7.6.35).

The `except ImportError` fallbacks in `scripts/materialize-missing-departments.py`
(strict), `scripts/department-floor.py`, `scripts/prove-zhe.py`,
`scripts/prove-board-join.py` and `scripts/upgrade-company-config.py`
(lenient) carry the identical precedence; all were executed against the client
shape and the four precedence cases and agree with the shared module.

## [Unreleased] - 2026-09-21 - fix(departments): a slug-keyed "departments" object is folded, not refused

A client Mac's real `departments.json` is `{"company": ..., "total_departments":
34, "total_roles": N, "departments": {"<slug>": {...}, ...}}` — the `departments`
KEY holds an OBJECT keyed by slug. The shared envelope normalizer accepted a
slug-keyed object only at the top level, so 34 real departments read as a hard
`MalformedDepartmentsError` instead.

`shared-utils/departments_payload.py` now folds a slug-keyed object of
department objects in BOTH positions, under the `departments` key and at the
top level, with the key filling `id`/`slug` only when the entry lacks its own
and file order preserved. The fold still refuses unless EVERY value is an
object, so a metadata envelope's keys can never become departments.

The `except ImportError` fallbacks in `scripts/materialize-missing-departments.py`
(strict), `scripts/department-floor.py`, `scripts/prove-zhe.py`,
`scripts/prove-board-join.py` and `scripts/upgrade-company-config.py` (lenient)
carry the identical rule, so a box predating the shared module does not report
zero departments on a file the module reads fine.

No writer here emits that shape: `scripts/build-workforce.py` writes a bare
list (`generate_departments_json`) or `{removedWithProvenance, departments:
[list]}` (`_make_artifact_payload`), and `scripts/retire-confirmed-decline.sh`
writes a list. The dict-keyed `departments` built by
`scripts/register-library-additions.py` belongs to
`templates/role-library/_index.json`, a different file. No writer was changed.

## [Unreleased] - 2026-09-21 - fix(persona-selector): Stage-D stops outbidding the fleet for Ollama Cloud

`PERSONA_SCORE_WORKERS` default 6 -> 3. Ollama Cloud's concurrency limit is
ACCOUNT-WIDE (10) and the operator's standing ceiling is 8, shared by every
running agent on every box — not a per-process budget. A 6-wide scoring burst
queued behind whatever agents were already live and step 1 of the scoring chain
timed out: measured on a client Mac, 0 of 3 scoring calls reached
`ollama-cloud/minimax-m3` and all fell through to OpenRouter/Agnes at 4-20s.
Three is wide enough to hide per-call latency without spending the fleet's
shared concurrency.

The env override is unchanged, and `PERSONA_SCORE_WORKERS=1` is still the
literal sequential path with no thread created.

`tests/unit/stage-d-parallel-scoring.test.py` now runs its overlap leg at the
SHIPPED default rather than a pinned 6, so a default that stops overlapping
fails there instead of passing against a width nothing ships (6 personas x 0.2s
at 3 workers is ~0.4s, inside the unchanged 0.6s bound), and pins the default at
3 with the reason. Paired with the `shared-utils/llm_score.py` OSError fix in
onboarding v25.1.58: on Python 3.9 a `socket.timeout` is not a `TimeoutError`,
so a step timeout escaped the per-step handler, propagated out of `pool.map` in
`score_personas`, and killed the whole selection instead of advancing the chain.

## [Unreleased] - 2026-09-21 - fix(departments): a wrapped departments.json is read, not folded into departments

`<company_dir>/departments.json` legitimately ships in two top-level shapes: the
bare LIST `generate_departments_json()` returns, and an OBJECT wrapping that
list under a `departments` key. This skill writes the second one itself —
`scripts/retire-confirmed-decline.sh` emits
`{removedWithProvenance, departments}` and `build-workforce.py`'s
`_make_artifact_payload` deliberately preserves it so the retirement audit trail
survives every later apply-diff build. A client Mac additionally carried a build
envelope of the same family, `{company, total_departments, total_roles,
departments}`.

Every reader here gated on `isinstance(data, list)` and read the object shape as
"no departments" — a false negative on an artifact this skill wrote. The envelope
layer now goes through one shared normalizer,
`shared-utils/departments_payload.py`: a list is used, an object carrying a
`departments` list is unwrapped, and anything else fails loudly naming the path
and the top-level type. A dict's keys are never iterated as departments.

- `scripts/materialize-missing-departments.py` also closed a DATA-LOSS path. It
  fell back to `existing = []` on the object shape and then wrote the merged list
  back, overwriting the client's real departments and destroying
  `removedWithProvenance`. It now unwraps, writes back in the shape it read, and
  REFUSES to touch an artifact it cannot read rather than clobbering it.
- `scripts/prove-zhe.py` (sr-b) no longer scores a wrapped artifact "present but
  lists no departments"; `scripts/prove-board-join.py` and
  `scripts/department-floor.py` no longer report chosen-source "none" on one;
  `scripts/upgrade-company-config.py` no longer emits an empty `dept_kpis` block.

Neither writer changed. Onboarding v25.1.57.

## [Unreleased] - 2026-09-21 - perf(persona-selector): Stage-D scores finalists concurrently

Stage-D scored its finalists one at a time. In `llm` mode each finalist costs
four sequential HTTPS chat calls, one per scoring layer, so a profiled
`--blend` run spent 43.7s of its 46.6s wall clock blocked in
`llm_score._post_chat` (other runs: 206s, 258s). The Command Center killed the
selector at its spawn budget and the blend never landed.

- `score_personas()` replaces the Stage-D list comprehension and maps
  `score_persona` over the finalists on a `ThreadPoolExecutor`. `executor.map`
  yields in INPUT order, so the scored list is element-for-element what the
  comprehension produced and variety sampling, the bonus passes and the
  tie-breaks are untouched.
- `PERSONA_SCORE_WORKERS` (default 6) sets the width, capped at the finalist
  count. `PERSONA_SCORE_WORKERS=1` takes a literal sequential path with no
  thread created, as the escape hatch.
- `shared-utils/semantic_task_fit.py` locks the task-embedding cache behind one
  `_task_embed()` so the G13 "one embed per selection" contract holds with
  concurrent callers instead of becoming one embed per finalist.
- `shared-utils/llm_score.py` sets `_secret_helper()`'s latch only after the
  module reference is final, closing a window where a racing thread degraded to
  exact-name-only credential resolution.

`decompose-task.py`'s sub-task loop stays sequential on purpose: each
sub-task's `record_selection` write is what the next sub-task's variety penalty
and sticky-assignment read.

Tests: `tests/unit/stage-d-parallel-scoring.test.py` (5 cases, hermetic,
fail-first proven at 1.19s against the 0.6s bound).

## [Unreleased] - 2026-09-17 - fix(workforce): refresh-stale-roles restamps role provenance so refilled roles stop re-flagging STALE

`refresh-stale-roles.py` rewrote a STALE role's `how-to.md` from the role
library and reported `REFRESHED`, but restamped `.workforce-build-state.json`'s
`artifactProvenance` for `kind=="sop"` and `kind=="dept"` rows only, never for
`kind=="role"`. `detect-stale-artifacts.py`'s fast path reads that state file
and nothing else (its own comment calls the path filesystem-blind), so the
refilled role kept its OLD `source_content_sha`, was re-classified STALE on the
very next run, and the roll's D2 completeness gate withheld the version stamp.
One box sat on a single version with 10 roles looping this way across five
consecutive rolls, every roll printing `REFRESHED` for them.

- `refresh_one()` now returns the provenance record for the bytes it wrote,
  built from the `workforce-provenance` marker `try_library_fill()` stamped into
  those bytes (falling back to the queue row's own `current` manifest sha), in
  the same record shape `build-workforce.py`'s
  `_flush_artifact_provenance_to_state()` writes for a fresh build.
- `_apply_state_restamps()` merges role restamps in the SAME atomic build-state
  write as sop/dept, so content and provenance can never land separately.
  `artifactProvenance.personas` and every unrelated state key are untouched.
- A role refreshed with no establishable sha counts against the completeness
  contract instead of being reported as a clean refresh.
- ONE LIBRARY PER DRAIN: `create_role_workspaces.py` resolves the role-library
  with different precedence than this consumer does (it probes the INSTALLED
  skills dir; the consumer probes the directory it was run from), so a drain run
  from any other tree refilled `how-to.md` out of a different library than the
  queue it was consuming, producing `library_fill produced no usable content`
  for exactly the roles the running tree had added. The consumer now pins
  `ROLE_LIBRARY_PATH` to its own resolved `SKILL_DIR`, which an explicitly-set
  operator value still overrides.
- `tests/unit/refresh-stale-roles.test.sh` gains scenarios 17-22: end-to-end
  refresh-then-`detect-stale-artifacts.py`-says-CURRENT, the sha landing in both
  the marker and build state, a control proving sop/dept/persona records survive
  byte-identical, dry-run restamps nothing, and the library-pin pair.

## v22.0.31 — durable jq resolution on container boxes

- The container image does not ship `jq`, and a distro-installed `jq` vanishes on
  container recreate. Under `set -euo pipefail` that aborts the affected script
  with rc 127 — `resume-workforce-build.sh` exited with "jq not installed -
  cannot parse state", so a client whose interview was COMPLETE could never have
  their workforce built.
- `~/.openclaw` is a persistent bind mount on container boxes, so a static jq at
  `~/.openclaw/bin/jq` survives recreate. The seven jq-dependent production
  scripts now prefer PATH's jq and fall back to that persistent copy
  (`/data/.openclaw/bin` also probed for the VPS layout).
- Chosen over hand-translating ~80 jq expressions in resume-workforce-build.sh:
  prepending a PATH entry cannot change filter semantics, whereas a mistranslated
  filter would break builds silently across the fleet.
- Scripts patched: resume-workforce-build.sh, verify-zhc-standard.sh,
  verify-library-gate.sh, send-presentation-dept-welcome.sh, verify-wiring.sh,
  closeout-readiness-watchdog.sh, interview-nudge-cron.sh.


<!-- U14 (A-U14, master-spec v2 §A.1.8) — RETROACTIVE BACKFILL, added 2026-07-15. Before this backfill this CHANGELOG's newest entry was v17.0.38 (2026-07-05) and a search for "persona_blend" returned ZERO hits: the blend engine's own skill changelog never mentioned persona_blend.py, W7, P4-01, or P4-02, even though the work had already shipped to `main` and skill-version.txt had moved on to v19.1.0 / v19.66.0 / v19.67.0 (and, by the time of this backfill, v20.0.49) — the CHANGELOG had gone stale relative to skill-version.txt while real feature work kept landing. The three entries immediately below are added out of chronological order (v19.x precedes the existing v17.0.38 entry) because they document work that shipped to `main` AFTER v17.0.38 but was never recorded here; each entry's version, date, and commit hash is git truth (`git log`/`git show` on this repo's history), not reconstructed from memory. No historical entry below this backfill block is altered. -->

## [23.0.0] - 2026-08-17 - fix(interview): repair the interview-completion path — nine defects that stranded finished interviews

An owner could answer every question and still never reach a built workforce.
Nine independent defects on the completion path, each individually capable of
producing the same client-visible symptom ("I finished the interview and nothing
happened"), fixed together because they compound.

**D1 — hard `jq` dependency under `set -euo pipefail` (`update-interview-state.sh`).**
`jq` is not in the OpenClaw container image and has vanished from boxes on
container recreate. Absent, the shell aborted with **rc 127 before the write
landed** — not a soft degradation. Two client-visible failures: every
per-question progress stamp died, freezing `interviewProgress.lastQuestionNumber`
at its last pre-breakage value while the client kept answering; and `--complete`
died *after* the evidence gate had already PASSED, so a genuinely-complete
interview never got `interviewComplete`. De-jq'd the whole client-facing path:
`apply_interview_stamp()`, the `--complete` combined write, and all six remaining
reads (a new `state_read()` helper mirrors `jq -r '<path> // <default>'`,
including jq's treatment of `false` as absent). `python3` was already a hard
dependency of this script — the deferred spool, the phases parser, and
`lib-interview-rate-limit.sh` all require it and all run *before* any jq call —
so this removes a dependency rather than adding one. Verified with jq genuinely
absent from `PATH`: rc 127 → rc 0, `lastQuestionNumber` written as an int.
`resume-workforce-build.sh` / `record-dept-decision.sh` still use jq (~100 call
sites, same disease) — deliberately out of scope, follow-up work.

**D2 — the transcript resolver never probed where the conversational lane writes
(`_interview_transcript.py`).** `candidate_bases()` stopped after the two
`<workspace>/company-discovery/` paths, but the Telegram/agent interview logs
answers to the **master-files tree** (`~/Downloads/openclaw-master-files` on Mac,
`/data/openclaw-master-files` on VPS, `MASTER_FILES_DIR` when overridden), and
the Command Center probes a **flat `<workspace>/` fallback** its own
`answersFilePath()` accepts. A fully-answered interview therefore reported
"transcript not found", which the gate treats as unverifiable → `exit 87`,
forever. Both locations added; the list is now a strict superset of every
writer's, with existing entries keeping their exact priority.

**D3 — the mandatory-field gate was unsatisfiable on the web lane, the only lane
clients use (`qc-interview-completion.py`).** `ownerChat` and `agentName` are box
plumbing, not interview answers: the owner is never asked for either, nothing on
the web path populates them, and `ownerChat` is seeded as the integer `0`
(`backfill-build-state.py`) — which is **falsy**, so a field that WAS present read
as missing. A client who answered everything hard-failed on
`Missing mandatory fields: ownerChat, agentName`. Both are demoted to a
`plumbing` WARNING (still named, so an unconfigured box gets follow-up).
`companyName`/`industry` are now satisfiable by answered-transcript evidence like
every branding field. `departments[at-least-one]` now also accepts a recorded
`canonicalReconciliation.decisions` **yes** — on the standard-first/web lane
`departments[]` is deliberately not materialized until the apply-diff build runs,
so an owner who explicitly kept departments still presented an empty array and
failed for a decision they had in fact made. `no`/`later` deliberately do not count.

**D4 — the grading standard was chosen by the last stamp alone.**
`is_structured_web_interview()` reads exactly one field —
`interviewProgress.lastQuestionAskedBy` — so *who stamped the final answer*
decided how the entire interview was graded. Answered-everything hard-failed in
**both** directions on any mixed-channel interview: a fully-covered web deck whose
last answer came back via Telegram was graded on raw count (~19 blocks, below the
25 floor); a rich 25-35 question conversational interview whose last stamp
happened to be `interview-web` was graded on deck coverage it never matched.
Check #1 now grades on **either satisfied standard** and hard-fails only when
neither is met. Both standards keep full strength: coverage still requires every
REQUIRED canonical question answered with substance, and the conversational chain
is untouched — including the ABSOLUTE `>36` ceiling, the 25-35 band, and the
24/36 borderline soft fail (which the mixed-channel branch inherits).

**D5 — `INSTRUCTIONS.md` ordered a hand-write that bypassed the evidence gate.**
Moment 1 listed `interviewComplete: true` / `interviewCompletedAt` among the
fields the orchestrator must write by hand — walking straight around the one
chokepoint that requires QC evidence. The resulting failure is silent and
terminal: `interviewComplete: true` alongside `interviewQc.status: fail`, which
every build lane refuses, while the nudge cron (which self-removes the moment
`interviewComplete` flips true) has already torn itself down. Nothing nudges,
nothing builds, nothing reports why. Both fields removed from the hand-write
list, with an explicit prohibition and instructions for handling an `exit 87`
refusal. Two downstream sentences that contradicted the new rule were corrected
in the same pass.

**D6 — rate-limit amplifier.** The `--complete` budget of 3/hour is consumed even
when the evidence gate REFUSES, and a refusal is exactly what a client retries.
An owner refused three times — for a cause they cannot see and did not create —
was then locked out for a full hour *even after the fault was repaired*. Raised
to 6, still far below the 60/hour ordinary-submission budget, still
env-overridable.

**D7 — `CHECK_SHARED_HOST` compared a URL against a bare hostname
(`send-interview-link.sh`).** Its only caller passes `"$DASH"`, a full URL, so
`host in ("localhost","127.0.0.1")` was never true and the box-own-CC branch was
**dead code for every input**. A genuine localhost dashboard was classified
"shared", sent down the gate-status probe, failed to verify, and degraded to the
Telegram-native invite — so boxes with a working local Command Center stopped
handing owners the web link at all. Now parses the hostname with `urlparse`
(handles scheme-less `host:port`, and treats `::1` as the loopback it is).

**D9 — the recovery lane still demanded a strict `pass`
(`resume-workforce-build.sh`).** Every other gate had been reconciled to
"`pass` OR `needs-review`", and nothing anywhere promotes `needs-review` → `pass`.
So a `needs-review` interview was refused by the one lane built to rescue it, and
refused again on every subsequent cron fire — a permanent silent strand for a
client who had actually finished. `fail`/`pending` still block (`--complete`'s own
evidence gate refuses those with `exit 87`).

**Test fixture repair (not a production change).**
`test-qc-question-count-structured-coverage.py` had been **red since the day it
was written**: one shared fixture builder hardcoded `lastQuestionNumber: 11` for
every case, so U1 (19 blocks) and U4 (29 blocks) tripped the counter-vs-transcript
disagreement HARD FAIL and never reached the logic they assert. The disagreement
guard predates the test (2026-06-10 vs 2026-07-30). Each case now carries a
counter consistent with its own transcript, and a new **U6** pins the guard
directly: the same 29-question transcript that PASSES in U4 must HARD FAIL when
the counter is frozen back to 11. The guard is not weakened anywhere — it keeps
full production strength and remains covered by
`test-interview-completion-evidence-gate.sh`.

**Deliberately NOT changed:** the counter-vs-transcript disagreement hard fail
(2026-07-30 anti-fabrication decision), the jargon / no-fabrication /
decline-provenance checks, the absolute `>36` ceiling, the 25-35 standard, and
the workspace-override path split (`detect_platform.py` / `paths.ts` mirror the
skill's two hardcoded branches BY DESIGN — fixing the scripts alone would create
a new split; it needs one shared resolver applied in lockstep).

## [v22.0.26] - 2026-08-14 - fix(presentations): close the sixth bypass — owner-skip anchor (Trust Boundary Increment 2)

`build_deck.py:_owner_skip_approved()` waived 13 gates (AF-IMAGE-QC-VISION,
AF-OCR-READBACK, AF-CANONICAL-RENDER-BYPASS, AF-LOCAL-CANVAS,
AF-DECK-TYPE-UNSET, AF-MODE-UNSET, AF-STYLE-UNPICKED, AF-STYLE-DOUBLECHARGE,
AF-PRIORITY-SHIFT, INTAKE-INTERVIEW, plus AF-COPY-QC/AF-PROMPT-QC/AF-HARMONY
via `run_signature_deck.py`) based on an unsigned, agent-writable dict in
`process_manifest.json`, validated only on `owner_approved==True` plus four
non-empty strings — there is no adversary-unwritable anchor in this codebase,
so a real cryptographic signature check was not an option. Fix: (1) a real
friction floor — `reason` must be >= 8 real characters and `timestamp` must
parse as a real ISO-8601 date/time, killing the one-line copy-pasted PoC
shape outright; (2) a blanket-skip signature reused across more than 2
distinct `af_code`s in one manifest disqualifies every record sharing it —
a per-gate reason is required; (3) mandatory, unconditional disclosure —
every consumption AND every rejected attempt is printed to stderr and
appended to a new, code-owned ledger key, `process_manifest.json
["owner_skip_events"]`.

Independently reproduced (fresh sandbox import of `build_deck.py`, both
trees, no fixture): a 13-gate self-approval with `reason="x",
timestamp="t"` waives **13/13 gates on the unmodified pre-fix module**
(`origin/main`) and **0/13 on the fixed module**; the identical 13-gate
approval with distinct, substantive per-gate reasons and real timestamps
still waives **13/13 on both** — the legitimate-operator path is
unaffected. Regression-checked: `tests/` (presentations scripts) — same
build_deck.py swapped for the pre-fix version in place, same suite: 646
passed, 2 skipped, 6 failed both before and after (byte-for-byte identical
failing test names) — zero regressions.

Scope note: ~10 other independent reimplementations of "read
owner_skip_approval from process_manifest.json" exist elsewhere in this
scripts/ directory (canonical_render_guard.py, delivery_gate.py,
ghl_media_push.py, phase_verifiers.py, presentation_job/curate.py,
prove-deck.py, qc_generator_guard.py, ...) — out of scope for this named
function/bypass, flagged here for a future sweep.

## [v22.0.25] - 2026-08-14 - fix(wi-11): make --sops-only a real, responsive acceptance gate

QC-WI-11 was re-scored PASS->FAIL: its binary acceptance criterion
(`python3 scripts/sync_check.py --sops-only 2>&1 | grep -c "HIGH"` must return
0) was unconditionally satisfiable, for two independent reasons — `main()`
never read `--sops-only` out of argv (it was silently swallowed and the
script ran its normal full lockstep check regardless), and the literal string
"HIGH" appeared nowhere in the script's output, so the grep returned 0
whether the SOP corpus was pristine or had every HIGH-severity fix reverted.
Fix: `--sops-only` is now a real, recognized flag running three independently
mechanical checks over `sops/*.md` (phantom-symbol, stale-repo-path,
unresolved-registration), each finding reported at severity HIGH; any
unrecognized `--flag` is now a FATAL exit-2 usage error instead of a silent
no-op. Independently reproduced on a from-scratch sandbox copy (never the
live checkout): confirmed the unmodified pre-fix `sync_check.py` reports
"IN SYNC" / exit 0 / `grep -c HIGH` == 0 on a tree with SOP-NORTHSTAR-00's
registration marker reverted to "PENDING Agent W3" and SOP-IMG-01's shipped
renderer path swapped for a nonexistent one — a false PASS on sabotaged
input; the fixed `sync_check.py`, same sabotaged tree, correctly reports
2 HIGH findings and exits 4. Regression-checked: `--json`, plain (no-flag),
and unknown-flag-rejection behavior all still work correctly.

## [v22.0.24] - 2026-08-14 - fix(presentations): kill the deck-type routing bypass, fix requester/legacy-field resolution against the REAL nested ledger shape

A real client intake could not reach the 36-phase deck engine at all for
either `from_scratch` or `signature` presentation types: `cmd_next` derived
`presentation_type`/`requester_chat_id`/`client_name` against an assumed flat
ledger shape instead of the real nested `intake_ledger.json` shape the driver
itself writes, so the very next bare `--next` call after answering
`presentation_type` crashed with `AF-MODE-UNSET` (`presentation_type {...} is
not one of (...)`) before a single question of the standard-mode interview
could be asked. Independently reproduced against the real, unmodified
`deck-intake-driver.py` (fresh process per turn, no fixture): pre-fix, turn 3
(`--next` immediately after `--answer presentation_type from_scratch`) exits
1 with `AF-MODE-UNSET`; post-fix, the identical fresh-process sequence exits
0 and returns the `standard_mode` question, for both `from_scratch` and
`signature` presentation types. `run_signature_deck.py` is also no longer
silently bypassed by deck-type routing, `requester_chat_id` now persists into
`intake.json` at dispatch time instead of defaulting silently, and
`cmd_next` flattens nested ledger entries before `derive_legacy_fields()` so
the derivation never runs against a dict-shaped answer wrapper again.
Verified against the real 36-phase engine via `presentation-canonical-entry.sh`:
both presentation types now genuinely dispatch and correctly BLOCK at
P-CONVERTER pending agent-authored `slides` content — the documented boundary
of a driver-only CLI reproduction with no content-authoring agent in the loop,
not a regression. `tests/unit/presentation-deck-intake-driver-workspace.test.sh`:
9/9 PASS, zero regressions.

## [v22.0.17] - 2026-08-13 - fix(send-interview-link): shared-dashboard tenant verification (shared-dashboard incident)

A client (box #39, Contabo) clicked their AI Workforce Interview link
(`https://<client>.zerohumanworkforce.com/interview`) and the page flashed the
interview then jumped straight to the Command Center dashboard. Root cause:
that hostname is served by the OPERATOR's SHARED Command Center deployment
(the single CC serving every client dashboard), whose interview-state
endpoint was hostname-blind and answered from the OPERATOR's own canonical
interview files — a fresh client was told `interviewComplete: true` and the
interview page's own redirect (`interviewComplete -> /`) bounced them to the
dashboard. They had zero interview answers; they were never served their own
interview.

This entry fixes the SKILL side so no future client hits the class:
`send-interview-link.sh` now NEVER emits an unverifiable web link. When the
dashboard host is the shared/operator CC (any non-localhost
`<client>.zerohumanworkforce.com`), the script verifies that host's
`/api/interview/gate-status` answers `interviewComplete: false` for this
company BEFORE sending; on mismatch or unverifiable it FAILS to the
Telegram-native reply-here invite instead of sending the broken link. A
`localhost`/`127.0.0.1` dashboard (the box's OWN CC, reading this same state
file) is exempt — the state read above is authoritative. New env:
`INTERVIEW_GATE_URL` overrides the base used for the check (defaults to the
dashboard host). Backed up as `send-interview-link.sh.bak-client-skill23-fix-20260813`.

The COMMAND CENTER side of the fix (tenant-scoped `/api/interview/state` +
`/api/interview/gate-status` + turn relay to the client's own gateway +
migration 125) lives in the command-center repo and is deployed on the
operator box; a future shared-CC deploy picks it up from there.

## [v21.7.2] - 2026-08-03 - feat(dept-floor): register master-orchestrator as the 24th mandatory department, floor 29 -> 30

Operator ruling: department-naming-map.json's `mandatory` block gains
`master-orchestrator`, the 24th mandatory id. build-workforce.py's
`generate_departments_json()` has always unconditionally PREPENDED the
`dept-ceo` / `departments/master-orchestrator` Command Center board column
ahead of every client's selected departments — no industry gate, no decline
path, not derived from `selected_departments` — and
`templates/role-library/master-orchestrator/how-to-use-this-department.md`
has always documented it as a real client department folder. Only
department-naming-map.json omitted it, so department-floor.py's on-disk floor
check never expected or counted it. Registering it closes that gap: the
on-disk floor department-floor.py enforces moves from 28 mandatory + 6
universal-primary = 29 to 24 mandatory + 6 universal-primary = 30.

master-orchestrator is FLOOR-VERIFICATION-ONLY. It is deliberately excluded
from the BUILD-TIME / interview-declinable canonical set:
build-workforce.py's `load_canonical_floor()` and
`scripts/qc-assert-repo-consistency.py`'s `floor_dept_ids()` both filter it
back out of the naming map's 24 mandatory ids immediately after reading them,
because it is never offered as an interview yes/no/later decision and is
provisioned outside `selected_departments` — every other call site in
build-workforce.py that touches it (`create_department_workspace`,
`add_agent_to_config`, `_resolve_prior_chosen_entries`,
`generate_departments_json`) already special-cases
`dept_id in ("ceo", "master-orchestrator", "dept-ceo")` on that assumption.
So the buildable/declinable floor `reconcile_canonical_floor()` /
`apply_vertical_packs()` actually union in stays 23 mandatory + 6
universal-primary = 29, unchanged by this ruling.

Also fixed as part of this reconciliation: the Issue #10 forbidden-stale-
floor-literal CI guard in `qc-assert-repo-consistency.py` had inverted itself
— it hardcoded `"currently 29"` / `"primary = 29"` as FORBIDDEN, blocking the
number that had been correct since v2.6.2 (funnels), while the genuinely
stale `28` framing went uncaught. Replaced the hand-typed forbidden list with
`_HISTORICAL_FLOOR_STATES` + a generator that derives forbidden phrasings
from every retired state EXCEPT whichever matches the LIVE naming-map count,
so the number that is correct today can never be forbidden today, and the
next floor move only requires appending the state being retired.
from 4 files to cover every doc/comment site that quotes a floor count, and
`scripts/check-floor-count-drift.py` Check 3's `-department` (hyphen-
required) regex and `ast.Constant`-only AST scan — which made `#` comments
and `"22 + 6 = 28"`-style docstrings invisible to it — are both fixed.

Client-facing fix: `INSTRUCTIONS.md`'s OPT-OUT WARNING, read verbatim to
owners during their interview, said "any of the 28: the 22 mandatory + the 6
universal-primary verticals" — corrected to the 29 actually-declinable floor
departments (23 mandatory + 6 universal-primary), with a note that
master-orchestrator is the naming map's 24th mandatory id but carries no
decision path.

Every stale doc/comment/fixture site this reconciliation touched: `SKILL.md`,
`department-floor.py`, `build-workforce.py`, `ZHC-BUILDOUT-EXPERIENCE.md`,
`qc-assert-repo-consistency.py`, `department-wiring/podcast-engine/`
(README.md + wiring.json), `department-wiring/anthology-engine/` (README.md +
wiring.json + verify-anthology-engine-wiring.py, which now derives its
expected floor count live instead of hardcoding `!= 29`),
`skill-department-map.json`, `qc-completeness.sh`, `verify-zhc-standard.sh`,
`verify-role-library.sh` (its `>=180` role-doc threshold, load-bearing and
meaningless against a ~440-role library, now derives its minimum from
`_index.json`'s own `total_roles`), `list-canonical-departments.py`, and
`build-state-schema.json` (whose `34`/`45` built/union tier numbers were
already stale before this change — corrected to `36`/`46`, both independently
verified: `36` against `templates/role-library/_index.json`'s own declared
`total_departments`, `46` as the 23 buildable-mandatory + 23 unique
vertical-pack ids a client's selection can actually reach, since
master-orchestrator is excluded from that tier for the same reason it is
excluded from the 29 buildable floor).

No client names. No secret values. No Anthropic model added, removed, or
substituted.

## [v20.0.93] - 2026-07-21 - fix(floor-fill): the UPDATE path re-created industry-gated departments on every box, on every update

PR #692 grandfathered `listings` as pre-2026-06-28 residue, which unblocked the
guard. It did not explain four boxes whose ENTIRE 36-department tree was created
fresh on 2026-07-20 (`mtime == birthtime`) while running the POST-demotion naming
map (2.6.2) — `listings` included. Those were not residue. They were being
re-created, live, by the update path.

ROOT CAUSE — the fill chain never consulted the naming map at all:

    update-skills.sh
      -> migrate-existing-workforce.sh --apply           (Step 2b)
         -> detect-stale-artifacts.py                    (verdict from
            templates/role-library/_index.json ONLY)
         -> make-gap-from-staleness.py                   (every MISSING role
            becomes a gap item)
         -> floor-fill-driver.py --apply                 (mkdir'd the department)

`detect-stale-artifacts.classify()` walks EVERY key in the role library and marks
anything the box has no built copy of `MISSING`. The role library ships all 36
departments, industry-gated ones included, and has no concept of vertical packs,
declared industries, or owner declines. So all five `listings` roles classified
MISSING, reached the gap-map as their own `kind: "role"` items, and the driver
created the department for them.

`make-gap-from-staleness.py` dropping `kind: "dept"` items never prevented this —
the department is reconstructed implicitly from its ROLE items — yet
`floor-wipe-fix-guard.yml`'s own header asserted the opposite ("a department that
is entirely absent was invisible to it"). That false premise is corrected in the
workflow.

Observed impact: `listings` present on 30/30 reachable boxes, including
`rescue-<client>`, whose build-state records an OWNER DECLINE of all six
universal-primary verticals and an operator-signed 18-department subset floor —
it still carried all 36.

THE FIX — `floor-fill-driver.py` now asks `vertical-derivation-guard.check_add()`
(the repo's existing refusal primitive, which reads `department-naming-map.json`
and nothing else) before creating a department that is ABSENT from disk. No new
list of industry departments is introduced anywhere; T7 of the new suite fails
the build if one ever is. Declared-set resolution is fail-closed and mirrors the
guard's own audit path: `--declared-packs`, then
`verticalPacks.detectedPacks`, then a `--core-answers` re-derivation, then EMPTY.

SCOPE, deliberately minimal:
- ONLY absent departments are gated. A department already on disk is filled
  exactly as before. This tool NEVER removes a department — cleaning up existing
  residue stays an owner decision.
- Canonical/mandatory departments and universal-primary verticals are never
  gated (`check_add` allows all of them).
- A refusal is a POLICY SKIP reported under `depts_vertical_gated`, rc 0, and is
  NOT counted as an unfilled gap — it must not turn every fleet update into
  `WORKFORCE-PROVISIONING INCOMPLETE`.

`scripts/test-floor-fill-vertical-gate.sh` (13 checks) is the permanent lock and
is wired into `floor-wipe-fix-guard.yml` as its fifth suite. T1 is fail-first:
against the pre-fix driver it reports `'listings' WAS created on a box that
declared no vertical`. Its invocation uses only flags the pre-fix driver also
accepted, so the fail-before is behavioral, not an argparse error.

## [v20.0.86] - 2026-07-21 - fix(vertical-guard): pre-2026-06-28 provisioning is no longer judged by the classification that replaced it

`vertical-derivation-guard.py` excluded universal-primary departments using the
CURRENT `department-naming-map.json`. Commit `b3e25876` (v14.28.1, 2026-06-28)
removed `universal_primary` from `real-estate`/`listings`, and before that commit
`apply_vertical_packs` PHASE 1 added every pack's primary to every client
unconditionally — so `listings` was universal FLOOR for every client built
between `1691b43e` (2026-06-02) and `b3e25876`. The forward-only fix left that
residue on disk fleet-wide, and the guard then read it as an undeclared vertical:
Command Center refresh went FATAL (rc=3 -> `fail_install`) on 28 of 30 reachable
boxes.

Adds `universal_primary_history.demotions[]` to the naming map (v2.6.2 ->
v2.7.0): a dated, per-department, commit-attributed record of every
`universal_primary` flag that was later removed. The guard grandfathers a
department ONLY when a well-formed row covers that exact id AND the box produces
its own dated witness (`verticalPacks.appliedAt` naming the dept = `direct`;
department-directory birth time = `filesystem`; `buildCompletedAt` /
`closeoutStartedAt` / `closeoutCompletedAt` / `commandCenterCompletedAt` =
`build-window`) predating the demotion by more than a 14h timezone safety margin.
No witness -> still rc=3. A build record naming the dept as added at/after the
demotion refuses the grandfather outright (`POST_DEMOTION_ADD`). Malformed,
wildcard, still-universal, and unknown-department rows are ignored WITH a
warning. `check_add()` ignores the table entirely — grandfathering never
authorizes a new add.

Residue is never silenced: `grandfatheredDepartments[]` (with witness +
strength), `warnings[]` (incl. `NO_DECLARATION_RECORD`) and `residueSummary` go
into the Phase-3b receipt and stderr on EVERY run, and `run-full-install.sh`
re-logs them at WARN on the PASS path.

Tests: `test-vertical-derivation-guard.sh` 26 -> 44 checks; cases (c)/(d)
tightened from bare `rc=3` to the named refusal + missing-record report. Measured
read-only across all 30 reachable boxes: PASS 21 (was 2), FAIL 9 (was 28), no box
that should fail now passes.

## [v19.67.0] - 2026-07-12 - feat(skill23): P4-02 step 7 — synergy blend directive gains the TASK-persona slot (backfilled by U14)

Merge commit `7dde7c5f` ("Merge P4-02: synergy directive task slot into main"), feature commit `57bacf5d`. The dual-persona content system combines a PERSONA SIDE (audience voice + topic expertise, from W7) with a TASK SIDE (the persona matched to the work) — the task side was computed and returned in the bundle but never reached the writer's instruction. `persona_blend.py::build_blend_directive` gains a fourth synergy slot: a `task_persona_pid=` arg appends "The task-side persona is **W** — apply ITS process and decision method to execute the work," content-gated so it never fires when the task persona is the same id as voice/topic (already covered). `build_bundle` reorders so `build_task_personas` runs before the directive is composed; the primary (first non-mechanical) task persona populates slot 4. Bundle shape, confirm-gate, audience resolution, and the back-compat `persona_id` mirror are unchanged. Tests: `23-ai-workforce-blueprint/scripts/test-p4-02-synergy-directive.py` (10 fail-first checks). Existing W7 matcher suite stays 46/46. Ref: P4-02.

## [v19.66.0] - 2026-07-12 - feat(persona): P4-01 — persona matching + book-to-persona (strengthen) (backfilled by U14)

Merge commit `a57ba913` ("Merge feat/p4-01-persona-match-strengthen into main"), feature commit `17f86e06`. Adds a 20-case persona-match regression corpus (`23-ai-workforce-blueprint/scripts/testdata/persona-match-regression-corpus.json`), grounded in the real shipped 99-persona catalog, gated at ≥90% by `test-persona-match-regression-corpus.py`. Building the corpus surfaced a real match-quality defect in `persona_blend.py::_tag_hit`: its docstring promises substring-containment matching for "long tokens (≥5 chars)," but only the QUERY-side stem was length-gated — a short TAG-side token (e.g. `a`/`b` from `a-b-testing`, or `hr` from `hr-leaders`) is a trivial substring of almost any long query word, so those tags silently won matches against semantically-unrelated requests (measured: 84 of 99 personas' audience/topic tags in the live catalog carry a ≤2-char hyphen-split token). Fixed by gating BOTH sides at ≥5 chars. Pre-fix the corpus scored 17/20 = 85% (below gate); post-fix 20/20 = 100%, with the existing 46-test persona-blend suite unchanged at 46/46. Also adds match-score-distribution logging (`log_match_score()` / `match_score_distribution()`, best-effort append-only JSONL, never raises) wired into `build_bundle()`, plus an end-to-end book-to-persona-write → matcher-read round-trip proof (`tests/unit/p4-01-book-to-persona-matcher-selectable-e2e.test.py`). New CI: `.github/workflows/persona-blend-match-quality-guard.yml` — the first workflow to run `persona_blend.py`'s own test suite at all. Ref: P4-01.

## [v19.1.0] - 2026-07-09 - integrate(release): voice-first persona-blend matcher (Skill 23) + schema-1.3 catalog enrichment (Skill 22) — introduces `persona_blend.py` (W7) (backfilled by U14)

Merge commit `22a18aa7`, feature commits `4742773c` (W7 build) + `41fa0e05` (W7 QC 8.3→ fixes). Introduces **`23-ai-workforce-blueprint/scripts/persona_blend.py`** — the voice-first audience+topic BLEND matcher (operator-confirmed design, 2026-07-08). Voice is decided FIRST: resolve the audience from the client ICP (`company-config.json` / `SOUL.md`), pick an AUDIENCE persona + a TOPIC persona over the whole catalog via `audiences[]/topics[]/voice_style{}/usable_as[]` (no static voice library), and BLEND — write in the audience's voice, carry the topic's expertise; COLLAPSE to one persona when it covers both. Decomposes the job into up to 10 TASK personas (reuses `decompose-task.combined_select`). ALWAYS-confirm / ASK-when-unsure doctrine: single ICP → confirm prompt; multiple/none → ASK "What audience are we dealing with?"; never fabricates an audience. `blend_directive` carries the mandatory, non-removable "STYLE-INSPIRED, NEVER IMPERSONATION" `GUARDRAIL_CLAUSE`. Emits the persona-bundle SUPERSET (`resolved_audience`, `confirm_required`, `voice{}`, `blend_directive`, `task_personas`, `rationale`, `funnel`, `fallbacks`) with the single-persona mirror keys preserved for back-compat. `persona-selector-v2.py` wired with `--blend`/`--topic` flags; default `select`/`--combined`/mechanical paths byte-unchanged. Tests: `test-persona-blend-matcher.py`, 42 assertions (31 initial + 11 from the QC-fix pass: word-wise content-intent detection so short signals like `ad`/`post` no longer false-positive as substrings of `read`/`compost`; honest `None` topic-match rationale instead of a misleading 0-signal "match"; no premature multi-audience voice pre-commit before the operator confirms). Ref: W7.

## [v17.0.38] - 2026-07-05 - feat(persona): wire multi-persona decomposition + SOP persona-slots (matcher side — DEP-4, F3.7 + F3.9)

<!-- DEP-4 relands on `main` after DEP-3 (v17.0.37) via a repo-wide `/version` roll to v17.0.38: skill 23's `skill-version.txt` is coupled to the repo-wide onboarding `/version` in LOCKSTEP via `bump-version.sh` (one of the 11 markers in `scripts/version-markers.json`), so clearing the skill-23 content-change gate G3 requires this bump — it is a version roll, NOT a repo release (rides the existing merge-train doctrine; the annotated tag is cut later by the consolidated wave release). -->

Wires the decomposition + SOP-slot matcher path that was BUILT but UNWIRED (F3.7),
and adds the SOP-declared per-step persona-slot contract (F3.9). Matcher side only;
the Command-Center wiring (migration, dispatcher, kanban chips) lands in DEP-5, and
the CODE/IMAGE craft specialists the slots resolve to land in DEP-6.

**`scripts/decompose-task.py`**
- **Live per-subtask department hints (F3.7).** `_DEPT_HINT_KEYWORDS` targets were
  remapped off the four DEAD legacy slugs to the live canonical slug whose
  `DEPT_DOMAIN_TAGS` actually pre-qualify the right pool: `creative→marketing`,
  `billing→billing-finance`, `hr→account-management`, `operations→logistics-fulfillment`.
  Every value is ALSO routed through `canonical_dept_slug()` at module load, so a hint
  can never again be non-canonical/dead. `_infer_dept_hint` is now CALLED in
  `select_for_subtask` (`dept = hint || caller_dept`) — previously defined and never
  invoked, so every sub-task scored under the single caller department.
- **SOP persona-slots are authoritative (F3.9).** `combined_select(..., slots=[…])`
  SKIPS text decomposition and uses the slots as the sub-task list: one
  `select_for_subtask` per slot with `task_category` FORCED to the slot's category
  (pins the craft floor + primary-domain bonus deterministically), the task audience
  folded into each slot's Layer-5 query (`audience_from: task`), and the slot label
  carried into the plan / `task_subtask_persona` rows (+ additive `slot` column, with an
  idempotent `ALTER TABLE` so an older CC-migrated table gains it). `--slots` CLI added.
- **No-naked guarantees (F3.9 → F3.1).** A `required: true` slot that returns no match is
  backfilled with `DEFAULT_PERSONA_FALLBACK` (`blackceo-house-voice`, Q2) so a required
  slot is never empty; a mechanical sub-task keeps `no_persona_required: true` but now
  carries `governance_persona_id` (`covey-7-habits`, `GOVERNANCE_PERSONA_FALLBACK`, Q1).

**`scripts/persona-selector-v2.py`**
- **Single-source mechanical gate (F3.7 sub-gap 3).** The inline shell-command gate in
  `main()` now calls the shared `is_mechanical` classifier (`shared-utils/mechanical-gate.py`),
  ending the divergence between the selector and the decomposer's copies. The whole-task
  gate passes NO delivery verbs (a task that merely mentions "deploy" is not persona-free);
  only decompose's per-subtask gate adds `DELIVERY_VERBS`. Mechanical output now carries
  `governance_persona_id` (Q1). `--sop-slots` pass-through added to the `--combined` path.

**`scripts/test-decompose-slot-and-hints.py` (new)**
- Hermetic contract lock (no live persona DB touched): T1 every dept hint is a live
  canonical `DEPT_DOMAIN_TAGS` key (no dead slug), T2 mechanical gate single-source +
  delivery-verb scoping, T3 slot-driven multi-persona (forced categories, slot labels,
  audience in the content query, distinct persona per slot), T4 no-naked fallback
  (required-slot default + mechanical governance persona). Each with a NO-WEAKENING probe.

## [v17.0.37] - 2026-07-05 - fix(persona-selector): F3.5 — category-level stickiness task-signal bypass (perspective/specialty deference)

<!-- DEP-3 relands on `main` after DEP-1 (v17.0.36) via a repo-wide `/version` roll to v17.0.37: skill 23's `skill-version.txt` is coupled to the repo-wide onboarding `/version` in LOCKSTEP via `bump-version.sh` (one of the 11 markers in `scripts/version-markers.json`), so clearing the skill-23 content-change gate G3 requires this bump — it is a version roll, NOT a repo release (rides the existing merge-train doctrine; the annotated tag is cut later by the consolidated wave release). -->

Task-deference fix (DEP-3 / persona-matching overhaul). `check_sticky_assignment()`
serves ONE cached persona for the whole `(department, task_category)` key once
`last_score >= 0.5`, short-circuiting the funnel, the Layer-5 semantic stage, AND
the perspective/specialty recall bonuses. With only ~17 coarse categories, two very
different tasks collapse to the same key — e.g. "write a sales email to Black women
founders" and "write a cold email to plumbing wholesalers" both infer
`(marketing, email-outreach)` — so the second task's cached pick is served for the
first, and a lived-experience or named specialist never gets a chance while the row
is TRUSTED (anti-staleness only fires after `ANTI_STALENESS_THRESHOLD` identical
picks in a row).

`23-ai-workforce-blueprint/scripts/persona-selector-v2.py`:
- New `task_signal_bypasses_stickiness(task_text, paths)`: before serving a sticky
  row, run the two CHEAPEST task-signal detectors already in the module — both pure
  Python, NO embedding, NO subprocess, NO network:
    1. `infer_task_perspectives()` — pure-regex scan over `PERSPECTIVE_KEYWORDS`.
    2. `find_specialists_by_custom_tags()` — substring probe of the task text against
       personas' distinctive `custom[]` specialty tags.
  If EITHER fires (the task explicitly invokes a perspective LENS or names a
  distinctive specialty), stickiness is skipped for THIS task and the selector falls
  through to a fresh full-funnel selection so perspective/specialty routing gets its
  chance. The perspective probe short-circuits before the (still cheap)
  `persona-categories.json` read for the common lens case; any load error fails OPEN
  (returns False) so the check can never break the trusted fast path.
- `main()` select path: when a trusted sticky row exists AND the bypass fires, the
  sticky row is dropped and the fresh-selection response carries
  `sticky_bypassed: "task-signal"` for audit. GENERIC tasks fire neither detector →
  `breakdown.stickiness == True` fast path is UNCHANGED (added cost: one keyword scan).
- Regression guard: `scripts/test-persona-selector-sticky-task-signal.sh` —
  hermetic, heuristic, canonical persona-categories.json. Asserts (1) a generic
  content-write task keeps the trusted sticky fast path, (2) a perspective task
  ("Black women") in the SAME category is bypassed via `task-signal`, (3) a generic
  email task keeps the fast path, (4) a named-specialty task ("network marketing") in
  the SAME category is bypassed and surfaces the correct specialist.

Matcher-only; no schema, dispatch, or command-center change. `Touches: matcher only`
per the analysis. Behaviour on generic tasks is provably unchanged.

## [v17.0.36] - 2026-07-05 - feat(persona-selector): SOP-aware matching — consume the governing SOP + persona_hints (DEP-1 / F3.4-selector + F4.2)

<!-- DEP-1 relands on `main` after the Wave-1 consolidation (v17.0.35) via a repo-wide `/version` roll to v17.0.36: skill 23's `skill-version.txt` is coupled to the repo-wide onboarding `/version` in LOCKSTEP via `bump-version.sh` (it is one of the 11 markers in `scripts/version-markers.json`), so clearing the skill-23 content-change gate G3 requires this bump — it is a version roll, not a repo release (rides the existing tag per merge-train doctrine; the annotated tag is cut later by the consolidated wave release). -->

The running SOP never informed the persona match, and `sops.persona_hints` had five
writers and ZERO readers (F4.2 — the "Triad Rule: Task + SOP + Persona" was declared
but never enforced). `persona-selector-v2.py` now CONSUMES the SOP, making the match a
function of Task + SOP + Persona. This is the selector-side foundation feeding DEP-2
(command-center wiring), DEP-4, and DEP-7.

23-ai-workforce-blueprint/scripts/persona-selector-v2.py:
- New CLI inputs `--sop-slug` / `--sop-name` / `--sop-steps` / `--sop-hints`. All
  optional — with none supplied the selection is byte-identical to the pre-SOP path
  (inertness; the existing selector regression suites remain green).
- COMPOSITE QUERY: `_build_sop_match_text()` folds the SOP name + step names (+ slug
  tokens) into the task text. That composite `match_text` is the SINGLE string used for
  `infer_task_category`, Stage-C semantic retrieval, AND the Layer-5 task_fit embed —
  passing the SAME string to Stage-C and Layer-5 keeps the shared module-level embedding
  cache at ONE embed per selection (no extra API call for SOP context). A specialty named
  only in the SOP (not the task text) now drives recall.
- PERSONA-HINT CONSUMPTION (kills F4.2): `--sop-hints` (canonical persona ids from
  `sops.persona_hints`) are treated exactly like specialty recall — UNIONed into the
  scoring pool DEPARTMENT-AGNOSTICALLY and never-to-zero (only ever ADD candidates;
  non-installed ids are ignored), surfaced at the FRONT of the semantic order so the
  LLM-finalist cap cannot drop them, and reported on a new additive `funnel.hinted` key
  (the narrowing funnel counts stay monotonic, like `recalled`).
- BOUNDED BONUS: `sop_hint_bonus()` mirrors `specialty_domain_bonus` — additive-only,
  task_fit-coupled, capped at 0.30 (env `SOP_HINT_BONUS`), strictly below the specialty
  cap (0.40). A relevant hinted persona wins among otherwise-equal candidates; a stale /
  off-topic hint earns only a small nudge and CANNOT overturn a strong semantic or
  specialty signal (bound proof in the new test).
- Category is now SOP-aware (fed by the composite), so stickiness/reporting shift with the
  SOP; interaction-mode and the mechanical-task gate stay on the literal task. A `sop`
  diagnostic block is emitted when any --sop-* flag is present (observability).

23-ai-workforce-blueprint/scripts/test-persona-selector-sop-aware.sh (NEW):
- Hermetic heuristic-path regression guard: inertness (no-SOP == baseline), bound proof
  (poison hint cannot overturn a named specialist), pool union / never-to-zero + capped
  bonus, tiebreak win among neutrals, SOP-name fold-drives-recall (with control), and
  non-installed-hint-ignored. 8/8 pass.

## [v17.0.33] - 2026-07-05 - docs(persona): DEP-9 doctrine — no-naked degraded state (F3.3) + three-way persona terminology (F4.5)

Persona doctrine surgery, no code/API change. Relanded on `main` after Wave-0 (v17.0.32 / DEP-8) via a
repo-wide `/version` roll to v17.0.33: skill 23's `skill-version.txt` is coupled to the repo-wide
onboarding `/version` in LOCKSTEP via `bump-version.sh` (it is one of the 11 markers in
`scripts/version-markers.json`), so clearing the skill-23 content-change gate G3 requires this bump —
it is a version roll, not a repo release (rides the existing tag per merge-train doctrine). Enforced by
an extended CI guard.

- **F3.3 — `persona-matching-protocol.md` "What if Skill 22 is not installed?" rewritten.** The old
  wording ("No persona matching happens. The agent operates without persona guidance. **This is a valid
  state.**") normalized persona-less operation, contradicting the no-naked-tasks invariant. It is now a
  **DEGRADED** state (not a valid steady state) with two mandatory obligations: (1) attach the default
  fallback persona (`blackceo-house-voice`, the `DEFAULT_PERSONA_FALLBACK` constant — excluded from
  normal persona competition, surfaces only as a fallback; a purely mechanical task keeps its
  `no_persona_required` flag but still carries `governance_persona_id` = the `GOVERNANCE_PERSONA_FALLBACK`
  constant `covey-7-habits`), and (2) an operator-visible install nag (never client-facing). Added a
  top-of-file note declaring this protocol governs the coaching persona (concept 2) ONLY.
- **F3.3 regression guard.** `.github/workflows/persona-task-mode-wiring-guard.yml` header extended with
  group **(B2)**, and `tests/unit/persona-task-mode-wiring.test.sh` gains a (B2) assertion: the
  Skill-22-absent edge case must contain `DEGRADED` + `DEFAULT_PERSONA_FALLBACK` + a default-persona
  attachment + "install nag", and must NOT contain the old "operates without persona guidance. This is a
  valid state" wording — so the invariant cannot silently regress.
- **F4.5 — terminology surgery (doctrine text only, no API break).** `SOP-00-Owner-Task-Routing.md`: the
  ingest `persona` key is now documented as a `dept_label` / `workspace_hint` (a routing hint, NOT a
  coaching persona; the coaching persona is matched per task at runtime inside `createTaskCore`). See the
  repo-root `TERMINOLOGY.md` "Persona — three distinct meanings" section (concept 1 `dept_label`/
  `workspace_hint` vs concept 2 coaching persona vs concept 3 buyer/customer avatar) and the aligned
  wording in skill 32 `CORE_UPDATES.md` and skill 52 `SKILL.md`.

## [v17.0.32] - 2026-07-05 - feat(persona-selector): add `--strict` degradation exit code (F3.2, DEP-8)

Persona-matching-overhaul Phase-2 (DEP-8). Shell consumers (QC gates, fleet
heartbeat probes) previously could not tell a genuine task-matched persona from a
degraded selection without parsing the JSON — `main()` returned exit 0 for
NO_PERSONAS_AVAILABLE, LOW_CONFIDENCE, and mechanical `no_persona_required` alike.

scripts/persona-selector-v2.py:
- New `--strict` flag (select mode). DEFAULT (non-strict) behaviour is UNCHANGED —
  always exit 0 for any successful / mechanical / low-confidence result — so the
  Command Center's spawn contract (spawn → read JSON only) is never broken. Under
  `--strict`, the process exits 3 (STRICT_DEGRADED_EXIT) when the selection is
  DEGRADED: `warning == NO_PERSONAS_AVAILABLE`, or a fallback tier was used
  (top-level `fallback` set and/or `persona_mode == "fallback"`, forward-compatible
  with the F3.1 fallback guarantee). Under `--combined`, a naked non-mechanical
  sub-task (persona_id null, not `no_persona_required`) also trips exit 3.
- Explicitly NOT degraded (stay exit 0): mechanical `no_persona_required` tasks
  (a truthful contract, not a failure) and `LOW_CONFIDENCE_SELECTION` (a real, if
  weak, match). The nested LLM-scoring provider fallback in `layers._llm_meta`
  (Ollama→OpenRouter→Gemini) is a different concept and is deliberately not
  consulted — a healthy match may score via OpenRouter.
- stdout JSON is byte-for-byte identical between strict and non-strict; only the
  exit code differs, so a `--strict` caller still parses the same payload.
- Helpers `_selection_is_degraded` / `_combined_is_degraded` / `_strict_exit` are
  the single source of the degradation verdict.

scripts/test-persona-selector-strict.sh (new, hermetic; sandboxed empty HOME,
public-author persona set, heuristic path):
- Proves the 1↔0 / --strict↔3 matrix end-to-end (empty universe, mechanical task,
  healthy match) and asserts the stdout payload is identical strict vs non-strict.

## [v17.0.27] - 2026-07-05 - fix(Presentation department — the gold-standard template): T-presentation-dept hardening pass (FIX-PRES-01..09)

Nine hardening fixes to the presentation department (the gold-standard enforcement template) from the skills-analysis master fix-plan. No behavior change on a healthy governed run; every change closes a silent-bypass / stale-state / board-invisibility seam.

- **FIX-PRES-01 (P1)** — `QC_SKIP_PRESENTATION_DEPS=1` no longer silently bypasses the GATE-1 runtime-deps hard gate on a live run. `presentation-canonical-entry.sh` deps_check removes the bare env short-circuit: a LIVE run may skip ONLY via a logged `owner_skip_approval` token; the env var is honored ONLY with a `.test-context` run-dir marker, and every honored bypass (env-test OR owner-token) appends a `dep_gate_bypassed` audit record to `working/checkpoints/process_manifest.json`. Mirrored in `qc-completeness.sh` (a honored bypass logs a loud `DEP_GATE_BYPASSED` line + JSON artifact, never silent).
- **FIX-PRES-02 (P2)** — `update-skills.sh` now runs an idempotent, fail-soft "presentation deps converge" step (mirrors install.sh Step 6.5: Mac brew poppler + NONINTERACTIVE LibreOffice cask + pip --user reportlab/python-pptx; VPS reassert script) with a hard end-of-update warning when any of the four deps is still missing — a Mac box predating install.sh Step 6.5 no longer refuses every deck build at GATE 1 forever.
- **FIX-PRES-03 (P2)** — new GATE 1b in `presentation-canonical-entry.sh` asserts the Skill-48 `ghl_media` module is importable (else resolved-path existence) BEFORE any paid Kie render, exit 8 `PRESENTATION_GHL_MODULE_MISSING`, owner-token skippable — a deck no longer renders on paid credits then dies at delivery.
- **FIX-PRES-04 (P2)** — `create_role_workspaces.py` scripts-copy filter now includes `.sha256` and `.pdf` (always-overwrite like `.py`/`.sh`) so `CANONICAL-RENDERER-PIN.sha256` and `STANDARD-presenter-speech-layout.pdf` reach the materialized department; GATE 3's hash-pin no longer silently disarms.
- **FIX-PRES-05 (P2)** — `test_cc_contract.py` replaces the hardcoded operator-machine session path with env-driven `CC_VALIDATION_TS_PATH` (unset → skip); `qc-assert-no-client-names.sh` gains the dash-separated session-path spelling of the operator home as a banned token (the form that evaded the slash-only ban) so the class cannot ship again. (The bare username is deliberately not an always-on token — it is the literal each skill's own leak-detection already scans for.)
- **FIX-PRES-06 (P2)** — `cc-compat.json` Skill-51 note rewritten to current scope (methodology layer that DOES card via `cc_board.py` and depends on the CC presentations done-gate — task-PATCH `{phase_id,status,process_certificate_sha}`); records the done-gate was introduced in CC v4.56.0 and is guaranteed at the pinned minVersion v4.59.1.
- **FIX-PRES-07 (P3)** — `run_signature_deck.py` fails CLOSED when `phase_verifiers.py` is missing beside the runner AND the phase is in the governed verifier set; a degraded pass is allowed ONLY under an explicit test/CI marker (`PRESENTATION_ALLOW_DEGRADED_VERIFIERS=1` / `CI` / `OPENCLAW_TEST` / `.test-context`).
- **FIX-PRES-08 (P3)** — CC card is opened at the runner's Phase-0 pre-flight (`_board_ingest_preflight`, idempotent; build_deck render-begin reuses the stamped `cc_task_id`) so pre-render phases are board-visible and a pre-render death still lands a card; new `cc_board.py --reconcile <run_dir>` (and in-process `reconcile()` from the end-of-run visibility check) replays a transport-failed advance so a delivered deck is never stranded at `in_progress`.
- **FIX-PRES-09 (P3 bundle)** — (i) `build_deck._sp_prover` gains `skills/51-signature-presentation/scripts` + `/data`/`~` `.openclaw/skills` candidate roots so a materialized dept tree can find Skill 51; (ii) legacy renderer pair already retired on main (no-op, verified); (iii) presentations dept agent gets a per-dept tools allow-list (`tts,exec,read,write,edit,web_fetch,web_search`) WITHOUT `image_generate`/`video_generate`/`music_generate` — its imagery goes through the governed kie pipeline, not the free-form built-in; (iv) reassert-presentation-deps cron dropped from a `*/15` furnace to a daily `0 4 * * *` backstop, with event-shaped self-heal on the GATE-1 deps-missing path; (v) stale comments corrected to the 9,000-char floor / manifest v23 (`qc_generator_guard.py`, `phase_verifiers.py`) and the retired 5,000-char floor added to `retired-doctrine-patterns.json` (Guard B).
## [v17.0.29] - 2026-07-05 - fix(funnel copy scoring + persona wiring): T-funnel-copy-engine (Wave-0 merge-train)

Funnel copy quality + persona grounding hardened in the full-funnel pipeline and marketing role library.

- **FIX-XC-02b** — `full-funnel-pipeline/funnel_rubrics.py`: de-hardcoded the `hormozi-100m-offers`
  persona award in R-COPY (persona_grounded) and R-STRUCTURE. Both now read the ACTUAL
  `selected_persona` from `persona-selection-log.md` (both `- selected_persona:` and
  `"applied_persona":` forms) and credit the matched slug — a correct non-hormozi match is no longer
  punished; miss only when the log is absent or the slug is unechoed.
- **FIX-XC-04a** — `shared-utils/fab_qc.py` D2 now enforces lengthClass-keyed copy floors (body slots
  ≥40 words; page-level lengthClass floors), a HARD MISS below floor with a bounded re-author, so a
  thin fab-artifact can no longer clear the FAB-QC gate. Consumer test fixtures re-authored
  (`06-ghl-install-pages/tests/test_v2_dispatcher.py`, `tests/unit/fab-qc.test.py`).
- **FIX-XC-04h** — `funnel_rubrics.py` R-COPY gains a load-bearing `length_vs_funnel_type` sub-check
  (weight 3.0, hard-miss below floor) keyed to the per-funnel-type depth table (squeeze/opt-in 300 /
  2-step-application 400 / webinar-VSL 800 / long-form-sales 1,500) — an approved 150-word copy.md can
  no longer score 10/10. `conversion-copywriter.md` Gate 1/Gate 2 + `qc-specialist--marketing.md`
  SOP 9.1 gain the depth criterion (f): under-band or thin-section copy is returned as a revision.
- **FIX-XC-04b** — `conversion-copywriter.md` §8 copy.md contract expanded to the full direct-response
  section inventory keyed to funnel-spec `pageStructure`, with a §8a per-funnel-type depth-band table
  and SOP 9.2 steps 10a/10b (section-by-section authoring + one expansion pass before PENDING-QC).
- **FIX-XC-02a** — copywriter-persona Step-0 grounding wired: goldens/harness now carry a real
  `persona-selection-log.md`; re-authored the scent-bar and FocusForge copy goldens to genuinely clear
  the long-form depth floor (teach-the-right-behavior).

## [v16.2.10] - 2026-06-30 - fix(presentations): migrate the presenter speech-build harness off the hardcoded Anthropic HTTP transport to the client's OpenAI-compatible provider (Ollama Cloud primary, OpenRouter fallback)

Client model sovereignty / runtime portability: the speech-build harness POSTed directly to the
Anthropic Messages API (x-api-key + anthropic-version headers, required ANTHROPIC_API_KEY, parsed
content[0].text). A client box has no Anthropic key, so a REAL speech build could only ever FAIL.
Migrated the transport to be provider-configurable and OpenAI-compatible, with ZERO change to the
resilience layer.

templates/role-library/presentations/scripts/speech_build_harness.py:
- Transport: default endpoint is now Ollama Cloud's OpenAI-compatible chat/completions
  (override via SPEECH_LLM_BASE_URL / OPENAI_BASE_URL; a bare /v1 root is normalized). Auth is
  Authorization: Bearer <key>, key resolved OLLAMA_API_KEY -> OPENROUTER_API_KEY (with generic
  SPEECH_LLM_API_KEY / OPENAI_API_KEY overrides) — never ANTHROPIC_API_KEY. Request body is the
  OpenAI chat/completions shape ({model, messages, max_tokens, temperature}); response parsed as
  choices[0].message.content. Renamed _anthropic_generate_once -> _llm_generate_once. OpenRouter
  documented as the fallback base.
- Model default: primary -> glm-5.2:cloud (content-writing policy), fallback -> minimax-m3:cloud;
  both non-Anthropic Ollama Cloud ids, verified to resolve and return budget-hitting content.
- Reasoning-model correctness: Ollama Cloud content models (GLM/minimax/deepseek) emit a large
  chain-of-thought into message.reasoning BEFORE message.content, so the old max_tokens
  (word_budget*2) starved them and content returned EMPTY. Added REASONING_HEADROOM_TOKENS and
  sized max_tokens to cover reasoning + content; added an empty-content guard that treats blank
  message.content as a permanent bad-shape error (fail fast / fall back) rather than silently
  writing an empty speech.
- PRESERVED verbatim: retry/backoff/jitter (429/500/502/503/529 + overloaded/rate-limit body; 502
  added for OpenAI-compat gateways), per-slide checkpoint + ledger resume, up-front word-budget
  math, auto-expand loop, and --dry-run. Optional SPEECH_LLM_REASONING_EFFORT passthrough, OFF by
  default for this content-writing role.
LEFT INTACT: the sibling guards (canonical_render_guard.py / qc_generator_guard.py /
build_teleprompter.py) carry NO Anthropic transport — they reference the harness only by basename
in allow-lists — so none needed changes; the 'never ANTHROPIC_API_KEY' guard note is kept.

## [v16.2.9] - 2026-06-30 - chore(model-policy + ghl): scrub client-facing Anthropic-model recommendations; surface Skill-48 dependency at wiring; canonicalize GHL credential guidance; reconcile version markers

Client model sovereignty: NONE of the client-facing model recommendations/defaults may point at
Anthropic (clients run their own Ollama Cloud / OpenRouter providers). Replaced genuine
client-runtime recommendations BY ROLE JOB TYPE — content/HTML writing -> GLM 5.2; high-reasoning
/ strategy / code-review -> DeepSeek v4 pro (or GLM 5.2); browser-control / tool-calls / QC ->
MiniMax 3 (Ollama Cloud preferred, OpenRouter backup, thinking=HIGH):
- ai-workforce-blueprint-full.md intelligent-routing template table (content -> GLM 5.2; strategy
  -> DeepSeek v4 pro; quick/simple -> GPT-5 Nano or DeepSeek-flash; CRM/tool + image -> MiniMax 3).
- QC-ROLES-MASTER.md code-review + legal/HR/compliance QC notes -> DeepSeek v4 pro (GPT-5.4 kept).
- scripts/build-workforce.py build-agent model requirement -> DeepSeek v4 pro / GLM 5.2 (MiMo,
  Gemini, GPT kept).
- scripts/create_role_workspaces.py SCRIPT_ANALYSIS_TOOL default -> GLM 5.2 (Ollama Cloud).
- openclaw-maintenance/sops/sop-model-overkill-daily.md tier vocabulary re-based onto the clean
  client-model tiers used by its authoritative source role file (fast/mid/pro-tier: deepseek-flash
  / minimax-m3 / deepseek-v4-pro / GLM 5.2).
- web-development/funnel-builder-specialist.md build-loop model discipline (browser loop ->
  MiniMax 3; reasoning escalation -> DeepSeek v4 pro / GLM 5.2; mechanical -> fast-tier).
- crm/automation-workflow-specialist.md workflow-build model pre-flight -> GLM 5.2 (and dropped the
  redundant light-model detection keyword).
- presentations SOP-SLIDE-00 vision-QC note + test_preflight.py fixtures -> the dept vision-QC
  model qwen3-vl:235b-cloud, consistent with the director-of-presentations routing.
- openclaw-maintenance/deep-research-role--openclaw-maintenance.md flash-assessment EXAMPLE:
  completed the already-started vendor genericization by removing the residual model token.
LEFT INTACT (not model recommendations): every 'never Anthropic'/'FORBIDDEN'/no_anthropic policy
guard and the defensive provider-string selector filters; framework 'mcp__claude_ai_*' tool
namespaces; OpusClip (product); 'autopush' + the audio codec (substrings); docs.anthropic.com and
multi-provider knowledge references; operator-authored bylines.

GHL: surfaced the Skill-48 sibling dependency in scripts/verify-wiring.sh (presentations dept) —
the presentations ghl_media.py re-exports 48-facebook-ad-generator/tools/ghl_media.py and raises
FileNotFoundError at import if absent; wiring now warns at QC time instead of failing mid-deck.
Canonicalized the GHL credential guidance in create_role_workspaces.py (name GOHIGHLEVEL_LOCATION_ID
/ GOHIGHLEVEL_API_KEY and WHERE to set them: ~/.openclaw/secrets/.env via Skill 05, or openclaw.json).
Version markers reconciled: skill-version.txt 16.2.8 -> 16.2.9 and SKILL.md frontmatter version
2.1.0 -> 16.2.9 (single source of truth). No functional gate changed (delivery_gate, GHL_UPLOAD_GATE,
owner_skip_approval, persona_grounding_gate, fail-soft CC all intact).

## [v14.23.3] - 2026-06-27 - fix(persona-selector): enforce the anti-staleness flag (sticky cache no longer "goes deaf") + protect the craft specialist from variety

Root cause (live regression, operator box): the persona-selector picked `sinek-start-with-why`
(0.5915) instead of `rohde-the-sketchnote-workbook` (0.6896) for "Visually sketchnote and map our
customer-onboarding process" `--department operations`, even though the v14.15 craft-domain bonus
and gemini-search both rank rohde #1. The craft routing was NOT broken — `--skip-stickiness
--no-variety` still returned rohde. The fault was the `persona_assignment` STICKINESS cache:

1. `check_sticky_assignment()` selected only `last_score` and gated on `>= 0.5`. It never read
   `needs_review`. The anti-staleness machinery raised `needs_review=1` after
   `ANTI_STALENESS_THRESHOLD` identical picks in a row (it even logged the FLAG), but the gate
   ignored the flag it itself set and kept serving the stale pick forever — detection without
   enforcement. A `(operations, design)` row that had locked onto sinek during the day's noisy
   LLM-scored runs was therefore returned on every call; the sticky early-return path's own
   `record_selection()` kept re-writing it, ratcheting `consecutive_count` to 6.
2. Compounding it, anti-repetition variety could PENALISE / SAMPLE-AWAY the genuine craft
   specialist below a generalist on its own craft task (rohde 0.6896 vs a near-3-way tie), and
   stickiness would then re-lock the wrong persona — defeating the purpose of craft routing.
3. The upsert's `needs_review` CASE latched the flag at 1 forever (never cleared, even on a switch).

Fix (enforcement, not description):
  - `check_sticky_assignment()` now reads `needs_review`; a flagged row (`needs_review=1`) busts the
    cache and returns None so `main()` re-scores. Tolerant of installs without the column.
  - On a genuine craft/specialty task, the specialist that is the top PRE-variety candidate AND
    carries a `craft_domain_bonus` / `specialty_tag_bonus` is exempt from the variety penalty and
    picked deterministically (bypassing sampling). Gated on bonus presence -> provably inert on
    non-craft tasks (sales, strategy, general): no bonus is awarded there, so variety is unchanged.
  - `write_persona_assignment_db()` resets the streak on a post-flag re-score and the upsert now
    lets `needs_review` clear (switch or reset), so a re-validated row earns a fresh trust window
    (periodic re-validation, no thrash).

Proof: live deployed selector now returns `rohde-the-sketchnote-workbook` (0.6896, deterministic)
for the sketchnote task and the poisoned row heals to `needs_review=0`. Zero regression: sales
follow-up -> a sales persona, strategy -> a strategist (variety still samples normally), video-edit
-> `vsevolod-pudovkin-film-technique` (the correct editing specialist, NOT rohde). New hermetic
regression guard: `test-persona-selector-stickiness-staleness.sh` (wired into full-funnel-pipeline).
(Was authored as v14.23.2; rebased to v14.23.3 because v14.23.2 shipped concurrently in PR #406.)

## [v14.23.1] - 2026-06-27 - fix(build-materialize-handoff): dept agents now registered in openclaw.json after every successful build

Root cause (two live boxes confirmed): `materialize-dept-agents.sh` (Skill 32) scanned only
`$OC_ROOT/workspace/departments/` and `$OC_ROOT/workspaces/command-center/` for department
folders. `build-workforce.py` (Skill 23, v9.6.0+/PRD 1.9) writes ALL new department folders
to a completely separate tree — `~/Downloads/openclaw-master-files/zero-human-company/<slug>/departments/`
on Mac and `/data/openclaw-master-files/zero-human-company/<slug>/departments/` on VPS. This
path mismatch caused materialize-dept-agents.sh to find ZERO department folders and register
ZERO agents even after a fully successful workforce build. Clients ended up with roles on disk
but only the default `main` agent visible to the runtime (gateway, Telegram bots, dashboard).

**Fix 1 — `32-command-center-setup/scripts/materialize-dept-agents.sh`** (PATH-MISMATCH FIX):
Glob-expands the canonical ZHC master-files tree
(`~/Downloads/openclaw-master-files/zero-human-company/*/departments/` on Mac and
`/data/openclaw-master-files/zero-human-company/*/departments/` on VPS) and appends every
found `departments/` directory to `DEPT_SCAN_ROOTS` before the Python scanner runs. Existing
scan roots (`$OC_ROOT/workspace/departments` and `$OC_ROOT/workspaces/command-center`) are
preserved at lower priority so legacy installs still work. Idempotent: re-running adds zero
duplicates regardless of how many companies exist.

**Fix 2 — `23-ai-workforce-blueprint/scripts/build-workforce.py`** (POST-BUILD ASSERTION):
After the primary `add_agent_to_config` registration loop, a new FAIL-WIRING-NOT-MATERIALIZED
gate verifies ALL expected `dept-<id>` entries are present in `agents.list` on disk. If any are
missing it auto-invokes `materialize-dept-agents.sh` (resolved relative to the script's own
path) and re-checks. If the repair succeeds, `registration_failures` is cleared so
`_build_progress` reaches 100% and the build is declared complete. If the repair still fails it
emits a loud `[WIRING-ASSERT] FAIL-WIRING-NOT-MATERIALIZED` line and appends
`wiring:not-materialized` to `registration_failures` so progress stays capped at 90%. Both
fixes are idempotent and safe to re-run. No client names or secrets added.

## [v14.11.1] - 2026-06-27 - fix(leadership-wiring): persona Task-Mode governance now fires at task time

`persona-matching-protocol.md` gains "Step 5: Load and Apply the Task Mode" (the concrete at-task-time load of
Section 4 + Definition of Done). Every role-library `## 2. Persona Governance Override` now carries the concrete
load step (run the persona search → open the matched blueprint → apply Section 4 → self-verify), so a role is no
longer silently dependent on a missing AGENTS.md Reflex; content-hash manifest restamped. `full-funnel-pipeline`
R-PERSONA-GROUNDING gains a graduated `task_mode_applied` sub-check so persona grounding means governance-applied,
not just name-surfaced (committed live-run stays the single documented residual at 8.43). Guarded by
`tests/unit/persona-task-mode-wiring.test.sh` + `persona-task-mode-wiring-guard.yml`.

## [v14.8.0] - 2026-06-27 - feat(org-wiring): template-first / reuse-before-reinvent wired into the roles, SOPs, and dept guides

Pointer references + a template-first MANDATE (flexibility = guide-not-rule) added so the agent identities that DO funnel/automation work actually consult the shipped libraries instead of hand-reinventing:
- `funnel-strategist.md` SOP 9.5 — new Step 1.5 (run `funnel_matcher` against `06-ghl-install-pages/funnel-templates/`) + `funnel_template_id` / `linked_automations` on the funnel-spec.json schema + Tools rows.
- `automation-workflow-specialist.md` SOP 9.6 — new Step 0.4 (run `automation_matcher` against `44-.../automation-templates/` + the `_links` map keyed by `funnel_template_id`) + Tools rows.
- `conversion-copywriter.md` SOP 9.2 Step 0f — reuse the matched funnel template `copyFramework` as the copy scaffold.
- Pointer references added to email-campaign / follow-up-sequence / sms-whatsapp-dm / webinar-event / lead-magnet / customer-journey / funnel-builder / landing-page specialists.
- `how-to-use-this-department.md` (marketing/crm/web-development/sales) gain a "Reusable libraries" section.
- Governance standard added to CMO / CSO / Director-of-CRM / Head-of-Web-Dev.
- `master-orchestrator-dept/SOP-07` P1/P5 dispatch carry the matchers + the FAB-QC ≥ 8.5 gate, P4→P5 handoff carries `funnel_template_id` + `linked_automations`, and the hardcoded `hormozi-100m-offers` P1 persona is replaced with the top-ranked-selector rule.

The shipped funnel/automation templates and personas are unchanged — this is wiring + pointer references only.

## [v14.1.5] - 2026-06-25 - fix(resume-cron): durable PARK gate + consecutive-stuck hard cap (kills the never-stop furnace)

`scripts/resume-workforce-build.sh` no longer re-fires a stuck build forever. The old "Rule 8 / NEVER-STOP run accounting" (slow-to-2h-and-retry-forever) is replaced by: (1) a durable PARK gate — if the box-level park marker is set (an operator park, or an agent-browser breaker trip), the cron STOPS and self-removes; (2) a consecutive-no-progress hard cap (`MAX_STUCK_FIRES`, default 24, override `WORKFORCE_RESUME_MAX_STUCK_FIRES`) that PARKS + escalates once + DISABLES the cron. A progressing build never trips it (the counter resets the moment build state advances); pre-interview / pre-seed phases are never parked. `resume-prompt.txt` gains a PARK-STOP so the current agent fire stops too. Un-park is operator-only (`scripts/unpark-build.sh`). See root CHANGELOG v14.1.5.

## [v12.17.2 / skill build] - 2026-06-15 - fix(sop-gate): widen SOP_BLOCK_RE + extend fill_tokens token map (0/406 → 327/406 SOP floor)

See root CHANGELOG.md for full details. Two deterministic fixes: (1) qc-completeness.sh SOP_BLOCK_RE widened to match `### SOP-01:` / `### SOP-AUDIO-001:` / `### SOP-01 —` formats in addition to dotted `### SOP 9.x`; (2) fill_tokens in create_role_workspaces.py extended from ~8 to 400+ tokens, eliminating all TOKEN_LEAK_RE hits in built output.

---

## [v12.7.0] - 2026-06-14 - feat: Quality Control department (the fleet-wide quality function that owns and runs the system analyzer); mandatory floor raised 28 to 29

> **Superseded by `department-naming-map.json` v2.6.1 (2026-06-28) — live floor is now 28, NOT 29.** The counts in this entry (floor 29 = 22 mandatory + 7 universal-primary) were accurate as of THIS release, when 7 vertical packs each contributed a universal-primary dept. v2.6.1 later removed the real-estate pack's `listings` dept from the `universal_primary` layer (reclassifying it to a real-estate-only, industry-gated vertical), dropping the universal-primary count from 7 to 6 and the **live canonical floor from 29 to 28 (22 mandatory + 6 universal-primary)**. The mandatory count (22) is unchanged. This 29→28 change was intentional. The floor is always computed live from `department-naming-map.json`, so the numbers below reflect the state at v12.7.0, not the current floor — see `scripts/list-canonical-departments.py` for the live count.

New canonical, fleet-wide MANDATORY department shipped to every Zero Human Company. Quality Control owns and operates the ZHC System Analyzer: it reads every OTHER department's roles and standard operating procedures and holds them to the standard on two independent axes, reported side by side: Axis 1 Reality (is each mechanism actually executed at runtime, with file-and-line proof, never from prose) and Axis 2 Specificity / right-sizing (can an autonomous worker who has never seen the business run each procedure end to end without guessing, with the hard allowance that a procedure may run up to roughly 7,500 words when it earns it; brevity is never a merit; artificially thin procedures are flagged). The department diagnoses; it never repairs in place. Every failure it finds is filed to the Bugs Department and routed to the Healer.

### Changes

**A. New department `templates/role-library/quality-control/` (3 roles, all live):**
- `director-of-quality-control.md` (head; Trevor may rename) - owns the standard and operates the analyzer: maintains the two-axis rubric, the four specificity classes, the six mechanical auto-flags, the up-to-7,500-word allowance, and the visual scorecard; runs the per-department audit fan-out; assembles the system-wide rollup; signs every ship-or-hold; routes every failure to the Healer.
- `role-auditor.md` - audits role documents (reality B-dimensions + the role-document specificity overlay), hunts the summarized-away anti-pattern explicitly.
- `procedure-auditor.md` - audits standard operating procedures (the six fail-closed auto-flags, the reality checks, the eight specificity dimensions with the three autonomous-execution-floor dimensions weighted double, the earned-length test above 3,000 words).
- `00-START-HERE.md` - department front door (what it does, the two axes, the role roster, the SOP mirror index, the audit fan-out, the four classes, the six auto-flags).
- `sops/` - four executable SOPs mirrored from the role files: Q-9.1 Audit a Department's Procedures, Q-9.2 Audit a Department's Roles, Q-9.3 System-Wide Quality Rollup, Q-9.4 Maintain the Standard. Each carries purpose, the hard rule, the enforcement check, generic pass-versus-fail examples (no client names), and escalation to the Healer.

**B. Mandatory canonical floor raised 28 to 29 (22 mandatory + 7 universal-primary), computed live:**
- `department-naming-map.json` (v2.5.0 to v2.6.0): added `quality-control` to `.mandatory` with `suggested_roles_file: quality-control-suggested-roles.md`; description narrative updated to the 29-department standard.
- `scripts/department-floor.py`: `HARDCODED_MANDATORY` fallback gains `quality-control` (22 ids), docstring updated.
- `scripts/build-workforce.py`: `load_canonical_floor()` fallback gains `quality-control` (22 ids), floor comments updated.
- `scripts/list-canonical-departments.py`: descriptive docstring updated to 22 + 7 = 29.
- `suggested-roles/quality-control-suggested-roles.md`: new (department purpose + 3-role roster).
- `templates/role-library/_index.json`: new `quality-control` dept entry (count 3); 3 role entries added to `roles`; `total_departments` 23 to 24; `total_roles` +3.
- `build-state-schema.json`, `INSTRUCTIONS.md` (mandatory list + 3 count strings), `scripts/test-reconciliation-engine.sh` (floor assertion 28 to 29, mandatory 21 to 22): floor count strings reconciled to 29.

The floor count is computed live everywhere (no integer floor gate is hardcoded). The CI count-drift guard (`scripts/check-floor-count-drift.py`) computes 29 (22 mandatory + 7 universal) and passes; `list-canonical-departments.py` reports floor 29 with `quality-control` in the canonical mandatory set.

## [v12.5.0] - 2026-06-14 - feat: department-reconciliation engine (PRD R2.x) - semantic combine/merge, per-dept custom roles + SOPs, symmetric opt-out for floor + verticals + customs; stale floor numbers corrected to 21+7=28

Reconciliation-engine release for Skill 23. Builds the six reconciliation capabilities into the engine per ZHC-INTERVIEW-CLOSEOUT-FIX/PRD.md coverage area 2 + diag/02-departments.md. No roles added or removed (canonical floor stays 21 mandatory + 7 universal-primary = 28, computed live from department-naming-map.json v2.5.0). CORRECTION HONORED: no "Ant Farm fold-in" was added as a fleet/repo capability - Ant Farm is Trevor-only, handled on his box separately, and must NEVER appear in the shared client interview/build flow; build-workforce.py contains zero ant-farm references and no antfarm-foldin.py was authored.

### Changes

A. **`scripts/build-workforce.py`** - engine capabilities:
   - R2.3 Capability 2 SEMANTIC COMBINE/MERGE (new): `SEMANTIC_OVERLAP_KEYWORDS` + `SEMANTIC_OVERLAP_KEYWORDS_VERTICAL` maps, `_semantic_overlap_match()`, `detect_semantic_overlaps()`, `apply_semantic_merges()`. Detects a custom dept that semantically overlaps a canonical/universal-primary dept under a NON-aliased, NON-variant name (e.g. Accounting->billing-finance, Client Success->customer-support, Brand & Identity Design->graphics, Marketing & CRM Automation->crm). On an owner `mergeDecisions[<custom_id>]=="merge"` it FOLDS the custom into the canonical survivor (records `mergedInto`, annotates `mergedFrom`) and DROPS the duplicate; `"keep"` ships both; un-decided overlaps stay standalone + recorded PENDING. Never a silent merge. Wired into `build_from_config()` after `apply_vertical_packs()`. Replaces the advisory-only "recommend merge/drop" prompt strings (which had no executor).
   - R2.4 Capability 3 per-dept CUSTOM ROLES (new): `materialize_custom_roles()` + `_next_role_number()`. Reads `dept_config.customRoles` / `canonicalReconciliation.customRoles[<dept>]`, materializes each as a real role folder with a library-fill PENDING how-to.md at build (not the post-build add-role.sh path), records `customRolesBuilt`. Also materializes absorbed-merge functions as a role inside the survivor dept. Idempotent.
   - R2.5 Capability 4 per-dept CUSTOM SOPs (new): `capture_custom_sops()`. Captures owner procedures to `<dept>/owner-procedures.md`, RESPECTING `sop_boundary_gate.py` - canonical dept = supplemental overlay over copied 233-template SOPs (LLM authoring stays refused), custom dept = LLM-authoring ground truth. Records `customSopsCaptured` with `isCanonical`.
   - R2.6 Capability 5 symmetric OPT-OUT (extended): `apply_vertical_packs()` now skips a universal-primary vertical the owner declined (`canonicalReconciliation.decisions[id]=="no"` or `declinedDepartments[]`, read via the shared `_canonical_decline_set`), records `verticalPacks.declinedVerticals`. Custom-dept opt-out uses the same decline path.
   - R2.1 stale floor numbers corrected: every "16 canonical / 16 mandatory / 16+7 / 23-dept / below 23 / canonical-16 / = 23 / = 26 / 19 mandatory" string replaced with the live-computed "21 mandatory + 7 universal-primary = 28 (v2.5.0)" language. Enforcement was already correct (runtime-derived); this is documentation truth. Also fixed the `load_canonical_floor()` hardcoded FALLBACK list from 16 ids to the full 21 so a broken install (no naming map) still enforces the full floor.

B. **`scripts/department-floor.py`** - docstring header refreshed to the 21+7=28 floor narrative and explicit symmetric-decline note (mandatory / universal-primary vertical / custom). `declined_set()` already reads `canonicalReconciliation.decisions=="no"` OR `declinedDepartments[]`, so vertical + custom declines are honored on the on-disk enforcer with no logic change (kept in lockstep with the builder).

C. **`scripts/list-canonical-departments.py`** - docstring "19 mandatory ... = 26" -> "21 mandatory + 7 universal-primary = 28", with a note the count is computed live and never a hardcoded gate.

D. **`INSTRUCTIONS.md`** - Phase 5.5: added Step 3.5 (semantic merge decision), Step 3.6 (opt-out for the 7 universal-primary verticals AND customs), Step 3.7 (per-dept custom roles), Step 3.8 (per-dept custom SOPs). Extended the `canonicalReconciliation` JSON example with `mergeDecisions` / `customRoles` / `customSops` and a vertical opt-out in `decisions`. Step 2/Step 4 stale "16 departments" prose replaced with the live-count guidance. (Built additively on top of the interview-redesign agent's build-intake framing - no sibling content removed.)

E. **`SKILL.md`** - "Creates departments" bullet extended to describe the reconciliation engine (semantic combine, symmetric opt-out, custom roles, custom SOPs) with the boundary-gate note.

F. **`build-state-schema.json`** - documented the `canonicalReconciliation` object (decisions, mergeDecisions, customKeeps, customRoles, customRolesBuilt, customSops, customSopsCaptured, semanticMerges, mergedInto) and `verticalPacks` (incl. declinedVerticals). Additive; root allows additional properties; remains draft-07 valid.

G. **NEW `scripts/test-reconciliation-engine.sh`** - 30-check regression guard for R2.1-R2.6 + the no-Ant-Farm correction, importing build-workforce.py as a module against an isolated temp build-state. Green.

---

## [v12.3.10] - 2026-06-13 - fix: interview-nudge cron self-removes at closeout + on next fire; converted to silent command mode (no operator-announce)

- `scripts/interview-nudge-cron.sh`: added `self_remove_cron()` / `find_nudge_cron_uuid()` (UUID-from-state primary, name-scan fallback). `interviewComplete=true` branch now calls `self_remove_cron("interviewComplete")` before `exit 0` - guarantees removal on the next 6h fire even for clients completed before this release. Added OPERATOR-ANNOUNCE RULE and SELF-REMOVAL docs to header.
- `build-state-schema.json`: added `interviewNudgeUuid` + `interviewNudgeRegisteredAt` (additive, non-required, mirrors `closeoutResumeUuid`/`closeoutResumeRegisteredAt`).
- `scripts/test-interview-experience.sh`: added T13 - `interviewComplete=true` + recorded UUID → shim receives `cron rm <uuid>` (self-remove behavioral test).

---

## [v12.3.4] - 2026-06-13 - feat: Skill 23 interview ingests existing client context to ask sharper, non-redundant questions (no-fabrication guardrail)

### Overview

Logic/interview-flow release. No roles added or removed (total_roles stays 335). Implements a structured context-ingestion pre-pass that reads all 6 core workspace files + prior answers + Phase 0 research BEFORE asking any question, classifies each interview theme as KNOWN/PARTIAL/UNKNOWN, and routes accordingly - skipping redundant cold questions, deepening partial ones, and asking fresh only for unknowns. Ships the KNOWN-CONTEXT vs RECORDED-ANSWER distinction with a real enforcement layer (not just prose).

### Changes

A. **NEW: `scripts/context-ingest.py`** - Skill 23 context ingestion helper (mirrors qc-interview-completion.py conventions: `_resolve_openclaw_root`, argparse, `--json`/`--human`). Reads 10 sources (6 core workspace .md files + pre-interview-research.md + software-stack-capabilities.md + prior workforce-interview-answers.md + provided-context-manifest.md). For each of 33 interview themes (Phase 1-6 + branding question ids) emits `{theme_id, phase, label, status, source, snippet, confidence, suggested_action}`. Writes `[slug]/interview-context-map.json` atomically; hard-coded to NEVER open `workforce-interview-answers.md` for writing. On a box with no context files, all themes are UNKNOWN and the interview runs exactly as today (pure superset).

B. **`build-workforce.py`**: CONTEXT_FILES expanded from 4 files `[USER, MEMORY, AGENTS, TOOLS]` to 6 files `[USER, MEMORY, AGENTS, TOOLS, IDENTITY, SOUL]`. `read_existing_context()` (L1795) picks up IDENTITY + SOUL with no other change. `main()` docstring Step 2 note updated; new Step 2.5 'Context Ingestion Pre-Pass' instructs the agent to invoke `context-ingest.py`, load the resulting map, and apply KNOWN/PARTIAL/UNKNOWN routing before Phase 1. Building-block comment updated to list context-ingest.py first.

C. **`INSTRUCTIONS.md`**: Added Phase 0.5 'Context Ingestion (0 questions)' immediately after Phase 0. Replaced 'Pull-Forward Rule (Binding)' with 'Context Ingestion + Pull-Forward Rule (Binding)' - enumerates all 10 ingestion sources (6 core files + 4 context files), defines KNOWN-CONTEXT and RECORDED-ANSWER, specifies three-way routing (confirm/deepen/ask-fresh), de-duplication rule, and three enforcement levels (structural file separation + state field + QC check #5). INTERVIEWER-BEHAVIORAL-CONTRACT fence and all 6 required keywords remain intact.

D. **`SKILL.md`**: Replaced one-liner 'Before Asking Any Question' with full context-ingestion section (6-file list + KNOWN/PARTIAL/UNKNOWN routing + two-label definitions). Updated 'What This Skill Does' bullet #1 to make context-ingestion a first-class step. Updated question-count note to reference interview-context-map.json as the source of 'what is already known'.

E. **`scripts/qc-interview-completion.py`**: Added check #5 (`check_no_fabrication()`). If `interview-context-map.json` exists, any answer containing a verbatim context snippet >= 30 chars WITHOUT a `confirmed-from-context:` provenance note → HARD FAIL exit 3 'unconfirmed-context-as-answer'. Answers WITH the provenance note pass. Map absent → check skips (not a failure). Added `--context-map` and `--no-context-map` CLI flags. Updated docstring from 4 checks to 5. PRD version bumped to PRD-2.15 + PRD-2.16.

F. **`build-state-schema.json`**: Added `interviewProgress.contextIngest` object (ranAt, sources[], themesKnown, themesPartial, themesUnknown, mapPath). Schema remains draft-07 valid; all existing fields untouched.

G. **`ai-workforce-blueprint-full.md`**: New subsection 'Context Ingestion (Before Any Question)' in the Context-Aware Question Flow section. Plain-English explanation of the KNOWN/PARTIAL/UNKNOWN routing, the confirm-not-fabricate pattern, and the NO-FABRICATION rule. Updated context flow step 1 to reference Phase 0.5.

### Version

Version: v12.3.3 → v12.3.4. Markers updated: version, install.sh, update-skills.sh, skill-version.txt, _index.json, _qc-summary.md, README.md (x2), DIRECT-TO-AGENT-UPDATE-MESSAGE.md. total_roles unchanged at 335.

---

## [v11.11.0] - 2026-06-10 - PRD 2.15: Interview experience - persona block, industry-pack assertion, completion QC gate, nudges verified - QC score 9.1/10 (PASS)

### Overview

Four converging deliverables - all wire-it-up + gate-it, not greenfield:

1. **Interviewer behavioral contract (persona block)** - Wrapped the existing "Oprah / Couric Standard" doctrine (INSTRUCTIONS.md lines 103–151) in `<!-- INTERVIEWER-BEHAVIORAL-CONTRACT v1 (PRD-2.15) -->` … `<!-- /INTERVIEWER-BEHAVIORAL-CONTRACT -->` sentinels. Added explicit six-behavior checklist (ONE question, leads with knowledge, suggests answers, earlier answers, celebrates milestones, NEVER uses forbidden term) so the QC gate can grep each. Added "Jennifer Hudson" to the world-class interviewer trio.

2. **Industry-pack assertion (industryPack provenance)** - New `record-industry-pack.sh` wrapper calls `shared-utils/industry-detector.py` and writes `industryPack` provenance object (slug, confidence, source, matchedSignals, detectedAt) into build state atomically. `build-workforce.py` now requires `industryPack.slug` in state before building; absent = hard fail with remediation message; slug="unknown" = loud warning (not a hard block - unclassifiable business is still buildable). `update-interview-state.sh` accepts `--industry-pack <blob>` passthrough.

3. **Interview QC gate** - New `scripts/qc-interview-completion.py`. Four checks: (a) question count 25–35; (b) zero forbidden-jargon hits in AI-authored transcript text (loads from `interview/forbidden-jargon.json` - single canonical source); (c) every branding `required:true` field + structural fields present (branding fields derived at runtime from `branding-questions.json`, not hardcoded); (d) nudge cadence statically verified wired. Exit 0/2/3 contract mirrors `qc-completeness.sh`. Added Phase 6.5 subsection to INSTRUCTIONS.md invoking the gate. `update-interview-state.sh --complete` now sets `interviewQc.status="pending"`.

4. **Nudges live, gateway-routed, state-driven** - New `interview-nudge-cron.sh` (cheap-check-first, lockfile, kill-condition, mirrors `resume-closeout-cron.sh`). Registered every 6h in `install.sh` (Step 13.5). `nudge-incomplete-interviews.py` converted from direct `api.telegram.org` urllib path to `openclaw message send` (binding memory rule). Worker now reads `interviewProgress.lastQuestionAt` and `interviewComplete` from `.workforce-build-state.json` as PRIMARY; falls back to `interview-handoff.md` frontmatter only if state is absent. Idempotency: nudge keys recorded in state (canonical) and handoff (legacy compat).

### New files
- `interview/forbidden-jargon.json` - single machine-readable source of truth for 7 forbidden terms + approved replacements. INSTRUCTIONS.md and build-workforce.py are pointers.
- `scripts/qc-interview-completion.py` - completion QC gate (exit 0/2/3).
- `scripts/record-industry-pack.sh` - industryPack provenance recorder.
- `scripts/interview-nudge-cron.sh` - state-driven gateway-routed nudge cron.
- `scripts/test-interview-experience.sh` - 12 offline fixture tests (T1–T12).

### Schema additions (build-state-schema.json)
- `industryPack` object: slug, confidence, source (enum), matchedSignals, detectedAt.
- `interviewQc` object: status (enum), questionCount, jargonHits, missingFields, nudgesWired, ranAt, rubricVerdict.

### Cross-skill seam (Skill 37 follow-up)
`run-closeout.sh` (Skill 37) should gate on `interviewQc.status != "pass"` before advancing past `pending`. The state field and gate that populate it are in this PR; the one-line Skill 37 wiring is flagged as the next Skill 37 touch.

---

## [v11.8.7] - 2026-06-10 - PRD 2.5: branding-questions.json single source of truth

**New:** `interview/branding-questions.json` - canonical structured definition of all 8 branding questions. INSTRUCTIONS.md Phase 3 + header annotated with question ids and JSON reference. SKILL.md required-read-order note added. Command Center vendoring + sync test defined in syncTest block (implemented in CC sub-agent 2.5-cc).

---

## [v11.8.2] - 2026-06-10 - PRD 2.3: list-canonical-departments.py + stale count sweep

**New:** `scripts/list-canonical-departments.py` - single-source-of-truth script that reads `department-naming-map.json` and prints the 19 mandatory departments, 7 universal-primary vertical-pack departments, and computed floor (26). All live docs now reference this script instead of hardcoded counts (16, 17, 23, 24 swept from SKILL.md, INSTRUCTIONS.md, ZHC-BUILDOUT-EXPERIENCE.md, SYSTEM-DIAGNOSTIC-CHECKLIST.md, 34-ARCHIVED.md).

---

## [v11.1.0] - 2026-06-09 - General Task + PAO departments, auto-wire detection, Ollama HARD RULE, model-object enforcement

### Overview

This is a **minor release** - new functionality (2 new mandatory departments, post-build extension detection, N30/N31 hard rules) built on top of v11.0.1 with zero breaking changes to existing client installs.

### Highlights

#### Step 1 (merged pre-bump)
- **Skill 22 (Book-to-Persona):** argparse `--single-book`, path unification, inbox watcher, headless Calibre, schema fix
- **Skill 23 (CEO = orchestrator-only):** `build-workforce.py` production tool lock (CEO agents get `"skills": []`) + SOP-00 canonical Owner Task Routing document

#### Step 2 - Two new mandatory departments (floor 23→26)
- **General Task** (`general-task`): 5 roles - head-of-general-task, generalist-operator, triage-classifier, qc-specialist-general-task, sop-writer. Routing priority 1 (lowest, fallback-only). Zero-drop catch-all for tasks that fail all routing.
- **Project Architecture Office** (`project-architecture-office`): 6 roles - chief-project-architect, research-agent, code-monitor, code-editor, qc-agent, sop-writer. Loop engineering harness: max 12 loops, 72h deadline, ≥8.5 gate, pao-reaper cron.
- **PRD folder templates**: PRD.md, checklist.md, CHANGELOG.md, todo.md, QC.md, loop-state.json
- `department-naming-map.json` v2.3.0→v2.4.0 (mandatory block updated, 26-dept floor)
- `department-floor.py` HARDCODED_MANDATORY + evaluate_floor() updated (23→26)
- `_index.json`: total_roles 233→244, total_departments 17→19
- 2x `suggested-roles/` files added

#### Step 3 - Auto-wire detection + Ollama hard rules
- `32-command-center-setup/scripts/sync-extensions.sh`: master idempotent post-build orchestrator
- `32-command-center-setup/scripts/detect-extensions.py`: manifest-diff detector (last-sync.json)
- `32-command-center-setup/scripts/register-routing-dept.py`: routing registration (N31-compliant)
- `32-command-center-setup/EXTENSIBILITY.md`: operator runbook
- `universal-sops/adding-capability-after-build.md`: DMAIC SOP for agents
- **N30 HARD RULE**: `OLLAMA_BASE_URL` MUST be `https://ollama.com` for `:cloud` models - NEVER `127.0.0.1`
- **N31 HARD RULE**: agent model field MUST be object `{primary, fallbacks:[...]}` - never bare string
- `build-workforce.py` N31 FIX: `add_agent_to_config()` now writes model as object

#### Step 4 - Version bump (this commit)
- `bump-version.sh v11.1.0` run atomically - all 9 markers agree at v11.1.0

### Files touched (complete list)
See individual step CHANGELOG entries below (v11.1.0-step2, v11.1.0-step3) for per-file details.

---

## [v11.1.0-step3] - 2026-06-09 - Auto-wire detection + Ollama HARD RULE + model-object enforcement (v11.1.0 pre-bump)

### Why
Three gaps in the system needed closing before the v11.1.0 release:
(1) No mechanism to detect and register new skills/departments added post-build - client boxes
would stay frozen even after the role library grew. (2) No hard rule preventing agents from
routing `:cloud` model calls to `127.0.0.1` (local daemon) - every client box → ECONNREFUSED.
(3) `build-workforce.py` wrote bare-string `"model"` fields with no fallbacks - a single Ollama
Cloud outage silences ALL department agents.

### Changed

#### Auto-wire / extension detection (Skill 32)
- `32-command-center-setup/scripts/sync-extensions.sh` - NEW master idempotent orchestrator:
  detects delta via `detect-extensions.py`, registers new depts, materializes workspaces,
  updates `last-sync.json`, sends Telegram summary
- `32-command-center-setup/scripts/detect-extensions.py` - NEW manifest-diff detector:
  diffs current `_index.json` against `last-sync.json`; emits `NEW: <slug>` / `SKIP: <slug>`
- `32-command-center-setup/scripts/register-routing-dept.py` - NEW routing registration:
  writes dept into `extension_registry.departments[]` in `openclaw.json`; idempotent;
  N31-compliant model objects; atomic backup+write
- `32-command-center-setup/EXTENSIBILITY.md` - NEW operator doc: manual + auto paths,
  script reference, rollback, model rules cross-reference
- `universal-sops/adding-capability-after-build.md` - NEW SOP for PAO/General Task agents

#### Ollama HARD RULE (N30 + N31)
- `AGENTS.md` - added N30 (Ollama Cloud URL must be `https://ollama.com`; NEVER 127.0.0.1) and
  N31 (model field must be object `{primary, fallbacks:[...]}`) to the canonical N-rule index
  AND as full expanded sections with violation examples and correct forms
- `23-ai-workforce-blueprint/scripts/build-workforce.py` - N31 FIX: `add_agent_to_config()`
  now writes model as object `{"primary": ..., "fallbacks": [...]}` instead of bare string;
  fallback chain: kimi-k2.6:cloud → openrouter/moonshotai/kimi-k2.6 →
  deepseek-v4-pro:cloud → openrouter/deepseek/deepseek-v4-pro

### Files touched
- `32-command-center-setup/scripts/sync-extensions.sh` - NEW
- `32-command-center-setup/scripts/detect-extensions.py` - NEW
- `32-command-center-setup/scripts/register-routing-dept.py` - NEW
- `32-command-center-setup/EXTENSIBILITY.md` - NEW
- `universal-sops/adding-capability-after-build.md` - NEW
- `AGENTS.md` - N30 + N31 added (index rows + full expanded sections)
- `23-ai-workforce-blueprint/scripts/build-workforce.py` - N31 model-object fix
- `23-ai-workforce-blueprint/CHANGELOG.md`

Note: umbrella version bump deferred to Step 4 (bump-version.sh --tag with all 9 markers).

## [v11.1.0-step2] - 2026-06-09 - General Task + Project Architecture Office departments (v11.1.0 pre-bump)

### Why
Two mandatory departments were missing from the 26-department floor: (1) General Task - a
zero-drop catch-all for tasks that fail keyword + semantic routing; (2) Project Architecture
Office (PAO) - a bounded execution department that governs any project from PRD to verifiable
completion. Without General Task, low-confidence fallback tasks vanish silently. Without PAO,
there is no canonical loop-engineering harness (max 12 loops, 72h deadline, ≥8.5 gate) for
cross-department projects.

### Changed

#### New department: General Task (`general-task`)
- **5 roles** added to `templates/role-library/general-task/`:
  - `head-of-general-task.md` - leadership/triage; SOP-03 recurrence detection with ≥4/month dept recommendation trigger
  - `generalist-operator.md` - on-call execution with QC gate
  - `triage-classifier.md` - on-call re-classifier returning `{task_id, dept_slug, confidence, reason}`
  - `qc-specialist-general-task.md` - dedicated QC (Rule 6: different model from writer)
  - `sop-writer.md` - SOP codification for recurring novel task types
- **Routing priority: 1** (lowest); intentionally no keywords - reached only via explicit fallback path
- `suggested-roles/general-task-suggested-roles.md` - NEW

#### New department: Project Architecture Office (`project-architecture-office`)
- **6 roles** added to `templates/role-library/project-architecture-office/`:
  - `chief-project-architect.md` - leadership/orchestrator with 8 SOPs; owns PRD folder lifecycle, loop-state.json, pao-reaper cron
  - `research-agent.md` - deep-research; Context7 primary; mandatory source citations
  - `code-monitor.md` - CI/build watcher; NEVER edits code; short-lived
  - `code-editor.md` - implementation agent; elevated reasoning; no self-approval
  - `qc-agent.md` - QC gatekeeper; `{task_id, round, score, dimension_scores, pass, fix_directives, model_used, writer_model}`; max 3 rounds
  - `sop-writer.md` - SOP authoring for reusable project patterns
- **PRD folder template** added at `templates/prd-folder/`:
  - `PRD.md`, `checklist.md`, `CHANGELOG.md`, `todo.md`, `QC.md`, `loop-state.json`
  - `loop-state.json` schema: `{project, goal_ref, loop, max_loops:12, deadline_iso, last_qc_score, gate:8.5, cron_id, status, started_iso, active_agents[]}`
- **Routing priority: 7**; keywords: `prd`, `project requirements`, `spec`, `scope`, `milestone`, `project plan`, `architecture`, `build plan`, `requirements doc`, `project architecture`
- `suggested-roles/project-architecture-office-suggested-roles.md` - NEW

#### Config updates
- `department-naming-map.json` - version 2.3.0 → 2.4.0; both departments added to `mandatory` block; description updated to "26-department standard" (floor 17+7+2=26)
- `scripts/department-floor.py` - `HARDCODED_MANDATORY` + `evaluate_floor()` updated to include `general-task` and `project-architecture-office`; all "23-department standard" refs updated to "26-department standard"; floor math 23→26
- `templates/role-library/_index.json` - total_roles 233→244, total_departments 17→19; 11 new role entries + 2 new department blocks
- `templates/role-library/_qc-summary.md` - heading updated to v11.1.0, total 233/233→244/244, rows added for both new departments

### Files touched
- `23-ai-workforce-blueprint/templates/role-library/general-task/` - 5 NEW files
- `23-ai-workforce-blueprint/templates/role-library/project-architecture-office/` - 6 NEW files
- `23-ai-workforce-blueprint/templates/prd-folder/` - 6 NEW files
- `23-ai-workforce-blueprint/suggested-roles/general-task-suggested-roles.md` - NEW
- `23-ai-workforce-blueprint/suggested-roles/project-architecture-office-suggested-roles.md` - NEW
- `23-ai-workforce-blueprint/department-naming-map.json`
- `23-ai-workforce-blueprint/scripts/department-floor.py`
- `23-ai-workforce-blueprint/templates/role-library/_index.json`
- `23-ai-workforce-blueprint/templates/role-library/_qc-summary.md`
- `23-ai-workforce-blueprint/CHANGELOG.md`

Note: umbrella version bump deferred to Step 4 (bump-version.sh --tag with all 9 markers).

## [v10.15.35] - 2026-06-09 - CEO = orchestrator-only: production tool lock + canonical SOP-00 Owner Task Routing

### Why
Two gaps remained after v10.15.34's behavioral SOP addition: (1) the CEO/Master Orchestrator
agent entry in `openclaw.json` had no runtime enforcement - an agent could still invoke
production skills. (2) The canonical fleet-wide SOP-00 routing procedure (classify → POST
/api/tasks/ingest → notify owner → NEVER execute) had no permanent home in the
`master-orchestrator-dept/` folder that every install loads.

### Changed
- **`23-ai-workforce-blueprint/scripts/build-workforce.py` - `add_agent_to_config()`**
  - CEO/master-orchestrator agents now get `"skills": []` in their `agents.list[]` entry
  - OpenClaw `skills` at agent level REPLACES defaults (per docs.openclaw.ai/tools/skills-config)
  - Result: `dept-ceo` / `dept-master-orchestrator` cannot invoke image_generate, tts,
    video_generate, coding-agent, browser-automation, or any other installed skill
  - Other department agents (graphics, video, audio, etc.) are unaffected - no `skills` key
    = unrestricted (inherits platform default)
  - Applies to both Mac (`openclaw-onboarding`) and VPS (`openclaw-onboarding-vps`) repos

- **`23-ai-workforce-blueprint/master-orchestrator-dept/SOP-00-Owner-Task-Routing.md` - NEW**
  - Canonical fleet-wide Owner Task Routing SOP (6-step protocol)
  - Covers: classify task, POST to `/api/tasks/ingest` with idempotency_key, acknowledge owner,
    escalation path when CC is unreachable, tool-lock enforcement explanation
  - Binding rules table: what the orchestrator can and cannot do
  - Verified canonical graphics dept head name: Chief Design Officer (role #0 in
    suggested-roles/graphics-suggested-roles.md - "Imani"/"Amani" do not exist in the library)
  - Cross-platform: identical file in both Mac and VPS repos

### Files touched (merge coordination)
- `23-ai-workforce-blueprint/scripts/build-workforce.py` - ONLY `add_agent_to_config()` function
  (the `agent_entry` dict + the `is_ceo_agent` guard that follows it). Skill-22 branch touches
  `create_role_workspaces.py` and `install.sh` - zero overlap.
- `23-ai-workforce-blueprint/master-orchestrator-dept/SOP-00-Owner-Task-Routing.md` - NEW FILE
- `23-ai-workforce-blueprint/CHANGELOG.md`

Note: umbrella version bump deferred to Step 4 (bump-version.sh --tag with all 9 markers).

## [v10.15.34] - 2026-06-09 - master-orchestrator: hard owner-task routing protocol (SOP-00)

### Why
The master-orchestrator (CEO) template lacked an explicit, binding rule preventing it from
executing owner tasks directly. Without SOP-00 the CEO would perform department-level work
itself when an owner sent a task via Telegram - bypassing the routing system, bypassing SOP
coverage, and breaking the AI-workforce model entirely.

### Changed
- **`23-ai-workforce-blueprint/templates/role-library/master-orchestrator/master-orchestrator.md`**
  - Added hard "You are NOT an executor" binding at the top of the "What This Role Is NOT" section
  - Added **SOP-00: Owner Task Routing (HARD PROTOCOL - NO EXCEPTIONS)** immediately before SOP-01
    - 7-step dispatch protocol: receive → classify to THIS client's dept roster → identify specialist → pull SOP → dispatch with full context → confirm to Owner → log
    - Explicit semantic matching: dept names matched by MEANING (e.g. "Brand Storytelling Lab" = brand narrative work), not by canonical keyword
    - Hard "NEVER" list: never draft deliverables, never route to a dept not in THIS client's roster, never dump to CEO/COM as a catch-all
    - Failure-mode handling: one clarifying question OR sub-route to dept director for sub-classification (never self-execute)
  - This is a behavioral document update - **umbrella version NOT bumped** (cut separately per standing policy)

## [v10.15.33] - 2026-06-09 - command-center pipeline fixes: 9 RC repairs to persona selection, governing-personas gate, slug hygiene, build-state backfill, and role-library path

### Why
Live builds exposed 9 pipeline failures in the AI-Workforce → Command Center flow: the
persona scorer crashed on DeepSeek V4 Pro's `content: null` thinking-model response;
governing-personas.md was a soft operator self-report with no enforcement; `departments.json`
lacked a canonical `slug` field; `soul_md` DB column was always empty; `company-config.json`
had no upgrade path to the v2.0 schema the 5-layer scorer needs; legacy clients missing gate
fields in `.workforce-build-state.json`; the stale-persona-index marker was written but never
consumed; Skill 22 absence was a soft warning instead of a hard stop; and the role-library
importer had no env-var escape hatch when the default path yielded an empty templates tree.

### Changed
- **`shared-utils/llm_score.py` - persona-selector null-content crash (CRITICAL, Fix 1)**
  - `_extract_message()`: null-guard + three-level fallback chain
    (`content` → `reasoning_details` list → `reasoning` string). DeepSeek V4 Pro as a
    THINKING model returns `content: null`; old code did `.strip()` on `None` → AttributeError.
  - `_attempt_openrouter()`: added `"reasoning": {"exclude": True}` to request body to ask
    OpenRouter to suppress thinking tokens upfront; widened except clause to also catch
    `AttributeError`, `KeyError`, `TypeError`.
- **`scripts/generate-governing-personas.sh` - NEW (Fix 2 / build RC-1)**
  New script that writes stub `governing-personas.md` files for any department missing one,
  then exits 0 only when every department has a valid file. Exit 1 = hard fail; exit 2 =
  departments dir unresolvable. Auto-detects ZHC tree (canonical → Mac fallback → VPS
  fallback). Supports `--dry-run`.
- **`INSTALL.md` - Phase 0a HARD STOP + Phase 5-PERSONA HARD gate (Fix 8 / RC-2, Fix 2)**
  - Phase 0a: changed from soft warning to HARD exit 1 when `coaching-personas` Gemini
    collection / `coaching-personas/personas` dir is absent. Operator action item printed.
  - Phase 5-PERSONA gate: replaced soft grep count with call to `generate-governing-personas.sh`
    as a HARD gate; non-zero exit blocks progress to Phase 5-ORG.
- **`INSTALL.md` - Phase 5-BUILD-A2 upgrade-company-config step (Fix 3 / Runtime D)**
  New Phase 5-BUILD-A2 documents and wires `upgrade-company-config.py` into the build
  immediately after config safety and before department workspace creation.
- **`INSTALL.md` - ROLE_LIBRARY_PATH env var documentation (Fix 9 / SOP-pull RC-3)**
  Step 4 of ACTIVATION now documents `$ROLE_LIBRARY_PATH` and `$OPENCLAW_WORKSPACE_PATH`
  overrides for operators whose default skill install templates tree is empty.
- **`scripts/upgrade-company-config.py` - NEW (Fix 3 / Runtime D)**
  Generates or upgrades `company-config.json` to schema v2.0 (adds `mission`,
  `owner_values`, `company_kpis`, `dept_kpis`). Idempotent. CLI: `--upgrade`, `--output`,
  `--dry-run`. Exit 0/1/2.
- **`scripts/sync-md-content-to-db.py` - NEW (Fix 4 / build E)**
  Reads per-dept `SOUL.md` files and writes to `agents.soul_md` in `mission-control.db`.
  Idempotent (skips non-empty rows unless `--force`). Exit 0/1/2.
- **`scripts/build-workforce.py` - explicit `slug` field in departments.json (Fix 5 / RC-3)**
  `generate_departments_json()` now emits `"slug": dept_id` (bare slug) alongside the
  existing `"id": "dept-{dept_id}"` entry. Eliminates runtime string-stripping in CC
  slug-based lookups.
- **`scripts/backfill-build-state.py` - NEW (Fix 6 / build RC-6)**
  Stamps missing gate fields (`sopLibraryStatus`, `roleLibraryStatus`,
  `commsAutomationStatus`, `canonicalReconciliation`, per-dept `roleLibraryFilled` /
  `sopLibraryFilled`) into `.workforce-build-state.json` for pre-v10.16.8 clients.
  Idempotent; heuristic detection. `--force` overwrites existing values. Exit 0/1.
- **`scripts/select-persona-for-task.py` - stale marker consumer (Fix 7 / build RC-5)**
  `_consume_persona_stale_marker()` called at start of `main()`: if `.persona-index-stale`
  exists AND coaching-personas collection is present, re-runs `gemini-indexer.py` then
  deletes the marker. Closes the add-department → stale-persona-index → re-index loop.
- **`scripts/create_role_workspaces.py` - ROLE_LIBRARY_PATH env var (Fix 9 / SOP-pull RC-3)**
  `_resolve_skill_dir()` now checks `$ROLE_LIBRARY_PATH` (validates index exists; warns +
  falls back if not) then `$OPENCLAW_WORKSPACE_PATH/skills/23-ai-workforce-blueprint`
  before the standard detect_platform path. Operators can point the library importer at
  a live ZHC departments tree.

### Also fixed (Skill 32 - seed-workspaces.py)
- **`32-command-center-setup/scripts/seed-workspaces.py` - `dept-` prefix strip (Fix 5 / RC-3)**
  `scan_skill23_workspaces()`: added `dept_id = re.sub(r'^dept-', '', dept_id)` after the
  existing `-dept` suffix stripping so both `dept-marketing` (prefix) and `marketing-dept`
  (suffix) normalize to the bare canonical slug.

### Risk
Low. All new scripts are additive and idempotent. No existing scripts deleted. INSTALL.md
changes only add Phase 5-BUILD-A2 and ROLE_LIBRARY_PATH documentation. Gate changes
(Phase 0a + Phase 5-PERSONA) enforce constraints that were already operator-documented
best-practice - hard-failing only helps operators catch gaps earlier.

---

## [v10.15.32] - 2026-06-02 - 23-department standard (N23): universal vertical-pack primaries

### Why
Clients were shipping with 17 departments (one client: 16 mandatory + CEO counted as custom = 17) instead
of the intended 23-25. Root cause: `apply_vertical_packs()` only fired for clients whose industry
keywords matched a pack - a client with no matching keyword got 0 vertical departments added,
landing at 16. Trevor's stated standard is 23-25 = 16 mandatory + 7 vertical packs. The fix makes
one primary department per pack (the `universal_primary` dept) fire for EVERY client regardless of
industry, giving a guaranteed 23-dept floor. Industry keyword matching is preserved for ADDITIONAL
flavor departments on top of the 23 - it no longer acts as a gate reducer.

### Changed
- `department-naming-map.json` v2.2.0 → v2.3.0: each vertical pack's first department is marked
  `"universal_primary": true`; description updated to document the 23-dept standard. 7 packs, 7
  universal primaries: `presentations` (personal-pro-dev), `listings` (real-estate),
  `scheduling-dispatch` (service-industry), `logistics-fulfillment` (ecommerce), `engineering` (saas),
  `account-management` (agency), `podcast` (content-creator). TODO comment: PA dept pending proposal
  will bring floor to 24.
- `scripts/department-floor.py`: new `universal_primary_vertical_departments()` function returns the 7
  universal primaries from the naming map; `matched_vertical_pack_departments()` now always includes all
  7 universal primaries (Phase 1) before adding keyword-matched extras (Phase 2); `evaluate_floor()`
  gates on 16 mandatory + 7 universal primaries = 23 minimum (exit 3 when below 23); verdict dict adds
  `universal_primary_vertical` and `missing_universal_primary` fields; docstring and stderr output
  updated to say "23-department standard".
- `scripts/build-workforce.py`: `apply_vertical_packs()` runs Phase 1 (universal primaries, always) then
  Phase 2 (keyword extras, flavor); canonical floor comment updated to N23; log lines show universal
  vs extras count.
- `ZHC-BUILDOUT-EXPERIENCE.md` Stage 2 prose updated to "23-department minimum"; Stage 2 checklist item
  updated from "16 mandatory" to "23 departments minimum - run `department-floor.py --json`".
- `INSTRUCTIONS.md`: "I Don't Have a Business" pivot and "What Gets Built" section updated to 23-dept.

### Repo
- Repo version bumped to `v10.15.32`.

---

## [v10.15.9] - 2026-05-29 - Cross-skill chain to Skill 38 (ENFORCED) + library-gate status surfacing

Part of repo `v10.15.9` (the 8 rated improvements, port of VPS #47). Two improvements land here:

### Added
- **commsAutomationStatus** state field (+ `commsAutomationDepartments`, `commsAutomationVerifiedAt`,
  `librariesNearCapNotified`) in `build-state-schema.json`. Enforces the Skill 23 → Skill 38 cross-skill
  chain: when the workforce builds a Communications / Sales / Customer-Support department, the build is
  not fully delivered until Skill 38 has scaffolded the matching comms automations.
- New binding **Moment 3.8 - Comms-automation handoff to Skill 38** in `INSTRUCTIONS.md`, plus a
  reciprocal cross-reference in `SKILL.md` (the two siblings previously had zero cross-references).

### Changed
- `scripts/resume-workforce-build.sh`:
  - Treats the build as dirty (and dispatches a `[COMMS-AUTOMATION-RESUME]` self-ping) when all
    departments + libraries are done but `commsAutomationStatus NOT IN {done, not-applicable}`. The
    self-ping points at Skill 38 + `qc-trinity-registry.sh`. Fires after `[LIBRARY-RESUME]`.
  - **Library-gate status surfacing:** emits a one-line OPERATOR-FACING status when libraries stay dirty
    into the last 2 resume attempts (throttled via `librariesNearCapNotified`), and names the library
    status in the hard-cap escalation - a persistently-failing library pull is now visible instead of
    silently retrying to the cap.
- Repo version bumped to `v10.15.9` via `bump-version.sh` (skill-version.txt + the other 7 locations).

---

## [v10.15.8] - 2026-05-29 - ENFORCED Role Library + SOP Library auto-pull gate

### Why
Last night several clients had workforces *scaffolded* -
department + role folders existed, depts even flipped to `status: "done"` - but the **role library was
never pulled into the `how-to.md` files** AND the **SOP placeholders were never authored**. Nothing GATED
on those two libraries being populated, so the build "looked done." Prose like "AUTOMATIC NEXT STEP: also
pull the role library" is NOT enforcement (same lesson as the v10.14.16 build-resume fix). Enforcement =
a STATE FIELD + a VERIFY/RESUME GATE. This release adds both. A workforce is now NOT complete (no
`buildCompletedAt`, no closeout) until both libraries are populated.

### Added
- `scripts/verify-library-gate.sh` - the verify gate. Runs `qc-completeness.sh` (read-only), then writes
  `roleLibraryStatus` / `sopLibraryStatus` + per-dept `roleLibraryFilled` / `sopLibraryFilled` +
  `libraryFailureReason` into `.workforce-build-state.json` and exits non-zero unless every dept has the
  role library pulled into every `how-to.md` (library_pct == 100) AND SOPs authored (sop_stubs_remaining
  == 0, avg_sop_per_role > 0). Exit codes: 0 = both done, 2 = role library not done, 3 = SOP library not
  done, 4 = both not done, 5 = no workforce / qc could not run.

### Changed
- `build-state-schema.json` - new enforced gate fields: top-level `roleLibraryStatus`
  (`pending`→`pulling`→`done`/`failed`), `sopLibraryStatus` (`pending`→`authoring`→`done`/`failed`),
  `libraryFailureReason`; per-department `roleLibraryFilled` / `sopLibraryFilled` booleans. `closeoutStatus`
  description updated: the library gate runs BEFORE the closeout gate.
- `scripts/build-workforce.py` - after `qc-completeness.sh`, the build now invokes `verify-library-gate.sh`
  and logs LIBRARY GATE PASS/FAIL; on FAIL it instructs to re-pull and re-run before writing
  `buildCompletedAt` / `closeoutStatus=pending`.
- `scripts/resume-workforce-build.sh` - the 15-min resume cron now computes `library_dirty` (all depts done
  but `roleLibraryStatus != done` OR `sopLibraryStatus != done`) and fires a `[LIBRARY-RESUME]` self-ping
  (BEFORE the closeout gate) instructing the agent to re-run `post-build-role-workspaces.py` /
  `populate-sops-from-manifest.py` then re-run the gate until it passes.
- `resume-prompt.txt` - added a LIBRARY FLOW + decision-tree branch A2 + a gate step in BUILD FLOW step 5.
- `INSTRUCTIONS.md` - new "Moment 3.6 - ROLE LIBRARY + SOP LIBRARY auto-pull gate (BINDING)"; Moment 1 now
  seeds `roleLibraryStatus`/`sopLibraryStatus = pending`; resume-layer section lists the library-dirty
  trigger; "When ALL departments are done" renamed to require the gate first.
- `SKILL.md` - item 10 documents the enforced role/SOP library gate.

### Version
- Repo-wide bump v10.15.7 → v10.15.8 via `scripts/bump-version.sh` (all 8 version locations agree).

---

## [v10.6.2] - 2026-05-19 - Role Library Version Realigned + verify-role-library.sh

### Added
- `scripts/verify-role-library.sh` - 7-check sanity script for the role library on disk. Was referenced from the QC summary "next step" line but never existed until now. Use:
  ```bash
  bash 23-ai-workforce-blueprint/scripts/verify-role-library.sh
  # or
  bash 23-ai-workforce-blueprint/scripts/verify-role-library.sh --skill-dir /path/to/skill
  bash 23-ai-workforce-blueprint/scripts/verify-role-library.sh --json
  ```

### Updated
- `skill-version.txt` → `10.6.2` (was `10.6.1`)
- `templates/role-library/_index.json` `"version"` → `"10.6.2"` (was `"10.6.0"` - stale since the role library merge)
- `templates/role-library/_index.json` `generated_at` refreshed
- `templates/role-library/_qc-summary.md` heading → `Role Library v10.6.2` (was `v10.6.0`)

### Why these were stale
The Wave 5b commit (v10.6.1) only touched `/version` and `/skill-version.txt`. The library files were left at their original v10.6.0 generation values. Repo-wide drift-prevention (`scripts/bump-version.sh` + `.github/workflows/version-consistency.yml`) was added in this same release to prevent recurrence - see root `CHANGELOG.md`.

---

## [v10.6.1] - 2026-05-19 - Wave 5b: Library Template-Fill

### Added
- `scripts/create_role_workspaces.py` - replaces `create-role-workspaces.py` (deleted)
  - New: `library_lookup(role_slug, dept_slug)` - reads `templates/role-library/_index.json` for matching role
  - New: `try_library_fill(role_name, dept_path, is_ceo)` - orchestrates lookup + token-fill, returns filled content or None
  - New: `fill_tokens(content, role_name, dept_name, is_ceo)` - substitutes `{{COMPANY_NAME}}`, revenue cascade tokens (`{{YEARLY_GOAL}}` → cascade ÷4 ÷12 ÷52 ÷250), `{{INDUSTRY_VERTICAL}}`, `{{ROLE_TITLE}}`, `{{DEPARTMENT_NAME}}`, `{{DIRECTOR_OR_MASTER_ORCHESTRATOR}}`, `{{ISO_DATE}}`, `{{ASSIGNED_PERSONA}}`
  - New: `augment_role_folder(role_path, workspace_root)` - idempotent v2.1 file augmentation (previously referenced by post-build, never defined - Wave 4 bug)
  - New: `augment_all_existing_role_folders(dept_path, workspace_root, dry_run)` - walks a dept and augments each role folder (Wave 4 bug fix)
- `create_role_workspace()` now uses library template-fill for `how-to.md` when a match exists; falls back to `stub_how_to()` when no match

### Behavior change for `build-workforce.py`
When `build-workforce.py` finishes a dept build, the post-build hook (in place since Wave 4) now actually works - and where the v10.6.0 library has a matching role doc, the role's `how-to.md` is template-filled from the library instead of left as a stub awaiting a fresh sub-agent generation.

Estimated time-per-role on a typical build: ~3 min (template-fill) vs ~15 min (sub-agent fresh write). With ~210 of 216 library matches across the 16 mandatory depts, a typical build drops from ~3 hours to ~30-45 minutes of role-doc work.

### Removed
- `scripts/create-role-workspaces.py` (hyphen-named - Python could not import it as `create_role_workspaces`)

### Library header stamp
Every doc filled from the library carries a header comment so QC/owner can identify provenance:
```
<!-- Filled from role-library v10.6.0 on YYYY-MM-DD -->
```

---

## [v10.6.0] - 2026-05-19 - Role Library Production (216 PASS docs)

Backfilled. The 216-doc role library was merged to main via `role-library-v10.6.0` branch. The library lives at `templates/role-library/[dept]/[role-slug].md` with an `_index.json` registry.

Library is dormant at v10.6.0 - nothing reads from it. v10.6.1 (Wave 5b) wires it into role workspace creation.

---

## [v10.5.2] - 2026-05-17 - Wave 4.5: Specialist Coverage Expansion

Every mandatory department now has the role roster needed to operate at Fortune-500 scale. Brings 12 pre-v2.1 department files up to the v2.1 baseline (added missing QC + Deep Research roles to depts that had them only conceptually) AND adds 70 new specialist roles across 16 departments.

### What changed per department

| Department | Pre-Wave-4.5 specialists | Post-Wave-4.5 specialists | Net change |
|---|---:|---:|---:|
| Marketing | 4 → | 11 (Brand Positioning, Content Strategist, Content Marketing, Funnel, Customer Journey, Influencer, Marketing Analytics, Lead Magnet, Webinar/Event, Email Campaign, Affiliate) | +7 |
| Sales | 4 → | 11 (SDR, Appointment Setter, Discovery, Closer, AE Full-Cycle, Account Manager, Proposal, Follow-up, Sales Ops, CRM-Sales, +1 deep research) | +7 |
| Billing & Finance | 3 → | 9 (Invoicing/AR, Subscription, Bookkeeping, Cash Flow, FP&A, Collections, Financial Reporting, Tax Liaison, CRM-Billing) | +6 |
| Customer Support | 3 → | 11 (Tier 1/2, Refunds, Onboarding, Retention, KB, Live Chat, Voice, Account Health, Churn Prevention) | +8 |
| Web Development | 3 → | 12 (Funnel, Landing Page, SEO, Tech SEO, Web Designer, Frontend/JS/React, CRO, WordPress, Member Area, A11y, Web Security) | +9 |
| App Development | 3 → | 11 (Desktop, iOS, Android, PWA, API/Backend, UX/UI, Cloud Infra, ASO, App Analytics, QA Tester) | +8 |
| Graphics | 5 → | 12 (AI Image Gen, Brand Identity, Social Media Graphics, Ad Creative, Presentation Designer, Course Slides, Book Cover, Infographic, Email Designer, Print, Thumbnail) | +7 |
| Video | 5 → | 13 (Storyboard, Long-form, Short-form, AI Video Gen, Editor, Video SEO, VSL, Motion Graphics, Animation, Color Grading, Captioning, Live Streaming, CRM-Video) | +8 |
| Audio | 6 → | 11 (Producer, Editor, AI Voice, Sound Design, Speech Writing, Music, Transcription, Audio Mastering, Audiobook, Voice Agent Builder, CRM-Audio) | +5 |
| Research | 3 → | 7 (Industry Analysis, Competitive Intel, Market Trends, Customer Research, Persona Research, Data Analysis, Survey & Polling) | +4 |
| Communications | 3 → | 10 (PR, Internal Comms, Brand Messaging, Press Release, Crisis Comms, Speech/Talking Points, Media Pitching, Op-Ed Ghostwriter, Investor/Stakeholder, Deep Research) | +7 |
| CRM | 7 → | 7 (already complete in v2.1, no expansion needed) | 0 |
| OpenClaw Maintenance | 6 → | 9 (System Health, Skill Update, Memory Hygiene, Integration/MCP, Backup & Recovery, Security & Secrets, Monitoring/Observability, Performance Tuning, Disaster Recovery) | +3 |
| Legal | 2 → | 10 (Contract Drafter, Customer Agreement, Affiliate Agreement, Employment Contract, Compliance Monitor, Industry-Specific Regulatory, Terms/Privacy, IP/Trademark, Vendor Contract, Dispute Resolution) | +8 |
| Social Media | 10 → | 13 (Facebook, Instagram, TikTok, LinkedIn, Twitter/X, Pinterest, YouTube Channel, Threads, Bluesky, Community Manager, Reddit, Quora, Discord) | +3 |
| Paid Advertisement | 12 → | 17 (Google, Bing, Facebook, Instagram, TikTok, LinkedIn, Twitter/X, Pinterest, YouTube, Spotify, Snapchat, Native, Cross-Platform Attribution, Retargeting, Creative Testing, Audience Research, Conversion Tracking) | +5 |
| **TOTAL specialists** | **79** | **174** | **+95** |

Plus universal roles (Director + QC + Deep Research per dept = 47 universal) + Master Orchestrator = **~222 total roles in the canonical roster**.

### v2.1 Baseline Brought Forward

Every department now has all 4 universal roles confirmed:
- Director (role #0)
- QC Specialist
- Deep Research Specialist (except Research dept which IS deep research)
- Devil's Advocate (sub-folder, created by `build-workforce.py:create_department_workspace`)

### Calendar Specialist NOT added
Confirmed via owner feedback: clients use GoHighLevel calendar or Google Calendar directly. No Calendly/booking-system specialist needed in Web Development.

### Why this matters for the role library generation (PRD v2.3)
PRD v2.3 estimated 146 docs. With this expansion, the library generation produces **~205 docs** (Master Orchestrator + ~204 mandatory specialists across 16 depts). Adjusts:
- 20 writer sub-agents → still 20 (each writer handles ~10 docs instead of ~7)
- Wall-clock: ~130-150 min instead of ~100-115
- Cost: ~$22-35 (Ollama primary) or ~$110-150 (all OpenRouter)
- Still well within owner's time and budget tolerance

### Versions
- `skill-version.txt`: 10.5.1 → **10.5.2**
- Onboarding root `version`: v10.5.1 → **v10.5.2**

---

## [v10.5.1] - 2026-05-17 - Wave 4: Hand-Touch Integration

### Changed

- **`scripts/build-workforce.py`** - Inline v10.5.1 hook at the end of `build_from_config()`. After all departments and persona matrix are created, spawns `post-build-role-workspaces.py` via subprocess (30s timeout) to augment every role folder with v2.1 files. Wrapped in try/except so failure doesn't break the main build.
- **`scripts/post-build-role-workspaces.py`** - Reworked to AUGMENT existing role folders rather than create duplicates. Detects pre-v2.1 role folders (any naming pattern, with or without numeric prefix) and adds IDENTITY.md, SOUL.md, MEMORY.md, HEARTBEAT.md, how-to.md stub, and AGENTS/TOOLS/USER symlinks in place. Master Orchestrator (CEO) created at company root with CEO deferral clause if missing. Pre-v2.1 files like `00-START-HERE.md` are preserved.

### Version

`skill-version.txt` bumped to `10.5.1`.

### What's no longer a hand-touch (RUNBOOK Section 5)

- ✅ `build-workforce.py` post-build call - now automatic
- ✅ `install.sh` shared-utils copy - fixed in install.sh
- ✅ Command Center `src/lib/persona-selector.ts` - created and points at `persona-selector-v2.py`

---

## [v10.5.0] - 2026-05-17 - Wave 3: v2.1 Integration Layer

### Added - scripts/

- **`post-build-role-workspaces.py`** - Post-hoc role-level workspace creator. Walks `[ZHC]/[company]/departments/` and creates role folders for every department missing them. Reads from `suggested-roles/[dept]-suggested-roles.md` to determine role list. Includes Master Orchestrator (CEO) creation at company root with CEO deferral clause variant. Idempotent.
- **`persona-selector-v2.py`** - v2.1-aware drop-in alternative to `select-persona-for-task.py`. Adds stickiness check, adaptive weights, behavioral profile reading, hybrid mode, weight override application.
- **`gemini-section-indexer.py`** - Section-level indexer. 14 vectors per persona (one per `##` section) instead of 80+ character chunks. Real Gemini embeddings when `GOOGLE_API_KEY` set; deterministic fallback otherwise.
- **`run-v2.1-migrations.sh`** - Orchestrates: platform detect → migrate deferral clauses → re-index Gemini at section level → create role workspaces. One command.
- **`verify-v2.1-installation.sh`** - End-to-end smoke test. 36 checks across file existence, Python syntax, bash syntax, and runtime execution.

### Added - root

- **`RUNBOOK-v2.1.md`** (in skill root) - Operator runbook covering upgrade flow, day-to-day scripts, persona stickiness walkthrough, hand-touch integration list, cron recommendations, troubleshooting, rollback.

### Version

`skill-version.txt` bumped to `10.5.0`.

---

## [v10.4.1] - 2026-05-17 - Wave 2 Execution

### Added

- `scripts/infer-task-category.py` - Classifies a task description into one of 14 task categories. Used by persona stickiness (v2.0 Ch 13) and adaptive weights (v2.0 Ch 17).
- `scripts/create-role-workspaces.py` - Creates role-level workspaces inside a department. Each role gets its own folder with unique IDENTITY/SOUL/MEMORY/HEARTBEAT/how-to.md files plus symlinks to the company-root AGENTS/TOOLS/USER.md. Master Orchestrator role uses the CEO variant of the Persona Governance Override clause.

### Moved

These previously-mandatory suggested-roles files moved to `suggested-roles/_deprecated/`:
- `creative-suggested-roles.md` (folded into Graphics + Video + Audio)
- `hr-people-suggested-roles.md` (no longer mandatory)
- `it-tech-suggested-roles.md` (replaced by OpenClaw Maintenance)
- `operations-suggested-roles.md` (distributed across departments)

Preserved for Audit/Resume mode (Option C) backward compatibility.

### Version

`skill-version.txt` bumped to `10.4.1`.

---

## [v10.4.0] - 2026-05-17 - Zero-Human Company Spec (PRD v2.1)

### Added
- `INSTRUCTIONS.md` rewritten for v2.1 - 30-question interview, 16 mandatory departments, 3 vertical packs
- `department-naming-map.json` reorganized into mandatory / vertical_packs / deprecated tiers
- `templates/universal-how-to-template.md` - 18-section template every role document follows
- `prompts/role-doc-generation-prompt.md` - sub-agent generation prompt with research protocol
- `suggested-roles/crm-suggested-roles.md` - CRM department roles including Email Deliverability flagship
- `suggested-roles/openclaw-maintenance-suggested-roles.md` - OpenClaw Maintenance department with recursive-modification guard
- `suggested-roles/social-media-suggested-roles.md` - Social Media organic department with 10 platform specialists
- `suggested-roles/paid-advertisement-suggested-roles.md` - Paid Advertisement department with 12 platform-specific ad specialists
- Persona Governance Override clause baked into INSTRUCTIONS.md (standard + CEO variant)

### Changed
- Interview density: ~50-65 questions → ~28-30 questions
- All assisting language preserved from v9.6.0: "I Don't Know" 6-step flow, hesitation detection, plain-English progress, pause/resume, specialist auto-staffing

### skill-version.txt
Bumped to `10.4.0`

---

## [v1.5.0] - March 7, 2026

### Changed
- Converted INSTALL.md to agent-executable, autonomous execution format.
- Ensured TYP guardrails are present: MANDATORY TYP CHECK, CONFLICT RULE, and TYP file storage instructions.
- Replaced "say to your AI" instructions with a real multi-phase autonomous execution flow.

## [23.0.0] - 2026-09-03 - v23 major generation bump: no behavior change, version roll only

No functional changes. Version advanced to the next major generation alongside the v23.0.0 repo release.
