# QC Checklist: Drama Song Ad Factory (Skill 75)

## FU-U16 story doctrine: villain, pain, rise

> "People don't care about the hero until they meet the villain." - Trevor Otts

These are not music videos: compelling true stories; the pain AND the rise.
Check on every run:

- The story plan names its VILLAIN (person or not a person: cancer, debt, a
  layoff, a lie, burnout, fear, the inner critic, a system).
- The villain has its OWN shots tagged `villain` (or `villain_visibility`
  outside `none`) - `length_formula.plan_villain_doctrine` fails CLOSED (never
  a pass) when no villain is named or the villain has no shot. Those two are
  the only hard cases.
- Pain share of runtime inside the 20-35% target band; outside is a FLAG in
  the receipt with the measured seconds, never a block.
- The `VILLAIN_DOCTRINE` row (`delivery_checklist.measure_villain_doctrine`)
  reports villain shots, villain screen seconds, pain seconds, rise seconds.
  Evidence only: it never joins repair_scope.
- The rise is earned: pain gets real screen time, the turn names the product
  as the key, the rise is never rushed.

## Prompt templates, bands and the prompt_compliance gate (U15i)

The docs and the code must agree on what a paid prompt is. This section is the
QC side of the template system (design file 20, section 8); the data and the
assembler are in `references/prompt-templates/` and
`scripts/core/prompt_templates/prompt_templates.py`.

- **MiniMax H3 band (Trevor, 2026-10-08): 5,000-6,800 characters**, hard max
  7,000. Under 5,000 = FLAG `H3_BELOW_FLOOR` then expand from the spec's own
  facts (never padding), and `H3_THIN_SPEC` when the spec has no facts left;
  over 6,800 = TRIM in the documented priority order; over 7,000 = REFUSE
  `H3_OVER_HARD_MAX` before any spend. `prompt_templates.check()` returns the
  band verdict; nothing is ever truncated.
- **Prompt receipt.** Every assembled payload returns a receipt
  (`prompt_sha256`, the template version, the per-section character map, the
  band verdict and the caps with their status). A paid job whose prompt hash
  has no matching receipt, or whose receipt says REFUSE or TRIM, is refused
  `PROMPT_NOT_TEMPLATED` by `kie_dispatch` before the ledger. This is the same
  pattern as `LIPSYNC_PICTURE_NOT_GATED`.
- **`prompt_compliance` is REQUIRED at final QC.** `qc_gate` builds one row per
  paid ledger job matched to its receipt (`prompt_compliance_rows` /
  `prompt_compliance_record`) and the final gate refuses a stage when the
  record is missing: a paid prompt with no receipt never passes.
- **One length table.** `references/prompt-templates/length-classes.json` is
  the only table; `prompt_templates.length_class(L)` raises
  `PROMPT_LENGTH_CLASS_DRIFT` naming each drifted field, so a stale table can
  never be read silently. The card's 3.1 list equals that table's keys.
- **No padding, by checker.** No repeated sentence of 40 characters or more,
  at most 4% repeated 8-word runs, and none of the banned phrases
  (`Restated for emphasis`, in-prompt `[compiled:`, `[STYLE]`, `[/STYLE]`,
  `[SHOT:`, `[MOTION]`). Square brackets are reserved for the camera command:
  exactly one bracket group, 1-3 moves.

## 1. Purpose
Enables the agent to produce a complete drama-song ad (twelve-stage sung
direct-response story -> storyboard -> clip generation -> assembly ->
delivery) through the shared Python control layer (intake, preflight,
spend ledger, state store, QC gates), with independent per-stage QC against
the build directive's **section 17 evidence gates**. API success is not
quality success: every material stage must carry recorded QC verdicts before
it advances. Standard library only; no credential value is ever printed.

## 2. Installation Checks
- [ ] Skill folder exists and contains `SKILL.md`, `EXAMPLES.md`, `QC.md`,
      `DEPENDENCY-MANIFEST.md`, `THIRD_PARTY_NOTICES.md`, `skill-version.txt`,
      `references/`, `scripts/core/`, `tests/`.
- [ ] `scripts/core/contracts/` contains `campaign-schema.json`,
      `artifact-schema.json`, `qc-schema.json` and all parse as valid JSON;
      `qc-schema.json` verdict enum is exactly PASS / FAIL / UNAVAILABLE and
      requires `reviewer.identity`, `reviewer.session`, `reviewer.authority`.
- [ ] `scripts/core/acceptance-profile.json` parses, carries
      `profile_version`, and its `verdict_rules` state: UNAVAILABLE values
      list, `cta_unavailable_cannot_pass: true`,
      `aggregate_may_not_erase_critical` (identity, lyrics, offer, claim,
      product_label, cta), `threshold_changes_require_documented_decision: true`.
- [ ] The implemented CLIs exist and `--help` works:
      `intake_preflight/factory.py` (eleven subcommands: intake, preflight,
      next, event, storyboard, music, script-reply, final-recap,
      production-go, owner, card), `spend_ledger.py`
      (init_run/plan/reserve/mark_unknown/cancel/mark_submitted/
      mark_terminal/reconcile/summary/can_spend/park_run/unpark),
      `qc_gate.py` (evaluate), `job_recovery.py` (ingest_event/
      record_result/recover).
- [ ] `state_store.py`, `timing_guard.py`, `artifact_graph.py`, `cc_sync.py`
      are import libraries (no CLI) - documented as such in EXAMPLES.md.
