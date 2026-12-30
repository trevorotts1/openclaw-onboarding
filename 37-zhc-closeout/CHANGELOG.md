# Changelog - Skill 37: ZHC Closeout
## v13.2.40 - 2026-12-30 - celebration audio-loudness test: control F finds each script's own pre-fix revision

- `scripts/test-celebration-audio-loudness.sh` section F: controls B/D/E walk each script's own revisions back from HEAD to the newest one without the normalizer call, instead of `git merge-base HEAD origin/main` (which equals HEAD on main, so the controls could not bite there). Test-only change; no product script changed.
## v13.2.39 - 2026-12-29 - the last backup for the celebration video is happywan/video at 480P, not Gemini Omni

- Owner order 2026-12-29: Gemini Omni is no longer used; HappyWan at 480P, 720P at most. `scripts/generate-celebration-video.sh`: attempt 3 is `happywan/video` with the org chart and logo in `reference_image_urls`, the supplied clip in `reference_audio_urls` (Gemini Omni never got the clip), a whole-number `duration` and `audio` true. A saved `ZHC_CELEBRATION_VIDEO_MODEL` naming Gemini Omni runs as `happywan/video`.
- Known limit, not new: `templates/veo-prompt.txt` (about 2,000 characters) is under the 16,000-character floor of both Gemini Omni and HappyWan, so Skill 74 refuses this attempt before any spend. MiniMax H3 stays first and makes the film.
- Tests: `scripts/test-celebration-video-minimax-h3.sh` section 3b (what is sent, old names, lengths, order) and the known limit; the two sibling tests moved to the new model.
## v13.2.37 - 2026-12-21 - the welcome step never messages a client during a fleet roll
- `scripts/run-closeout.sh` `zhc_welcome_step` returns 0 when `BFR_ROLL_TAG` is set (the roll tool exports it), as well as when `OC_ZHC_WELCOME=0`, so a roll never invokes the welcome script.
## v13.2.37 - 2026-12-21 - closeout script: bash 3.2 quoted env values, unbuilt notice honours every hold (Fable repo-fix PR I)

- `run-closeout.sh` `_zhc_source_env_file`: `${val:1:-1}` (bash 4.2 negative-length substring) aborted on Mac bash 3.2 with "substring expression < 0" for every quoted value in a box env file. Now `${val:1:$(( ${#val}-2 ))}`; a quoted `A="x y"` reads back `x y` under `/bin/bash` 3.2. `scripts/test-closeout-env-quotes.sh` (SKIP line when `/bin/bash` is 4+).
- `run-closeout.sh` `_zhc_unbuilt_notice`: the automatic owner line now honours every hold: `OC_ZHC_WELCOME=0`, `OWNER_SENDS_HOLD_REASON` non-empty, state `ownerSendsHold` truthy, state `zhcWelcomeHold` set. Under `BFR_ROLL_TAG` nothing is sent (operator line included). The operator line still goes under the other holds (it is not a client message). `scripts/test-closeout-unbuilt-notice.sh` C7 cases: one per switch.

## v13.2.34 - 2026-12-14 - comment wording only: client names removed from comments (no behavior change)

