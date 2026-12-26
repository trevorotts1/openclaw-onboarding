# Changelog — 32-command-center-setup

## v13.1.121 - 2026-12-26 - fix(32): no automatic database copy; backfill-per-dept-healer.sh copies mission-control.db only when a person asks

- Cause: `scripts/backfill-per-dept-healer.sh` copied the whole Command Center database (`mission-control-backup-<ts>-pre-backfill-healer.db`) on every real run. The copy was never restored from (only `openclaw.json` is restored on a failed validate), and clients ran out of disk from database copies.
- Fix: no database copy by default. A copy is made only on a manual opt-in, `--db-backup` or `CC_DB_BACKUP=1` typed by hand. The `openclaw.json` backup is unchanged. No script in this repo passes the flag or sets the variable. `run-full-install.sh` passes no backup flag to `atomic-deploy.sh` (searched: both calls, tier 2 and fresh).
- Test: `tests/unit/no-auto-db-backup.test.sh` (default none; flag or env makes one; dry-run none; repo-wide scan with a control proving the scan works).
- Companion: blackceo-command-center v8.0.42 makes `atomic-deploy.sh` copy the database only on `--db-backup`.

## v13.1.120 - 2026-12-23 - fix(32): the phase 7z gate waits for the converter when only the board checks fail (U35)

- Cause: on a box that was converted before, `run-full-install.sh --update-only` failed on `command_center_board` / `command_center_board_join`, which only the updater's converter can repair, so the converter never ran.
- Fix: with `OC_CONVERT_RUNS_NEXT=1` and every failing line one of those two checks, the gate is recorded `deferred-until-conversion`; the updater proves it again after the converter. Any other failing line still fails the install.
- Test: `tests/unit/i45-convert-before-cc-gate.test.sh`.

## v13.1.119 - 2026-12-21 - fix(32): the agent builder never turns a junk folder or an old/twin id into an agent (Fable Dec 21 plan, unit J)

- Cause: materialize-dept-agents.sh registered a folder called `departments`, `company`, `memory`, `identity-archive`, `runs`, `total-departments` or `total-roles` as `dept-<name>` (observed on client boxes: dept-company, dept-departments, dept-memory, dept-total-departments, dept-total-roles), and on a core-v1 box still registered ours-old role folders such as `healer-marketing` or `cc-sales`. add-department.sh accepted junk and old/twin slugs.
- Fix (J1): materialize skips `junk_names` read from 23-ai-workforce-blueprint/department-aliases.json (plan list as fallback until unit E lands) on every path, legacy and core-v1.
- Fix (J2): on a core-v1 box materialize refuses any id that resolves as ours-old or junk (core_roster.resolve_ours when shipped; the same E2 rule applied locally until then), one refusal line per id, before any roster lookup. add-department.sh refuses junk slugs on every box and old/twin shapes (cc-, healer-, brainstorming-buddy-, -dept, -bak) on a core-v1 box before any DB write.
- Test: materialize-dept-agents-roster-shape.test.sh T8 (junk folders -> zero agents, legacy path; fails on main) and T9 (core-v1 `healer-marketing` and `cc-sales` refused with one line each, standard head still registers; fails on main); test_add_department_head_name.py cases F and G (fails on main).

## v13.1.118 - 2026-12-21 - feat(32): commandCenterHosting=remote build-state switch (Command Center hosted on the operator server)

- Cause: a client's Command Center runs on the operator Contabo, but the updater saw no local checkout/pm2 app/bound port and bootstrapped a second ~1.8 GB Command Center onto her low-disk Mac (Trevor's order, 9:25 AM Eastern).
- Fix: when build-state has commandCenterHosting="remote", update-skills.sh skips the CC refresh AND bootstrap branches (word "skipped"), and run-full-install.sh exits 0 before touching anything.
- Test: scripts/test-updater-traps-1-and-3.sh CASE 12 (remote flag: installer never invoked even with no checkout; control: flag absent still bootstraps).

## v13.1.107 - 2026-12-13 - fix(32): B18 — invite stage no longer delivers on a repair re-run; log states what happened

- Cause (a client Mac, 12:19 PM Eastern): run-full-install invite stage ran sender unconditionally, delivered interview link to owner Telegram (accepted receipt, messageId recorded), then startability log claimed invitation minted and ticket discarded (nothing sent).
- Fix: interview-launch invite defaults send=False (mint-only proof, ticket discarded, no ledger line, no delivery); delivery requires explicit --send-interview-link flag plumbed interview-launch.py --send-interview-link <- cc_launch_stage <- run-full-install.sh --send-interview-link. Already-accepted receipts honoured without re-sending; expired still renewal-required. Installer end line now names the mode actually taken and matches send log/receipt.
- Test: tests/unit/interview-launch.test.py test_no_send_invite_mints_without_delivering (stub sender proves mint-only only, no receipt, minted/not-attempted) + existing delivery path kept under send=True.

## v13.1.102 - 2026-12-12 - fix(32): blocker B7 — reload live MC_API_TOKEN from .env.local so tenantReadiness passes on healthy boxes

- Cause (final2 Mac, both passes): state fresh-stamped v28.0.2 with 6d/6e2 true and `commandCenterTenantReady=false`; receipt `live Command Center token mismatch (loopback HTTP 401)`; `/api/health` 200. Hash proof (values never printed): pm2 token hash != `.env.local` token hash; `verify()` with the `.env.local` token fails loopback 401, with the pm2 token passes exact identity (`ready=true`). `pm2 restart --update-env` merges the caller shell env and keeps the persisted token, and the at-pin update-only path skips the deploy restart entirely, so a rotated `.env.local` token never reached the running process.
- Fix (`run-full-install.sh`): `cc_live_token_matches_env_local` (hash compare in-process) + `cc_reload_live_token_from_env_local` (delete + canonical ecosystem start with `MC_API_TOKEN` exported from `.env.local`, health-gated). Reloads only on proven mismatch. Wired at the at-pin return and as one bounded reload+reprobe after a failed FINAL tenant probe. A genuine receiver refusal (403/503 missing names, wrong tenant) never reloads into a pass: the reprobe still runs the exact identity checks in `verify-tenant-readiness.py`.
- Test: `tests/unit/blocker-b7-cc-tenant-reload.test.py` (before degraded fixture, after fresh pass with stub pm2, genuine-mismatch still degraded).
- Claim gate: VPS `BEHIND` in final2 is the updater rc=2 consequence (B1 ZHE gate), not tenant logic; Mac verify after the roll was `claim_gate=CURRENT`. No claim-gate semantics change in this PR.

## v13.1.101 - 2026-12-12 - version-only bump (carried on main)

## v13.1.100 - 2026-12-12 - fix(32): canary FINAL C17 — every roll restamps CC provisioning phases

- `run-full-install.sh` FINAL: each run that reaches the stamp block writes `commandCenterStamps` (per required phase: value, checkedAt, rollId) plus `info.rollId`/`info.stampedAt`, so a stamp can never outlive its roll. A genuinely failed phase keeps its false/`script-missing` value and still stamps `done-degraded` naming it.
- `update-skills.sh`: new `_cc_stamp_probe` in the content-recheck convergence gate (initial + re-probe). Stale degraded stamps, a prior rollId, or a missing stamp set force the full pass, which re-runs the installer phases and restamps — instead of exiting 0 on skills-content currency while Dec 10 stamps read degraded forever (roll-5 Mac, G10).
- Tests: `tests/unit/final-c17-cc-restamp.test.py` (stale-snapshot before, fresh restamp after, genuine-failure honest degraded).

## v13.1.99 - 2026-12-11 - fix(32): canary R5 G10 — tenant loopback-401 receipt names stale live token

- tenant (`verify-tenant-readiness.py`): a loopback 401 now reports "live Command Center token mismatch" with the atomic-deploy reload remediation instead of a bare "Unauthorized"; still fail-closed, no fallback widened. Measured on the roll-5 Mac: running pm2 token differs from .env.local while 6d/6e2 already pass on the same snapshot with post-F3 code.
- Test: `tests/unit/canary-r5-g10-cc-mac-cause.test.py`.

## v13.1.98 - 2026-12-11 - fix(32): canary R3 F3 — CC provisioning phases 6d/6e2/tenant stop failing on consolidated boxes

- 6d (`sync-md-content-to-db.py`): fall back to the live `workspace/departments` tree when the canonical company dir has no `departments/` inside it (the rerun rc=4). Still rc=4 when no tree exists anywhere.
- 6e2 (`guard-department-runtime-parity.py`): retirement evidence (convert receipt / deletion journal) enables the CORE-06 department-head pass when the `rosterModel=core-v1` marker was never stamped; head must still be registered, custom rows still need their own agent.
- tenant (`verify-tenant-readiness.py`): a public 401 JSON front-door answer falls back to the on-box receiver probe (exact identity checks unchanged); JSON refusal bodies on any error status are reported with the receiver's own names instead of a bare HTTPError. 403/503 JSON refusals never fall back.
- Test: `tests/unit/canary-r3-f3-cc-phases.test.py` (per-phase before/after, incl. honest-fail controls).

## v13.1.96 - 2026-12-09 - fix(32): skill-version bump for the A6+A16 merge (QC round 2)

- Version-only bump so the G3 guard sees skill 32 content changes (Head Of titles, unconditional client-name guard) carry a version.txt change against current main, which already held v13.1.95.


## v13.1.94 - 2026-12-09 - fix(32): Head Of titles on unconverted boxes, client names never overwritten (orders A6+A16)

- `materialize-dept-agents.sh` non-converted path now ships "Head Of <Department>" (capital O) for the ten departments, General, and shipped specialty folders (mapped to their ten-department home), and "Head Of <own words>" for client-custom folders. The old C-suite titles ("Chief Marketing Officer", "Head of Web Development", ...) are kept only as shipped defaults the name guard may refresh forward.
- The name guard is unconditional: a set name is never overwritten on any box; only an absent/empty name is created, and a shipped default title may move to today's title. A client name ("Tom", "Head Of Sales & Partnerships - Ana") always survives. Before/after proof: second run leaves config and scaffolded IDENTITY.md byte-identical (scaffolder writes IDENTITY.md only when missing; update-skills link-shared dedups PRESERVED blocks by hash).
- Test: `test_materialize_head_of_name_kept.py` (fails on main: "Tom" -> "Chief Marketing Officer"), wired into ceo-fallback-execution-guard.