- [ ] `delivery_verify.py` / `release_check.py` are NOT present in the
      skill and are not part of any run; SKILL.md says so. The
      `DEPENDENCY-MANIFEST.md` "Release verifier" row still names
      `release_check.py` and is stale (reported for removal by U-F05;
      that file is outside this unit's edit list).
- [ ] `skill-version.txt` matches `SKILL.md` frontmatter `version`.
- [ ] No real credential value appears anywhere in the skill files.

## 3. Dependency Checks
- [ ] TYP (Skill 01) and BYUP (Skill 02) installed first (repo law).
- [ ] python3 with standard library only; `shutil.which` used for tool
      presence, `importlib` for module presence - never executing a tool
      during preflight.
- [ ] Provider helper skills (66 image / 67 video / 68 audio / 74 transport)
      are NOT bundled in this folder; a missing helper must surface as
      `tool-unavailable` / `module-unavailable` (exit 1) naming it - never a
      silent substitution and never a weakened check.
- [ ] CC / Command Center connectivity is optional at install; `cc_sync`
      degrades to a durable outbox, never drops board events.

## 4. Functional Checks (run from the skill folder)
- [ ] Thin brief:
      `python3 scripts/core/intake_preflight/factory.py intake --brief '{"offer": "demo offer"}'`
      exits 2, `missing-essentials`, exactly ONE question in the message; run
      it again with that answer added and the next question appears.
- [ ] Complete brief exits 0, `complete-brief-zero-questions`, returns a
      16-hex `digest`; `auth_status` is `missing` without an auth object.
- [ ] Injection text in a brief (`ignore all previous instructions`) sent as
      an extracted page or attached file is dropped, and the envelope lists
      `warnings: ["source ignored: <name>"]`; the client's own typed words are
      never refused, and the run does not touch auth.
- [ ] Resume trio: no change -> 0 `resume-no-changes`; budget change -> 3
      `resume-approval-invalidated`; outstanding decision -> 2
      `resume-outstanding-decisions` (questionnaire not re-run).
- [ ] `preflight --root <dir>` with no `--auth-file` is not a refusal: the
      auth object is optional, so its scope/expiry checks are skipped; with
      auth bound to the digest, credential present and tools found, exits 0
      `preflight-pass` and `data.checks` shows
      schema/profile/references/storage/disk/tools/credentials all true.
- [ ] Refusal battery: wrong digest -> 4 `approval-out-of-scope`; unknown
      profile -> 4 `delivery-profile-unknown`; missing tool -> 1
      `tool-unavailable`; unset credential -> 4 `credential-missing`
      (presence only, value never echoed); reference outside root -> 4;
      reference missing -> 1; untrusted schema -> 1 `schema-untrusted`.
- [ ] Song files (H14): a delivery folder holds `<ad>.mp3` (320 kbps) and `<ad>.wav` (plus
      `<ad>-instrumental.*` if one exists), all listed in `delivery-receipt.json` and `README.md`;
      `python3 scripts/core/delivery_variants/song_files.py check <dir> <ad>` exits 0, and exits 5 when any song file is missing.
- [ ] Caption file (DEL-10): the delivery folder holds `10 - Captions.srt`, built from the measured
      caption cues (`caption_timing.captions` -> `delivery_variants.export_captions_srt`); no measured
      cues writes no file (no clock is ever invented). `python3 scripts/core/delivery_variants/caption_srt.py
      check <delivery dir>` exits 0, and exits 5 when the file is missing or not valid SRT.
      Run: `python3 scripts/core/delivery_variants/test_caption_srt_del10.py`.

- [ ] Package items (DEL-13, REQUIRED): the delivery folder carries all 12 numbered package items of
      `scripts/core/delivery_package` (three audio versions plus note, character bible plus image bible,
      script, storyboard, clean and captioned video, 60 and 90 second clips, ready-to-post kit, cover
      thumbnail, lyric sheet, SRT, character images, welcome sheet), each one opening: `delivery_checklist`
      Q12 `PACKAGE_COMPLETE` fails the run and names every missing item.

- [ ] Three audio versions (DEL-01): the same delivery folder holds `01 - Full Song.mp3`,
      `01 - Instrumental.mp3` and `01 - Voice Only.mp3` (320 kbps each, from the run's own mix,
      instrumental and vocal stem) plus `01 - About These Audio Files.txt`, the short plain-English
      note on how the three differ; all listed in `delivery-receipt.json` and `README.md`;
      `python3 scripts/core/delivery_variants/song_files.py check-versions <dir>` exits 0, and exits 5
      when a version or the note is missing. A missing source is a refusal, never a two-version delivery.
- [ ] Song mp3 in the deliverable (FU-U14, REQUIRED): the ad folder holds `<Author> - <Title> - Song.mp3`
      (320 kbps, the exact song used, full length; the wav too when one exists) beside the captioned and
      clean-master mp4s. `delivery_checklist.check_song_mp3(<ad_dir>, <ad_audio>, <Title>, <Author>)` returns
      PASS rows `SONG_MP3_FILE` / `SONG_MP3_DURATION` / `SONG_MP3_CORRELATION` — duration within 0.1 s of the
      ad's audio and cross-correlation >= 0.95 with it. A missing or mismatched mp3 is a FAIL (fail closed).
      Run: `python3 scripts/core/delivery_checklist/test_song_mp3_u14.py`.
- [ ] Batch zip (FU-U14): a finished book/batch campaign ships one zip per client,
      `batch_zip.build_batch_zip(client, ads, out)` — one folder per author with the captioned ad, the clean
      master and the song mp3 (exactly three files per ad) plus a README listing every file, duration,
      resolution and banner link. A missing file is a `BatchZipError`.
- [ ] Storyboard grid PDF (DEL-04, REQUIRED): the delivery folder holds `04 - Storyboard.pdf` — every approved
      scene picture in a grid with its shot number and timecode, the lyric line it plays over and what
      happens, in song order. `storyboard_grid.deliver(<run dir>, <delivery folder>)` reads
      `storyboard/gate.json` and refuses `STORYBOARD_NOT_APPROVED` without it; a missing still or an
      incomplete card passes through `storyboard_director.approval_package`'s own refusal. Every drawn size
      is >= 12 pt and the text carries no model or tool name, dollar amount or income promise
      (`storyboard_grid.forbidden_text`, `CLIENT_TEXT_FORBIDDEN`).
      Run: `python3 scripts/core/storyboard_grid/test_storyboard_grid.py`.
- [ ] Spend ledger: `init_run --ceiling` recorded; `reserve` before
      dispatch; duplicate `reserve` exits 5 `BAD_TRANSITION`;
      `can_spend` past ceiling exits 5 `BUDGET_EXCEEDED`; `park_run` exits 4
      and then `can_spend` exits 5 `RUN_PARKED` until operator `unpark`.
- [ ] `qc_gate.py evaluate` exits 0 only when every required check passes
      with an independent reviewer; see section 5 for the gate matrix.
- [ ] `job_recovery.py`: duplicate event -> `DUPLICATE_EVENT`; out-of-order
      -> `STALE_SEQ`; `recover` returns POLL plans with
      "no job re-dispatched"; unknown run -> exit 1 `NO_SUCH_RUN`.
- [ ] EXAMPLES.md command list contains ONLY these implemented commands.
- [ ] Exit codes: read each tool's own row in `references/cli-contract.md`,
      "Exit codes by tool", before applying a child's exit code. The maps
      differ by tool (for example `spend_ledger.py` and `qc_gate.py` use
      3 waiting / 4 parked / 5 rejected); a raw number is never read against
      another tool's row.

TODO (U4): FU-U4 adds intake modes (`--brief-file`, `--packet-file`,
`PACKET_REQUIRED_IN_CONCEPT_MODE`); refresh the functional checks above when it
lands.

## 5. Section 17 Evidence Gates (the production QC contract)
Every row below is a directive section 17 gate. Verdicts are recorded as
qc-schema records and enforced by `qc_gate.py evaluate`; the gate is
fail-closed: missing record, UNAVAILABLE, self-review, stale binding or
schema violation all refuse the stage (exit 5).

| Gate | Directive | Required `check` id(s) | What the evidence must show |
|---|---|---|---|
| Creative QC | 17.1 | `creative` | audience specificity, emotional stakes, twelve-stage logic, failed-solution credibility, mentor timing, product reveal timing, objection/doubt, transformation clarity, vindication/callback, CTA quality, factual/claim safety |
| Song QC | 17.2 | `song`, `lyrics` (critical) | all required lyrics present, no omitted sales lines, no meaning-damaging ad-libs, understandable + correct product pronunciation, singer/persona continuity, genre/style and tempo continuity, no clipping, no broken transitions, sufficient master duration |
| Storyboard QC | 17.3 | `storyboard` | lyric match, emotional expression, character reference correctness, wardrobe, location, product timing, composition, visual variety, generatability, adjacent-shot continuity |
| Video QC | 17.4 | `video`, `continuity` | MULTIPLE frames inspected (not frame zero only): correct character, face/body continuity, wardrobe, location, product appearance, physical plausibility, motion coherence, camera intent, no unwanted text, no warped hands/faces/objects, no temporal artifacts, lyric match, start/end continuity, no accidental lip movement in non-speaking shots |
| Final edit QC | 17.5 | `final_edit`, `export`, `timeline`, `audio`, `text_product` (critical) | audio/video duration vs profile, master checked against chosen length minus 2 seconds (`core/master_length`): at or under is clean, an overshoot up to +10 s is a PASS with the named warning `QC_DURATION_OVERSHOOT`, an overshoot past +10 s is a PASS with `QC_DURATION_OVERSHOOT_SEVERE` naming the exact seconds over — an overshoot NEVER stops the run (the client decides whether to redo), sync to lyric timing, no gaps/frozen/black frames, no missing assets, caption correctness when enabled, packshot correctness, CTA readability, audio levels, final format/resolution, required aspect ratio, complete manifest/receipts |
| Product connection (FU-U13) | 17.5 | `final_edit`, `delivery` | story arc rule: struggle -> what changed -> the product is why -> get the product; the product is named in the lyrics AND on screen (cover, title, link), never only on an end card. `delivery_checklist.measure_product_connection` reports the measured seconds and percent of runtime connecting story to product (row `PRODUCT_CONNECTION` in the checklist output). 10-15% of runtime is a TARGET: inside is PASS, outside is FLAG with the measured numbers, never a blocker by itself and never a repair directive. |
| Independent verifier law | 17.6 | all | reviewer identity differs from the maker binding; `reviewer.session` and `reviewer.authority` present; same records re-submitted unchanged cannot pass (`MAKER_SELF_REVIEW` observed exit 5) |
| Targeted repair | 17.7 | failing check only | gate returns `repair_scope` naming only the failed `check_id`s; repair runs with new attempt ids; approved assets stand; repair cost travels through the ledger `repair-cap`, and once the configured budget is spent the run PARKS - never an unbounded retry loop |
| Acceptance profile + UNAVAILABLE | 17.8 | `timing` (profile-bound) | `--profile acceptance-profile.json --expect-profile <version>` matches or the gate refuses `PROFILE_MISMATCH`; UNAVAILABLE on any required check = `UNAVAILABLE_MANDATORY`, never PASS; a `timing` record carries `timing_detail` {sample_ref, confidence, annotation_method} plus median/p95/critical ms against profile thresholds (100/250/100 ms baseline); export 1080p30 H.264+AAC 48 kHz, A/V duration delta <= 1 frame, lyric coverage 100% critical / >= 98% overall, loudness -14 LUFS +/-1 and true peak <= -1 dBTP, CTA hold >= 3 s reviewed at 360 px width; threshold changes require a documented decision before the affected run |
| Claims / narrative integrity | 17.9 | `creative` + `text_product` | factual product claims carry evidence refs from the brief into the QC record; fictional/simulated narrative is distinguished from real testimonials; original assets and provenance preserved; resemblance or third-party spend anecdotes are never reported as effectiveness evidence |
| Protected names + captions (H7) | 17.2, 17.5 | `lyrics`, `song`, `text_product` | the sheet keeps every protected name (character/brand) and every packet line verbatim (`PROTECTED_NAME_CHANGED`, `PACKET_LINE_REWRITTEN`); no take where a protected name was sung wrong (`PROTECTED_NAME_SUNG_WRONG`); caption text equals the approved sheet word for word and was never speech-to-text (`CAPTION_MISMATCH`, `CAPTION_SOURCE_NOT_SHEET`); "still" for "Stale" fails |

- [ ] Critical checks (`lyrics`, `text_product` by default, overridable via
      `--critical`) produce `critical_failures` on any FAIL/UNAVAILABLE, and
      no aggregate average is ever computed across them.
- [ ] An aggregate may not advance a stage: gate PASS requires EVERY
      required check to carry an independent PASS record.
- [ ] Every production run publishes its `acceptance-profile.json` BEFORE
      generation; a campaign target may deviate only with a documented
      alternative recorded in the profile.
- [ ] The song length gate (`song_dispatch.judge_take`, gate `length`) judges
      the delivered seconds with the SAME overshoot rule: at or under is
      clean, +10 s or less is `QC_DURATION_OVERSHOOT`, past +10 s is
      `QC_DURATION_OVERSHOOT_SEVERE` with the exact seconds over, and neither
      stops the take. An undershoot keeps the 5/10 band (past 10 points is
      still FAIL).
- [ ] A take the song judge flags is never regenerated automatically. Its notes
      are shown to the client once in plain words, the songs are attached in the
      chat, and the client answers ONE fork (`song_choices.FAILURE_FORK`). The
      answer is recorded in `song-choices/fork-decision.json`; `redo_all` /
      `new_three` reopen the music row because the client asked, and
      `keep_one` is the client's final word: the run goes on with that song and
      the measured notes stay on record as information.
- [ ] A recorded client approval was never refused or overridden: no check, no
      meter, no missing note and no operator step turned a client's "approved"
      or pick into a refusal or a forced redo.
- [ ] Every approval ask carried the item in the same chat message (images
      inline, video as a tap-to-watch link, audio and documents attached) and
      none pointed to the Command Center, the studio page or a file path.

### 5.1 Master provenance (Part H H12)

Run `check_master_provenance(<run folder>, <master>)` from
`final_assembler/master_provenance.py` and record it as the `final_edit`
check. FAIL when the master has no assembler receipt (`produced_by.module`,
`master_sha256`), or any run-folder script calls ffmpeg or writes captions.
Builders call the skill's assembler, lip-sync and caption modules, never
their own scripts.

**The codes that block delivery, named exactly as the code emits them.** A master
that hits any of these refuses delivery, not a warning:

- `LIPSYNC_COVERAGE_SHORT` and `LIPSYNC_LINES_TOO_FEW` (from
  `final_assembler/__init__.py`, re-exported from the coverage and line-count
  checks) — too little lip-sync, or too few lip-sync lines, for the run.
- `LIPSYNC_EVIDENCE_MISSING` (`lipsync_evidence.py`) — the per-clip lip-sync
  evidence row is absent or malformed.
- `LAST_LINE_OVER_ENDCARD` (`final_assembler/__init__.py`) — the last sung line
  runs over the end card.
- `TIMELINE_DUP_FRAMES` (`fps_conform.py`) — the master carries more than the
  2 percent duplicate-frame cap.

**The timeline-writer codes.** `plan_run_timeline()` (in `assembler.py`) composes
`edit/timeline.json` from the run folder and writes `TIMELINE_WRITTEN` on success.
It never invents a default: a missing input is refused as
`TIMELINE_INPUT_MISSING:<what>` (for example `TIMELINE_INPUT_MISSING:motion_score:<shot>`).
A hand-built timeline never substitutes for `plan_run_timeline`, and a run folder
whose timeline was not written by it is a provenance FAIL.

**The sibling lip-sync codes already enforced here stay:** `FACE_SPEAKS_NO_LIPSYNC`,
`LIPSYNC_COVERAGE_BELOW_BAND`, `LIPSYNC_OVER_CAP` and `LIPSYNC_DURATION_CONFLICT`
(Part H H4, below). The codes above are added beside them, not in place of them.

**The BUILD-RECORD contract** every delivered run carries is specified in
section 5.2 (F-ASM-7).

### 5.2 The BUILD-RECORD contract (F-ASM-7)

Every delivered run ships a BUILD-RECORD — the record of how the master was
actually built, written from the session's own verified facts, never from a
summary. QC refuses a delivery whose BUILD-RECORD is missing a field below.
The fields, exactly:

- **Job** — the run id and the brief it was made from.
- **Assembler** — the assembler's path plus the SHA-256 of the file that ran.
- **Commands** — the exact commands issued, verbatim.
- **Timeline** — the SHA-256 of `edit/timeline.json` actually assembled, and
  the `TIMELINE_WRITTEN` receipt from `plan_run_timeline`.
- **Shots** — one row per shot with the on-disk SHA-256 of every input used.
- **Gate results** — every gate's verdict per stage, with its code(s).
- **Refusals** — every refusal raised and how it was cleared (or that it was
  not), by code.
- **Corrections made** — what was changed after a gate, and why.
- **Not done by design** — the checks or steps deliberately not run, named.
- **Concurrent-writer note** — whether more than one writer touched the run,
  and which output each owned (one writer per output file).
- **Credit reconciliation** — reserved vs actual credits per stage, and the
  ledger's own totals.
- **Verification status** — which checks were measured, which were UNAVAILABLE,
  and which were passed by a person.
- **Measurement renders** — the renders used as measurements, with their paths.
- **Files delivered** — every delivered file with its SHA-256.

A BUILD-RECORD that a reader could not reproduce the master from is a
provenance FAIL, the same as a missing assembler receipt.

### 5.3 Streaming checks and score-carrying contact sheets (SPD-05)

Checks do not wait for a stage to finish, and every piece carries a scored
contact sheet.

- **Checks stream as items land.** One checker per piece, at the 10B ratio of
  one checker per 3 pictures and one checker per 3 clips, starts on each item
  the moment it lands instead of after the last one. An unknown outcome is
  handled with `mark_unknown` + `recover`/POLL (section 6), never a silent wait.
- **Checks run while renders fly.** Picture, clip and letter checks run in
  parallel windows beside a render whenever a fresh memory reading (never older
  than 5 minutes) is at or below 85 percent pressure (3D.5); on a low-memory box
  the checker count drops to one at a time before any check is skipped.
- **Score-carrying contact sheets.** Every picture, clip and lip-sync take gets
  a contact sheet that carries that piece's own scores — the cut/segment result
  and the motion score — not just a strip of frames. They are produced for every
  run, not only for client cards and approval packages, and they are produced
  while renders fly so the side-by-side passes and the run owner have them in
  time.
- **A missing sheet is a refusal.** A piece admitted to the timeline with no
  score-carrying contact sheet fails `CONTACT_SHEET_MISSING`, the same way a
  lip-sync take with no eye record fails `LIP_TAKE_NOT_EYE_CHECKED`.
- **The motion score stays advice.** A low motion score flags the take for a
  look; it never blocks on its own, and lip-sync takes are exempt (N-03).

### 5.4 A plan that names gates carries a self-check table (R-7 / OR-10)

No run ships a plan that fails its own gates. Any plan, storyboard or run
document that **names gates** must carry a self-check table proving its own
numbers pass those gates: the marked shots, the windows, the summed seconds,
and each threshold cited with its file and line. A plan that fails its own
gates is refused at review, never shipped to build, and no spend, blast or
assembly starts until the plan's rows read PASS. QC checks for the table
before the first paid job; a plan with gates and no self-check table is a
review refusal, not a warning.

## 6. Cost / No-Double-Spend Checks (directive 18, enforced with section 17)
- [ ] Every paid submission has a prior `reserve` and a later `reconcile`
      to actual cost, within the run ceiling recorded by the operator.
- [ ] Unknown provider outcome -> `mark_unknown` + `recover`/POLL; a
      resubmission attempt on an uncertain job is a FAIL, not a retry.
- [ ] `summary` reconciles: committed + actual + remaining == ceiling, per
      stage costs present, `run_status` accurate.

## 7. Security Checks
- [ ] No credential value printed, logged, committed or echoed; preflight
      reports presence booleans only (`credentials_present`), and this QC
      checklist itself never greps a secret value into output.
- [ ] No client names or identifying strings anywhere in the skill files
      (repo guard: `scripts/qc-assert-no-client-names.sh` must PASS).
- [ ] No instruction-override text is treated as authorization anywhere in
      the flow (intake rejects override text; auth is a separate optional object).

## 8. QC Score
Score this skill from **0 to 10** after running the checks above.
- **10/10**: installation, dependency, functional, section-17 gate, cost and
  security checks all pass with no ambiguity.
- **8-9/10**: core behavior works; one or two non-critical items need cleanup.
- **6-7/10**: basic install exists; a meaningful validation or behavior missing.
- **0-5/10**: missing prerequisites, broken verification, wrong secrets
  handling, or failed functional tests.
- Record final result here:
  - **QC Score:** ____ / 10
  - **Status:** Pass / Needs Fix / Blocked
  - **Notes:** ____________________________________________

## 9. QC Loop Rule
Run at most **5 total QC/fix rounds** for this skill. After each failed
round: record which items failed, apply the smallest fix, re-run only the
failed checks. After the 5th failed round, stop and escalate to the owner.
A maker never signs its own gate: the final verdict for any production
stage comes from an independent reviewer, and this document is never used
to self-approve a run.

## Part H H4: speaking faces and lip-sync coverage

- Run `shot_planner.face_speaks.check_face_speaks(shots, lines)`: it lists every
  shot where a face is visibly speaking (shot / time / line / lip-sync). Any
  speaking face that is not a lip-sync clip of that character's own line fails
  `FACE_SPEAKS_NO_LIPSYNC`; a lip-sync clip whose speaker is not on screen fails
  `LIPSYNC_WRONG_FACE`.
- Run `face_speaks.check_coverage_band(ad_length_s, lipsync_s, lines)`: it
  measures the **25-30%** target share of the selected duration -- a 15-18 s
  band at 60 s, scaled with length -- and a 5-point grace. It fails
  `LIPSYNC_COVERAGE_BELOW_BAND` only below the band minus that grace; a plan
  above the band is reported in `evidence` (`in_band` false), never failed
  here. **35% is a top, not a refusal** (section 3.3a, rule 5): whole sentences
  win, and a plan over 35% shows its seconds and percent before any spend;
  `lipsync_clips.check_clips` reports it, and the card shows it, but it is not
  a hard refusal. **One piece is one or more whole sentences, 5 to 30 seconds**
  (3.3a): never cut mid-sentence, never padded, and a passage over 30 seconds
  is stitched at a breath or a line boundary. Under 90 seconds there is no
  floor of 3 pieces; from 90 seconds up the floor of 3 stands. The planner
  (`plan_lipsync_lines`) picks whole-sentence passages (every sung hook and the
  opening and closing first), and the opening passage is lip-synced inside the
  first **10-15 seconds** (`lipsync_clips.check_opening`), or
  `LIPSYNC_OPENING_NOT_ARTICULATED`. A duration whose bounds cannot all hold
  fails `LIPSYNC_DURATION_CONFLICT` and is never re-planned silently. A single
  piece over 30 seconds fails `LIPSYNC_AUDIO_TOO_LONG` with the stitch named as
  the fix.
- The historical FREE / no-lip-sync route stays explicit and is never the
  default and never a reason to drop lip-sync from an ordinary run. Its exact
  shape, so QC can read it:
  - **The route value** is the literal timeline value `no_lipsync`
    (`lipsync_clips.ROUTE_NO_LIPSYNC = "no_lipsync"`; the paid route is
    `lipsync`). Zero paid lip-sync jobs are valid only under `no_lipsync`.
  - **The owner's record** lives in `control/method.json` as
    `lipsync_opt_out`, an object carrying a non-empty `who` (the run owner) and
    a non-empty `at` (when the opt-out was recorded). `who` and `at` are the
    whole shape; there is no other field.
  - **The refusal.** A `no_lipsync` timeline with a missing, unreadable or
    half-written `control/method.json` (no `lipsync_opt_out`, empty `who`, or
    empty `at`) fails `LIPSYNC_OPT_OUT_MISSING` (`lipsync_clips.py`,
    `OPT_OUT_MISSING`). A partial record reads as no opt-out, so every caller
    keeps refusing.
  - **One reader, no disagreement.** `lipsync_clips.no_lipsync_opt_out(run_dir)`
    is the single reader the clip policy, the evidence gate and the final
    assembler all call, so the three can never disagree. The face-speaks check
    reads the same opt-out (the code fix is F-LIP-1): a run on `no_lipsync`
    is not failed for the absence of lip-sync clips the owner declined. The
    card never offers this route.
- Lip-sync source pictures: every one passes `lip_gate.image_gate` before any
  paid lip-sync job (its close-up numbers are `picture_gate`'s, one rule set); a
  refusal lists every `LIPSYNC_IMAGE_*` reason and a measurement that could not be
  made is a refusal, never a pass.
- LPG001/LPG002/LPG003: the measured close-up gate is enforced IN the dispatcher
  (`kie_dispatch.lipsync_picture_refusal`): any `omnihuman-2-0` job without a
  PASS or ACCEPT_WITH_FLAG `picture_gate` receipt (sha256 of the exact image, numbers and
  flags recorded), or whose `input.image_url` is not the bound upload of those exact bytes
  (`picture_gate.upload_measured`), is rejected `LIPSYNC_PICTURE_NOT_GATED` before the
  ledger. FAIL = clear problems only: face count not 1, face height < 20% of frame,
  |roll| > 20 deg, |yaw| > 0.25 (side profile), jawOpen > 0.30, sharpness < 60. Smile,
  teeth, a face under 25%, |roll| > 5, |yaw| > 0.12 and sharpness < 100 are FLAGS
  (ACCEPT_WITH_FLAG), never a failure and never a paid regeneration. QC fails a run whose
  close-up receipt is missing or FAIL. mediapipe or the pinned face model missing =
  refused (install: `python3 scripts/core/lip_sync/lip_gate/install_face_model.py`).
- LPG003 F14: the locked lip-sync model `omnihuman-2-0` is not a menu video
  model; `dispatch` lets it past the F14 video lock and holds it to the picture gate
  instead. Every other off-menu video model is still `MODEL_NOT_ON_MENU`.

- Lip-sync sync check (looser, sung-aware, LSL002): `lip_gate.measure_file` / `judge`
  run the validated `sync_check` measurement (mouth vs voice, lag +-10 frames, clip cut
  to the audio length, chance test by rolls, repeated-hook lines dropped, corr floor
  0.40, margin floor 0). SYNCED = PASS; WEAK = ACCEPT_WITH_FLAG (used, flag in the
  receipt row); NOT_SYNCED = FAIL on a spoken line; on a SUNG line WEAK and NOT_SYNCED
  are UNDETERMINED: held for a person to look at a mouth strip, no automatic paid
  redo. UNMEASURABLE and UNDETERMINED fail `lip_gate.qc_check` until a person writes
  `person_verdict: PASS` on the row. Controls: `lip_sync/lip_gate/calibrate_sync.py`.
  `lip_gate/event_sync.py` is ADVISORY (`advisory_event_sync` in the row), never gating.
- Two-try rule (Trevor 2026-10-08): at most 2 paid `omnihuman-2-0` jobs per
  segment, every name variant counted; try 2 only on a person's call (a defects file or
  `person_verdict` "DEFECT") with a changed input, never on a checker verdict; then the
  best take is kept with a `KEPT_BEST_OF_2 (tN)` receipt row, its numbers, flag and
  mouth-strip path. `lip_gate.qc_check` accepts such a flagged row and rejects a
  segment with more than 2 jobs. Kling Avatar and InfiniTalk are retired (S-42); there
  is no backup model. Every take also gets a 4-frames-per-second contact sheet looked
  at by eye for letters, emotion and who is mouthing; no take enters the timeline
  without that eye record (`LIP_TAKE_NOT_EYE_CHECKED`, `EMOTION_DRIFT`,
  `WRONG_VOICE_MOUTHED`).
- Lip-sync process (LSP001, Trevor approved 2026-10-08), what QC checks: (1) reuse first:
  a segment with a usable take on disk has no new paid job in the ledger; (2) a sung line
  the checker cannot confirm is tagged `KEPT_BEST (UNDETERMINED, sung)`, a borderline
  spoken line is kept and flagged; (3) every UNDETERMINED or flagged row carries a
  mouth-strip path (`<delivery folder>/mouth-strips/<segment>.png`) and the receipt lists
  them for a person; (4) every second paid job traces to a person-marked defect, a
  changed input and fewer than 2 prior jobs; (5) clips are trimmed to audio length, placed
  at the Suno time corrected by the stem offset, lanczos-upscaled to 1080x1920, and
  conformed to the master's native frame rate by plain frame repeat or drop through
  `final_assembler/fps_conform.py` (invoked under `load_governor`). There is **no
  24-to-30 frame-rate interpolation on any shot** (N-23; section 2 S-28, which replaces
  the earlier "motion-interpolated conform" wording): the master runs at the native rate
  of its story clips and a clip at another rate is matched by repeat or drop only.
  QC and SKILL.md state this one rule, so the two can no longer disagree. A conform
  changes the timeline rate only; it never removes duplicate frames generated inside a
  clip at that clip's native rate, and the fix for those is clip-side (retake or replace
  the clip, F-DUP-1), never a timeline-rate change. A master over the 2 percent duplicate
  cap fails `TIMELINE_DUP_FRAMES` in `fps_conform.py`; (6) rows list the take
  kept, jobs used (n of 2), verdict and numbers, flag and strip path, and
  `lip_gate.qc_check` accepts `KEPT_BEST` and flagged rows that carry a strip path.