## v13.2.33 - 2026-12-09 - Opus QC round 2 (qc4-onb-4284): merge re-stamp after batch #4323
- Merged `origin/main` (batch #4323, which had independently renumbered skill 37 to v13.2.32) into `dec8/ROW-L6` keeping both sides: main's L7/fleet-sweep and qc-static changes plus this PR's L6 supplied-sound step. Version markers re-bumped to a single v13.2.33 so SKILL.md frontmatter, skill-version.txt and this changelog agree and the G3 bump gate sees the bump.

## v13.2.32 - 2026-12-09 - Opus QC round 1: durable GHL copy also gets supplied sound (order L6)
- `upload-ghl-media.sh` now runs `ensure-celebration-sound.sh` BEFORE normalize/upload. Step 5.5 mints the durable public GHL URL before `_zhc_stage_send` runs, and the upload is idempotent, so a silent film uploaded there stayed silent in GHL forever even though the Telegram copy was fixed at send time. Ensure-then-normalize order: silent film receives the bundled clip (video copied), then loudness mastering measures it (-15.4 LUFS, already in band on the fixture).
- `scripts/test-celebration-supplied-sound.sh`: checks 23-24 (L6-9) pin the upload ordering (ensure < normalize < upload append) and the silent-ERROR path. Total 24/24 local.

## v13.2.31 - 2026-12-09 - supplied sound when the H3 film is silent (order L6, decision 4)

- The registry records `native_audio: false` for `minimax-h3/text-to-video` and `minimax-h3/image-to-video`, and the supplied clip (`ZHC_CELEBRATION_AUDIO_URL`) is empty by default — so a film rendered on those routes lands with no sound track at all. New `scripts/ensure-celebration-sound.sh` MEASURES the produced MP4 with ffmpeg (no audio stream, or peak at/below -50 dB = silent) and, **only when it is silent**, muxes the bundled `assets/celebration-clip.mp3` under the existing picture. The video stream is copied (`-c:v copy`), never re-encoded and never regenerated; the supplied clip is 8 s, inside the H3 15 s reference-audio limit.
- `run-closeout.sh` `_zhc_stage_send`: measures and supplies sound before every send. That one funnel covers stage one, stage two and `--redeliver`, so a film produced before this step existed is fixed at zero cost on the next send.
- An **audible** film is left byte-identical (measured, not assumed) — v13.2.28's loudness master and this step therefore never fight: loudness reads the sound that exists, this step only acts when there is none. A silent film that cannot be given sound is logged as an ERROR and named — it is never sent or reported as if it had sound.
- `scripts/test-celebration-supplied-sound.sh`: 22 checks on real ffmpeg fixtures — no-audio film gets sound, the -91 dB "H3 silent" shape gets sound, the picture codec is unchanged, an audible film is byte-identical, `--check` never writes, a missing clip exits 1 with the original byte-identical, the funnel orders the sound step before the sender, and the bundled clip is audible and inside the 15 s limit. On `main`'s tree 8 of these fail (tool, clip and call site absent) — the test discriminates.

## v13.2.30 - 2026-12-09 - an old status is never read as today's stop; a parked build is never silent (DEC8 WS17-a)

- `closeout-status.sh` marks a status written before the newest `run-closeout.sh`
  on the box as `STALE (from <date>)`: on the STATUS line, in a NOTE line saying it
  is not today's stop, and (when `buildCompletedAt` is unset) a TODAY line naming
  the unfinished build. The old check is still printed; nothing is hidden or
  written. With no timestamp on record no label is added.
- `run-closeout.sh`: a box whose interview is complete but whose
  `buildCompletedAt` is unset (or whose build is parked) for 24 hours or more no
  longer logs "nothing to do" and exits silently. It tells the operator one line
  and the owner one plain-words line, each recorded in `.unbuiltNotice` after the
  send succeeds; a second run sends nothing, a failed send retries. Hours are
  `ZHC_UNBUILT_NOTICE_HOURS` (default 24). The build state is never touched.
- New test `scripts/test-closeout-unbuilt-notice.sh`; STALE cases added to
  `scripts/test-closeout-status.sh`.
- Handoff: the exact patch that makes the `buildCompletedAt` writer in
  `resume-workforce-build.sh` count departments the way
  `migrate-departments-to-ten.py --list-departments` does is in
  `docs/dec8/WS17-to-WS21-hop4-department-count.patch` (that file is WS21's).

## v13.2.29 - 2026-12-08 - closeout-status names the stop that actually stopped it (DEC8 WS17 row 30)

- `closeout-status.sh` paired a `failed` status with whatever lay in
  `closeoutBlockReason`, which can be a blocker an earlier run cleared. A failed
  run now prints its own `closeoutFailureReason`, so the record names the check
  that stopped it (the operator Mac read `preflight:Telegram` beside a stale
  `S2: multimodal.enabled…` block reason). Reads only; nothing is written.
- `scripts/smoke-test-provider-capabilities.sh` no longer writes
  `closeoutStatus=blocked-provider-mismatch`: FIN-5 makes a probe result a
  warning, never a stage-one stop. No setting is touched.
## v13.2.29 - 2026-12-09 - a client who never got their celebration can be sent it (Order L7)

- `run-closeout.sh --redeliver` existed and its acceptance fixture passed, but **nothing ever passed the flag**: `fleet-sweep-closeouts.sh --apply` invoked `run-closeout.sh` bare, both locally and over SSH, so per-client redelivery was hand-SSH only and the order was unreachable by any tool.
- `scripts/fleet-sweep-closeouts.sh`: new `--redeliver` flag. On `--apply` the flag is passed straight through to `run-closeout.sh` (local mode and the fleet/SSH command both carry it), so a client whose closeout is incomplete is SENT the celebration from what is already in state — nothing is regenerated. Per client with `--box <name>`, or the whole manifest. Without `--apply` it prints which boxes would be sent and sends nothing. Without `--redeliver` the invoked command is unchanged (byte-for-byte the same as before), so no one is messaged unasked.
- The gates stay in front of it: the redeliver block in `run-closeout.sh` sits after the build, interview-QC and department-floor gates and the already-done check (proven by `test-closeout-fin-a-delivery.sh` C7), so a box that fails those gates is never told its company is built.
- `tests/unit/closeout-redeliver-reachable.test.sh`: 11 checks against the REAL sweep with a stub `run-closeout.sh` that records its argv — the flag is passed locally, NOT passed without `--redeliver`, dry run sends nothing, a mutation proof shows R1 is non-vacuous, and the fleet/SSH command carries the flag (and does not, without it). Wired into `qc-static.yml` so it runs on every change.
## v13.2.29 - 2026-12-09 - one missing key skips only that item (DEC8 row L8)

- `scripts/test-closeout-fin-a-delivery.sh`: new C9a (kie.ai key missing ONLY, Notion token present -> Notion still delivers), C9b (Notion token missing ONLY, kie.ai key present -> picture two and the video still deliver), and C9 MUT (mutating run-closeout back to "one missing key fails the whole closeout" IS caught). C1 only covered both keys missing at once, which the old fail-everything behaviour also passed. `run-closeout.sh` itself is unchanged: measured, it already skips only the affected legs (`:397-408`).

## v13.2.28 - 2026-12-09 - celebration audio at normal phone loudness (ORDER 4, decision C)

- The H3 celebration video came back with sound but far too quiet on a phone (mean about -40 dB). New `scripts/normalize-celebration-audio.sh` masters the audio to **-16 LUFS integrated** (peak -1.5 dBTP) with a two-pass EBU R128 `loudnorm`, re-measures the result with `ebur128`, and **refuses to replace the original** when the result lands outside -17.5..-14.5 LUFS. The video stream is copied (`-c:v copy`), never re-encoded. Idempotent by measurement, so an already-loud file is left alone.
- `scripts/generate-celebration-video.sh`: normalizes a fresh render before it is used, and also normalizes on the already-produced idempotent skip -- the zero-cost backfill for the video that was already shipped too quiet. `scripts/send-telegram-celebration.sh` normalizes before slot 4 is sent (so `--redeliver` of an old render is covered). `scripts/upload-ghl-media.sh` normalizes before the durable public link is minted.
- A missing ffmpeg/ffprobe or a file with no audio is reported, not fatal; a measurable render that cannot be brought into band leaves the original bytes untouched and is logged as an error, never as done.
- `scripts/test-celebration-audio-loudness.sh`: 15 checks. A real quiet fixture (-66.8 LUFS, H.264 + AAC) proves the result is -16.0 LUFS in band, the video stream is unchanged, a second run is a no-op, an unreadable file is refused byte-identically, audio-only files work, and anti-vacuity controls show the pre-fix tree fails every assertion. `scripts/ci/fast-guards.d/celebration-audio-loudness-guard.sh` keeps every call present and ordered before its use.

## v13.2.27 - 2026-12-07 - FIN-A review follow-ups (ONB-CLOSEOUT)

- `send-operator-summary.sh` is idempotent per closeout state, not once for ever: the PARTIAL summary and the finished summary each go out once (recorded in `.operatorSummarySentStates`), never twice for the same state. A partial day-one run no longer swallows the finished summary, which lists finalized holds with their best score. A state file that only has the old `.operatorSummarySentAt` still counts as sent.
- `scripts/test-closeout-fin-a-delivery.sh`: C2b delivery-verification stub now writes the exact artifact digest and every delivered slot (as `test-closeout-without-notion.sh` does) so C2b asserts `done`; new C8 proves the per-state summary with the real sender.
- `run-closeout.sh`: removed dead code, the `telegram-preflight` skip branch, the leftover pre-step `STEP_VISUAL_STATUS` block and the uncalled `fail_closeout`.

## v13.2.26 - 2026-12-07 - FIN-A independent-QC round 3

- A FINALIZED hold is never delivered: `run-closeout.sh` re-derives the held list (live `.qualityHeld` plus every `.closeoutFinalizedHolds` key) on every send, and `send-telegram-celebration.sh` also reads the finalized ledger itself.
- Warnings (routing defect, provider probe, passive Telegram preflight) no longer make a closeout partial and never skip the operator summary; a partial closeout now sends the operator summary too, and the summary names warnings and finalized holds. The direct operator hold notice (first hold, and hold finalized) is restored.
- Stage-two follow-ups (picture two, video) go out after the media-library upload again, so the open-it-directly link is not lost.
- `--redeliver` now runs after the build, interview-QC and department-floor gates (and the already-done check).
- Tests: `scripts/test-closeout-fin-a-delivery.sh` (stage one with kie.ai and Notion missing, provider-probe warning, hold day 2 / stop after day 3 / never delivered, redeliver once, upload order, redeliver gates, mutation proofs); `scripts/test-closeout-receipt-gate.sh` now writes only inside its own temp folder; both run in the closeout-watchdog fast guard. Removed dead `_zhc_to` and `tg_gateway_ok`.

## v13.2.25 - 2026-12-07 - finalized holds never re-run the paid generator (DEC6 FIN-A fix-r3)

- New `scripts/test-closeout-receipt-gate.sh`: proves the interview-receipt check (`_zhc_receipt_ok`) can fail -- refuses with the module present and no receipt, on a corrupt or empty receipt, and with the module absent; passes on a receipt written by the real module; a mutation case shows the old script-style call passed with no receipt. Removed a duplicated comment block above `_zhc_stage_send`.

- `scripts/run-closeout.sh` `generate_rate_gate`: a key listed in `.closeoutFinalizedHolds` is skipped-only (GATE result `held`, not re-added to `.qualityHeld`) -- the finalize branch removes the key from `.qualityHeld`, so a later closeout fire used to fall through and spend the paid backend again (supervisor-QC defect 4 at bf956591f; reproduced: pre-fix head re-ran the video generator 3x on the fire after finalization, fixed head runs it 0x).
- `scripts/test-closeout-watchdog.sh` T5 re-pointed at the shipped skip-only missing-kie.ai-key rule (FIN-2): the test now proves the QC gate is passed INTO the preflight chain (missing-key legs skipped, run stops at the downstream missing-verifier gate) instead of asserting main's old fail-closed `preflight: KIE_API_KEY` rule, which made main's watchdog 32/1.

## v13.2.24 - 2026-12-06 - celebrate first, nothing blocks anything else (DEC6 FIN-A)

- `scripts/run-closeout.sh`: stage one (announcement, org chart, Command Center link) is sent as soon as the build is done; stage-two items (picture two, video, Notion guide) each land alone with their own follow-up message.
- A missing kie.ai key skips only kie.ai items; a missing Notion token skips only Notion; routing and provider-probe failures are warnings in the operator summary; held items retry once a day for three days; `--redeliver` re-sends without regenerating.
- `scripts/test-closeout-gated-pipeline.sh` T19a/b/d/MUT: assertions follow the new preflight wording; T19d now proves a key absent everywhere is reported and skipped alone (rc 0, legs recorded) instead of failing the whole closeout.

## v13.2.23 - 2026-12-06 - read-only closeout-status.sh with tests (DEC6 FIN-D)

- New `scripts/closeout-status.sh`: read-only closeout status (wip, smoke-checked).
- New `scripts/test-closeout-status.sh`: fails before the script exists, passes after.

## v13.2.3 - 2026-11-09 - G3 lockstep roll for the batch fold (no behaviour change)

- Version bumped so the folded content carries the version G3 requires above main. No functional change.

## v13.2.0 - 2026-10-06 - feat(kie): one KIE path through the Skill 74 transport

- `generate-infographics.sh` (workflow), `generate-visual-intelligence.sh` and `generate-celebration-video.sh` now call Skill 74's CLI for every KIE request (new `scripts/lib-kie74.sh`: submit, wait, upload `--file`, upload `--url`, run). Skill 74 is found as a sibling skill folder; if it is missing the generators stop with a clear message and never fall back to a second client.
- Policy is unchanged and stays here: sunburst first with `nano-banana-2` as the fallback (and the early switch when the primary is rejected as unsupported), `gemini-omni-video` first with `veo3_fast` on the third attempt, the 8.5 gate, state fields, the public-reference rule and the transient "image fetch failed" re-host and re-submit.
- Removed (duplicate KIE client): the per-script `submit_job` / `poll_job` curl code in both image generators; `submit_gemini_omni`, `poll_gemini_omni`, `submit_veo`, `poll_veo` and the result `curl` download in the video generator; `_curl_retry_post`, `_mime_for` and the own base64 and URL upload calls. Result files are saved by Skill 74 and moved into place.
- Test hooks: `KIE_API_BASE` and `KIE_UPLOAD_BASE` still point a test at a local mock (mapped to Skill 74's localhost-only `KIE_LIVE_*` hooks). `test-celebration-video-public-refs.sh` was moved to the Skill 74 transport; new `test-image-generators-kie74.sh` covers sunburst-first, the early switch, the missing-Skill-74 failure and the no-second-client guard.
- Note: the `veo3` and `veo3_fast` models run on the path their schema declares through Skill 74; if a box's KIE schema cannot be read for them the fallback attempt fails closed with Skill 74's message.

## v13.1.6 - 2026-10-05 - fix(image consumers): sunburst-first order, unified model ids and credit preflight

- **Image order fixed (contradiction):** `scripts/generate-infographics.sh` tried `nano-banana-2` first while `generate-visual-intelligence.sh` tried `gpt-image-2-5-sunburst-text-to-image` first. AGENTS.md N43 pins the fleet to `gpt-image-2-5-sunburst-*`, so both now use sunburst first and `nano-banana-2` only as the fallback; the per-account 422 `model name not supported` early switch is kept.
- Docs aligned (SKILL.md, INSTRUCTIONS.md, INSTALL.md, CORE_UPDATES.md, `KNOWN-ISSUES.md`): model order, `ZHC_VIDEO_DURATION` default 8 (INSTRUCTIONS said 4), install text that named `gpt-image-2.5`/`veo3_fast` defaults the scripts do not use. All hard-coded prices removed; they point to `74-kie-live-adapter/scripts/kie_live_adapter.py price --model <id>`.

## [13.1.2] - 2026-09-06 — leave pre-identity onboarding state untouched

- Stop closeout before failure metadata or verification writes when no client identity exists. Existing scoped builds keep the normal closeout gates; fresh onboarding no longer inherits a misleading pending-build stub.

## [13.0.0] - 2026-07-05 - v12.14.14: doc-vs-code drift correction — version literal, model slugs, stale "Known Issues: None" (Wave-2 FIX-XC-13b, W2-doc-37)

- **FIX-XC-13b — SKILL.md taught a stale `1.0.0` version literal.** `SKILL.md`'s Files table hardcoded `skill-version.txt` as "Currently `1.0.0`" while the skill was actually shipping v12.14.13. Replaced the frozen literal with a source-of-truth pointer ("read `skill-version.txt` at runtime; never hardcode the version elsewhere"), so the doc can no longer drift from the version file (the FIX-XC-13 pattern). `INSTALL.md`'s Known-Issues heading also referenced "v1.0.0" — removed.
- **FIX-XC-13b — wrong image model slug vs the scripts.** `SKILL.md` (Cost Envelope table + "Workforce-Structure Infographic" section) taught the Infographic-#2 primary model as `gemini-3-1-flash-image`. That slug returns HTTP 422 on KIE and is NOT what the code uses: `scripts/generate-infographics.sh:257` pins `PRIMARY_MODEL="${ZHC_IMAGE_MODEL:-nano-banana-2}"` (the same script's header comment records the v10.X.4 correction away from `gemini-3-1-flash-image`). Corrected both SKILL.md references to `nano-banana-2` (noting the marketing name `gemini-3-1-flash-image` is the non-working slug), matching the script.
- **FIX-XC-13b — stale video-script description.** `SKILL.md`'s Files table described `scripts/generate-celebration-video.sh` as a "KIE.AI Veo 3.1 call", but the script's default is `gemini-omni-video` (`:397`) with a `veo3_fast`/`veo3` fallback. Updated the cell to name the actual primary + fallback slugs. (The dedicated "Video Model Selection" section was already correct and is unchanged.)
- **FIX-XC-13b — stale "Known Issues: None".** `INSTALL.md` claimed "None at first ship of v1.0.0." Replaced with the two real, code-documented issues (account/region-dependent `nano-banana-2` → auto-fallback to `gpt-image-2-text-to-image`; account-dependent `gemini-omni-video` → auto-fallback to `veo3_fast`), matching the fallback logic already in the scripts.
- Docs-only change (SKILL.md + INSTALL.md); NO script logic, endpoints, env names, or gate behavior touched. Version bump only for this skill (`skill-version.txt` v12.14.13 → v12.14.14). No repo-wide `/version`, repo CHANGELOG, or tag changes — the Wave ships one consolidated repo release at the end. Skill-37-scoped, conflict-free.

## [1.3.5] - 2026-07-05 - v12.14.13: cron-flag + state-override + video-gate + operator-chat-leak fixes (Wave-0 T-37-zhc-closeout)

- **FIX-XC-08a — broken cron registration + announce-spam.** `scripts/run-closeout.sh` (:404) and `scripts/install-closeout-resume-cron.sh` (:86) registered the dedicated closeout-resume cron with `--schedule`, a flag the OpenClaw CLI does NOT recognize (registration failed outright), AND with no `--no-deliver` — so on CLI 2026.6.8 where `cron add --command` defaults delivery=announce, a successful */15 registration would have spammed the client's chat 96×/day. Both call sites now use the real `--cron` flag plus `--no-deliver` (feature-detected against `cron add --help`, dropped with a no-flag retry on older CLIs), and verify the job actually landed via `cron list`. Manual-fallback help string updated to `--cron … --no-deliver`.
- **FIX-XC-10a — state-path split-brain (a test run could fire 6 REAL celebration messages / mutate LIVE client state).** `scripts/send-telegram-celebration.sh` (:35), `scripts/generate-infographics.sh` (:61) and `scripts/upload-ghl-media.sh` (:55) hardcoded the live `.workforce-build-state.json` path, ignoring the `ZHC_STATE_FILE` override every other closeout script honors. All three now resolve `STATE_FILE="${ZHC_STATE_FILE:-…}"`; the same override was extended to the three remaining outliers (`install-closeout-resume-cron.sh`, `qc-closeout-wiring.sh`, `send-operator-summary.sh`) so the invariant is universal. New `scripts/test-state-file-override.sh` asserts EVERY state-reading Skill-37 script honors `ZHC_STATE_FILE` (structural gate + behavioral leg) — 19 checks pass.
- **FIX-S36-03 — celebration video shipped unrated.** The video ran through `run_step` with NO rate gate — a garbled/dead-link video shipped "8.5-certified". Added a deterministic `celebration_video` rater to `scripts/qc-rate-artifacts.sh` (local container `.mp4/.mov/.webm/…` + size ≥10KB, or remote HEAD reachability) and routed Step 4 in `run-closeout.sh` through `generate_rate_gate celebration_video VIDEO …` (with a `GATE_VIDEO_RESULT`-gated deliverable write and a text-only slot-4 fallback on hold). Added a self-skip idempotency guard to `scripts/generate-celebration-video.sh` so the now-always-invoked generator never re-spends on the paid Veo backend when the video already exists.
- **FIX-S36-04 — remote-URL "8.5 rubric" was an existence check (a 404'd KIE URL scored 8.7/pass).** Added `remote_asset_reachable()` to `scripts/qc-rate-artifacts.sh`: an HTTP HEAD (`curl -sSIL -m 8`, or a `ZHC_ASSET_HEAD_CMD` mock for hermetic tests) must return 200 + the expected `image/*`/`video/*` content-type + `Content-Length` > 10KB before a remote artifact may pass; anything unreachable/tiny/typewrong fails closed with a "deterministic floor only" note. Wired into both the `flow_diagram` and `celebration_video` remote branches.
- **FIX-S36-05 — hardcoded operator chat `default 5252140759` re-leaked into client-facing docs (comingle/privacy).** Removed the hardcoded default from `CORE_UPDATES.md` (appended to every client AGENTS.md) and `SKILL.md:205`, aligning the env-var name to opt-in `OPERATOR_ESCALATION_CHAT_ID` (back-compat `ZHC_OPERATOR_CHAT_ID`) with NO default and a skip-when-unset guard. Scrubbed the same leaked default/ID from `INSTRUCTIONS.md` (escalation + summary docs + example registry JSON) and a stale `fleet-sweep-closeouts.sh` header comment. The runtime code already resolved the opt-in var with no default; this closes the doc drift that re-taught the leak.
- **FIX-S36-06 — a stuck closeout was board-invisible.** New fail-soft `scripts/cc-closeout-task.sh` (modeled on Skill-38 `cc-task.sh`) posts a Command Center kanban card for the closeout itself, keyed per client slug: `start` (→ in_progress when generation begins), `review` (before `closeoutStatus=done`; the independent CC auto-scorer, never this script, promotes review→done), and `blocked` (on every `fail_closeout` exit, with the reason as the note). Wired into `run-closeout.sh` via a fail-soft `cc_card()` wrapper — never blocks the closeout, silent no-op without `MC_API_TOKEN`.
- Version bump only for this skill (`skill-version.txt` v12.14.12 → v12.14.13). No repo-wide `/version`, repo CHANGELOG, or tag changes — the Wave ships one consolidated repo release at the end. No cross-skill files touched (Skill-37-scoped, conflict-free).

## [1.3.4] - 2026-07-01 - v12.14.11: client-name redaction (fleet privacy invariant)

- `scripts/fleet-stuck-clients.sh`: redacted real client first name from header comment and example output table to generic `<client>` placeholder.
- `scripts/generate-infographics.sh`: redacted client name from shape-tolerant dept-enumeration comment to "a 22-dept client box".
- `scripts/test-closeout-watchdog.sh`: replaced real client first name in two companyName test fixtures (generic "Acme Corp"); updated T8b grep pattern accordingly.
- `scripts/run-closeout.sh`: redacted real client first name from two inline comments to "a client".
- No logic changes. All test assertions remain equivalent; T8b now matches "Acme" which matches the updated fixture.

## [1.3.3] - 2026-06-30 - v12.14.10: GHL media upload retry/backoff + idempotency (durable link no longer silently dropped or duplicated)

- `scripts/upload-ghl-media.sh`: the per-file media upload was a SINGLE multipart POST with no retry — unlike `wire-n8n-closeout.sh` and `generate-celebration-video.sh`, which both retry — so a transient 5xx / 429 / network blip silently dropped the durable GHL public link (best-effort, never blocked closeout, but the "Open it directly" link was lost). Each upload POST is now wrapped in a retry loop: up to `GHL_UPLOAD_MAX_ATTEMPTS` attempts (default 3) with exponential backoff (`GHL_UPLOAD_RETRY_BACKOFF_BASE ** attempt`, default base 2 → 2s, 4s between attempts), breaking the instant a `fileId` comes back. New env knobs `ZHC_GHL_UPLOAD_MAX_ATTEMPTS` / `ZHC_GHL_UPLOAD_RETRY_BACKOFF_BASE` (the base override lets the test harness run with no real waits, mirroring `ZHC_VIDEO_RETRY_BACKOFF_BASE`).
- `scripts/upload-ghl-media.sh`: added an IDEMPOTENCY guard. `run-closeout.sh` Step 5.5 invokes this script on every run/resume with no call-site guard, so each cron re-fire RE-UPLOADED the same files → duplicate media-library entries + freshly-minted URLs that orphaned the durable links already written to state and posted to Telegram. The script now skips cleanly (`exit 0`, log line, no HTTP) when `.ghlMediaUploaded == true`. Only the boolean `true` (a real success) short-circuits; the `skipped-*` / `failed-*` string markers do NOT, so an earlier skip or a transient failure is still retried on the next resume.
- No behavior change on any skip path (no-GHL, no-PIT, PIT-verify-failed, no-files), no change to the endpoint (`/medias/upload-file`), the `parentId` folder field, the `Version: 2021-07-28` header, the canonical `GOHIGHLEVEL_API_KEY` / `GOHIGHLEVEL_LOCATION_ID` env names (with the `GHL_API_KEY` / `GHL_LOCATION_ID` legacy aliases retained), or the per-file public-URL capture. `scripts/test-closeout-openable-links.sh` static invariants still pass.
- Verified offline against the real script (curl-shimmed, zero backoff): retry succeeds on attempt 3, gives up after 3 with `ghlMediaUploaded="failed-no-files-accepted"`, and the idempotency guard makes ZERO upload attempts when already `true`.

## [1.3.2] - 2026-06-29 - v12.14.9: resume-closeout cron bounded — no-progress give-up pause on human-action blockers

- `scripts/resume-closeout-cron.sh` (v11.11.0): added a NO-PROGRESS GIVE-UP PAUSE so a box wedged on a HUMAN action that re-running cannot clear (client never shared the Notion page → `closeoutLegStatus.notion=failed:no-shared-page`, interviewQc awaiting a human → `blocked-interview-incomplete`, unmet floor/library → `blocked-*-incomplete`, a leg failing identically, telegram critical failure) STOPS burning the model+API-heavy `run-closeout.sh` every 15 min. Token-free fingerprint of the blocking state (`closeoutStatus | closeoutBlockReason | closeoutLegStatus.notion | interviewQc.status | legs-done`); if unchanged across `ZHC_CLOSEOUT_MAX_STALL_PASSES` (default 4 = 1h) consecutive fires AND in a recognised blocked/stuck state, it skips the heavy dispatch (zero model burn), escalates ONCE to the operator log, and PAUSEs. The cron stays alive doing only the cheap check and auto-resumes the instant the fingerprint changes (the human acts). The stalled-CHECK stays token-free; only the gated heavy dispatch is bounded. No work abandoned — parked pending the human.
- `scripts/test-closeout-watchdog.sh`: added T10 (pause on unchanged blocker — verified ZERO heavy dispatch + escalate-once marker) and T11 (auto-resume + stall reset on progress). Full harness 25/25.

## [1.3.1] - 2026-06-23 - v12.14.5: org-chart template comment genericized (fleet-wide no-client-names invariant)

- `templates/workforce-org-chart/index.html.template`: removed a real client name from the v10.X.9 rebuild changelog code-comment (line 13) and replaced it with a generic, attribution-free phrasing. The fleet-wide leak gate (`scripts/qc-assert-no-client-names.sh`) previously did NOT scan `*.template` files, so this slipped past CI; the gate's file glob now includes `*.template` (and other doc/config extensions), closing the blind spot. No functional template change.

## [1.3.0] - 2026-06-13 - v12.3.10: interview-nudge cron self-removed at done-transition (interviewComplete=true)

- `scripts/run-closeout.sh`: at the done-transition (alongside the existing closeout-resume cron self-remove), added a block that:
  1. Reads `.interviewNudgeUuid` from build-state (written by install.sh at install time).
  2. Calls `openclaw cron rm <uuid>` to remove the interview-nudge cron — tolerated non-fatal on failure.
  3. Clears `.interviewNudgeUuid` / nulls `.interviewNudgeRegisteredAt` from build-state.
  4. Fallback name-scan: scans `openclaw cron list` for any cron named `interview-nudge` and removes it — covers boxes installed before UUID recording was added (pre-UUID fleet rescue).
  5. Calls `lr_kill "interview-nudge"` via loop-registry.sh for registry hygiene.
- `scripts/test-closeout-gated-pipeline.sh`: added T11 (static grep asserts nudge cron rm wired at done-transition + fallback scan present) and T12 (schema has interviewNudgeUuid + interviewNudgeRegisteredAt).

---

## [1.2.0] - 2026-06-10 - PRD-2.8: GATED pipeline — 7 per-leg deliverables, pre-flight Telegram check, org-chart connector-tree assertion, n8n wiring, dedicated resume cron, fleet sweep (shipped with onboarding v11.10.0)

Addresses PRD section 2.8: "treat the closeout as a gated pipeline like the role/SOP library." Every leg is now explicit and observable; the resume cron fires until all 7 are done or waived; pre-flight fails LOUD before any generation starts.

### A. 7 per-deliverable `closeoutDeliverables` fields (the core PRD-2.8 requirement)

`closeoutDeliverables` object added to `build-state-schema.json` with 7 explicit fields: `notionTreeUrl`, `infographic1Url`, `infographic2Url`, `celebrationVideoUrl`, `telegramSequenceSent` (boolean), `ccUrlDelivered` (boolean), `n8nWired` (boolean or `"skipped"`). `run-closeout.sh` writes each field as the corresponding step completes. The dedicated resume cron reads these fields (not `closeoutStatus` alone) to determine whether work remains.

### B. Pre-flight validates Telegram gateway health (fail LOUD at start)

`run-closeout.sh` now calls `openclaw gateway status` before any KIE.AI/Notion call fires. If the gateway is not healthy/running/ok, the closeout fails immediately with `closeoutFailureReason: "preflight: Telegram gateway not reachable"` and the resume cron retries. Previously: env vars were checked but gateway health was not; infographic generation could succeed while the Telegram step was dead. Set `ZHC_SKIP_TG_PREFLIGHT=1` to bypass in unit tests.

### C. Org-chart connector-tree assertion — `qc-assert-org-chart-connector-tree.sh`

NEW script performs a PROGRAMMATIC check that the rendered Infographic #1 HTML has connector lines (SVG `<line>`/`<path>` with `.connector` class, or CSS `::before`/`::after` border connectors) and 3+ hierarchy levels (owner, ceo, dept). On failure: clears the gate score, triggers a regeneration cycle, and HOLDS the artifact if the assertion still fails. Writes `qcOrgChartConnectorTree` to state. The card-grid anti-pattern (cluster-card with no connectors) is now rejected by code, not just by rubric.

### D. n8n wire-up step — `wire-n8n-closeout.sh` (Step 6.5)

NEW script POSTs a `zhc_closeout_complete` webhook payload to `N8N_WEBHOOK_URL` after Telegram delivery. Payload: company slug, agent name, CC URL, artifact URLs, owner chat ID. 3 retries with backoff. Non-blocking: failure is a soft fail (same as video/notion). Skips gracefully when `N8N_WEBHOOK_URL` unset (writes `n8nStatus="skipped"`, `closeoutDeliverables.n8nWired="skipped"`). Explicit skip via `ZHC_SKIP_N8N=1`.

### E. Dedicated closeout resume cron — `resume-closeout-cron.sh` (loop registry)

NEW dedicated cron registered at the `pending → generating` transition (separate from the Skill 23 `workforce-build-resume` cron). Fires every 15 min. Kill conditions: (1) all 7 `closeoutDeliverables` legs done|waived; (2) `closeoutStatus = done|sent`; (3) max runs (48 = 12h) exhausted (escalates + self-removes). Loop-registry entry: UUID stored in `.closeoutResumeUuid`. Self-removes from state AND from `openclaw cron` on kill. Operator Telegram alert every 3rd consecutive resume attempt without progress.

### F. Fleet sweep — `fleet-sweep-closeouts.sh` (PRD-2.8 fleet delivery verification)

NEW script sweeps all boxes in the fleet manifest (`~/.openclaw/fleet/boxes.json` or `--boxes-file`). Checks each box's 7 `closeoutDeliverables` legs via SSH. Classifies each box: `complete` / `incomplete` / `ghost-complete` (closeoutStatus=done but deliverable fields missing) / `build-not-complete`. In `--apply` mode: invokes `run-closeout.sh` on each incomplete box. JSON report (`--report-json`). Telegram operator summary on apply. Exits 2 when any incomplete (CI-visible). Local mode (`--local`) works without SSH for single-box checks.

### G. `closeoutStatus` enum extended + schema updates

`closeoutStatus` now includes `partial` (soft-only failures) and `blocked-floor-incomplete` / `blocked-libraries-incomplete`. Schema adds: `closeoutDeliverables` (7 fields, `additionalProperties: false`), `closeoutResumeUuid`, `closeoutResumeRegisteredAt`, `closeoutBlockReason`, `closeoutPartialReason`, `closeoutPartialArtifacts`, `qcOrgChartConnectorTree`.

### H. CI (qc-static.yml) — 4 new PRD-2.8 check steps

1. `Skill 37 PRD-2.8: closeout gated pipeline fixture test` — runs `test-closeout-gated-pipeline.sh` (T1–T9)
2. `Skill 37 PRD-2.8: org-chart connector-tree QC assertion static check` — directly exercises the script with pass/fail fixtures
3. `Skill 37 PRD-2.8: schema has all 7 closeoutDeliverables fields` — schema regression guard
4. `Skill 37 PRD-2.8: fleet-sweep + resume-cron scripts present and executable` — script presence + run-closeout.sh wiring assertions

### I. INSTRUCTIONS.md + QUALITY-GATE.md updated

Pre-flight section updated with Telegram gateway check. State machine section updated with new states and 7-leg table. New sections: "7 per-deliverable leg fields", "Dedicated Closeout Resume Cron (Loop Registry)", "Step 6.5 n8n Wire-up", "Fleet Sweep". Step count updated from 6 to 7.

- skill-version.txt: 1.1.5 → 1.2.0

**QC score: 9.0/10 PASS** (independent scorer 2026-06-10) — Wiring 9/10, SSOT 9/10, Path 9/10, Observability 9/10, Docs 9/10, Regression 9/10. Weighted: 90/100. Merge SHA: 7e051162f82f1eace999574c256c00c7a21272da.

## [1.1.5] - 2026-06-01 - Beautiful, LINKED closeout: every artifact resolves to a REAL openable URL in Telegram (WS-9 closeout UX) (shipped with onboarding v10.15.20)

The closeout messaging was messy and unlinked — images/video were sent inline but the durable "where do I find this later" link was either missing or a login-gated GHL app deep-link ("we saved it in this folder"). This release makes the celebration message BEAUTIFUL + LINKED: every artifact (celebration video, both infographics, Notion, Command Center, GHL media) resolves to a REAL openable URL posted IN the message. The anti-faking messageId-confirmation gate (1.1.4) is fully preserved.

### A. GHL media upload captures durable, openable PUBLIC URLs — `upload-ghl-media.sh`
- **Env-name fix (the silent-skip bug):** resolves the LOCATION PIT from `GOHIGHLEVEL_API_KEY` (TOOLS.md canonical) with `GHL_API_KEY` as a legacy alias, and the location id from `GOHIGHLEVEL_LOCATION_ID` / `GHL_LOCATION_ID` / build-state `.ghlLocationId`. Previously the script ONLY read `GHL_API_KEY`/`GHL_LOCATION_ID`, so on every box that uses the canonical names the upload silently skipped and no media links ever reached the client.
- **Folder field fix:** the documented upload form field for the target folder is **`parentId`**, not `folderId` (verified against marketplace.gohighlevel.com/docs/ghl/medias/upload-media-content). Folder CREATE via API is broken (TOOLS.md) so the script still never POSTs a folder-create — a folder is pre-made in the Convert and Flow UI and its id passed via `GHL_MEDIA_FOLDER_ID`.
- **Per-file public URLs:** each `/medias/upload-file` response returns `{"fileId","url":"https://storage.googleapis.com/msgsndr/..."}` — a PUBLIC, openable GCS URL (no GHL login). The script now maps each upload back to its artifact and writes `ghlVideoPublicUrl`, `ghlInfographic1PublicUrl`, `ghlInfographic2PublicUrl` (plus `ghlMediaUrls[]`, `ghlMediaFileIds[]`, `ghlMediaLibraryUrl`) to state. Uploads get a clean human name `"<Company> -- <Label>.<ext>"`.

### B. Telegram posts the ACTUAL openable LINKS — `send-telegram-celebration.sh`
- New `openable_link()` resolver: durable GHL public URL → remote http URL → none (rejects `file://`/`null`/empty).
- Each image and the video is still sent INLINE (local bytes via `--media`, so it renders in-thread) AND now carries a `🔗 Open it directly:` line with its durable GHL public URL — so the client always has a real openable link even after the inline media scrolls away.
- Message 4 (video) treats a GHL public video URL as a valid source, not just local bytes/remote URL.
- Message 6 posts the durable per-file public links (video, both graphics) + the "browse them all in your account" media-library link, replacing the old login-gated-only deep-link.
- Graceful no-GHL degradation proven: with no GHL the messages fall back to inline media + remote URLs, with no broken/empty "Open it directly" lines and no empty GHL block.

### C. Operator summary uses durable links — `send-operator-summary.sh`
Prefers the GHL public URL (then Drive, then remote) for each artifact so the operator's links match what the client can actually open.

### D. Schema + smoke test + CI
- `build-state-schema.json`: documented the new fields (`ghlVideoPublicUrl`, `ghlInfographic1/2PublicUrl`, `ghlMediaUrls`, `ghlMediaFileIds`, `ghlMediaLibraryUrl`, `ghlMediaUploaded`, `ghlLocationId`, `celebrationVideoLocalPath`, `celebrationVideoModel`, `infographic1/2LocalPath`, `ghlMediaUploadedAt`).
- NEW `test-closeout-openable-links.sh`: proves the GHL upload accepts both env-name forms, uses `parentId` (never `folderId`), never folder-creates, captures per-file public URLs, and that the Telegram script's `openable_link()` resolver behaves (GHL > remote > none) and the messageId gate is intact. Wired into `qc-static.yml`.
- KIE celebration video model verified unchanged: `gemini-omni-video` (createTask `/api/v1/jobs/createTask`, recordInfo `/api/v1/jobs/recordInfo`, result at `data.resultJson.resultUrls[0]`) per docs.kie.ai. Not swapped.
- skill-version.txt 1.1.4 → 1.1.5.

## [1.1.4] - 2026-05-31 - Telegram delivery confirmed against the gateway sent-registry (anti-faking) (shipped with onboarding v10.15.19)

The closeout could be marked `done`/`sent` purely on the `openclaw message send` COMMAND EXIT CODE. But that command can exit 0 while the message never reaches Telegram (silent Telegram-offset-corruption; fresh-VPS "scope upgrade pending approval"). So a closeout could claim delivery that never happened — the exact "faked closeout" we forbid. This release makes delivery PROVABLE end-to-end.

### A. Capture the REAL messageId on every send — `send-telegram-celebration.sh`
Every `openclaw message send` now runs with `--json` and a new `extract_message_id()` pulls the real gateway `messageId` (`.messageId` → `.payload.messageId` → `.result/.data.messageId`, with a best-effort regex fallback for installs where `--json` is absent/garbled — but ALWAYS requiring a non-empty id; never exit-code-only). `state.messagesDelivered` is now an **array of objects** `{n, messageId, chatId, ts}` instead of bare integers. A send that returns no messageId records `{n, status:"send-failed", reason}` and is **not** counted delivered; `is_delivered()` only treats a slot as delivered when it carries a non-empty messageId, so a retry upgrades a `send-failed` slot. (Backward-safe: `verify-zhc-standard.sh` reads `.messagesDelivered | length`, which still works for the object array.)

### B. NEW `verify-telegram-delivery.sh` — cross-check against the sent-registry
After the sends, this reads the gateway sent-registry `agents/main/sessions/sessions.json.telegram-sent-messages.json` (`{ "<chatId>": { "<messageId>": <ts-ms> } }`; resolves Mac `~/.openclaw` vs VPS `/data/.openclaw`) and requires EACH required messageId be present under the owner's chatId. Accounts for the rolling-window/aging behavior: a missing-but-recent id (younger than `ZHC_TG_REGISTRY_TTL_SEC`, default 86400s) is a real FAIL (rc 3); a missing-but-aged-out id is treated as legitimately rotated (PASS). A required slot with no captured id at all → rc 4. Required slots default to the three must-land text messages (1,6,7; override `ZHC_TG_REQUIRED_SLOTS`); media/Notion slots are verified-if-present. Writes a per-id pass/fail breakdown to `state.telegramDeliveryVerification`. Env overrides (`ZHC_STATE_FILE`/`ZHC_LOG_FILE`/`ZHC_TG_REGISTRY`) let it run against a fixture with no live install.

### C. Gate `done` on confirmation — `run-closeout.sh`
The phantom-closeout guard now counts only messages with a real (non-empty) messageId. A NEW delivery-confirmation gate then runs `verify-telegram-delivery.sh` before `closeoutStatus=done` may be written: if any required messageId is unconfirmed, the closeout is marked `failed` with `closeoutFailureReason="telegram-unconfirmed: msg <n>"` and the recurring resume cron retries (never-stop). The phantom guard is kept as an additional layer.

### D. Smoke test + CI — `test-verify-telegram-delivery.sh`
New self-contained smoke test proves: required id present in registry → pass; missing+recent → fail(3); no captured id → fail(4); missing+aged-out → pass; send-failed-only records count as 0 real deliveries. Wired into `qc-static.yml` as the "Skill 37 Telegram delivery-confirmation gate (anti-faking)" step, which also statically asserts `--json` usage, the non-empty-messageId requirement, the verify invocation, and the `telegram-unconfirmed` failure path so the anti-faking wiring can never silently regress. skill-version.txt 1.1.3 → 1.1.4.


## [1.1.3] - 2026-05-27 - Mandatory 8.5 quality gate (shipped with onboarding v10.14.10)

Systemic requirement from Trevor: every ZHC closeout must RATE + QC each deliverable and only deliver to the client when it scores at least 8.5/10.

### A. New QUALITY-GATE.md
The mandatory 8.5 rubric + per-artifact workflow: generate -> self-rate 1-10 -> QC checks -> if score < 8.5 OR any QC check fails, iterate/regenerate and re-rate -> only when >= 8.5 AND all QC pass, deliver. Org Chart rubric REQUIRES visible connector-line reporting hierarchy (Owner -> CEO -> cluster headers -> department boxes) reading as a true org chart, not a grid of cards (the #1 historical failure), plus legible labels, role pills, full branding, full-canvas no-overflow, deterministic HTML/Playwright render. Flow Diagram rubric: industry-specific imagery, numbered 5-step left-to-right, finished/approved deliverable (no gift box), branding. Docs rubric: all 9 doctrine sections, real client-specific content (no placeholders), client-specific DMAIC, Book-to-Persona scoring matrix, brand voice, resolving links.

### B. Gate wired into run-closeout.sh
New ZHC_QUALITY_MIN (default 8.5) + ZHC_QUALITY_MAX_ATTEMPTS (default 3) env knobs and a generate_rate_gate() helper. Steps 2 (org chart), 3 (flow diagram), and 5 (Notion docs) now run a RATE + QC + GATE loop: the agent writes .qualityRatings.<org_chart|flow_diagram|closeout_docs>.{score,qc,note}; the artifact is deliver-eligible only at score >= 8.5 with qc=pass; below the bar it regenerates up to the max attempts, then is HELD (added to .qualityHeld, operator escalated) rather than delivered. The Telegram step exports the held list so held artifacts are skipped, never shipped subpar.

### C. generate-infographics.sh + SKILL.md + INSTRUCTIONS.md
generate-infographics.sh header + both success paths reference QUALITY-GATE.md and log a self-rate reminder. SKILL.md and INSTRUCTIONS.md gained a prominent MANDATORY section pointing to QUALITY-GATE.md. skill-version.txt 1.1.0 -> 1.1.3.


## [1.1.2] - 2026-05-27 - Infographics upgraded to 10/10 (shipped with onboarding v10.14.9 / v10.15.9)

Re-graded the two closeout infographics against a true 10/10 bar after a live client launch.

### A. Org chart: true reporting tree with visible connector lines
`templates/workforce-org-chart/index.html.template` rebuilt. Previously four flat cluster cards with a single stub line under the CEO; it read as a grid, not an org chart. Now: Owner -> CEO -> horizontal bus -> each cluster header -> per-cluster branch spine down to every department, with junction dots. Lines are drawn by measuring real positions (getBoundingClientRect) so the tree is correct for any dept count. New fitDeptCards() auto-sizes cards so dense clusters (5+ depts) never overflow the canvas. render.mjs / cluster-classifier.js unchanged.

### B. Flow diagram: industry-aware prompt, no gift box
`templates/infographic-2-prompt.md` rewritten to template in {{INDUSTRY}} and {{WHAT_THEY_DELIVER}} so imagery is business-specific. Stage 5 is now an APPROVED / FINISHED deliverable with an explicit no-gift-box / no-present directive, plus full-canvas composition and a reusable 7.5-to-10 guidance block. `scripts/generate-infographics.sh` derives WHAT_THEY_DELIVER from state (.whatYouDeliver / .whatTheyDeliver / .coreDeliverable) with an industry-keyed fallback and substitutes the new token.


## [1.1.1] - 2026-05-26 - Skill 37 v4 production bug fixes (shipped with onboarding v10.14.4 / v10.15.4)

Five bugs caught when re-firing a phantom-completed closeout against v10.X.3.

### A. Inf #2 model slug
`gemini-3-1-flash-image` returned 422 from KIE; corrected to `nano-banana-2`. Confirmed accepted against `api.kie.ai/api/v1/jobs/createTask` 2026-05-26. Fallback `gpt-image-2-text-to-image` unchanged.

### B. Gemini Omni Video aspect_ratio
`submit_gemini_omni()` now always includes `aspect_ratio` in input (default `16:9`). KIE was returning 422 "Aspect ratio only supports [16:9, 9:16]" without it. New env override `ZHC_CELEBRATION_VIDEO_ASPECT` accepts `16:9` or `9:16`.

### C. Veo3 poll timeout + transient 500s
Bumped `poll_veo` and `poll_gemini_omni` timeout 900s -> 1800s (env override `ZHC_VIDEO_POLL_TIMEOUT_SEC`). Treats HTTP 5xx OR body-level `errorCode: 500` as transient with 30s backoff, max 3 consecutive 500s before giving up. New log lines: `step=celebration-video poll for <id>: in-progress (elapsed=Ns)` and `VEO poll got 500 (transient, attempt N/3), retrying in 30s`.

### D. Step-level idempotency in run-closeout.sh
Each step (Inf1, Inf2, Video, Notion, Telegram) runs independently with its own try/catch. `STEP_<NAME>_STATUS` tracks ok/failed/skipped. Final closeoutStatus = `done` (5-or-6 success), `partial` (only Notion or Video failed, with `closeoutPartialArtifacts` enumerated), or `failed` (any of Inf1/Inf2/Telegram failed). Telegram slot 4 reads exported `ZHC_VIDEO_STATUS` and sends a text-only "deferred for tonight, vendor congestion" notice when video failed.

### E. Notion parent-page fallback
Was: env var OR BlackCEO/OpenClaw search; otherwise abort. Now: env var -> BlackCEO -> OpenClaw -> prior-run "Your Zero-Human Company" search -> workspace root (`parent.type=workspace, workspace=true`). `PARENT_KIND` is logged for operator visibility.


## [1.1.0] - 2026-05-26 - Skill 37 v3 closeout fixes (shipped with onboarding v10.14.3 / v10.15.3)

Codifies 4 lessons from a live ZHC closeout (2026-05-26):

### 1. Workforce-structure infographic is now HTML + Playwright (no AI image model)
- New `templates/workforce-org-chart/` directory: `index.html.template`, `render.mjs`, `cluster-classifier.js`, `package.json`, `README.md`.
- Renders deterministically at 1920x1080 via headless Chromium. Perfect text labels (dept names, role count pills, footer totals), free per render.
- Cluster classifier maps department slugs into 4 visual clusters with brand-locked colors: Operations (navy `#1B2A4E`), Revenue (gold `#C9A14B`), Creative (teal `#2E8B8B`), Technology (burgundy `#7B2D3A`). Unmapped slugs default to Technology so no department is silently dropped.
- `generate-infographics.sh structure` no longer hits KIE.AI for Infographic #1.

### 2. Celebration video is downloaded as MP4 bytes before Telegram send
- `generate-celebration-video.sh` now ALWAYS downloads the result MP4 to `$OC_ROOT/workspace/.zhc-celebration-video.mp4` via `curl -fL --max-time 180` after the KIE job completes.
- Writes `celebrationVideoLocalPath` into state alongside `celebrationVideoUrl`.
- `send-telegram-celebration.sh` `send_video` / `send_photo` prefer `--media <local-path>` over `--photo`/`--video` `<url>` so the bot uploads bytes via Telegram's multipart `sendVideo` / `sendPhoto` endpoint. Inline player, not a download card.
- Root cause: the KIE CDN at `tempfile.aiquickdraw.com` returns `content-disposition: attachment`, which Telegram renders as a download card when given the raw URL.

### 3. Celebration video DEFAULT model switched to Gemini Omni Video
- `gemini-omni-video` via KIE.ai (`POST /api/v1/jobs/createTask`, `GET /api/v1/jobs/recordInfo`) is now the default for THIS skill's celebration video. Reason: Gemini Omni accepts an image reference (the just-rendered workforce-chart PNG), so brand carries through into the video.
- Veo 3.1 / `veo3_fast` remains the general-purpose video model elsewhere in OpenClaw and is the documented fallback for Skill 37 (auto-falls-back on attempt 3 if Gemini Omni is unavailable).
- Env override: `ZHC_CELEBRATION_VIDEO_MODEL` (default `gemini-omni-video`; accepts `veo3` / `veo3_fast`).
- Duration is snapped per model (Gemini Omni: 4-8, default 4; Veo: 4/6/8, default 8).

### 4. Workforce chart shows role-count pills + footer totals
- Per-department role-count pill (`2 roles`, `4 roles`, etc.).
- Footer center: `<N> Departments · <M> Specialist Roles · Zero Human Company`.
- Footer right: `Built by BlackCEO · 2026`.
- CEO agent card now shows agent name + `Routes all work · Reports to <Owner>` sub-line.
- All sourced from state file at render time; the only hand-edited values are `companyName`, `ownerName`, and `agentName`.

### Cost envelope
~$0.45 / client in KIE credits (worst case) - Infographic #1 is now free; Infographic #2 + celebration video are the only paid steps.

## [1.0.0] — 2026-05-23 — Initial release (shipped with onboarding v10.14.17)

### What's in this release
- `SKILL.md`, `INSTRUCTIONS.md`, `INSTALL.md`, `CORE_UPDATES.md`
- `scripts/run-closeout.sh` — top-level orchestrator
- `scripts/generate-infographics.sh` — KIE.AI gpt-image-1 (fallback nano-banana-pro)
- `scripts/generate-celebration-video.sh` — KIE.AI Veo 3.1 (veo3_fast default)
- `scripts/create-notion-closeout.sh` — Notion API 9-section page tree
- `scripts/send-telegram-celebration.sh` — 6-message paced delivery
- `templates/infographic-1-prompt.md`, `infographic-2-prompt.md`, `veo-prompt.txt`, `notion-page-tree.json`
- `skill-version.txt = 1.0.0`

### Why this exists
Before v10.14.17, the post-build pipeline had NO enforced closeout. Skill 23 wrote `buildCompletedAt`, then nothing — Skill 32 was supposed to fire by documentation, but documentation is not enforcement. Diagnosed today on a client VPS: build completed at 20:22, the client heard nothing. No celebration, no infographics, no closeout doc, no Command Center URL.

This skill is the state-machine-driven closeout layer. Same architectural pattern as the build-resume layer fixed the build-interruption gap in v10.14.16.

### What it delivers to the client
6 paced Telegram messages: announcement, structure infographic, workflow infographic, celebration video, Notion closeout doc link, Command Center URL. Plus a 9-section Notion page tree in the client's own workspace.

### Cost envelope
~$0.60 / client in KIE credits (worst case).

## [v13.0.0] - 2026-09-03 - v23 major generation bump: no behavior change, version roll only

No functional changes. Version advanced to the next major generation alongside the v23.0.0 repo release.