## v13.1.94 - 2026-12-08 - fix(32): the embedding heartbeat probe reads the live database (DEC8 WS14)

- `heartbeat-embedding-probe.py` resolves the Command Center database the way the box itself states it: `dir=` in `<openclaw root>/skills/.command-center-state` first, then the app's own `DASHBOARD_DB_PATH`/`DATABASE_PATH`, then `resolve_db`, then the fixed layouts. A database whose highest migration id is below that checkout's is refused with exit 3 and both levels printed before anything is counted, so a stale sibling can no longer be reported healthy.
## v13.1.94 - 2026-12-08 - fix(32): a name the client set is never overwritten (spec WS3-a, audit row A16)

- `materialize-dept-agents.sh:807` wrote this script's own title over ANY existing `name` on a box that is not converted (`if existing.get("name") != name and CORE_HEADS is None:`), so every update renamed an agent the client had named. The audit found the live case: an agent renamed "Tom" on an unconverted box. The client's order is that a name they set is never changed on any box.
- The condition now writes the name only when the current one is empty or absent, or equals the shipped default title for that agent (`name_is_ours`). That list is ONE list generated from the shipped table this file already carries -- `pretty_name` (PRETTY_NAMES for the slugs it lists, titlecase for the rest) -- never a second hand-written copy beside the condition. Any other name is kept, and the run prints `= kept name <id> (<name> is the client's; not rewritten)`.
- Converted (core-v1) boxes are unchanged: they already kept the client's name and only created one when absent.
- No model, `thinkingDefault`, provider or budget setting is touched; `workspace`, `agentDir` and the memory-search migrations are unchanged (a stale workspace is still repaired).
- Test: `32-command-center-setup/scripts/test_materialize_client_name_kept.py`, run against the real script and temp boxes under the lane's `TMPDIR`. It fails on main (`'Tom'` becomes `'Chief Marketing Officer'`; `'Sales'` becomes `'Chief Revenue Officer'`) and passes on this branch. Wired into the `ceo-fallback-execution-guard` fast guard and its path filters.
## v13.1.94 - 2026-12-09 - fix(32): interview readiness reads the shared invitation state (order row H11)

- `interview-launch.py` and `verify-tenant-readiness.py` now share the interview-invitation helper in `shared-utils/interview_invitation.py`; covered by `tests/unit/test_interview_invitation.py`.

## v13.1.93 - 2026-12-08 - fix(32): the parity guard actually finds the build state from --config (spec WS3)