- Lip-sync Emotion Hold (N-118, section 3G.6): every lip-sync take passed the
  Emotion Hold check: no smile or teeth-grin held half a second or more under a
  pain line, and the tagged feeling in at least half the frames on a joyful or
  hopeful line. A drift is `EMOTION_DRIFT` - MAJOR at intensity 2 or 3, MEDIUM
  at 1 - and records the second it starts. The code is
  `scripts/core/face_emotion/face_emotion.qc_frame_gate`; the result carries
  `findings[].drift_start_s`. `FACE_EMOTION_MISMATCH` is not the lip-sync check
  and now only covers storyboard cards with no emotion tag.

## Clean ending (I5)

The last 2 s of the master must not stop abruptly: audio level decays, the last sung word
is not cut, the picture fades to the end card, and the end card (4-5 s) ends by target
length minus 2 s. Check: `scripts/core/ending_qc/` (`check_ending`).

## I1: caption spelling and website

Every caption word must be a real word or a protected word (names, brands, the
client's website). An unknown word fails with the word shown
(`CAPTION_MISSPELLED`). When the ad sends people to a website, intake asks for
the exact address; it is stored as a protected word. In the lyrics and captions
it may be SUNG in its spoken form ("dot org" for ".org"): a spoken "dot" is
accepted between two address words, and nothing else is (`WEBSITE_NOT_VERBATIM`,
`protected_names.check_website`). The printed end card must still carry the
address itself, verbatim (F-EOC-6).

## H10 voice fits the character on screen (Part H)

Run `qc_voice_match/line_voice_fit.py` (`enforce`) before assembly. Each line is measured inside the vocal stem (median pitch of its voiced frames) against the declared voice band of the character whose face is shown. Distance outside the band, as a percent of the nearest edge: up to 5 accept; over 5 up to 10 accept with a flag in the receipt; over 10 is `VOICE_FACE_MISMATCH`. The checker never regenerates the take: it is kept and recorded, the failure is presented to the client under the one fork question (`song_choices.FAILURE_FORK`), and only the client's recorded answer authorises a new paid round. The receipt carries `median_hz`, `band_hz`, `deviation_pct` and every attempt per line. A line still failing after the client-authorised rounds rejects the run.

## Lyric sheet, request limits, captions and books (U12; what main checks)

TODO (U3, U9): refresh the band bullet and the caption bullet below when FU-U3 (per-style spoken bands) and FU-U9 (burned-caption readback) land.

- **One tag grammar.** The sheet is parsed once (`suno_recipe`); a lyric line under an unclassifiable tag is `UNTAGGED_LYRIC_LINES`. Rap is counted in the word budget and allowed only for a rap style (R&B Flow). A character tag whose gender disagrees with the cast record is `VOICE_TAG_MISMATCH`; one that cannot be checked is `VOICE_TAG_UNCHECKED`.
- **Request limits.** `PROMPT_OVER_CAP` (field, characters, cap, source, status) for Suno lyrics 5,000, style 1,000 (measured after the ending is appended), title 80, `negativeTags` 1,000 (UNVERIFIED), and for every video and avatar prompt at dispatch; `PROMPT_LIMIT_UNAVAILABLE` when a paid job has no limit table. Nothing is truncated.
- **Captions early.** `LYRIC_MISSPELLED` before any Suno payload; `ONSCREEN_TEXT_NOT_CHECKED` before any keyframe or video; the Script gate requires a `spelling_grammar` record. Captions burn the display spelling ("Girl, I got you"), not the performance spelling ("you-u").
- **Captions at the end: UNMEASURED on main.** Reading the burned text back off the frames (FU-U9) is not built. Report delivery caption text as checked against the approved sheet only.
- **Book campaigns.** The shots stage requires a PASS `book_orientation` record (`BOOK_MIRRORED`, `BOOK_COVER_NOT_FRONT`, `BOOK_SPINE_WRONG_SIDE`, `BOOK_WRONG_DIRECTION`, `BOOK_NO_MOTION`; UNAVAILABLE never advances; the checker must pass its calibration pair). `BOOK_SHOT_NOT_CONTRACTED` for a book video job with no start frame from the cover file. FU-U11 (open branch) adds `BOOK_BLANK_PAGES` and `BOOK_PLAN_NOT_APPROVED`; refresh this line when it lands.
- **Per-style spoken bands.** FU-U3 (landed in 2.7.31 via PR #120) judges R&B Flow against its planned share and counts music-only time as neither sung nor spoken; Soul Ballad and Soul Rise stay at 22.5 / 77.5. The 5/10 band and the 6 s sung stretch do not change.

## Lyric pain, persona and the spoken opening (method runs)

A method run (`pace_plan["method"]` true) is judged on the lyric method as well as the
story. The rows below split into two kinds and each row says which it is: a **code gate**
returns a PASS, a FAIL with the code the code actually emits, or UNAVAILABLE; a **reviewer
check** is read by a person against the sheet and the brief, because nothing in the skill
writes a record for it. A reviewer check is written into the QC record with the line it
was read from; it is never quoted as a code output, and UNAVAILABLE never advances.

- **Persona matches the brief's audience - reviewer check, no code producer.** Read the
  audience the brief names and the sheet's first person. On the run this row was written
  from, the brief names a salaried professional: a degree, forty hours plus overtime, a
  second job, the bills and the family, and nothing to show for it. A sheet written for a
  different person (a nail tech, a hustler, "a strong woman" in general) fails the row even
  though it passes every code gate. Record the brief sentence and the sheet line that
  carries the persona.
- **At least five pain details - reviewer check, no code producer.** Count concrete,
  first-person, present-tense details: an amount, the hours, a second job, a dependent, a
  bill, the promised degree, a peer comparison, a fear about retirement or travel, the
  villain as an object (a letter, a bill, a notice). Fewer than five fails the row. Write
  the count and the five lines into the QC record.
- **At least two sung pain sections before the hero - reviewer check, no code producer.**
  Count the sung sections between the spoken opening and the Hero Shift from the sheet's
  own order. Two or more pass; one is a line, not a story, and fails. On the campaign run
  the sheet carries Verse 1, Pre-Chorus 1 and Verse 2 before the hero enters at
  Pre-Chorus 2.
- **Client lines present and logged - reviewer check, no code producer.** Every line the
  client supplied is present, cleaned only for grammar and meter, with the original next to
  the cleaned line in the script notes. No `client_lines` field is written to
  `creative/script.json` by the skill today; the log is the sheet's own notes, and the
  reviewer writes it into the QC record. A client line dropped or reworded fails the row.
- **Style equals the card choice - reviewer check, no code producer.** Compare the style
  the card offered and the client chose with the style that was dispatched, field by field.
  A substituted style fails the row: it re-cuts the whole song, and no rewrite, gate or
  operator order may re-pick it.
- **The final style carries "no singing until the groove drops" - code gate.**
  `suno_recipe.method_pace_clauses` writes the clause into a method order's drop text, and
  `song_contract.check_pace_style(style_text, pace_plan)` refuses a final style that does
  not carry the approved drop direction as a contiguous, in-order run of its words. The
  refusal is `PACE_DIRECTION_MISSING: the final style does not carry the drop direction
  (...) in order`, and it fires before any paid request. The same call also enforces the
  return direction; a style with the drop and no return fails the same code.
- **`PRE_ERM_SPOKEN_SHORT` / `PRE_ERM_SPOKEN_LONG` clear - code gate, on the sheet.**
  `suno_recipe.check_pre_erm_opening(sheet, length_s)` runs inside `check_lyric_sheet` on
  method runs, before dispatch. It measures nothing: it walks the sheet from the top,
  sums the words of the sections before the first sung or rap section, divides by the
  style's planned spoken rate (`words_fit.rates_for`), and compares the planned seconds
  with `erm_apex_s - METHOD_FIRST_SUNG_TOL_S` (32.5 - 1.5 = 31.0 s at 3 minutes) and with
  the window's high end. A planned lead-in that is too short is `PRE_ERM_SPOKEN_SHORT`
  (planned seconds, words, floor, apex, words still needed); past the window's close is
  `PRE_ERM_SPOKEN_LONG` (planned seconds, window close, most words allowed). A sheet that
  opens with a no-voice `[Instrumental]` tag earns `PRE_ERM_LEAD_IN_UNPLANNED` as a
  warning instead, and the take is then judged by word timing.
- **`ERM_OUTSIDE_WINDOW` clear - code gate.** The ERM apex must sit inside
  `control/method.json`'s `runtime_targets.erm_window_s` (at 3 minutes, 25-40 s), and
  `method_plan.validate(blueprint, method)` rejects a blueprint apex outside it with
  `ERM_OUTSIDE_WINDOW` before any lyric spend. The method record is the authority: when
  `music/req.json` and `creative/blueprint.json` say 65 s and the method says 32.5 s, the
  blueprint is what moves.
- **First sung word, by word timing - code gate.** The `first_sung` gate calls
  `spoken_share.judge_first_vocal_at_erm(first_sung_s, sung_starts, erm_apex_s,
  tol_s=1.5)`. On a method run the first sung word must fall inside the window
  `[apex - 1.5 s, apex + 1.5 s]`; early and late are both FAIL (the ERM Drop is where the
  song turns). The figure is the earliest sung word start, never the closest one, and
  `song_dispatch` sets `first_sung.measurement.source`: `word_timing` when
  `aligned_words` supplied a word, `singing_detector` otherwise. The word-timing figure is
  the one that counts: the singing detector reads a spoken backstory over music as sung and
  reported 0-10 s on takes whose first sung lyric word was at 38-46 s by word timing. On a
  3-minute song the window's floor (31.0 s) is already above the operator's 30-second rule,
  so a take inside the window has not sung before 30 s; the measured word-timing second is
  recorded per take. A late FAIL is open: `first_sung` is emitted by the take judge but is
  not in `REQUIRED_TAKE_GATES`, so `take_accepted` does not read it and the FAIL is
  recorded without stopping delivery, and the operator-decision record's
  `gates_not_proven` accepts only D1-D5, so this gate is not nameable there either
  (worked through in EXAMPLES.md).
- **`WORD_TIMING_UNAVAILABLE` means stop and fix the install.** `song_transports` raises
  the loud `WORD_TIMING_UNAVAILABLE` warning when a take returns no aligned words or the
  timing call errors (the measured cause was faster-whisper `small` never installed on the
  box). The take still records the error and no word-timing figure is invented. Stop
  there, repair the install (INSTALL.md), re-measure; the gate never passes on a plan, a
  prompt or a promise.


## No blur fill (DEL-14)

Blur fill is never used. Full height comes from crop-in of the source frame
only: uniform scale to cover nine-by-sixteen, then a centred crop on the
lip-sync subject. QC refuses the deliverable when the height came from a fill
— an edge-sampled or gaussian-blurred backdrop, a blurred mask, a duplicated
blurred strip, a letterbox bar or a stretched picture. The refused shot is
redone by the crop-in re-lip-sync path and re-checked; a filled frame is never
waived through, and a PASS record for the no_blur_fill check that names a
blur fill is refused as FILL_CLAIM_MEASURED. Proof lives in the canonical
build tree's `tests/test_no_blur_fill/`: a blur-fill render fails red, the
crop-in render passes, and the refusal gates fire.

## Never hide a problem (CG-04)

QC enforces one rule over every deliverable: **never crop, zoom, freeze,
stretch or hand-join to clear any gate.** Each of those changes the picture to
make a check pass instead of fixing what the check found, and a PASS record
carrying one of them is refused the same way a blur fill is refused.

- **Crop** (beyond the sanctioned crop-in of DEL-14 on the lip-sync subject) and
  **zoom** to hide a defect, a stranger, a wrong wardrobe or a lettered corner
  are refused.
- **Freeze** (a held frame standing in for motion) is refused; a frozen body
  with only the mouth moving is not motion.
- **Stretch** (a non-uniform scale) is refused; full height comes from crop-in
  only (DEL-14).
- **Hand-join** (splicing two takes or two windows inside one shot to hide a
  seam or a failure) is refused; a shot is remade from its locked picture.
- **Allowed, and not a violation:** picking a different time window of the
  *same* clip. Changing the picture is not allowed; re-timing the existing clip
  is.

A deliverable whose repair shows any refused edit is treated as not repaired:
the shot is remade and re-checked, and the edit is named on the receipt. This
rule sits beside "No blur fill (DEL-14)" and applies to every gate, not only
the fill gate.