- v13.1.91's `read_build_state` built its `<dirname(config)>` candidate as the `workspace` DIRECTORY and never appended the file name, so `os.path.isfile` was always false and the guard silently fell through to the platform defaults. On the operator Mac (real `~/.openclaw/workspace/.workforce-build-state.json`, no marker) the core-v1 pass was therefore dead even on a box whose own `--config` sat beside a marked state file -- the very call shape `run-full-install.sh` Phase 6e2 and `update-skills.sh` use, neither of which passes `--state`.
- The candidate is now `<dirname(config)>/workspace/.workforce-build-state.json`. Verified by hand on all four paths: from `--config` (marker found, 48/48 PASS, 1 by own agent + 47 by department head), explicit `--state`, no marker (own agent still required, exit 1), and the operator Mac's real unmarked state (core-v1 pass off, exit 1).
- `test_guard_department_runtime_parity_core.py` g1 now asserts `read_build_state(None, --config)` itself returns the marker (the test previously passed only because it exercised `--json`, which read the same broken candidate -- the assertion fails on v13.1.92's guard).

## v13.1.92 - 2026-12-08 - fix(32): materialize never re-creates a retired agent (spec WS3 item 1)

- `materialize-dept-agents.sh` registers department folders as runtime agents. After consolidation the old specialty folders are still on disk (retire keeps files by design), and the core-v1 branch only knows the heads of the CURRENT marker -- so on a converted box whose marker had not yet reached `retired` (the window inside `--phase convert`), and on a converted box that lost its marker, a retired specialty agent was registered again by the very step that runs after the conversion.
- The converter's receipt (`workspace/.core-company-convert.receipt.json`) is now read on every run, in every phase, at the root or beside the build state. An id it lists under `retired` is skipped by name and never re-created. An absent or unreadable receipt changes nothing.
- On a core-v1 box the planner now receives the live config, the gateway's `cron list --json` jobs and the config's `bindings`, so the head list is the list WS1's converter acts on. The call reads the planner's own signature, so it works with both today's `roster(state, live, config, table)` and WS1's `roster(..., jobs, bindings)`. `OC_CRON_JSON` names a saved `cron list --json` for tests and reviewers; unreadable jobs mean the planner keeps every agent, never that it retires one.
- No model, `thinkingDefault` or provider setting is written on any agent (asserted by test).
- Names were already never overwritten on a core-v1 box (`:805-812`); the test that proves it now exists. Tests: `materialize-dept-agents-roster-shape.test.sh` T7 (m1: converted box -- retired ids not re-created, client head name preserved, head with no name gets one, no model setting written) and `materialize-dept-agents-company-scope.test.sh` Test 3 (m2: half-converted box, heads added, receipt lists 10 retired -- none of the 10 re-created, no name changed). Both fail on main: no receipt is read there, and the build state still lists the retired slugs as departments, so the planner's custom_heads registers them again.

## v13.1.91 - 2026-12-08 - fix(32): the parity guard learns the core-v1 roster (CORE-06 / spec WS3)

- `guard-department-runtime-parity.py` demanded one registered agent per Command Center `workspaces` row. After consolidation that is false by design: 48 specialty rows stay on the board, only the 11 department heads are registered, so a CORRECTLY consolidated box could never pass the gate that proves it is wired (and Phase 6e2 is install-blocking).
- When the build state carries `rosterModel == "core-v1"`, a row now also passes when `workspaces.department_group` resolves to a registered head (`dept-<department_group>`; `general` resolves to `dept-general-task`). A row with no group, or a group outside the shipped eleven, is custom and still needs its own agent. The two passes are reported separately ("N by own agent, M by department head"), plus `by_own_agent` / `by_department_head` / `department_head_matches` under `--json`.
- No marker: nothing changes. Same exit codes, same printed lines, same mismatch rows (the extra `department_group` field is added to a mismatch ONLY in core-v1 mode); the `--state` and `--groups-json` flags are the only new surface.
- The build state is found through the caller's `--config` directory first (`<dirname(config)>/workspace/.workforce-build-state.json`), so `run-full-install.sh` Phase 6e2 and the `update-skills.sh` belt-and-suspenders call both pick the marker up with no call-site edit. `run-full-install.sh` and `update-skills.sh` are NOT changed.
- Test: `test_guard_department_runtime_parity_core.py` (g1 a converted 48-row/11-head fixture PASSES and reports both counts -- fails 47 of 48 rows on main; g2 one missing head FAILS and names the department; g3 an unconverted box behaves exactly as today and no core-v1 key appears). Wired into the `department-runtime-parity-guard` fast guard and its path filters.
## v13.1.90 - 2026-12-08 - fix(32): Command Center update leftovers (ONB-CCLEFTOVERS)

- A client-edited file that upstream deleted is kept under `.client-preserved/`, and an interrupted earlier update (unmerged index, merge/rebase/cherry-pick/revert in progress) is saved on a `cc-rescue/<stamp>` branch plus plain copies, then cleared. A failed recovery makes the update-skills.sh gate skip the refresh; a client rename hit by an upstream deletion is refused; ignored or untracked client files are never overwritten; paths are read NUL-separated; the operator note lists only the client's own paths.
- The recovery builds the rescue commit with a temporary index and changes the live checkout (index, HEAD, MERGE_HEAD) only after the rescue is recorded. Any failure leaves `<git-dir>/onboarding-cc-leftover-unresolved`, which the update-skills.sh gate, the Command Center currency probe and the content-recheck fast path all honour on every later roll until a recovery succeeds. A client's `git rm --cached` file stays untracked. Skip notes name a rescue branch or an open git operation only when it exists.
- Round 6 (QC round 5: untrue operator lines across several failed rolls): the marker is now CUMULATIVE until a recovery succeeds. It keeps every rescue branch any attempt created (`rescue_branches=`), every tracked file an attempt really returned to the committed version (`reverted=` and `reverted_on=<branch><TAB><path>`, the first branch that captured it) and `checkout=changed` once anything really changed (`index=replaced` when the real index was rewritten); a later pre-rescue failure (a stale `index.lock`) rewrites it with the same facts and never with `checkout=unchanged` or an empty rescue. `checkout=changed` is written only for paths whose bytes on disk really differ after `cc_leftover_return_to` (measured, not queued) or when the real index was replaced. Every SKIP, failure and success line is built from the cumulative marker and the live refs: it names the branch that holds each reverted file's edit and the copy folder, and never says "No rescue branch exists" / "left exactly as found" / "all still in place" over an earlier change. An identical retry (same tree, same HEAD) reuses the earlier rescue branch and copy folder instead of piling up another. The currency probe no longer forecasts that the recovery "runs in this roll".
- Round 7 (QC round 6: two untrue operator lines): (B1) the success note's "no longer live" list now holds every client file this attempt or any earlier attempt (from the cumulative marker) really returned to the committed version, whether or not a fresh copy succeeded; copies are plain (`cp -p` and its uchg flag / read-only mode are gone), an identical copy already in a reused `.client-preserved/leftover-*` folder counts as kept, and "a plain copy could not be made" is printed only when no byte-identical copy exists in any copy folder. (B2) only the client's own paths (the ones the client changed before the update, not what upstream's side of a merge staged) are recorded as `reverted=` / `reverted_on=` or printed as client-edited; upstream's half-merged files are described as set aside (`upstream_set_aside=1`, a count in the note). Also fixed: a mode-only change that the clean-up puts back counts as a change; two attempts in one second get separate copy folders; a hand-finished leftover is reported as a stale marker; no untracked-files line directly before a leftover SKIP; no copy-folder claim when no file was copied.
- Round 8 (QC round 7): (blocking) when the last recovery attempt has nothing new to save (an earlier attempt already returned the files to the committed version and only the `--quit` step failed: merge, cherry-pick, rebase), the success note now also prints the "no longer live" list built from the cumulative marker (every `reverted=` file with its branch and copy), exactly as the other success branch does. A client who edits a file again between rolls now has that file tied to the NEWEST branch and copy (`reverted_on` is updated, not kept at the first branch). A mode-only change (chmod +x) is said to be kept on the branch only; no plain copy is claimed for it. "N untracked file(s) - not dirt, refresh proceeds" is printed only when the refresh really proceeds, never before any "refresh SKIPPED" (also the ordinary dirty-overlap SKIP).

## v13.1.89 - 2026-12-07 - fix(32): the watchdog cron lookup reads a cron list larger than one environment string

- `cc_watchdog_cron_lookup` passed `openclaw cron list --all --json` to Python in an environment variable; on Linux a string over 128 KB cannot be passed, so a big list read as unknown. It now travels on file descriptor 3. No other change.

## Unreleased - 2026-11-18 - fix(32): tenant readiness probe sends an explicit User-Agent, survives a Cloudflare edge 403, and the final installer call reads the client's own .env.local

`verify-tenant-readiness.py` sent the stock `Python-urllib` User-Agent. A Cloudflare-fronted public host answers that agent with its own 403 page before Access runs, which was neither an Access redirect nor a receiver refusal, so the probe failed with "authenticated readiness probe failed: HTTPError" and every `run-full-install.sh` pass (including `--update-only`) stamped a healthy Command Center `done-degraded` (`tenantReadiness`), which also kept the ZHC closeout deferred.

1. Every request (`_probe` and `_bounded_json`) sends `User-Agent: OpenClaw-TenantReadiness/1.0` unless the caller set one.
2. A 403 whose body is not JSON AND that carries a Cloudflare marker (`cf-ray` header or `Server: cloudflare`) raises the new `EdgeBlocked` and is probed on loopback like the Access redirect, with the same identity checks. A JSON 403/503 stays a receiver refusal, and an unmarked HTML 403, a 503 page, any other redirect and a network error still fail with no fallback.
3. `verify()` reads `tenantId` / `installationId` from the build state first, then `MC_TENANT_ID` / `MC_INSTALLATION_ID` (the startability gate's precedence).
4. `--env-file`: an unreadable file prints `{"ready": false, "missing": ["service environment unreadable: <error>"]}` and exits 1 instead of a traceback; the file never overrides `--port`.
5. The FINAL `run-full-install.sh` readiness call passes `--env-file "$DASHBOARD_DIR/.env.local"`, like the interview calls.

Tests: `tests/unit/verify-tenant-readiness-access.test.py` (29 cases; 12 failed on the previous probe and installer).

## v13.1.68 - 2026-10-29 - fix(32): `backfill-dept-agent-personalization.sh` keeps its backups in the box's central backup folder, not inside the department

The backfill copied each department's IDENTITY / SOUL / MEMORY / HEARTBEAT files to `<dept>/.backfill-backup-<UTC stamp>/` before re-scaffolding them, so a backup folder sat inside every department it touched and was walked by every scanner afterwards. It now copies them to `<OpenClaw root>/backups/backfill-dept-personalization/<UTC stamp>/<dept>/` (resolved by `shared-utils/central_backup.py`, outside every workspace) and prunes that tool's folder to the newest 3 runs after the pass. A dry run creates nothing. If `central_backup.py` is not installed yet the script stops before writing anything and says to run the weekly update first. Folders earlier runs left inside a department are moved to the same place by the roll (`update-skills.sh` `migrate_backups_out_of_departments`).

Tests: `tests/unit/backups-out-of-departments.test.sh` (the migration picks up `.backfill-backup-<stamp>` and the other stray backup shapes; 69 checks, 18 mutants caught).

## v13.1.67 - 2026-10-29 - fix(32): the installer repairs a missing better-sqlite3 native binding, and a pin-current box stamps commandCenterBuildFresh

Two faults from the last Big Fleet Roll, both in `run-full-install.sh`.

1. **Native binding (#12).** A user npm config with `ignore-scripts=true` made `npm ci` skip better-sqlite3's install script, so its native binding was never built and the refresh died at `db:push failed; migration incomplete`. After `npm ci`, `cc_install_locked_dependencies` now calls the new `cc_ensure_sqlite_binding`: it loads better-sqlite3 (`new Database(":memory:")`) with the exact node the Command Center runs on (`cc_with_node`). If that fails it runs `npm rebuild better-sqlite3 --ignore-scripts=false` for that one package, on that node, and loads it again. The flag is per command, so the user's npm config (global or project) is never changed. A checkout without better-sqlite3 in `node_modules` is left alone; a binding that still will not load after the rebuild stops the install with the real reason instead of the later `db:push` failure.
2. **AT_PIN stamp (#13).** On a pin-current box the `CC_AT_PIN=1` branch of `cc_route_update_through_canonical_path` returned before anything stamped `commandCenterBuildFresh`, so the FINAL check saw the key unset and a successful run ended `done-degraded` (`ccBuildFresh(6)`). That branch now stamps the key from the same content oracle every other path uses (`build-inventory.sh --verify`): `true` when the served `.next` verifies against the checkout, `false` (still degraded, recovery retries) when it does not. It still deploys nothing.

Tests: `scripts/test-d18-d19-npm-ci-node-and-cron-agent-rebind.sh` (6 new cases, 3 failed on the previous installer) and `tests/unit/cc-update-path-build-fresh.test.sh` (3 new cases, 2 failed on the previous installer). skill-version v13.1.66 -> v13.1.67.

## v13.1.65 - 2026-10-28 - fix(32): the public host's registry entry records the owner's Access subject at provision; tenant doc matches the persona-context rule

`interview-launch.py provision` now records `subjects: [<owner email>]` on the public host's `MC_TENANT_REGISTRY_JSON` entry when it creates the entry and the build state holds a real owner `contactEmail` (never a `pending+` placeholder, never added to an existing entry). Issuer and audience still come only from the live Cloudflare Access login, which `register-access` reads; boxes hold no Cloudflare credentials, so the roll reports a host still missing them on a `CC_TENANT_REGISTRY_ACCESS_MISSING` line (`shared-utils/ensure_cc_tenant_env.py`). `TENANT-CONFIGURATION.md` now states the rule the Command Center applies to the persona company config (no id fields, or every id field equal to the key). skill-version v13.1.64 -> v13.1.65.
## v13.1.66 - 2026-10-28 - fix(32): the tenant readiness probe no longer fails on a public host behind Cloudflare Access

`verify-tenant-readiness.py` called `/api/auth/tenant-ready` on the PUBLIC hostname. A host behind Cloudflare Access answers that with a 302 to its login page, so the probe failed with "authenticated readiness probe failed: HTTPError", `commandCenterTenantReady` stayed false, and every `--update-only` run stamped the build `done-degraded` with `commandCenterDegradedPhases=tenantReadiness` even on boxes with complete tenant ids. The probe now treats a redirect to the host's own `*.cloudflareaccess.com` login as "Access in front" and asks the Command Center on this box instead (`http://127.0.0.1:<port>/api/auth/tenant-ready` with the public `Host` header and the same bearer token; `--port`, which `run-full-install.sh` now passes as `$DASHBOARD_PORT`). The receipt is checked against the same exact tenant, company, installation, host and protocol identities. Redirects are still never followed, any other redirect or failure still fails with no fallback, and a 403/503 from the receiver is now reported with the receiver's own `missing` names (for example `persona_company_context_or_catalog`) instead of a bare `HTTPError`. skill-version v13.1.64 -> v13.1.66.

## v13.1.64 - 2026-10-27 - chore(batch-20261027-0754): version stamp for T-56 (scope includes T-57)

Batch 20261027-0754 version stamp, Skill 32 v13.1.63 -> v13.1.64. T-56 (`pb/PBB-944/t-56-rebase` @ `75d69adb`) touches skill 32 files in this batch (`32-command-center-setup/scripts/verify-tenant-readiness.py`; scope includes T-57). No skill code changed in this commit; version stamp only.

## v13.1.60 - 2026-10-14 - model doctrine cleanup: client choice or configured default

`register-routing-dept.py` no longer writes a hardcoded model chain for a newly registered department: the entry takes the client's explicit `--model-primary` / `--model-fallbacks` choice, or inherits the client's configured default model (`agents.defaults.model` in openclaw.json), and stops with an ask-the-client error when neither exists. `run-full-install.sh` no longer rewrites a retired model id to a named successor: a retired id resolves to the box's own configured default model, and is left untouched with a `retired-unresolved` note when the box has no usable default. Anthropic/Claude exclusions unchanged. skill-version v13.1.59 -> v13.1.60.

## v13.1.48 - 2026-10-08 - Standard placeholder company builds the board without an interview (STD001)

`run-full-install.sh`: when build-state carries `companyMode = "standard-placeholder"` with `standardPlaceholder.status = "active"` (interview incomplete 14+ days, onboarding v26.4.7), the interview gate (BLOCK A to B) is skipped and BLOCK B runs for the standard company. BLOCK B treats an `--update-only` refresh as a full install (`BLOCK_B_UPDATE_ONLY`) until the first `done` stamps `standardPlaceholder.ccProvisionedAt`. `interviewComplete` is never changed and `/interview` stays open. Real-interview gating is otherwise unchanged. Tests: `23-ai-workforce-blueprint/scripts/test-standard-placeholder-install-gate.sh`.
## [13.1.47] - 2026-10-08 - INF002

- Runtime-parity guard test now proves every ALIAS_MAP pair matches board slug and runtime id both ways, plus the legal-compliance inverse through the CLI (INF002 F). No guard behavior change: main already matched both directions.

## v13.1.44 - 2026-10-08 - A hung contract check can no longer wedge an update; Command Center pin raised to v7.6.110

The CC contract check (`openclaw-contract-check.mjs`, shipped by the Command Center repo) printed OK and then never exited on one Mac, blocking the updater for 39 minutes. It is now run through `scripts/run-bounded.sh`: stdin from /dev/null and a 120 second hard limit (perl alarm, works on macOS without GNU timeout), from both `run-full-install.sh` and `update-skills.sh`. `cc-compat.json` `commandCenter.pinnedTag` moves v7.6.102 to v7.6.110 (the tag at Command Center main) so boxes get the latest Command Center.

## v13.1.43 - 2026-10-07 - Test: new department agents are scaffolded with multimodal off

`materialize-dept-agents-roster-shape.test.sh` now asserts that newly scaffolded department agents carry `memory.search.multimodal.enabled=false` (the scaffold already did; this pins it so a text-only local embedder never meets a multimodal agent). No script change.

## v13.1.41 - 2026-10-06 - Persona company contexts are written by every update

`TENANT-CONFIGURATION.md` no longer says operators add `MC_PERSONA_COMPANY_CONTEXTS_JSON` by hand: `shared-utils/ensure_persona_contexts.py` writes and verifies it on every update.

## v13.1.20 - 2026-09-21 - The parity guard can see agents.entries, and a dept folder stops becoming a doubled agent id

Three findings from the client box at the v25.1.66 skills roll.

**The parity guard was blind to the roster.** `scripts/guard-department-runtime-parity.py` read only `agents.list`; the box carries `agents.entries` (100 entries, 66 `dept-` prefixed). On an entries-mode box it saw ZERO agent ids and reported EVERY department as having no runtime, failing the roll. It now reads both shapes, taking the object key and each entry's own `id`. A genuinely missing runtime is still a FAIL.

The archived exclusion was already correct — `archived_at IS NOT NULL` rows have been excluded with `"reason": "archived"` since migration 095's guard. Proven with a fixture rather than assumed.

**The runtime materializer wrote doubled agent ids.** `scripts/materialize-dept-agents.sh` keys on the raw department FOLDER name and builds `f"dept-{slug}"`; the client's folders are named `<name>-dept`, so 22 rows landed as `dept-app-development-dept`. The scan now strips a leading `dept-` or trailing `-dept`.

That is an affix strip, NOT `canonical_dept_slug()`. The first attempt used the full canonicaliser and broke `materialize-dept-agents-roster-shape.test.sh` T4, dropping a folder named `Sales & Marketing`: case, spaces, `&` and collision detection are already handled downstream where the entries key is built.

**A department with no ACTIVE workspace row now gets no runtime entry**, with one log line naming it. Absent or unreadable board means write everything, as before.

**A parity finding is no longer a failed refresh.** On `--update-only`, `scripts/run-full-install.sh` WARNs and lets the roll finish; a FULL install still refuses.

New: `scripts/test_runtime_parity_and_slug.py`, 16 assertions on real sqlite boards, mutation-proved (4 red).

## v13.1.18 - 2026-09-21 - The installer finds the build state where it actually is

Verified on the operator's own box: `scripts/run-full-install.sh --update-only` built `STATE_FILE` from `OPENCLAW_WORKSPACE_PATH`, which `oc_set_platform_paths` sets from openclaw.json's `agents.defaults.workspace` (there `~/clawd`), while the real file lives at `~/.openclaw/workspace/.workforce-build-state.json`. With no state found, `interview-launch.py`'s inspector returned `requiresInitialization: true, companySlug: null` and the run exited 8 demanding an interactive interview on a fully built box.

A configured path is a hint, not evidence. `shared-utils/resolve-oc-root.sh` gains `resolve_build_state_workspace()`, which returns the first candidate that actually contains the file — `OPENCLAW_WORKSPACE_PATH`, `$OC_ROOT/workspace`, `~/.openclaw/workspace`, `/data/.openclaw/workspace` — and records every path tried. `run-full-install.sh`, `scripts/materialize-dept-agents.sh` and `scripts/backfill-per-dept-healer.sh` all resolve through it, so no two scripts read different copies.

When NO candidate has the file the installer falls back to the configured path and names every path searched. That is deliberate: a fresh install has no state file anywhere and the configured path is the correct place to write one.

Also: v25.1.66's name fallback could match an ARCHIVED workspace and update it, resurrecting a department the client archived. Both lookups in `_find_existing_workspace` now exclude archived rows.

## v13.1.17 - 2026-09-21 - Archived departments stay archived, a renamed one stays one column, and the company split is legible

Four findings from one client box during a v7.6.35 roll, measured by diffing the Command Center DB against the pre-deploy backup.

**48 agents were seeded into 12 ARCHIVED workspaces.** `scripts/materialize-dept-agents.sh` picks departments two ways and neither filtered `archived_at`: the workspaces query, and the manifest path which resolves by slug and never touches that query. The query gains `AND archived_at IS NULL`, and a per-workspace check sits after `ws_id` resolution so it covers both paths with one guard. An archived department gets no agents and no head link. Nothing writes `archived_at` — skipping is the fix; un-archiving would be a different bug.

**A renamed department became two columns.** `scripts/seed-workspaces.py` now looks for the same department already on the board by case-insensitive NAME, scoped to this company, before inserting. A hit UPDATES that row. No alias table was added: `shared-utils/canonical_slug.py` already maps `billing` → `billing-finance` and `legal-compliance` → `legal`, which is both pairs the client hit, and a second table would be a duplicate rule to drift.

**The company guard fired with nothing to act on.** The DB held three company rows (`default`, `wakeuphappysis`, `wake-up-happy-sis`). The seeder now prints ONE `[company-split]` line naming every company owning live workspaces, which owns the catch-all, and whether that differs from the id being seeded as. The guard itself is unchanged.

**The installer mirrored `MC_COMPANY_ID=default`** while live workspaces sat 31 under `wakeuphappysis` and 9 under `default`; the CC's ingest is company-scoped, so the catch-all `general-task` became unresolvable and routed tasks landed unrouted. `scripts/run-full-install.sh` now compares the mirrored value against the catch-all's owner after the cc-env mirror step, prints one loud `[cc-env] MC_COMPANY_ID MISMATCH` line and a state marker, corrects it on a FULL install, and in `--update-only` warns without touching it.

**Not done here:** the hard DELETE of 22 archived rows is in the Command Center's `scripts/sync-departments-from-build-state.py` (`--prune`, line 658; duplicate collapse, line 539), not in onboarding, and Phase 6c never passes `--prune`. A test pins that no installer script here gains a workspace delete.

New: `scripts/test_seed_workspaces_installer_hardening.py`, 15 assertions on real sqlite fixtures, wired into `full-funnel-pipeline.yml`, mutation-proved three ways.

## v13.1.16 - 2026-09-21 - A department's own slug beats the map key, so the board stops gaining a twin per department

The client artifact's department map is keyed `<name>-dept` while each entry names its real folder (`"account-management-dept": {"folder": "account-management", ...}`). v25.1.61 folded on the KEY, so all 34 departments were slugged `…-dept` while readers that take the slug off the entry produced the bare name.

`scripts/seed-workspaces.py` never showed it: `_canonical_dept_slug()` strips a trailing `-dept`, so this reader rescued the bad slug on the way to the insert. The Command Center's `phase=6c sync-departments`, which does not canonicalise, wrote `…-dept` verbatim. One department, two identities, a duplicate workspace for each, and 40 board columns became 74.

The fold now resolves identity by precedence `id` → `slug` → `folder` → the map key, using the key only when the entry carries none of the three and stripping a trailing `-dept` only from a key-derived slug. The inline `except ImportError` fallback in `scripts/seed-workspaces.py` carries the identical rule.

The fold's output is now canonical on the way OUT, so no reader has to rescue it and no two readers can disagree — which is the condition `seed-workspaces.py` and the `phase=6c` sync were failing, and what the client's `department company belongs to a different company` refusal was standing on.

## v13.1.15 - 2026-09-21 - A departments.json whose "departments" key holds an object keyed by slug now seeds

Verified on a client Mac: the real `departments.json` on the box is

```
{"company": ..., "total_departments": 34, "total_roles": N,
 "departments": {"account-management-dept": {...}, ...}}
```

The `departments` KEY holds an OBJECT keyed by slug, not a list. The shared envelope normalizer refused that outright, so 34 real departments read as a hard error and `seed-workspaces.py` could not seed the board.

A slug-keyed object of department objects now folds into a list wherever it appears, under the `departments` key or at the top level. The key fills `id` and `slug` only when the entry does not carry its own, and file order is preserved. The fold is refused unless EVERY value is an object, which is what keeps a metadata envelope from ever being read as a department map.

`scripts/seed-workspaces.py`'s inline `except ImportError` fallback (the copy marked KEEP IN SYNC, used on a box whose shared-utils predates the module) carries the identical rule.

**The metadata keys can no longer reach the board.** When `departments` is present its value is folded and returned before any top-level key is iterated, so `company`, `total_departments` and `total_roles` are never candidates. That is the guarantee behind the four bogus workspaces named "Company", "Total Departments", "Total Roles" and "Departments" that an older key-folding bug put on a live client board. `seed-workspaces.py`'s shared-client mutation guard is untouched; a correct file simply stops handing it a department named `company`.


## v13.1.14 - 2026-09-21 - Starter cards are for a new board only, and a wrapped departments.json is not a list of departments

Two defects seen together on one client Mac.

`scripts/seed-dashboard-content.py` seeds a "Welcome to <workspace>" card so a brand-new board renders something on first load. Its guard is "this workspace has zero tasks", which on a mature board is true of every department the client has never used, and `scripts/run-full-install.sh` Phase 6e ran the seeder in `--update-only` mode too. A routine code roll therefore dropped ten fresh welcome cards into a live backlog months after install, and the Command Center's grooming loop spawned failing "Author SOP: Welcome to X" work off them. The seeder now takes `--no-starter-tasks` (or `SEED_STARTER_TASKS=0`) and Phase 6e passes it whenever `UPDATE_ONLY=true`, logging one INFO line that says so. Companies and per-department head-agent rows are still ensured either way — those are idempotent identity and runtime rows, not board content. A full install is unchanged.

`scripts/seed-workspaces.py` folded EVERY key of a dict-shaped departments.json in as a department id. `<company_dir>/departments.json` legitimately ships wrapped — `23-ai-workforce-blueprint/scripts/retire-confirmed-decline.sh` writes `{removedWithProvenance, departments}` and `build-workforce.py` preserves that shape — and the client's file carried `{company, total_departments, total_roles, departments}`. The board gained four bogus workspaces named "Company", "Total Departments", "Total Roles" and "Departments"; install phases 6b and 6c exited non-zero and the 6e2 department-runtime-parity guard failed listing those four. The envelope layer now goes through one shared normalizer, `shared-utils/departments_payload.py`: a list is used, an object with a `departments` list is unwrapped, and anything else fails loudly naming the path and the top-level type. A dict's keys are never departments.

The Command Center's own `scripts/sync-departments-from-build-state.py` reads the same file and calls `.get("id")` per item, which on a dict yields string keys — the `'str' object has no attribute 'get'` behind Phase 6c's non-zero exit. That script lives in blackceo-command-center and is not changed here.

Tests: `scripts/test_seed_dashboard_starter_tasks.py` (new, 17) and `scripts/test_seed_workspaces_normalize.py` (7 -> 14, including an end-to-end `seed()` on the client's exact envelope). Onboarding v25.1.57.

## v13.1.13 - 2026-09-18 - An invitation origin must be a hostname, never an IP address

`scripts/interview-launch.py`'s `public_origin()` asked only whether an IP literal was globally routable, so `https://8.8.8.8` and any other public address were accepted as an invitation origin. No certificate exists for an address under the hostname the tenant registry selects configuration by, so an accepted literal would have carried a client's private sign-in link to an origin no tenant is registered under. Every literal is now refused, loopback and private ones included; hostnames are unaffected. Test added in `tests/unit/interview-launch.test.py`.

## v13.1.12 - 2026-09-18 - Cross-reference the paired Command Center pull request, not its version

Documentation only. The paired Command Center release was renumbered five times while both pull requests were open, because that repo shipped several patches from unrelated branches. Every line naming the number went stale within minutes. The entries now point at the pull request, which does not move.

## v13.1.11 - 2026-09-18 - Correct the paired Command Center release number

Documentation only. The v13.1.10 entry named a paired Command Center version that kept moving: that repo released several patches from unrelated branches while the paired PR was open. The entry now points at the pull request instead of a number that rots. No script, no behaviour change.

## v13.1.10 - 2026-09-18 - The automatic launcher reads a deadline-free interview link as live

`scripts/interview-launch.py` decided an invitation was spent by requiring `invitationExpiresAt` to be an integer in the future. A Command Center whose links stay valid until the interview is complete records no deadline at all, so a link the sender had just minted and delivered successfully would have been declared `renewal-required` and the launch would have raised. A recorded null now means live. A stated deadline is honoured exactly as before, and a missing field, a wrong type or a time already past still mean this client needs a fresh link, so absence and null stay distinguishable. Paired with onboarding v25.1.50 and the Command Center release in blackceo-command-center#366.

## v13.1.9 - 2026-09-17 - universal-sops craft-cluster SOP ingest (ISSUE-12)

`scripts/ingest-sop-library.py` gained a `--craft-clusters` mode that reads `universal-sops/<cluster>/SOP-*.md` and upserts each file into the Command Center SOP library, mapping `podcast-craft` to department `podcast`. Those SOPs were in neither source the ingester knew about: not the shared `sops.jsonl` release asset, and not `23-ai-workforce-blueprint/templates/role-library/<dept>/sops/` (role-library/podcast ships roles but no `sops/` directory), so the podcast department showed zero SOPs in the dashboard and in semantic SOP search on every box.

Identity is the same `sop_ + sha256(slug)` the JSONL pass uses, so the ingest is idempotent by slug and cannot collide with a shared-library row. It performs a local sqlite upsert only: no download, no network, zero embedding API calls, and nothing is ever deleted. The caller is `update-skills.sh` step U6c1b, which runs on every roll regardless of what the shared-library check decided, so a box already at canonical population gets the rows too. `scripts/ingest-sop-library.sh` is deliberately left alone: its already-populated skip gate is a contractual no-write path, and `tests/unit/sop-library-update-path-ingest.test.sh` asserts the database is byte-identical after it.
## v13.1.8 - 2026-09-17 - ISSUE-04: the Command Center self-heal watchdog is finally SCHEDULED

The Command Center ships `scripts/watchdog-cc.sh` (a */5 self-heal for pm2 crash
loops, EADDRINUSE, duplicate/legacy app-name zombies, `cc-start.sh` stale-build
refusal receipts, and the scheduler-stalled class), and this installer's own pm2
app-name contract block has NAMED that file since v16.1.7 - but no installer in
this repo ever registered it as a cron. `mac-mini-bootstrap.sh` wires the pm2
launchd job and nothing else. So the watchdog shipped to every box and fired on
none of them: a live client Mac reported "healthy" for 41 hours with no card
moving until an operator ran `pm2 restart` by hand. A self-heal that nothing
schedules is the same as no self-heal.

- `scripts/run-full-install.sh` now registers an openclaw cron named
  `cc-watchdog` on `*/5 * * * *`, delivery none, with `WATCHDOG_SELF_HEAL=1`,
  `WATCHDOG_PORT` and `WATCHDOG_CANONICAL_DIR` (the three variables
  `watchdog-cc.sh` actually reads; it has no pm2-app-name variable, the
  canonical name is compiled into both repos).
- Registered as PHASE 6j, deliberately OUTSIDE the phase-6 if/elif/else, so all
  three of its branches converge on it: a fresh full install, an `--update-only`
  refresh, and the already-done skip all schedule the watchdog. It sits in
  BLOCK A, above the interview gate, because a wedged board needs restarting
  whether or not the client has finished their interview. Existing boxes pick it
  up on the next fleet roll with no separate remediation pass.
- Idempotent by `--declaration-key skill32-cc-watchdog` (the CLI's own
  add-or-converge identity - `cron add` has no dedupe of its own, which is how
  one box accumulated nine copies of the same tick). On a CLI without the flag,
  an explicit remove-then-add by resolved job id reaches the same one-job end
  state. A job found DISABLED is re-enabled; a durable tombstone is never
  overridden.
- The cron payload stays a single plain command string. Environment travels via
  `--command-env` when the installed CLI advertises it, otherwise through a
  generated wrapper at `$OC_ROOT/scripts/cc-watchdog-run.sh`.
- Fail-soft, matching `install.sh`'s own cron registrars: no openclaw CLI, a
  failing `cron add`, or a Command Center checkout too old to carry
  `scripts/watchdog-cc.sh` each log a loud PENDING or SKIPPED line and let the
  install continue. None of them fails the run.
- `qc-command-center-setup.sh` now asserts the installer still carries the
  registration, and warns when the job is not live on the box.
- New coverage: `tests/unit/cc-watchdog-cron-registration.test.sh` (11 cases,
  45 assertions) extracts the registrar and its helpers verbatim and drives
  them against a fake openclaw CLI. Falsified against the pre-fix tree: 40
  failures there, 0 after the fix. Enforced by
  `.github/workflows/cc-watchdog-cron-guard.yml`.

## v12.9.57 — 2026-08-31 — FIX 26: non-self-issuable signoff + gated CC-API status writes (scripts/move-task.py)

- `move-task.py` can no longer self-issue a signoff: any status write that would
  mark a task complete/signed-off is gated behind a non-self-issuable signoff path,
  so a task never records its own QC verdict.
- All Command Center status transitions now go through gated API writes from
  `move-task.py`, instead of the previous non-gated `status` writes that let the
  worker task move itself.
- New unit coverage (`tests/unit/move-task-persona-lifecycle.test.sh`) proves the
  persona-lifecycle contract: self-signoff is refused, gated writes land, and a
  non-gated write fails closed.

## v12.9.52 — 2026-08-04 — qc-command-center-setup.sh's unbounded `find $HOME` no longer hangs a routine roll

Two unconditional `find $HOME /data -maxdepth 4 ...` scans (checkout dir + package.json)
ran on every QC pass. On a real, in-use Mac (`~/Library`, sync-mirror trees,
node_modules-heavy dev folders) `maxdepth 4` alone did not bound the cost — measured
20+ minutes PER find (40+ minutes for the pair), reading as a hang. Fixed: check the
same known/candidate CC locations `update-skills.sh`'s `cc_resolve_existing_dir()`
uses first (the common case never touches `find`), fall back to a depth- and
time-bounded, heavy-dir-pruned `find` only when nothing is found at a known location.
Also fixed a pre-existing `CC_PORT: unbound variable` crash (found while testing the
above) — the real `lib-shared.sh` `resolve_platform_paths()` never exported `CC_PORT`;
defaulted it to 4000 to match this script's own fallback stub.

## v12.9.46 — 2026-07-21 — phase=3b now REPORTS the pre-reclassification residue it stops failing on

`vertical-derivation-guard.py` gained evidence-based grandfathering for
departments that were universal FLOOR when they were provisioned and were later
reclassified as industry-gated (`listings`, demoted by `b3e25876` on
2026-06-28). That lifted an install-blocking rc=3 on 28 of 30 reachable boxes —
but a `rc=0` that hides what is actually on disk would just be the same failure
in the other direction.

So phase=3b now parses the guard's JSON on the PASS path and re-logs, at
**WARN**, every grandfathered department (with its demoting commit and the exact
witness that justified it) plus every guard warning — including
`NO_DECLARATION_RECORD` when the box carries no `verticalPacks` record — and
closes with an explicit "REPORTED, NOT REMEDIATED" line pointing at
`$OC_ROOT/workspace/provisioning/vertical-derivation.json` so cleanup can be
driven from the receipt instead of a fresh fleet survey. The rc=3 `fail_install`
path is unchanged; nothing is added or removed from any box.

## v12.9.43 — 2026-07-20 — SOP V2 library ingestion is now safe to run on EVERY roll (idempotent, non-clobbering, fail-loud)

The updater synced FILES but never populated the SOP DATABASE. A box could run
the update, receive every file, report a green "update complete", and still
hold a demo-fixture-sized `sops` table: 24 rows (23 of them the Command
Center's own `autoSeedStarterSOPs` boot seed) against a canonical library of
2,555 — with `SELECT COUNT(*) FROM sops WHERE source IS NOT NULL` = 0, i.e.
nothing had EVER been ingested from any file. Semantic SOP search covered
0.9% of the corpus while the box reported healthy.

`ingest-sop-library.sh` existed but no update path invoked it fail-closed.
`run-full-install.sh` phase 6i does ingest and does run in `--update-only`
mode, but `update-skills.sh` invoked it as
`if bash "$_CC_RUN_INSTALL" --update-only ...; then ✓ else ⚠ fi` — a phase-6i
`fail_install` was swallowed into an advisory line that never latched a gate,
never withheld the stamp, and never failed the run. Phase 6i also skips itself
entirely (exit 0) when no `CLIENT_SLUG` resolves, and is a documented no-op
when the box's CC checkout is not at the installer's hardcoded `DASHBOARD_DIR`.

Changes to `scripts/ingest-sop-library.sh` (all so the new `update-skills.sh`
Step U6c can run it unattended on every box on every roll):

- **Manifest pin.** Release tag, asset name, sha256 and canonical row count now
  come from the new `shared-utils/sop-library/SOP-LIBRARY-MANIFEST.json`, the
  single source of truth shared with the updater and `embedding_health.py`.
  Hardcoded fallbacks preserve pre-manifest behaviour.
- **Already-populated skip gate.** A box at/above the canonical population is
  left completely untouched — no download, no backup, no write, no network I/O.
  This is what makes a healthy box (e.g. one already carrying 2,578 = 2,555
  library + 23 starters) safe from a roll, and makes re-runs free.
  `SOP_LIB_FORCE=1` overrides.
- **sha256 hard gate.** A corrupt/truncated/substituted asset is never ingested
  (exit 5), mirroring `provision_sop_embeddings.py`'s contract.
- **Post-ingest population assert.** The Python ingester tallies per-row upsert
  errors and still exits 0, so "it ran" was never proof "it landed". The table
  is now re-read and the script exits 7 rather than report a green lie.
- **Embedding-cost transparency.** Ingestion is CONTENT ONLY and makes ZERO
  embedding API calls, so it cannot bill a client's key. The script now says so
  explicitly and prints an operator note that the ingested rows are UNEMBEDDED
  and that embedding them is a separate, explicitly-chosen, client-billed action.

The row counts reconcile exactly: the asset holds 2,618 JSONL records / 2,617
distinct slugs, and the ingester keys rows on `sop_<slug>` truncated to 60
chars, so 62 long slugs collapse and the asset lands as exactly 2,555 rows —
which is why a fully-populated box reads 2,578 and not 2,555 (the starter and
library id-spaces are disjoint, verified 0 collisions).

## v12.9.42 — 2026-07-20 — APPDIR-01: `--app-dir` / `$CC_APP_DIR` honored, and a non-checkout `--update-only` now FAILS LOUD (run-full-install.sh)

A false-success defect: `--update-only` could deploy nothing and still report
success, so a fleet roll would collect green receipts for code that never
shipped. Three lines, one failure mode:

1. `DASHBOARD_DIR` was hardcoded to `${HOME}/projects/command-center` with **no
   override of any kind** — no flag, no environment variable.
2. The `update.sh` call site exported `CC_APP_DIR="$DASHBOARD_DIR"` and
   `CC_PORT="$DASHBOARD_PORT"`, **clobbering** any ambient value, so pinning the
   env var could not rescue (1) either.
3. When that hardcoded path was not a git checkout, the phase logged
   `WARN ... .git not found — run full install first (skipping refresh)` and
   fell through the **entire** phase — no build, no restart, and no failure.

Proven on the operator Mac, where `~/projects/command-center` exists as a
non-git DATA directory (mission-control.db plus backups) while the live install
sits elsewhere. Phase 6 deployed nothing and did not fail; on a box whose
downstream gates are green the run ends 0.

Fixed:

* `cc_resolve_dashboard_dir()` — precedence `--app-dir` > `$CC_APP_DIR` >
  `${HOME}/projects/command-center`, and `DASHBOARD_PORT` now honors an ambient
  `$CC_PORT` (default `4000` unchanged). Because `DASHBOARD_DIR`/`DASHBOARD_PORT`
  are now DERIVED from those variables, the `update.sh` call site propagates an
  operator pin instead of overwriting it. `--app-dir` with a missing or empty
  path exits 2 rather than silently falling back.
* `cc_validate_cc_checkout()` — MIRRORS `blackceo-command-center`'s
  `update.sh:_cc_validate_checkout`: git top-level, `origin` remote resolving to
  the Command Center repo by normalized slug, required app structure, and
  `package.json` naming the app. It cannot be REUSED across repos because this
  installer must resolve the directory before any checkout is guaranteed to
  exist. ONE DELIBERATE DIVERGENCE: `ecosystem.config.cjs` and
  `scripts/atomic-deploy.sh` are NOT required markers here, because this
  installer's own tier-3 update path exists to serve older boxes whose checkout
  has neither. Using `git rev-parse --show-toplevel` also means a linked
  worktree — where `.git` is a FILE, not a directory — validates correctly; the
  old `[[ -d "$DASHBOARD_DIR/.git" ]]` test did not.
* `cc_assert_update_only_checkout()` — fails CLOSED via `fail_install` (exit 1),
  naming the resolved path, WHY it was rejected, and the `--app-dir` remedy.
  Never a silent, green skip. On success it canonicalizes `DASHBOARD_DIR` to the
  validated physical path so every downstream `cd`/git/npm call operates on the
  directory that was actually verified.

The full-install branch is unchanged: there, a missing `.git` still means
"clone it here", which is correct.

New `scripts/test-cc-app-dir-resolution.sh` (16 cases) extracts the four fixed
functions verbatim via function-name-anchored awk AND runs the real installer
end-to-end against sandboxed HOMEs with local-path git remotes (no network, no
gateway, no pm2, no credentials, no box touched). It covers precedence, the
anti-clobber contract, `$CC_PORT`, all four rejection reasons, valid-checkout
and linked-worktree acceptance, and the fail-closed exit. Measured against the
pre-fix revision it reports 1 passed / 27 failed; with this fix, 16 passed / 0
failed. Wired into new CI workflow `cc-app-dir-resolution-guard.yml`. The
sibling D6/D7 guard is unaffected (14 passed / 0 failed before and after).

## v12.9.39 — 2026-07-16 — X/U-X3 (U93): heartbeat-canary-probe.py renamed to heartbeat-embedding-probe.py

`scripts/heartbeat-canary-probe.py` renamed to `scripts/heartbeat-embedding-probe.py`
(D20 Option B, "CANARY, THEN HOLD" -> "PROVE ON THE OPERATOR BOX, THEN HOLD"
doctrine scrub). A one-release shim is retained at the old path — `os.execv`'s
the new script in the same process, forwarding `*sys.argv[1:]` — so any live-box
cron still calling `heartbeat-canary-probe.py` keeps resolving unchanged.
`HEARTBEAT.md` prose updated to match. `install.sh`/`update-skills.sh` persist
BOTH the new script and the old-path shim for the one-release window. No behavior
change to either the renamed script or the shim; verified byte-identical output
between old-path shim and new path. See root `CHANGELOG.md` / `61-loop-protection-
system/CHANGELOG.md` for the sibling `loop-protection-canary.sh` rename in the
same unit.

## v12.9.38 — 2026-07-12 — fix(cc): D6 update-only credential-mirror gate + D7 detached-HEAD-safe git sync (run-full-install.sh)

Two installer defects fixed together, both in `run-full-install.sh`:

- **D6 — credential-drift on a code-only roll.** `cc_write_env_local()` called `cc_mirror_api_auth_to_agent_secrets()` **unconditionally**, including during `--update-only` (the mode a code-only fleet roll drives via `update-skills.sh`'s CC refresh). The mirror WRITES into `$OC_ROOT/secrets/.env` whenever `MC_API_TOKEN`/`WEBHOOK_SECRET` are absent OR hold an empty placeholder there — exactly the store `scripts/fleet-roll/preflight-credential-guard.sh` fingerprints (label `openclaw-secrets-env`). A box in either state would have its guarded credential store mutated mid-roll by an update that never intended to touch credentials, the guard's `do_verify` would see CONTENT CHANGED, and the runbook would force-revert an otherwise-healthy box — and because the revert undoes the mirror's own write, the box would drift/revert on every subsequent roll too. **Fix:** the mirror call is now gated on `UPDATE_ONLY` — it runs ONLY on a full install (first-time provisioning); `--update-only` never writes the agent credential store. The existing loud post-condition (unchanged) still catches a genuinely under-provisioned update-only box and names the remedy (a full install). The guard itself is untouched and stays strict — this removes the CAUSE of the drift, not the detector.
- **D7 — CC update was a silent no-op on a detached-HEAD checkout.** Both git-refresh call sites used a bare `git pull --ff-only`, which ABORTS on a DETACHED HEAD (`"You are not currently on a branch"`) — the exact shape of a client Command Center pinned to a version tag. The abort was swallowed to a `WARN` and the stale checkout kept, so `npm install` / `db:push` / build all ran against OLD code and the CC never advanced. **Fix:** new `cc_git_sync_to_default_branch()` fetches origin's default branch and either fast-forwards (`git merge --ff-only`, already on a branch) or re-attaches (`git checkout -B <branch> origin/<branch>`, detached). Both call sites now use it. Never uses `git reset --hard` / `checkout -f` / `git clean`, so gitignored files (`.env.local`, `*.db`) are untouched by construction and a tracked local patch (e.g. `logo-config.json`) either carries across cleanly or makes the helper refuse non-destructively on a genuine conflict — identical safety posture to the old ff-only abort, just no longer blind to the detached case.
- **Tests.** New `scripts/test-cc-update-only-credential-and-git-sync.sh` (14 cases) extracts both fixed functions verbatim from the real installer (awk, function-name anchored) and exercises them against sandboxed HOMEs / a real local git remote: D6 teeth + fixed-gate behavior in all three credential states (absent/empty/present) under both `UPDATE_ONLY` values, plus the REAL `preflight-credential-guard.sh` proving no drift from the fixed call during a roll while genuine external drift is still refused; D7 teeth (bare `git pull --ff-only` fails on detached HEAD) + fixed detached-sync/attached-fast-forward/non-destructive-conflict-refusal/gitignored-file-survival, plus a static check that the new helper never invokes a destructive git verb.

## v12.9.36 — 2026-07-11 — fix(cc): provision a sovereignty-clean QC judge model (QC-08) + loud stale-mirror post-condition

**The Command Center quality-review judge had no model name assigned on ANY box, so no task could pass review — every client's board silently completed nothing.**

This was never a bug in the scorer. `qc-scorer.ts`'s `resolveClientJudgeModel()` reads exactly two sources — (a) the department QC agent's `model` column and (b) `QC_JUDGE_MODEL` — and both are empty on every box, so it fails **CLOSED by design** (QC-08: the judge must run on the CLIENT'S OWN model and must NEVER borrow a shared/operator key). Every review therefore fell through to the heuristic `'no-key'` path, which never auto-passes: tasks sat in `review`, escalated once to a terminal `[QC-HEURISTIC-FINAL]` marker, and were then **permanently excluded from the re-score sweep**. The board looked alive and completed nothing. It was an **unprovisioned setting**, and this release provisions it.

- **`cc_resolve_judge_model()`** — selects a judge from **THIS client's OWN Ollama Cloud text models**, read from the box's own `openclaw.json` (the same sovereign store `cc_resolve_sovereign_model` already reads: the `ollama`/`ollama-cloud` provider model lists plus the agent model defaults/fallbacks). Family precedence is the operator's decision — **deepseek > glm > qwen3 > gpt-oss > mistral**. A `*-code` / `*-coder` (or embedding) model is **never eligible**: the judge must be a strong *general reasoner*, not a code model.
- **⛔ Sovereignty, enforced.** The judge is always one of the client's OWN models. There is **no hardcoded fleet default** that could point at another client's key. If the client has **no eligible own-model**, `QC_JUDGE_MODEL` is left **UNSET** (fail-closed is the correct behaviour — the scorer holds the task for human review) and the installer logs a clear `judge not provisioned — needs a client model` line. We never guess and never borrow.
- **Idempotent.** An operator-set `QC_JUDGE_MODEL` is **preserved**, never overwritten. A per-client override is available via `CC_QC_JUDGE_MODEL` (which must itself still be a client-owned, non-code reasoning cloud model).
- **Model FORM — derived from real capability, not assumption.** We write the client's own id **verbatim** (`<m>:cloud`), stripping only a leading `ollama/` or `ollama-cloud/` provider prefix. We deliberately do **NOT** rewrite `<m>:cloud` → `ollama-cloud/<m>`: that strips the `:cloud` tag the box's endpoint may require. Proven on the operator canary — the box's Ollama endpoint **404s on the bare id** and **200s on `<m>:cloud>`**. The CC scorer's `isOllamaCloudModel()` accepts the bare `<m>:cloud` form and sends it to the endpoint unchanged.
- **JUDGE != WRITER — design note.** The scorer only enforces judge≠writer when the **writer** model is known (`input.writerModel`). Today **every** `agents.model` column is blank fleet-wide (verified on the canary: **0 of 290** agents carry a model), so `writerModel` is null and the equality guard is **skipped**. Therefore *any* eligible client-owned reasoning model is a safe judge today. When agent models are later populated, the deepseek/glm/qwen3 precedence still yields a judge that differs from a kimi/other writer in practice.
- **Endpoint dependency — explicitly OUT OF SCOPE here, and flagged.** Scoring also requires the box's Ollama Cloud connector to reach a working endpoint with the client's key. This block sets only the judge **NAME**, from the client's own models. Provisioning the connector's base URL is per-box and is deliberately **not** guessed here (never assume another box's endpoint). See the repo CHANGELOG for the canary finding.

**Loud stale-mirror post-condition.** After `cc_mirror_api_auth_to_agent_secrets`, the installer now asserts the mirror actually landed: if `MC_API_TOKEN` is present in the CC `.env.local` but **absent** from `$OC_ROOT/secrets/.env`, it logs an `ERROR` naming the cause (a **stale on-box Skill-32 checkout** predating the mirror, v12.9.31) and the remedy. A half-provisioned box — server fine, dispatch dead — must never fail silently.

## v12.9.35 — 2026-07-11 — fix(cc): tunnel daemon survives a power outage — root LaunchDaemon + resolved cloudflared + token-file

`scripts/setup-tunnel-daemon.sh` shipped three power-outage defects found in a
fleet audit (0 of 11 client Macs survived a power cut):

1. It installed the Command Center tunnel as a **user LaunchAgent**
   (`~/Library/LaunchAgents`). A LaunchAgent lives in the `gui/<uid>` launchd
   domain, which does not exist until a console login creates it —
   `RunAtLoad`/`KeepAlive` are a red herring. A tunnel has no GUI dependency, so
   it is now a **root LaunchDaemon** (system domain, starts at boot, no login).
2. It **hardcoded `/opt/homebrew/bin/cloudflared`**, which does not exist on an
   Intel Mac (Homebrew lives at `/usr/local` there). One fleet box exits 78
   (`EX_CONFIG`) on every launch and has never once run. The binary is now
   resolved with `command -v cloudflared`, with both Homebrew prefixes as
   fallbacks.
3. It referenced `~/.cloudflared/config-command-center.yml`, which is **missing
   on at least 3 fleet boxes**. It now runs from the connector **token** (what
   the registration webhook actually returns) — no config file to go missing.

Plus a fleet-wide security fix: the tunnel token was in **cleartext** in a
world-readable root plist and visible in `ps` to any local user. It now uses
`--token-file` with mode 600 (the `com.cloudflare.ghl-inbound` pattern).

Honest limit: a LaunchDaemon still does not run on a FileVault-ON Apple Silicon
box (pre-boot unlock halt). The FileVault gate in
`platform/mac/power-resilience/` is what makes this daemon meaningful. See that
directory's README for the full analysis.

## v12.9.31 — 2026-07-07 — fix(cc): durable converge guards so a Command Center rebuild can never re-break the Kanban

Root cause (proven on a client box): Phase 6 of `scripts/run-full-install.sh` pulled fresh
Command Center source and ran `npm install` (whose `postinstall` only `npm rebuild`s the
better-sqlite3 native addon) then restarted pm2 — but **never ran `next build`**. `npm start`
→ `scripts/cc-start.sh` → `next start` therefore kept serving the pre-existing `.next` bundle,
which predates the pulled source. The Next.js instrumentation hook
(`src/instrumentation.ts` → `registerCronJobs`) that registers the **intake-advance** +
**backlog-redispatch** sweeps is compiled INTO `.next`; a stale bundle omits them, so nothing
polls the backlog and cards stick in Backlog (`dispatch_attempts` stays 0). Three runtime env
vars were also never provisioned, so even a fresh build could fail closed: an empty
`OPENCLAW_GATEWAY_TOKEN` (Bridge unauthenticated to the local gateway), an unset
`SOVEREIGN_DEFAULT_MODEL` (AF-MODEL-SOVEREIGNTY blocks every text dispatch when nothing else
resolves a model), and unset `MC_API_TOKEN`/`WEBHOOK_SECRET` (newer CC middleware rejects the
ingest + agent-completion webhooks).

Four durable, idempotent, additive guards were added to `scripts/run-full-install.sh` and run
in BOTH the full-install and `--update-only` Phase-6 branches, after `npm install` and before
the pm2 (re)start:

- **(1) `cc_ensure_fresh_build`** — rebuilds `.next` **only when it is stale** (`.next/BUILD_ID`
  missing or older than any build input: `src/`, `public/`, `config/`, `next.config.*`,
  `package*.json`, ts/tailwind/postcss configs, `middleware.ts`). A no-change re-run does not
  rebuild. Verifies a fresh `BUILD_ID` (mtime ≥ build start) so a build that exits 0 yet
  produces no output is caught. A full install with no usable `.next` hard-fails; an update
  with a prior bundle degrades (resume cron retries). Freshness is folded into the FINAL
  "no false done" degraded-phase gate (`commandCenterBuildFresh`).
- **(2) `OPENCLAW_GATEWAY_TOKEN`** — copied into CC `.env.local` from **this box's own**
  `gateway.auth.token` when `gateway.auth.mode == "token"`. The token value is never logged.
- **(3) `SOVEREIGN_DEFAULT_MODEL`** — set to **this box's own** primary TEXT model, discovered
  per-box from `agents.defaults.model.primary` (→ main-agent primary → sovereign fallback →
  string form), gated to reject any free/Anthropic id (mirrors the CC model-selector) so the
  value is actually honoured. Operator override: `CC_SOVEREIGN_DEFAULT_MODEL`. Never a shared
  or hardcoded model.
- **(4) API-auth posture** — provisions `MC_API_TOKEN` + `WEBHOOK_SECRET` (generated once,
  reused, never rotated) by default so a rebuild cannot silently flip fail-closed; a
  Cloudflare-Access box may opt into `ALLOW_INSECURE_OPEN_API=true` via
  `CC_ALLOW_INSECURE_OPEN_API=true` (or `CC_API_AUTH_MODE=insecure`).

`.env.local` is written 0600 as the box user; existing operator values are always preserved
(never overwritten, secrets never rotated), so the guards are safe to re-run on every
install/update/resume.

## v12.9.30 — 2026-07-05 — feat(sop): add-sop.sh emits per-step persona SLOTS for multi-craft SOPs (F3.9, DEP-4)

- **`scripts/add-sop.sh` — new `--persona-slots` flag.** A multi-craft SOP (e.g. "build a
  landing page" = CONTENT + CODE + IMAGE) can now declare a per-step persona-slot contract:
  a JSON array of `{slot, task_category, domains?, audience_from?, required?}` objects. The
  value is validated as a non-empty JSON array (each slot needs at least `{slot, task_category}`)
  and FAILS LOUD on a malformed contract — a bad slot list must never silently drop, or the
  matcher would fall back to text-inference and hide the multi-persona wiring. On success the
  slots are emitted into the SOP header (`persona-slots: <compact-json>`, alongside the
  existing `persona-hints`) and surfaced in the `---SUMMARY---` line. The CC ingest (DEP-5)
  reads this back and drives `decompose-task.py --slots`, which fills each slot with a DISTINCT
  best-fit persona (F3.9). No behavior change when `--persona-slots` is omitted.

## v12.9.29 — 2026-07-05 — F4.5: align CORE_UPDATES persona wording with the matching protocol (doctrine only)

- **F4.5 (DEP-9) — Department-Head Pattern wording corrected.** `CORE_UPDATES.md` previously said
  departments get "Personas assigned from coaching-personas library", conflating a department's
  `dept_label` (its department-head display name) with a coaching persona. Corrected to state that
  coaching personas are matched **per task, at runtime** and are NOT assigned to departments, per
  `23-ai-workforce-blueprint/persona-matching-protocol.md`. Added a terminology callout pointing to
  `TERMINOLOGY.md` → "Persona — three distinct meanings". No provisioning/behavior change.

## v12.9.28 — 2026-07-05 — F4.4/F4.7: Kanban Persona-Gate + persona observability probe (DEP-10)

- **F4.4 — `scripts/move-task.py` now enforces a persona precondition on the Kanban
  lifecycle** (persona-aware boards only; migration 016+ `tasks.persona_id`). The
  sole sanctioned status mover previously had zero persona awareness — a card could
  travel backlog→done persona-"naked". New Persona-Gate:
  - **INTO `in_progress` → warn-and-heal.** If the card has neither an assigned
    persona nor a recorded `no_persona_required` decision, best-effort invoke the
    canonical selector (`persona-selector-v2.py`, **bounded `--no-llm --no-record`**)
    to heal it, then PROCEED regardless. Never parks work (availability > purity).
  - **INTO `review` → HARD gate.** A card may not enter Review naked: heal once, and
    if still naked BLOCK (exit 2) — by this stage a missing persona is a bug signal,
    not a workflow state. Explicit operator override `--allow-no-persona` records the
    `no_persona_required` decision (audited) for genuinely mechanical work.
  - Fully schema-tolerant: boards without persona columns (Skill 23 not installed)
    are unaffected — the gate is a silent no-op. `MOVE_TASK_SELECTOR` env override
    for CI/probe determinism. All transitions/heals/blocks written to
    `task_status_audit`.
- **F4.4/F4.7 — new `shared-utils/fleet-heartbeat-persona-probe.sh`** (operator-side
  only). Two signals for the fleet heartbeat / operator living-status doc: (1) SQL
  count of **naked in-flight tasks** per box (in_progress+review with no persona and
  no `no_persona_required`), and (2) a **synthetic selector `--no-record` dry-run
  self-test** asserting selection actually runs on THIS box (catches fleet CC version
  skew). Degrades LOUDLY when Skill 23 is absent. Per the operator-box-separate +
  silent-updates doctrine the probe performs **no messaging of any kind** — report to
  stdout + exit code only; never wired to a client channel.
- **CI — `.github/workflows/persona-task-mode-wiring-guard.yml`** now compiles
  `move-task.py`, syntax-checks the probe, runs the new `move-task-persona-lifecycle`
  contract test, and **wires FDN-2's `no-naked-dispatch` contract test as the runtime
  enforcement gate** (hard once FDN-2 lands the file; visible pending notice until
  then — dependency-ordered self-activation).
- Tests: `tests/unit/move-task-persona-lifecycle.test.sh` (18 assertions, hermetic,
  stubbed selector) covering warn-and-heal, the hard Review gate, the override, the
  no-op on non-persona boards, and "never park" on In Progress.

## v12.9.26 — 2026-07-03 — OQ-1: locked interview-mode CC is BY DESIGN (docs + gating comments)

- **OQ-1 (ratified 2026-07-03) — Locked interview-mode Command Center.** The CC now ships
  FIRST but LOCKED to the `/interview` surface: the client sees only the interview (and its
  `/onboarding` progress screen) until closeout, when the full dashboard is revealed. The CC
  middleware (P0-5) 302-redirects every non-`/interview`, non-`/onboarding` page to `/interview`
  while build-state `interviewComplete` is `false`, and unlocks the full dashboard once
  `buildCompletedAt` is set. This is documentation + gating clarity ONLY — no provisioning
  behavior changed in this skill.
- **Clarified what the interview-complete gate protects.** `SKILL.md`, `INSTALL.md`,
  `PREREQS.json`, and the `run-full-install.sh` interview-gate comments now state explicitly that
  the `interviewComplete` gate protects the seeding/materialization of the client's REAL
  zero-human workforce (departments, roles, agents) — NOT the shipping of the locked CC shell.
  The interview-only view in front of an empty board before closeout is the intended experience,
  BY DESIGN, and must not be "unlocked" or treated as a rogue/stale board.
- **No invented env names.** The lock is STATE-DRIVEN off the canonical build-state fields
  `interviewComplete` / `buildCompletedAt` that this installer already reads/writes; there is no
  separate CC "unlock" env var and provisioning must not introduce one. Enforcement of the lock
  itself lives in the CC middleware (P0-5), a separate deliverable in the blackceo-command-center
  repo.

## v12.9.23 — 2026-07-01 — Dept-scan dedup-priority fix, interview multi-signal corroboration gate, jq-injection-safe state writes, tunnel phase-letter dedup

- **P2-4 — Dept-scan dedup-priority fix.** `materialize-dept-agents.sh` `DEPT_SCAN_ROOTS` was
  scanned legacy-first / canonical-last while the Python discovery loop uses first-wins
  `setdefault()` — so a stale leftover folder under the legacy `workspace/departments/` path
  could silently shadow the current, correct `build-workforce.py` output for the same slug.
  Reordered to most-authoritative-first: canonical master-files ZHC tree, then the Skill 32
  `workspaces/command-center` alt path, then the legacy `workspace/departments` path last, so
  first-wins `setdefault()` actually picks the canonical copy.
- **P2-7 — Interview multi-signal corroboration gate (binding, SKILL.md).** `run-full-install.sh`
  no longer scaffolds a Command Center off the bare `interviewComplete` flag alone. After the
  fast pre-check passes, it now shells out to `23-ai-workforce-blueprint/scripts/qc-interview-completion.py`
  (question count, forbidden jargon, mandatory fields, nudge wiring, no-fabrication) and only
  proceeds on a PASS (rc=0). A missing qc script fails **closed** (exit 1, `commandCenterStatus =
  "interview-qc-unverified"`) rather than silently passing; a non-PASS QC result gates the CC and
  exits clean (`commandCenterStatus = "interview-pending"`) so the interview resume/nudge loop can
  drive it to PASS.
- **P3-2 — jq-injection-safe state writes.** New `state_set_arg` helper writes any free-form or
  user-derived string (failure reasons, GHL missing-cred lists, tunnel URLs) via `jq --arg`
  instead of interpolating it into the jq program text, so a reason containing a quote or newline
  can no longer corrupt `openclaw-state.json` or inject jq. Applied to `fail_install`, the GHL
  credential-preflight missing-cred record, and the tunnel-success URL write.
- **P3-2 — Tunnel phase-letter collision fixed.** The tunnel phase in `run-full-install.sh` was
  mislabeled "PHASE 6b", colliding with the workspace-seed phase (also 6b). Renamed to the next
  free letter, 6h (6b–6g are seed/sync/md-sync/dashboard-content/kpi/ghl-preflight). The state key
  renamed `commandCenterPhase6bStatus` → `commandCenterPhase6hStatus`, with a backward-compat read
  fallback to the old key so the duplicate-CC re-POST guard keeps working on boxes whose state
  predates the rename.
- **P1-3 — `--update-only` client-slug resolution.** Now reads `companySlug` (canonical, written
  by `build-workforce.py`) via `state_get`, falling back to the legacy `clientSlug` alias, instead
  of a raw one-off `python3 -c` read that only checked `clientSlug`.

## v12.9.21 — 2026-06-30 — DB-path reconciliation, GHL preflight, orphan wiring, Done-Gate enforcement

- **P0 — One DB resolver everywhere.** Reconciled every `mission-control.db` lookup to
  `shared-utils/resolve_db.py` (Mac `~/projects/command-center` first, then VPS
  `/data/projects/command-center`), killing the VPS-only `/data/...` hardcodes that broke Mac:
  - `scripts/ingest-sop-library.py` — imports the shared resolver for its default DB.
  - `scripts/ingest-sop-library.sh` — Mac-first candidate list (the "Mac mini variant" now
    resolves on a Mac instead of `exit 2`); `$MISSION_CONTROL_DB` override.
  - `scripts/ingest-template-libraries.py` — `_DEFAULT_DB` now resolver-backed.
  - `scripts/materialize-dept-agents.sh` Phase 3 — replaced the wrong
    `$OC_ROOT/workspaces/command-center` candidate list (which silently skipped install-time
    QC/Devil's-Advocate/Healer rows) with the shared resolver + add-department.sh fallback, so
    the trio/quad rows land in the SAME db `add-department.sh` writes to.
  - `INSTALL.md` — canonical-DB note + clone target corrected to `~/projects/command-center`;
    removed the false "`~/projects` is stale" claim and the misdirecting symlink instruction.
- **P0 — QC port.** `qc-command-center-setup.sh` fallback `CC_PORT` 3000 → 4000 (the dashboard
  is `:4000` everywhere else), so the CC-running check targets the right port.
- **P1 — GHL credential preflight.** New `run-full-install.sh` Phase 6g: presence-only check of
  `GOHIGHLEVEL_API_KEY` (PIT) + `GOHIGHLEVEL_LOCATION_ID` in `secrets/.env`. Operator-facing,
  non-blocking, never silent, never messages the client; records the verdict to state.
- **P1 — Wired the orphans into `run-full-install.sh`** (both full and `--update-only`,
  WARN-only + state-recorded): Phase 6e `seed-dashboard-content.py` (Kanban renders cards),
  Phase 6f `generate-kpi-rollup.py` (CEO Performance Board `kpi-rollup.json`).
- **P1 — Done-Gate is now enforced in code.** New `scripts/move-task.py` state machine: the only
  sanctioned way to change `tasks.status`; refuses Review→Complete unless a Devil's Advocate
  sign-off (verdict=pass) exists; writes a `task_status_audit` row per transition. CORE_UPDATES.md
  updated to point the Done-Gate prose at the tool.
- **P1 — Canary heartbeat.** Shipped `HEARTBEAT.md` (the block `heartbeat-canary-probe.py`'s
  docstring references) with the grounded `openclaw cron create` command. (Cron registration is
  documented, not auto-executed from the orchestrator — deliberate, to avoid fleet-wide cron/token
  risk; canary alerts are already gated on `RESCUE_RANGERS_HELP_CHAT_ID`.)
- **P2 — crm_platform from interview + verify PIT before stamping.** `ingest-sop-library.py` now
  derives `crm_platform` from the company-config `connectedSystems` (mirrors
  `create_role_workspaces.py`: GoHighLevel default, HubSpot/Salesforce override; `$CRM_PLATFORM`
  wins), keeping INSERT OR IGNORE. When stamping GoHighLevel without the PIT present it emits a
  non-blocking operator NOTE.
- **P2 — Tunnel hardening.** `create-tunnel.sh`: transport-only webhook retry/backoff (never
  re-POSTs a received response — the webhook is non-idempotent) and writes the tunnel token to the
  canonical `~/.openclaw/secrets/.env` (chmod 600) in addition to the legacy `~/.openclaw/.env`.
- **P2 — Hygiene.** `generate-kpi-rollup.py` `datetime.utcnow()` → `datetime.now(timezone.utc)`;
  reconciled version markers (`.skill` 1.0.0 → 12.9.21 to match `skill-version.txt`).

Functionality preserved: every existing phase, the interview gate, memory-bloat `extraPaths=[]`,
strict dept count (no 17-default), atomic writes + timestamped backups are untouched. No client
chatter introduced. No first-party-LLM model recommendation exists in this skill (model scrub:
0 found, 0 introduced); GoHighLevel credential var names already canonical (`GOHIGHLEVEL_API_KEY` /
`GOHIGHLEVEL_LOCATION_ID`).

## [13.0.0] - 2026-09-03 - v23 major generation bump: no behavior change, version roll only

No functional changes. Version advanced to the next major generation alongside the v23.0.0 repo release.
