# 00 -- START HERE -- Presentations Department

> **SOP-LOCKED DEPARTMENT:** if you add/modify any SOP, role, or gate, you MUST update
> `PIPELINE-MANIFEST.json` + `build_deck.py` + a test. Run `scripts/sync_check.py` — it fails
> the gate if the Python and the SOP stack drift. Single source of truth:
> `universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json`. Procedure:
> `universal-sops/presentation-slide-craft/SOP-SLIDE-06-EXTENSION-AND-SYNC.md`.

**Version:** 1.5 | 2026-10-06 (KIE integration with Skill 74: deck image chain, receipts and render guard described exactly as shipped; earlier 2026-06-14 density-floor overhaul: +5 roles, Phase 1.5, the slide-craft / design-system / image-library SOP clusters, and the enforcement-gate auto-fail batteries)
**Role library path:** 23-ai-workforce-blueprint/templates/role-library/presentations/
**SOP mirror path:** 23-ai-workforce-blueprint/templates/role-library/presentations/sops/

---

## ⛔ The ONE Sanctioned Build Command (entrypoint gate — read before you build)

> **There is exactly one way to build a deck**, and it is the canonical entry command:
>
> ```
> bash 23-ai-workforce-blueprint/scripts/presentation-canonical-entry.sh \
>     --run-dir <RUN_DIR> --slides slides.json --out <OUT>.pptx
> ```
>
> The entry script runs seven **fail-closed** gates and only then starts the slide maker
> (`scripts/runner/runner.py`), which cuts the deck into small units, starts each one when the
> units it needs are done, and writes every step to `ledger.jsonl` in the run folder (kie.ai
> GPT Image 2.6 Sunburst only, words baked into each image, zero native on-slide text). It
> does its own writing and checking, and asks the owner when it needs a decision. A deck the
> older slide maker started must be started again as a new deck. The seven gates:
> 1. **intake-ledger check** (GATE 0) — the interview ledger must exist and be complete.
> 2. **intake-trace check** (GATE 0b) — intake must be a real conversation, no owner override.
> 3. **drift gates** (GATE 0c) — warning-only: drift is reported and the build continues.
> 4. **deps check** (GATE 1) — the four runtime deps (`soffice`, `pdftoppm`, `reportlab`, `python-pptx`)
>    or the build refuses to start.
> 5. **Skill-48 GHL module co-location** (GATE 1b) — the `ghl_media` module must be importable.
> 6. **bypass-scan** (GATE 2) — refuses to start if any hand-rolled renderer/assembler is present in the
>    run directory: a non-canonical `*.py` defining a 2048×1152 `Image.new` slide canvas
>    (`AF-LOCAL-CANVAS`), a native `add_textbox`/`add_text_box` overlay, or a direct kie
>    `createTask` outside `build_deck.py` (`AF-CANONICAL-RENDER-BYPASS`).
> 7. **version/hash pin** (GATE 3) — the deployed renderer must be in lockstep with the SOP/manifest
>    stack (`sync_check.py`) and match the pinned governed head.
>
> **`python3 working/*.py` — writing and running your own per-deck driver/submit/assemble
> scripts — is the ungoverned path and is FORBIDDEN.** It re-creates the retired "skip kie.ai
> for hook slides + paste words on top in PowerPoint" failure; every guardrail lives inside the
> canonical path, so the only way they fire is to go through this command. **Skipping any gate
> requires an explicit, logged owner/founder approval token** in
> `working/checkpoints/process_manifest.json` (`owner_skip_approval`: `approved:true` +
> `approved_by` + `reason`, naming the exact gate code) — never silently, never by an agent's
> own choice. Agent doctrine: see `BUILDER-PROMPT.md` STEP 2.

---

## What This Department Does

> **The true goal first (the crown over every activity below).** The #1 job of every deck this
> department produces is to **HOLD THE AUDIENCE'S ATTENTION for the whole duration** — so that the
> owner's offer or idea **re-ranks to the top of the audience's priority stack** (the PRIORITY
> SHIFT). The creativity of the imagery is the engine that holds attention; the DESIGNER and the
> CONTENT author are the two most important roles, and every other role exists to protect the
> attention they earn. A deck ships only if it engineers a deliberate **peak + ending** and the
> owner's thing is the **single most vivid element by the end.** Doctrine root:
> `universal-sops/CLIENT-WEBINAR-DECK-SOP.md` §0 (THE TRUE GOAL). Everything in the activity list
> below is *how* the department serves that goal — never a substitute for it.

End-to-end branded webinar and slide deck production: copy writing, price ladder choreography, image prompt authoring, brand consistency, QC at every phase, image generation submission, media library management, PPTX assembly, adversarial review, hook development, live-presentation coaching, and verified final delivery.

### Deck Types This Department Builds

- **Standard webinar / slide deck** (default) -- the proven Mode-A / Mode-B webinar arc (hook, story, teach, proof, offer ladder, close); Mode-A capped at 90 slides. This is the deck type every role below assumes unless `deck_type` says otherwise.
- **Trevor Otts Signature Presentation** (`deck_type: signature_presentation`, Skill 51) -- the SACRED 4-phase methodology (Avatar >= 11 -> Signature Story >= 13 -> Transformational Teaching >= 36 -> Purpose Pitch >= 40, >= 100 slides total), authored by the **Signature Presentation Architect** (`signature-presentation-architect.md`) and independently graded by the **QC Specialist (Signature Presentations)** (`qc-specialist-signature-presentations.md`), in one of four client-facing frames -- **The Rulebook / The Vault / The Quest / The Original**. The 8 Questions are asked one at a time (choice-first) and recorded as ONE atomic block; the 90-slide Mode-A cap is explicitly N/A for this type; a client-exact slide count still wins when logged. Activated by `deck_type: signature_presentation` in `working/copy/intake.json` -- the single switch that turns on the `_chk_sp_*` gates (which DEFER for every other deck type). See `51-signature-presentation/SKILL.md`, `51-signature-presentation/MASTERDOC.md`, and the department how-to ("Requesting a Signature Presentation").

### The Ten Required Presentation Components (director-of-presentations SOP (`checklist_of_promises`) + qc-specialist-presentations SOP 9.5 (PRESENTATION-MASTER-DOCTRINE.md §4))

Every deck must carry, and the QC Specialist gates, the operator's ten named required components: (1) the Promise (pitch the promise, not the product), (2) the Hook (written like a song, 3-4 dedicated pure-typography slides, ceiling not floor), (3) Case Studies / "who says so other than you" (third-party proof woven between the drops; zero-proof deck FAILS), (4) the Wall of Wins / wall of results, (5) One Big Idea Per Slide (multi-idea slide AUTO-FAILS), (6) the Guarantee, (7) the Scarcity Factor (last-calls / doors-closing, real only), (8) the Story Arc (short-term fix vs long-term identity; self-recognition), (9) the Gradual Price Ladder (value-plant anchor -> spread earned-reason drops -> add value every drop -> final late), and (10) "a checklist for an AI is a list of promises" (the QC / checklist philosophy). Producing roles: Director (1, 10), Hook Strategist (2), Deep Research (3, 4), Copywriter (all copy beats), Offer Price Strategist (6, 7, 9). Gating role: QC Specialist (copy QC criteria c1, c11, c18-c22 + AF-C6 + final-deck structural-completeness).

---

## Role Roster (35 roles, one unique ROLE number per file)

> **Fix-77 uniqueness rule:** every role file in this directory carries exactly one ROLE number
> (the `**Role number:**` header line inside the file), and no two files share one. The numbers
> below are copied FROM each file's header, not the other way around; `scripts/tests/test_fix77_roster_uniqueness.py`
> fails CI if the roster and the file headers ever disagree or if a number is claimed twice.

| ROLE | Slug | Role type | File | How it is called |
|------|------|-----------|------|------------------|
| ROLE-01 | director-of-presentations | leadership | director-of-presentations.md | engine phase |
| ROLE-02 | brand-steward | specialist | brand-steward.md | engine phase |
| ROLE-03 | capacity-reliability-engineer | specialist | capacity-reliability-engineer.md | called by another role |
| ROLE-04 | deep-research-specialist-presentations | deep-research | deep-research-specialist-presentations.md | engine phase |
| ROLE-05 | devils-advocate-presentations | on-call | devils-advocate-presentations.md | on call |
| ROLE-06 | media-librarian-ghl-updater | specialist | media-librarian-ghl-updater.md | engine phase |
| ROLE-07 | offer-price-strategist | specialist | offer-price-strategist.md | engine phase |
| ROLE-08 | pptx-assembly-specialist | specialist | pptx-assembly-specialist.md | engine phase |
| ROLE-09 | qc-specialist-presentations | qc | qc-specialist-presentations.md | engine phase |
| ROLE-10 | slide-copywriter | specialist | slide-copywriter.md | engine phase |
| ROLE-11 | slide-image-creator | specialist | slide-image-creator.md | engine phase |
| ROLE-12 | slide-submitter | specialist | slide-submitter.md | called by another role |
| ROLE-13 | delivery-concierge | specialist | delivery-concierge.md | engine phase |
| ROLE-14 | presenter-coach | specialist | presenter-coach.md | called by another role |
| ROLE-15 | hook-strategist | specialist | hook-strategist.md | called by another role |
| ROLE-16 | healer-presentations | healer | healer-presentations.md | on call |
| ROLE-17 | brainstorming-buddy-presentations | specialist | brainstorming-buddy-presentations.md | front door, before the engine |
| ROLE-18 | typography-architect | specialist | typography-architect.md | engine phase |
| ROLE-19 | presenters-guide-specialist | specialist | presenters-guide-specialist.md | engine phase |
| ROLE-20 | presenters-speech-writer | specialist | presenters-speech-writer.md | engine phase |
| ROLE-21 | audio-demonstration-specialist | specialist | audio-demonstration-specialist.md | engine phase |
| ROLE-22 | first-time-onboarding-presentations | specialist | first-time-onboarding-presentations.md | front door, before the engine |
| ROLE-23 | content-to-presentation-architect | specialist | content-to-presentation-architect.md | engine phase |
| ROLE-23B | attention-content-strategist | strategist | attention-content-strategist.md | engine phase |
| ROLE-24 | prompt-author-presentations | specialist | prompt-author-presentations.md | engine phase |
| ROLE-25 | qc-specialist-prompt-presentations | qc | qc-specialist-prompt-presentations.md | engine phase |
| ROLE-26 | qc-specialist-image-presentations | qc | qc-specialist-image-presentations.md | engine phase |
| ROLE-27 | qc-specialist-typography-presentations | qc | qc-specialist-typography-presentations.md | engine phase |
| ROLE-28 | qc-specialist-speech-presentations | qc | qc-specialist-speech-presentations.md | engine phase |
| ROLE-29 | fish-audio-expression-specialist | specialist | fish-audio-expression-specialist.md | engine phase |
| ROLE-30 | qc-specialist-signature-presentations | qc | qc-specialist-signature-presentations.md | engine phase |
| ROLE-31 | signature-presentation-architect | specialist | signature-presentation-architect.md | engine phase |
| ROLE-32 | representation-casting-director | specialist | representation-casting-director.md | called by another role |
| ROLE-33 | image-grounding-steward | specialist | image-grounding-steward.md | called by another role |
| ROLE-34 | scripts-specialist | specialist | scripts-specialist.md | called by another role |

A role marked 'called by another role' is not started by the engine. Its work happens only when the role named in its own procedure calls it.

### Files a procedure requires that no phase produces

| File | Read by (procedures under `sops/`) | Role that is supposed to write it |
|------|--------------------------------------|-----------------------------------|
| hook_package.json | `audio-demonstration-specialist-sops.md`, `hook-strategist-sops.md`, `qc-specialist-presentations-sops.md`, `slide-copywriter-sops.md`, `SOP-DESIGN-02-PURE-TYPOGRAPHY-HOOK-SLIDES.md`, `SOP-SIGPRES-06-FRAMES-HOOK-DOCTRINE-AND-STRUCTURE-GATE.md`, `SOP-SLIDE-03-HOOK-DOCTRINE.md`, `SOP-SLIDE-00-MASTER-QC-AUTOFAIL-RULESET.md` | Hook Strategist |
| mission_prd.json | `capacity-reliability-engineer-sops.md`, `director-of-presentations-sops.md`, `hook-strategist-sops.md`, `media-librarian-ghl-updater-sops.md`, `pptx-assembly-specialist-sops.md`, `qc-specialist-presentations-sops.md`, `slide-copywriter-sops.md`, `SOP-SLIDE-00-MASTER-QC-AUTOFAIL-RULESET.md` | Director of Presentations |
| price_ladder.json | `audio-demonstration-specialist-sops.md`, `devils-advocate-presentations-sops.md`, `director-of-presentations-sops.md`, `offer-price-strategist-sops.md`, `qc-specialist-presentations-sops.md`, `SALES-CHECKOUT-BUILDER-SOP.md`, `signature-presentation-architect-sops.md`, `slide-copywriter-sops.md`, `slide-image-creator-sops.md`, `SOP-PITCH-06-PITCH-ENGINES.md`, `SOP-SLIDE-00-MASTER-QC-AUTOFAIL-RULESET.md`, `typography-architect-sops.md` | Offer Price Strategist |
| offer_stack.json | `offer-price-strategist-sops.md`, `qc-specialist-presentations-sops.md`, `SOP-DESIGN-01-CREATIVE-TYPOGRAPHY-GUIDE.md`, `SOP-PITCH-02-VALUE-STACK-AND-PROMISES.md`, `SOP-PITCH-06-PITCH-ENGINES.md` | Offer Price Strategist |
| audience_say_tags.json | `qc-specialist-presentations-sops.md`, `slide-copywriter-sops.md`, `SOP-SLIDE-02-AUDIENCE-FACING-ONLY.md`, `SOP-SLIDE-00-MASTER-QC-AUTOFAIL-RULESET.md` | Slide Copywriter |
| presenter_notes.json | `director-of-presentations-sops.md`, `pptx-assembly-specialist-sops.md`, `presenter-coach-sops.md`, `qc-specialist-presentations-sops.md` | Director of Presentations |
| approval_record.json | `director-of-presentations-sops.md` | Director of Presentations |

**New in the density-floor overhaul (2026-06-14):** ROLE-18 Typography Architect (locks the type/layout/treatment system in Phase 1.5, before any prompt), ROLE-19 Presenter's Guide Specialist (speaker-facing outline PDF + Notion), ROLE-20 Presenter's Speech Writer (word-for-word script at 130 wpm + audio demo via Fish > ElevenLabs > local + ffmpeg chunk/stitch), ROLE-29 Fish Audio / Expression Specialist (expression-tags the speech), ROLE-22 First-Time-User Onboarding (orients a newcomer once, then hands to the Brainstorming Buddy).

---

## Pipeline Sequence (phase order)
Today: the rule-12 prompt floor is 95% of the model's verified maximum (19,000 characters for a 20,000-character pin; shared-utils/prompt_policy.py FLOOR_PERCENT=95) — any 16,000 lower bound or 80% floor figure anywhere in this file is superseded.

> **This list is generated from `phases[]` in `universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json` (manifest_version 76, 56 phases) and MUST be kept in lockstep with it — GATE 4 of `scripts/ci/presentations-drift-gates.sh` fails CI if any manifest phase id below goes missing from this file.** The **order** shown is the manifest's own `order` field, the exact number `run_signature_deck.py` sorts phases on — it is a dispatch key, not a step count, which is why it runs negative, fractional, and out of round numbers. Every id is the literal `phases[].id` string; look it up in the manifest for its full preflight/gate-code contract.

> **This list is generated from `phases[]` in `universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json` (manifest_version 76, 56 phases) and MUST be kept in lockstep with it — GATE 4 of `scripts/ci/presentations-drift-gates.sh` fails CI if any manifest phase id below goes missing from this file.** The **order** shown is the manifest's own `order` field, the exact number `run_signature_deck.py` sorts phases on — it is a dispatch key, not a step count, which is why it runs negative, fractional, and out of round numbers. Every id is the literal `phases[].id` string; look it up in the manifest for its full preflight/gate-code contract.
>
> **Before phase order -1:** the Brainstorming Buddy (`brainstorming-buddy-presentations`, and, for a first-time owner, First-Time Onboarding `first-time-onboarding-presentations` first) hold the pre-manifest brainstorm that locks `working/brainstorm/presentations/<slug>/brief.json` and hands it to the Director. Neither step is a `phases[]` entry — the machine-checked, manifest-governed pipeline begins at intake.
>

> **Conditional phases (do not assume every phase ran on every deck):** `P-CONVERTER` runs ONLY on the content-first path (Zoom/video/doc source) and DEFERS otherwise. `P-SP-INTAKE`, `P-SP-INTAKE-TRACE`, `P-SP-STRUCTURE`, and `P-SP-P3-HYGIENE` DEFER (return empty, no-op) unless `intake.json` declares `deck_type: signature_presentation` -- they exist only for the Trevor Otts Signature Presentation type. `P-SP-CLAIM` is the exception among the signature-named gates: it runs on EVERY deck (never defers) as the router that fails closed if signature signals appear without the declaration. `P-SPEECH-QC` defers when no speech QC report exists (i.e., when the run's `DELIVERABLE_SET` did not put a speech in scope). **`P-U-SALES-BUILD`, `P-U-CHECKOUT-BUILD`, and `P-U-FORM-CHECKOUT`** (Wave C, manifest v70) DEFER unless the client elects the sales+checkout upsell (`intake/upsell-questions.json` `want_sales_checkout`, default YES; a decline is a logged client waiver, never silence). **`P-U-VSL-BUILD`** DEFERS unless the client elects the VSL upsell (`want_vsl_page`, default NO, opt-in only) and only ever runs after `P9.6-WEBINAR-VIDEO`. Every other phase below runs on every standard deck.
>
> **Executed counts (out of 56 declared):** the count now depends on BOTH deck type AND the two upsell elections — see `DEPARTMENT-COUNTS-CANONICAL.md` for the full mechanically-derived table (deck type x sales/checkout x VSL). With both upsells declined and no signature/content-conversion signals: **40 on a standard from-scratch deck, 44 on a signature deck, 41 on a content-conversion deck**. Do not restate the full matrix here — `DEPARTMENT-COUNTS-CANONICAL.md` is the single source; link to it.

<!-- BEGIN GENERATED: pipeline-sequence -- regenerate with: python3 scripts/ci/phase_doc_sync.py --write -->

### Upsell (P-U) and other conditional phases

All 56 declared phases are listed once, in the sequence below, in the manifest's own `order`. 15 of them are P-U upsell phases. 15 phases declare a `defers_unless` predicate in the manifest; each is marked CONDITIONAL below with that exact predicate, and defers (returns empty, no-op) when it is not met. A decline is a logged client waiver, never silence. The phases that defer through the runner's own filters rather than a `defers_unless` predicate -- `P-CONVERTER`, the four `P-SP-*` signature phases and `P-SPEECH-QC` -- are named in the note above. The sales/checkout and VSL upsell contracts are in [`sops/SALES-CHECKOUT-BUILDER-SOP.md`](sops/SALES-CHECKOUT-BUILDER-SOP.md) and [`sops/VSL-BUILDER-SOP.md`](sops/VSL-BUILDER-SOP.md).

1. **`P-CONVERTER`** (order -1) -- CONDITIONAL, content-first path only -- content-to-presentation-architect converts a Zoom/video/doc source into `intake.json` (`source_brief_origin: content-to-presentation-architect`); DEFERS unless a raw source is present. Mandates Phase -0.5 Deep Research immediately after (SOP 9.8 step 3).
2. **`P-0.5-RESEARCH`** (order -0.5) -- MANDATORY on every run -- deep-research-specialist-presentations runs the six research categories (A: niche deck structures, B: pricing/value benchmarking, C: supporting statistics, D: external corroboration/GP-8, E: grounded image context, F: design+hook+pacing best practices). Blocks everything downstream until `working/research/brief-*.md` carries `research_complete: true`. Category F routes to the Typography Architect and Slide Image Creator; the STYLE BRANCH (match/analyze -> `design_research_mode: delegated_to_DIU`, else complete F1-F4) is decided here.
3. **`P0A-INTAKE`** (order 0.1) -- director-of-presentations confirms the interview/intake and writes `intake.json`.
4. **`P-SP-CLAIM`** (order 0.14) -- ALWAYS RUNS (never defers) -- signature-presentation-architect: the SP router/claim gate. Fails closed if the run shows signature-presentation signals (an `sp_intake.json`, a set frame, a frame-selection question) but `deck_type` was never declared `signature_presentation` -- the gate that stops a signature deck from sneaking through the generic path by omitting the magic word.
5. **`P-SP-INTAKE`** (order 0.15) -- Signature-Presentation Intake Gate (8 Questions asked one at a time, recorded as one atomic record, plus the frame) -- SIGNATURE-ONLY (defers otherwise) -- signature-presentation-architect: the 8 Questions asked one at a time and committed as ONE atomic record, then the client-facing frame (Rulebook/Vault/Quest/Original) is set and the offer(s) declared.
6. **`P-SP-INTAKE-TRACE`** (order 0.16) -- SIGNATURE-ONLY -- signature-presentation-architect proves the intake was CONDUCTED choice-first, one bank question per turn (not a batched dump), against `working/interview/intake_transcript.json`.
7. **`P0B-PRIORITY`** (order 0.2) -- attention-content-strategist writes the Priority-Shift Spec (`priority_shift_spec.json`: `true_goal` + `priority_stack[]`, the Seven-P / Eight-Move build sequence) BEFORE any copy is written. All P0B gates DEFER until this spec exists.
8. **`P3-ARC`** (order 3) -- offer-price-strategist allocates the converting arc.
9. **`P-3.5-RESEARCH-MAP`** (order 3.5) -- deep-research-specialist-presentations maps the already-gathered facts/quotes/stats (Categories C/D/G/H) onto SPECIFIC slides, writing `working/research/research_map.json`. Phase 4 copy is BLOCKED until this map exists.
10. **`P-U-SALES-COPY`** (order 3.6, CONDITIONAL -- defers unless `intake.want_sales_checkout == "yes"`) -- Upsell Sales Page Copy (8-section main structure). Owned by `slide-copywriter`. Produces `working/upsell/copy/sales.fragment.md`, `working/upsell/copy/copy_ledger.json`. Full contract: the `P-U-SALES-COPY` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
11. **`P-U-CHECKOUT-COPY`** (order 3.7, CONDITIONAL -- defers unless `intake.want_sales_checkout == "yes"`) -- Upsell Checkout Page Copy (lean order-form structure). Owned by `slide-copywriter`. Produces `working/upsell/copy/checkout.fragment.md`. Full contract: the `P-U-CHECKOUT-COPY` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
12. **`P-U-VSL-RESEARCH`** (order 3.8, CONDITIONAL -- defers unless `intake.want_vsl_page == "yes"`) -- Upsell VSL Research (length, hook-to-reveal timing, gating practice). Owned by `deep-research-specialist-presentations`. Produces `working/upsell/vsl-research.md`. Full contract: the `P-U-VSL-RESEARCH` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
13. **`P-U-VSL-COPY`** (order 3.9, CONDITIONAL -- defers unless `intake.want_vsl_page == "yes"`) -- Upsell VSL Page Copy (headline, body, CTA). Owned by `slide-copywriter`. Produces `working/upsell/copy/vsl.fragment.md`. Full contract: the `P-U-VSL-COPY` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
14. **`P4-COPY`** (order 4, fanout by section, max None units) -- slide-copywriter (concurrent: offer-price-strategist) writes `slides_copy.md` + `price_ladder.json`, loading `research_map.json` and weaving each assigned anchor into the copy.
15. **`P-SP-STRUCTURE`** (order 4.1) -- SIGNATURE-ONLY -- signature-presentation-architect locks the SACRED 4-phase arc (Avatar >=11 -> Story >=13 -> Teaching >=36 -> Pitch >=40, >=100 slides floor) with contiguous phase labels, image suggestions on every slide, and the N.E.E.I.T. / 4-Quadrant markers.
16. **`P-SP-P3-HYGIENE`** (order 4.15) -- SIGNATURE-ONLY -- qc-specialist-signature-presentations enforces no-pitch hygiene on the Teaching band: no offer name, price, or enroll/buy/scarcity CTA before the Phase-3-to-Phase-4 bridge.
17. **`P1Q-COPY-QC`** (order 4.2) -- qc-specialist-presentations runs the copy QC gate (score >= 8.5). This is the current "Phase 1Q" -- it is sequenced AFTER Slide Copy (order 4.2, not before it); a QC now follows the artifact it grades, which is the defect the O1 re-sequence fixed.
18. **`P-U-BRIEF-SALES`** (order 4.32, script: `scripts/page_brief.py`, CONDITIONAL -- defers unless `intake.want_sales_checkout == "yes"`) -- Upsell Sales + Checkout Page Brief Emit (Item 20 page-brief seam: writes the versioned page-brief JSON the page builder consumes). Owned by `media-librarian-ghl-updater`. Produces `working/pages/page-brief-sales.v*.json`, `working/pages/page-brief-checkout.v*.json`. Full contract: the `P-U-BRIEF-SALES` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
19. **`P-U-BRIEF-VSL`** (order 4.42, script: `scripts/page_brief.py`, CONDITIONAL -- defers unless `intake.want_vsl_page == "yes"`) -- Upsell VSL Page Brief Emit (Item 20 page-brief seam: writes the versioned page-brief JSON the page builder consumes). Owned by `media-librarian-ghl-updater`. Produces `working/pages/page-brief-vsl.v*.json`. Full contract: the `P-U-BRIEF-VSL` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
20. **`PF-DESIGN`** (order 4.5) -- typography-architect locks `type_system` + `layout_map` + `treatment_table` and runs the self-audit before any prompt is written.
21. **`P-TYPO-QC`** (order 4.6) -- qc-specialist-typography-presentations independently reviews the design brief.
22. **`P4-PROMPT`** (order 4.7, fanout by slide, max None units) -- prompt-author-presentations writes each slide's image prompt to the treatment table, to the rule 12 prompt band (16,000 to 20,000 characters for the current image model).
23. **`P-PROMPT-QC`** (order 4.8, fanout by slide, max None units) -- qc-specialist-prompt-presentations independently (dual-scored) reviews the prompts.
24. **`P-STYLE-SPEC`** (order 4.84, fanout by slide, max None units) -- Style Preview Spec (fanout unit: 3 slide-bound units each author one attention-grade variant + representative slide, aggregated to the spec before the 9 samples render). Owned by `brand-steward`. Produces `working/copy/style_preview_spec.json`. Full contract: [`sops/brand-steward-sops.md`](sops/brand-steward-sops.md) and the `P-STYLE-SPEC` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
25. **`P-STYLE-PREVIEW`** (order 4.85, script: `scripts/build_deck.py`) -- slide-image-creator renders 9 samples across 3 style variants; the owner picks 1 via their OWN gateway before the full render, and the winner's 3 representative renders are LOCKED + reused so Kie never double-charges.
26. **`P-STYLE-PICK`** (order 4.86) -- Owner Style Pick (human gateway: owner approves ONE of the 3 variants; choice logged with a verified owner_msg_id). Owned by `brand-steward`. Produces `working/copy/style_preview_choice.json`. Gates: AF-STYLE-UNPICKED. Full contract: [`sops/brand-steward-sops.md`](sops/brand-steward-sops.md) and the `P-STYLE-PICK` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
27. **`P4-RENDER`** (order 4.9, script: `scripts/build_deck.py`) -- slide-image-creator's deterministic render via `build_deck.py` (this script; the ONLY renderer -- logo per SOP-IMG-05 Rule A (a local PNG placed at assembly on the canonical command); hook slides pure-type; no footer hook).
28. **`P-IMAGE-QC`** (order 4.95, fanout by slide, max None units) -- qc-specialist-image-presentations runs the independent multimodal vision QC gate on every rendered slide.
29. **`P-SHIFT-QC`** (order 7.5) -- qc-specialist-presentations runs the Priority-Shift Ship Gate -- the ONLY phase where copy, design, and rendered images all coexist; the framework's 14-item pre-output checklist (item 0 = the North Star: attention is the #1 job).
30. **`P9-SPEECH`** (order 7.9, script: `scripts/speech_build_harness.py`, fanout by slide, max None units) -- presenters-speech-writer writes the word-for-word Presenter's Speech at 130 wpm (length-gated).
31. **`P8-ASSEMBLE`** (order 8, script: `scripts/pd_assemble_step.py`) -- pptx-assembly-specialist assembles the final deck PPTX.
32. **`P8.1-PDF-EXPORT`** (order 8.1, script: `scripts/pdf_export.py`) -- exports the deck PDF (portable-document export, required delivery output + QC render).
33. **`P8.15-MOTION`** (order 8.15, script: `scripts/motion_phase.py`) -- Governed Motion Audit (Skill 72 MG-036). Owned by `pptx-assembly-specialist`. Produces `working/checkpoints/motion.json`, `working/checkpoints/slide_media_manifest.json`. Full contract: [`sops/pptx-assembly-specialist-sops.md`](sops/pptx-assembly-specialist-sops.md) and the `P8.15-MOTION` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
34. **`P8.2-GUIDE`** (order 8.2, script: `scripts/presenter_guide.py`) -- presenters-guide-specialist builds the speaker-facing outline PDF (font >= 12) + Notion.
35. **`P8.25-WORKBOOK`** (order 8.25, script: `scripts/workbook_builder.py`) -- pptx-assembly-specialist builds the branded content-rich Workbook (regular PDF + fillable AcroForm PDF).
36. **`P8.3-INFOGRAPHIC`** (order 8.3, script: `scripts/build_infographic.py`) -- Infographic Render (canonical Kie path, 9:16 1440x2560, 102,400-byte PNG floor). Owned by `slide-image-creator`. Produces `working/deliverables/infographic.png`. Full contract: [`sops/slide-image-creator-sops.md`](sops/slide-image-creator-sops.md) and the `P8.3-INFOGRAPHIC` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
37. **`P8.4-FISH-TAG`** (order 8.52, script: `scripts/speech_fish_tag.py`) -- fish-audio-expression-specialist expression-tags the speech for Fish Audio synthesis.
38. **`P9-SPEECH-WEBINAR-INTRO`** (order 8.54, script: `scripts/synthesize_full_speech.py`) -- audio-demonstration-specialist renders the webinarized speech audio (welcome + Q&A + crescendo close framing).
39. **`P9.1-SPEECH-PDF`** (order 8.55, script: `scripts/speech_pdf_chain.py`) -- presenters-speech-writer renders the teleprompter-print Presenter's Speech PDF.
40. **`P-SPEECH-QC`** (order 8.6) -- CONDITIONAL, defers when no speech QC report exists -- qc-specialist-speech-presentations independently reviews the speech (average >= 8.5).
41. **`P-QC-AGGREGATE`** (order 8.65, script: `scripts/qc_aggregate.py`) -- qc-specialist-presentations combines the six domain QC reports (Copy/Typography/Prompt/Image/Priority-Shift/Speech) into `working/qc/final_qc_report.json`, verifying independent-reviewer + anti-bypass provenance first.
42. **`P9.5-NOTES-SYNC`** (order 8.7, script: `scripts/build_deck.py`) -- pptx-assembly-specialist syncs the notes pane AFTER the speech is finalized.
43. **`P-U-SALES-BUILD`** (order 8.75, script: `scripts/sales_checkout_builder.py`, CONDITIONAL -- defers unless `intake.want_sales_checkout == "yes"`) -- CONDITIONAL, upsell branch -- DEFERS unless the client elects it (`intake/upsell-questions.json` `want_sales_checkout`, default YES; a decline is a logged client waiver in the client's own words, never inferred from silence) -- media-librarian-ghl-updater builds the sales page AND the checkout page in one invocation (copy -> kie GPT Image 2.6 Sunburst design -> HTML -> `06-ghl-install-pages/tools/ghl_rest_canvas.py` GHL funnel push-plan). Template: LOOP2C-VSL-SALES-CHECKOUT-WEBSITE.md.
44. **`P-U-CHECKOUT-BUILD`** (order 8.76, script: `scripts/sales_checkout_builder.py`, CONDITIONAL -- defers unless `intake.want_sales_checkout == "yes"`) -- CONDITIONAL, upsell branch, same flag/waiver as `P-U-SALES-BUILD` -- re-invokes the same script with `--skip-design` (no fresh kie.ai spend) purely to give the checkout page its own tracked gate/AF code and step-count entry; `P-U-SALES-BUILD`'s single invocation already wrote `checkout.html`.
45. **`P-U-FORM-CHECKOUT`** (order 8.77, script: `scripts/checkout_form_builder.py`, CONDITIONAL -- defers unless `intake.want_sales_checkout == "yes"`) -- CONDITIONAL, upsell branch, same flag/waiver as `P-U-CHECKOUT-BUILD` -- INTERIM PLACEHOLDER: re-verifies the same `build_receipt.json` P-U-SALES-BUILD produced; no dedicated payment/lead-capture form-wiring implementation exists yet (see `SALES-CHECKOUT-BUILDER-SOP.md` SS4 "THE CHECKOUT FORM" for the proposed follow-up).
46. **`P-U-GHL-SALES`** (order 8.78, script: `scripts/ghl_external_installer.py`, CONDITIONAL -- defers unless `intake.want_sales_checkout == "yes"`) -- Upsell Sales + Checkout GHL Funnel Build (Skill 6). Owned by `media-librarian-ghl-updater`. Produces `working/sales-checkout/ghl_build_receipt.json`. Full contract: the `P-U-GHL-SALES` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
47. **`P7-TELEPROMPTER`** (order 8.95, script: `scripts/build_teleprompter.py`) -- presenters-speech-writer builds the standalone scrolling teleprompter HTML app.
48. **`P9-DELIVER`** (order 9, script: `scripts/synthesize_full_speech.py`) -- audio-demonstration-specialist synthesizes the full-length presenter audio from the tagged speech; the postflight completeness and delivery gates run at `P-BUNDLE-GATE`.
49. **`P9.6-WEBINAR-VIDEO`** (order 9.01, script: `scripts/build_webinar_video.py`) -- media-librarian-ghl-updater builds the Ken Burns + xfade webinar video slideshow and pushes it to GHL's v3 500MB video tier.
50. **`P9.2-GHL-UPLOAD`** (order 9.02, script: `scripts/ghl_media_push.py`) -- media-librarian-ghl-updater uploads passed assets to the client's GHL media library.
51. **`P-U-VSL-BUILD`** (order 9.03, script: `scripts/vsl_builder.py`, CONDITIONAL -- defers unless `intake.want_vsl_page == "yes"`) -- CONDITIONAL, upsell branch -- DEFERS unless the client elects it (`want_vsl_page`, default NO, opt-in only; a decline is a logged client waiver) -- media-librarian-ghl-updater builds the video-sales-letter page (kie design -> HTML -> GHL funnel push). MUST run after `P9.6-WEBINAR-VIDEO` (order 8.92) -- `verify_video_dependency()` fails closed (`AF-VSL-NO-VIDEO`) if `{deck_slug}-WEBINAR.mp4` does not exist yet. Template: LOOP2C-VSL-SALES-CHECKOUT-WEBSITE.md.
52. **`P-U-FORM-GATE`** (order 9.04, script: `scripts/ghl_external_installer.py`, CONDITIONAL -- defers unless `intake.want_vsl_page == "yes"`) -- Upsell VSL Email/Phone Gate Form + Workflow (Skill 44). Owned by `media-librarian-ghl-updater`. Produces `ecosystem/gate-form.json`, `workflows/gate-workflow.json`. Full contract: the `P-U-FORM-GATE` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
53. **`P-U-QC`** (order 9.05, CONDITIONAL -- defers unless `intake.want_sales_checkout == "yes" or intake.want_vsl_page == "yes"`) -- Upsell QC + Playwright Verify (brand, logo, mirror, band, copy). Owned by `qc-specialist-presentations`. Produces `qc/upsell-scorecard.json`. Full contract: the `P-U-QC` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
54. **`P-U-GHL-VSL`** (order 9.06, script: `scripts/ghl_external_installer.py`, CONDITIONAL -- defers unless `intake.want_vsl_page == "yes"`) -- Upsell VSL GHL Funnel Build (Skill 6; gate form SKILL44_WIDGET). Owned by `media-librarian-ghl-updater`. Produces `working/vsl/ghl_build_receipt.json`. Full contract: the `P-U-GHL-VSL` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
55. **`P-U-COLLATERAL`** (order 9.07, CONDITIONAL -- defers unless `intake.want_sales_checkout == "yes" or intake.want_vsl_page == "yes"`) -- Upsell Collateral Backup (delivery/<SLUG>-FINAL/upsell/*). Owned by `delivery-concierge`. Produces `delivery/{deck_slug}-FINAL/upsell/*`. Full contract: the `P-U-COLLATERAL` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
56. **`P-BUNDLE-GATE`** (order 9.95, script: `scripts/bundle_gate.py`) -- Bundle-Completeness Gate (terminal; run_postflight_gate body via bundle_gate.py — exit 5 naming any missing/under-threshold deliverable). Owned by `pptx-assembly-specialist`. Produces `working/checkpoints/bundle_gate.json`. Gates: AF-BUNDLE-COMPLETE, AF-DELIVER, AF-DH1, AF-DELIVERY-COMPLETE, AF-I14. Full contract: [`sops/pptx-assembly-specialist-sops.md`](sops/pptx-assembly-specialist-sops.md) and the `P-BUNDLE-GATE` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).

<!-- END GENERATED: pipeline-sequence -->

On-call throughout: devils-advocate-presentations (high-stakes reviews).

**ROLE-04 Deep Research Specialist:** MANDATORY Phase -0.5 on EVERY deck run (personal brand and general). NOT on-call -- it is a blocking phase gate dispatched by the Director after Step 0.5. See Phase -0.5 above. Output: `working/research/brief-[DECK_SLUG].md` (`research_complete: true`, categories A-L). Categories B/C/D feed Copywriter; E feeds Image Creator; F feeds Typography Architect AND Image Creator. Category G (attributable quotes) -> Copywriter; H (fact-validation ledger) -> QC Specialist + Copywriter; I (objection research) -> Copywriter + Devil's Advocate; J (social proof) -> Copywriter; K (persuasion-framework validation) -> Director + Copywriter; L (compliance) -> Director + Devil's Advocate.

**Dogfooding doctrine (Workstream 1E):** Every role in this department that produces a deliverable (copy, prompts, images, layouts, assembly) MUST itself serve as a demonstration of the department's own doctrine. A slide written by the Copywriter is itself a proof-of-concept of AF-C1 through AF-C11. A prompt written by the Image Creator is itself a proof-of-concept of AF-P1 through AF-P23. An assembled PPTX produced by the Assembly Specialist is itself a proof-of-concept of AF-F1 through AF-F14. A layout template produced by the Typography Architect is itself a proof-of-concept of the min_body_pt and type_scale_steps requirements. The department's own internal documents -- SOPs, briefs, templates, schemas -- are held to the same bar as a client deliverable. A rule not enforced on the department's own artifacts does not exist.

**ROLE-16 Healer (LIVE)** receives: second consecutive stall handoffs from ROLE-03, loop-4 escalations from ROLE-09, API failCode events from ROLE-12, and any department error flag. Every such event is filed as a Bug Ticket to the ZHC Bugs Department first; the Triage and Dedup Analyst routes department-local Presentations defects to this Healer with the ticket bug_id.

> **STATUS NOTE - ROLE-16 The Healer (COMPLETE, full spec):** ROLE-16 is built to full spec per THE_HEALER_AND_BUGS_DEPARTMENT.md and the T3-BUGBOARD-HEALER-SPEC.md build contract. It is instantiated with department=Presentations and carries the three authority tiers (Tier 1 mechanical autonomous: apply immediately, log, report after; Tier 2 SOP-patch and core-file edits with notify plus version-bump and changelog; Tier 3 model-manifest changes, new roles or departments, doctrine, master SOP, pricing, brand, SOUL.md and USER.md, and command-center architecture held for the operator's written approval), the full Bug Ticket schema (bugs/bug-ticket-schema.json), all 12 Healer SOPs (9.1 to 9.12), and its failCode/stall/loop-4 triggers wired through the live ZHC Bugs Department (role-library/bugs/) which routes tickets to the assigned Healer. The Healer hands closed-out root causes, patches, regression entries, and teaching links to the Bug Librarian for the company-wide knowledge base. The role is on-demand by construction (no heartbeat, dormant until a trigger fires), so it adds zero token burn until dispatched.

---

## SOP Mirror Index

Each role's Section 9 (Standard Operating Procedures) is mirrored verbatim in sops/:

| SOP Mirror File | Source Role | SOPs Covered |
|----------------|-------------|--------------|
| sops/brainstorming-buddy-presentations-sops.md | brainstorming-buddy-presentations.md | 9.1 Simple Interview, 9.2 Extensive Interview, 9.3 Confirm-and-Lock, 9.4 Kickoff/Handoff |
| sops/brand-steward-sops.md | brand-steward.md | 9.1 Style Block, 9.2 Consistency Audit, 9.3 Exemplar Handoff |
| sops/capacity-reliability-engineer-sops.md | capacity-reliability-engineer.md | 9.1 Capacity Probe, 9.2 Watchdog Cron, 9.3 Model Routing |
| sops/deep-research-specialist-presentations-sops.md | deep-research-specialist-presentations.md | 9.1 Mandatory Phase -0.5 Research (all runs; categories A-F incl. Category F design/typography), 9.2 GP-8 Alert, 9.3 Design Style and Typography Research (Category F) |
| sops/delivery-concierge-sops.md | delivery-concierge.md | 9.0 Package Assembly and Hygiene Sweep (AF-DH1 gate; RUNS BEFORE 9.1), 9.1 Destination Resolution, 9.2 Upload, 9.3 Notification, 9.4 Verification |
| sops/devils-advocate-presentations-sops.md | devils-advocate-presentations.md | 9.1 Doctrine Review |
| sops/director-of-presentations-sops.md | director-of-presentations.md | 9.1 Interview, 9.2 PRD Gate, 9.3 Mode, 9.4 Slide Math, 9.5 Approval Gate, 9.6 Parallelization |
| sops/hook-strategist-sops.md | hook-strategist.md | 9.1 Hook Lab Gen+Score, 9.2 Variant Ladder+Audit |
| sops/media-librarian-ghl-updater-sops.md | media-librarian-ghl-updater.md | 9.1 Landing Zone, 9.2 Image Intake, 9.3 GHL Upload, 9.4 Verification, 9.5 Asset Acquisition |
| sops/offer-price-strategist-sops.md | offer-price-strategist.md | 9.1 Ladder, 9.2 Offer Stack, 9.3 Price Gate, 9.4 Straight Mode, 9.5 VIP, 9.6 Priceless Pitch, 9.7 SP-EXPERT, 9.8 Guarantee + Scarcity |
| sops/pptx-assembly-specialist-sops.md | pptx-assembly-specialist.md | 9.1 PPTX Build, 9.2 Portable-Document Export (system-wide deck PDF; required delivery output + QC render, Gate 6), 9.3 Text Overlay, 9.4 Typography-Safe Assembler |
| sops/presenter-coach-sops.md | presenter-coach.md | 9.1 Talk Track, 9.2 Q&A Prep, 9.3 Rehearsal Pack, 9.4 Rehearsal Gate |
| sops/qc-specialist-presentations-sops.md | qc-specialist-presentations.md | 9.1 Copy QC, 9.2 Prompt QC, 9.3 Image QC, 9.4 Loop Control, 9.5 Final Deck QC |
| sops/slide-copywriter-sops.md | slide-copywriter.md | 9.1 Write Slides, 9.2 Hook Placement, 9.3 Proof Integrity, 9.4 Mode B, 9.7 Doctrine |
| sops/slide-image-creator-sops.md | slide-image-creator.md | 9.1 15-Element Prompt, 9.2 Archetypes+Composition, 9.3 White-Base+Palette, 9.4 Engines+Overlays, 9.5 Strikethrough |
| sops/slide-submitter-sops.md | slide-submitter.md | 9.1 Model Pin + Mode Rule + Preflight, 9.2 Dispatch the One Render Command, 9.3 Receipts + Exit Codes, 9.3a API Contract, 9.4 Budget Discipline |
| sops/healer-presentations-sops.md | healer-presentations.md | 9.1 Intake+Triage, 9.2 Diagnosis, 9.3 Fix Forward, 9.4 SOP Surgery, 9.5 Gap Detection, 9.6 Model Census, 9.7 Healing Report, 9.8 Regression Watch, 9.9 Core-File Surgery, 9.10 Settings Repair, 9.11 Teacher-Self, 9.12 Embedding Refresh |
| sops/typography-architect-sops.md | typography-architect.md | 9.1 Weight Ladder + Type Tokens, 9.2 Five-Archetype Layout Rotation, 9.3 Price-Typography System, 9.4 Per-Slide Type Plan + Anti-Cookie-Cutter Audit |
| sops/presenters-guide-specialist-sops.md | presenters-guide-specialist.md | 9.1 Build the Speaker Outline, 9.2 Beautiful PDF (font >= 12), 9.3 Notion, 9.4 Surface-Boundary Audit + Delivery |
| sops/presenters-speech-writer-sops.md | presenters-speech-writer.md | 9.1 Word-for-Word Speech at 130 wpm, 9.2 PDF + Notion, 9.3 Expression-Tag Handoff, 9.4 Audio Demo (TTS fallback chain + ffmpeg), 9.5 Surface-Boundary Audit + Delivery |
| sops/fish-audio-expression-specialist-sops.md | fish-audio-expression-specialist.md | 9.1 Tag for the Tier, 9.2 Word-Fidelity + Tag-Discipline Audit, 9.3 Cross-Tier Translation Guidance |
| sops/first-time-onboarding-presentations-sops.md | first-time-onboarding-presentations.md | 9.1 First-Time Orientation, 9.2 Roles Tour + Surface Explainer, 9.3 Hand to Buddy + Set Flag, 9.4 On-Demand Refresher |

**Mirror rule:** role file is authoritative. If a sops/ file diverges from the role file's Section 9, the role file wins and the mirror must be regenerated immediately. Never edit the sops/ file directly.

---

## Cluster SOP Library (standalone cross-role doctrine, added v12.7.0)

These standalone SOP documents live in `sops/` alongside the per-role mirrors. They are NOT role mirrors; they are cross-role doctrine the design-system overhaul authored, each carrying purpose, the hard rule, the enforcement check (mapped to the LIVE qc-specialist auto-fail codes), pass/fail examples drawn from the forensic reference deck and the gold-standard reference deck, and an escalation path. Where a cluster SOP names a draft auto-fail code (AF-HOOK, AF-AUD, AF-OBI, AF-DEN, AF-I8..I12, AF-D1..D3), that protection is ALREADY WIRED in qc-specialist-presentations.md under the repo's existing codes (AF-C2 / AF-C6 / AF-C7 / AF-C8 / AF-C9 / AF-P3 / AF-P12 / AF-I1 / AF-F6 / AF-F7 / AF-F9 / AF-F10 / AF-DC1..7 and copy QC c5 / c17 / c19 / c23 / c24); each SOP carries the reconciliation. Do not re-add a parallel auto-fail namespace.

| Cluster | SOP file | Covers | Live enforcement it documents |
|---------|----------|--------|-------------------------------|
| Intelligence-Engines | sops/SOP-ENGINE-00-INTELLIGENCE-ENGINES-FRAMEWORK.md | The nine named engines (Facial, Lighting, Typography, Story, World, Pricing, Hook, Recap, Product) each with definition + verify + failure modes; the single artifact proving the department runs this taxonomy | AF-FACE-MOOD + AF-LIGHT-SKINTONE + AF-TYPE-8THROW + AF-TYPE-SALESY-FONT + AF-STORY-CHARACTER-DRIFT + AF-PRODUCT-MISSING/INVENTED + AF-WORD-IMAGE-MISMATCH (+ naming-only: AF-C7/AF-DEN, AF-HOOK/AF-C2, c23/c24) |
| Slide-Craft | sops/SOP-SLIDE-00-MASTER-QC-AUTOFAIL-RULESET.md | The master slide-craft auto-fail doctrine + the reconciliation map to the live codes (incl. the 2026-06-17 Intelligence-Engines codes, Section 8) | AF-C2/C6/C7/C9/C10/C11/P3/P12/I1/I11/I12/I13/F6/F7/F9/F10/F12/F13/F14/DH1/RESEARCH-GATE + AF-LIGHT-SKINTONE/TYPE-8THROW/TYPE-SALESY-FONT/STORY-CHARACTER-DRIFT/PRODUCT-*/NO-FORMULA/NO-MEASURABLE-RESULTS/NO-FORK/NO-BEFORE-AFTER/NO-EXPERT-PROOF/EMPTY-NOTES-PANE/WORD-IMAGE-MISMATCH |
| Slide-Craft | sops/SOP-SLIDE-01-ONE-BIG-IDEA-PER-SLIDE.md | One core idea per slide; mandatory splits; text-block + word ceilings | AF-C6 + AF-C8 + copy c5 |
| Slide-Craft | sops/SOP-SLIDE-02-AUDIENCE-FACING-ONLY.md | Six banned audience-facing categories (speaker lines, build doctrine, image narration, telegraphing/"webinar", credentials, build tokens) | AF-C9 + AF-F9 + AF-F10 |
| Slide-Craft | sops/SOP-SLIDE-03-HOOK-DOCTRINE.md | The sacred refrain: 3-4 dedicated pure-type hook slides, ceiling not floor, no footer | AF-C2 + AF-P12 + AF-P3 + AF-I1 + AF-F9 |
| Slide-Craft | sops/SOP-SLIDE-04-DECK-DENSITY-AND-PACING.md | Beat spacing, build-up before drops, value-stack/promises/re-pitch presence, section floors | AF-C7 + copy c17/c19/c23/c24 |
| Pitch-Craft | sops/SOP-PITCH-01-SLOW-DROP-PROCESS.md | The slow-drop choreography: anchor early, spread beats, earned reason + added value per drop, late final | AF-C7 + copy c17 |
| Pitch-Craft | sops/SOP-PITCH-02-VALUE-STACK-AND-PROMISES.md | Itemized stack summed to a total exceeding the anchor; promises before the first number | Offer Price Strategist SOP 9.2 + director-of-presentations SOP checklist_of_promises + qc-specialist-presentations SOP 9.5 (PRESENTATION-MASTER-DOCTRINE.md §4) component gates |
| Pitch-Craft | sops/SOP-PITCH-03-RE-PITCH.md | Mandatory 4-7 slide post-price recap before the close | copy c23 + c24 + Offer Price Strategist SOP 9.9 |
| Pitch-Craft | sops/SOP-PITCH-04-WALL-OF-WINS.md | Real-client homage ~5 slides before the offer; never a child future-pace | copy c19 + c24 |
| Design-System | sops/SOP-DESIGN-00-INTEGRATION-MAP.md | Where each design rule lands + the reconciliation map to the live codes | AF-C2/P12/P3/I1/F6/F7/F9/F10/DC1..7 |
| Design-System | sops/SOP-DESIGN-01-CREATIVE-TYPOGRAPHY-GUIDE.md | Locked weight ladder, expressive display, per-word emphasis | AF-DC1..7 |
| Design-System | sops/SOP-DESIGN-02-PURE-TYPOGRAPHY-HOOK-SLIDES.md | Hook line large over a low-opacity image, no competing imagery, no footer | AF-F6 + AF-C2 |
| Design-System | sops/SOP-DESIGN-03-VARIABLE-LAYOUT-ANTI-TEMPLATE.md | Rotate archetype + word-block position; no single chassis | AF-F6 + AF-DC |
| Design-System | sops/SOP-DESIGN-04-LOGO-CONSISTENCY.md | One locked mark, placed not redrawn, drift is a defect (full gold-standard design proof) | AF-F7 + AF-I4 |
| Image-Design | sops/SOP-IMG-00-CLUSTER-INDEX-AND-WIRING.md | The image-gen + design-library cluster index | (reference) |
| Image-Design | sops/SOP-IMG-01-KIE-CALL-MECHANICS.md | The three Kie.ai modes (T2I / I2I / analysis) made exact; logo = I2I | slide-image-creator I2I path + AF-F7 |
| Image-Design | sops/SOP-IMG-02-DIU-INTEGRATION-AND-SEEDING.md | Wiring skill 45 into Presentations; seeding the empty library; the auto-handoff trigger | forward work (Brand Steward + DIU) |
| Image-Design | sops/SOP-IMG-03-STYLE-OR-CREATIVE-DEVELOP-CONVERSATION.md | The three-way style branch + the creative-develop probe flow + the NAMED-STYLES seed | forward work (Brainstorming Buddy + Brand Steward) |
| Image-Design | sops/SOP-IMG-04-SIGNATURE-STYLE-RECALL-AND-DIU-LOGO-I2I.md | "Use Style 1" recall; the DIU logo-as-image-to-image mechanic | forward work + slide-image-creator I2I path |

---

## Design Intelligence Unit (DIU) Boundary

The Graphics department's Design Intelligence Unit (DIU) -- Style Analyst, Deck Systems Specialist, Generation Operator, Photo Shoot Director, Fidelity Tester -- operates entirely within the Graphics department and does NOT touch the presentations pipeline. This department's webinar and deck production workflow (ROLE-01 through ROLE-33, the full phase sequence above, and the Kie.ai submission path via ROLE-12 Slide Submitter) is the authoritative source for webinar deck delivery. The DIU's Deck Systems Specialist analyzes and generates deck IMAGERY STYLE SYSTEMS only; deck narrative writing, price ladder choreography, PPTX assembly, and final submission to Kie.ai for webinar decks remain exclusively with this department. Any cross-department request that would route deck narrative or assembly work to the Graphics DIU is a misroute -- return it here.

**Permitted cross-department request (presentations → Graphics DIU):** This department MAY request a style card analysis from the Graphics DIU when a client wants a NEW webinar deck built to match an existing deck's visual aesthetic. In that case, ROLE-02 Brand Steward submits the reference deck to the Graphics DIU Style Analyst (via Chief Design Officer) for a PPT-tier style card; the resulting style ID is then passed back to ROLE-11 Slide Image Creator as the style reference for `P4-PROMPT` prompt authoring. The narrative, copy, and assembly pipeline remain entirely with this department; only the imagery style analysis crosses the boundary. This is the ONLY permitted cross-department call; all other DIU capabilities (photo shoot, generation operator, fidelity testing) are out of scope for this department.

---

## First-Time Onboarding (the owner's first-run experience)

When an owner first says something conversational like "I need a deck," "make me a webinar,"
or "I want a pitch," this is the front door to the whole department. The experience is:

1. **Conversational trigger, friendly answer.** The owner does not fill a form. The
   Brainstorming Buddy (ROLE-17) answers "Let's brainstorm it together first." It is FRIENDLY
   proactive Q&A: roughly 3 to 10 adaptive questions, NOT a 50-question dump.
2. **Use what we already know.** The Buddy reads workspace SOUL.md / USER.md / any prior brief
   and NEVER re-asks what the agent already knows (governing rule from the master SOP
   "never re-ask what the agent already knows"). It only asks the unknowns.
3. **Capture the scope + style up front (SOP 9.0).** Before the mode offer, the Buddy runs the
   pre-presentation capture: the six hard-required audience/content/hook fields PLUS the three
   scope fields and the style branch:
   - **DELIVERABLE_SET** (deck only / +guide / +guide+speech / +audio) -- offered as an explicit
     add-on menu so the owner knows the Guide, Speech, and Audio demo exist.
   - **WANT_AUDIO_DEMO** (+ voice/persona) -- only when "+audio" is chosen; the voice is never
     defaulted silently.
   - **TARGET_WPM** (default 140; 130 teach-heavy / 150-160 high-energy) -- only when a speech is
     in scope.
   - **STYLE BRANCH** -- "do you have a style to match, a reference deck to analyze, or should we
     CREATE a signature style?" On match/analyze, the Brand Steward submits the reference to the
     Graphics DIU Style Analyst for a PPT-tier style card (the only permitted DIU crossing);
     on create, the Brand Steward builds the STYLE BLOCK fresh.
4. **ECHO -> PRD -> checklist gate.** The Buddy reads the brief back for explicit sign-off
   (the ECHO protocol), then hands the locked brief to the Director, who runs the Echo / Mission
   PRD gate and the checklist before any build begins.
5. **Then the build.** The Director dispatches the pipeline (`P-CONVERTER`/`P-0.5-RESEARCH` -> `P0A-INTAKE`
   -> ... -> `PF-DESIGN` Typography Architect -> ... -> `P4-PROMPT` prompt authoring -> ... -> Presenter Coach
   -> Guide/Speech/Audio per DELIVERABLE_SET -> `P9-DELIVER` Delivery Concierge), surfacing the owner-approval
   gate (Phase 1A -- a legacy, pre-manifest label for this gate with no corresponding `phases[]` id; see
   `director-of-presentations.md`) before any prompts.

A first-time owner who says "I need a webinar" is therefore met with a brainstorm, asked only
the unknowns (3 to 10 questions, known context not re-asked), offered the guide/speech/audio
add-ons and the style branch, and shown an ECHO + PRD + checklist before a single slide is built.

---

## Master SOP Authority

All roles defer to: `universal-sops/CLIENT-WEBINAR-DECK-SOP.md`

### density-floor-overhaul SOP clusters (2026-06-14) -- these EXTEND the master SOP and are enforced as auto-fails by ROLE-09 QC

- **Slide-craft** (`universal-sops/presentation-slide-craft/`): SOP-SLIDE-01 One Big Idea, SOP-SLIDE-02 Audience-Facing Only, SOP-SLIDE-03 Hook Doctrine (ceiling + anti-footer), SOP-SLIDE-04 Deck Density and Pacing, MASTER-QC-AUTOFAIL-RULESET (the machine-checkable spec the QC gate is wired from).
- **Design-system** (`universal-sops/presentation-design-system/`): Creative Typography Guide, Pure-Typography Hook Slides, Variable Layout / Anti-Template, Logo Consistency. Owned at write time by ROLE-18 Typography Architect + ROLE-02 Brand Steward.
- **Image-library** (`universal-sops/presentation-image-library/`): SOP-IMG-01 Kie call mechanics per mode, SOP-IMG-02 DIU integration + library seeding, SOP-IMG-03 style branch + NAMED-STYLES seed, SOP-IMG-04 signature-style recall + DIU logo-as-I2I.

### The enforcement gate (why this overhaul exists)

The 77 prior auto-fails did NOT catch the reference failure case (hook on 40 slides, speaker/doctrine/meta/"webinar"/placeholder text on the face, a misspelled/mutated hook, multi-idea slides, a crammed offer, a drifting logo). ROLE-09 QC now blocks a deck that trips ANY of: AF-HOOK (hook on >4 slides, footer-stamped, zero dedicated, doubled, mutated, misspelled, or conflated with the signature quote), AF-AUD (speaker line, internal pitch doctrine, image narration, "webinar"/meta, credential dump, or a bracket/placeholder token on a rendered slide), AF-OBI (multi-idea slide, value trio on one slide, pain list, oversized table), AF-DEN (price beats <8 slides apart, anchor not near one-third, missing BUILDUP/value-stack/promises/re-pitch, Wall of Wins mis-spaced, section below floor), AF-D1/D2/D3 + AF-I11 (single-device typography, layout never varies, no dedicated hook slide, logo drift). A description-only rule does not stop a defect; every rule is a binary trigger checked before scoring with a deck/slide-level veto, and is promoted into the PRODUCING role's write/render-time constraint as well as the gate.

---

## Bug Filing

Every error, stall, or failCode in this department is a filing event. File using the Bug Ticket schema (see ZHC Bugs Department) before continuing stabilization. ROLE-16 Healer receives the routed ticket.

**Mandatory:** An unfiled bug is a future repeat. File first, then stabilize.
## Restored SOP wording (append-only; worker-consolidation loss recovery)





## Restored SOP wording (append-only; worker-consolidation loss recovery)
Today: the rule-12 prompt floor is 95% of the model's verified maximum (19,000 characters for a 20,000-character pin; shared-utils/prompt_policy.py FLOOR_PERCENT=95) — any 16,000 lower bound or 80% floor figure anywhere in this file is superseded.

Today: the 8 Questions are asked one at a time and recorded as ONE atomic record; asking all eight in one block fails the intake proof (51-signature-presentation/scripts/prove_sp_intake.py).

Today: follow the generated Pipeline Sequence above, which is kept in step with PIPELINE-MANIFEST.json — the version 75 phase list below is superseded.

Restored verbatim per SUP-1796514716 as corrected by SUP-1796515621. These lines were dropped from this file by the worker-consolidation rewrite. They are kept as ONE appended section so the frozen per-section hashes in `_baseline/SOP-INVENTORY-BEFORE.jsonl.gz` stay intact (sop_zero_loss.py) and so the CI-generated `pipeline-sequence` region and `manifest_version` markers, which `scripts/ci/phase_doc_sync.py` owns, are untouched.
> The entry script runs three **fail-closed** gates and only then dispatches the canonical
> orchestrator `run_signature_deck.py` → `build_deck.py` (kie.ai GPT Image 2.6 Sunburst only, words baked
> into each image, zero native on-slide text, full phase-attestation chain):
> 1. **deps check** — the four runtime deps (`soffice`, `pdftoppm`, `reportlab`, `python-pptx`)
> 2. **bypass-scan** — refuses to start if any hand-rolled renderer/assembler is present in the
> 3. **version/hash pin** — the deployed renderer must be in lockstep with the SOP/manifest
## Role Roster (34 roles, one unique ROLE number per file)
All 56 declared phases are listed once, in the sequence below, in the manifest's own `order`. 15 of them are P-U upsell phases. 11 phases declare a `defers_unless` predicate in the manifest; each is marked CONDITIONAL below with that exact predicate, and defers (returns empty, no-op) when it is not met. A decline is a logged client waiver, never silence. The phases that defer through the runner's own filters rather than a `defers_unless` predicate -- `P-CONVERTER`, the four `P-SP-*` signature phases and `P-SPEECH-QC` -- are named in the note above. The sales/checkout and VSL upsell contracts are in [`sops/SALES-CHECKOUT-BUILDER-SOP.md`](sops/SALES-CHECKOUT-BUILDER-SOP.md) and [`sops/VSL-BUILDER-SOP.md`](sops/VSL-BUILDER-SOP.md).

<!-- BEGIN LEGACY-PRESERVED: superseded wording kept verbatim (no-shrink rule); phase_doc_sync ignores this region -->
> **This list is generated from `phases[]` in `universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json` (manifest_version 75, 56 phases) and MUST be kept in lockstep with it — GATE 4 of `scripts/ci/presentations-drift-gates.sh` fails CI if any manifest phase id below goes missing from this file.** The **order** shown is the manifest's own `order` field, the exact number `run_signature_deck.py` sorts phases on — it is a dispatch key, not a step count, which is why it runs negative, fractional, and out of round numbers. Every id is the literal `phases[].id` string; look it up in the manifest for its full preflight/gate-code contract.
5. **`P-SP-INTAKE`** (order 0.15) -- SIGNATURE-ONLY (defers otherwise) -- signature-presentation-architect runs the 8 Questions in ONE block + sets the client-facing frame (Rulebook/Vault/Quest/Original) + declares the offer(s).
22. **`P4-PROMPT`** (order 4.7, fanout by slide, max None units) -- prompt-author-presentations writes each slide's image prompt to the treatment table, to the KIE prompt rule 12 band (16,000 to 20,000 characters for the current image model).
29. **`P-U-FORM-GATE`** (order 5.6, script: `scripts/ghl_external_installer.py`, CONDITIONAL -- defers unless `intake.want_vsl_page == "yes"`) -- Upsell VSL Email/Phone Gate Form + Workflow (Skill 44). Owned by `media-librarian-ghl-updater`. Produces `ecosystem/gate-form.json`, `workflows/gate-workflow.json`. Full contract: the `P-U-FORM-GATE` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
30. **`P-U-GHL-SALES`** (order 6.2, script: `scripts/ghl_external_installer.py`, CONDITIONAL -- defers unless `intake.want_sales_checkout == "yes"`) -- Upsell Sales + Checkout GHL Funnel Build (Skill 6). Owned by `media-librarian-ghl-updater`. Produces `working/sales-checkout/ghl_build_receipt.json`. Full contract: the `P-U-GHL-SALES` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
31. **`P-U-GHL-VSL`** (order 6.4, script: `scripts/ghl_external_installer.py`, CONDITIONAL -- defers unless `intake.want_vsl_page == "yes"`) -- Upsell VSL GHL Funnel Build (Skill 6; gate form SKILL44_WIDGET). Owned by `media-librarian-ghl-updater`. Produces `working/vsl/ghl_build_receipt.json`. Full contract: the `P-U-GHL-VSL` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
32. **`P-SHIFT-QC`** (order 7.5) -- qc-specialist-presentations runs the Priority-Shift Ship Gate -- the ONLY phase where copy, design, and rendered images all coexist; the framework's 14-item pre-output checklist (item 0 = the North Star: attention is the #1 job).
33. **`P8-ASSEMBLE`** (order 8) -- pptx-assembly-specialist assembles the final deck PPTX.
34. **`P8.1-PDF-EXPORT`** (order 8.1, script: `scripts/pdf_export.py`) -- exports the deck PDF (portable-document export, required delivery output + QC render).
35. **`P8.15-MOTION`** (order 8.15, script: `scripts/motion_phase.py`) -- Governed Motion Audit (Skill 72 MG-036). Owned by `pptx-assembly-specialist`. Produces `working/checkpoints/motion.json`, `working/checkpoints/slide_media_manifest.json`. Full contract: [`sops/pptx-assembly-specialist-sops.md`](sops/pptx-assembly-specialist-sops.md) and the `P8.15-MOTION` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
36. **`P8.2-GUIDE`** (order 8.2, script: `scripts/presenter_guide.py`) -- presenters-guide-specialist builds the speaker-facing outline PDF (font >= 12) + Notion.
37. **`P8.25-WORKBOOK`** (order 8.25, script: `scripts/workbook_builder.py`) -- pptx-assembly-specialist builds the branded content-rich Workbook (regular PDF + fillable AcroForm PDF).
38. **`P8.3-INFOGRAPHIC`** (order 8.3, script: `scripts/build_infographic.py`) -- Infographic Render (canonical Kie path, 9:16 1440x2560, 102,400-byte PNG floor). Owned by `slide-image-creator`. Produces `working/deliverables/infographic.png`. Full contract: [`sops/slide-image-creator-sops.md`](sops/slide-image-creator-sops.md) and the `P8.3-INFOGRAPHIC` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
39. **`P9-SPEECH`** (order 8.5, script: `scripts/speech_build_harness.py`, fanout by slide, max None units) -- presenters-speech-writer writes the word-for-word Presenter's Speech at 130 wpm (length-gated).
40. **`P8.4-FISH-TAG`** (order 8.52, script: `scripts/speech_fish_tag.py`) -- fish-audio-expression-specialist expression-tags the speech for Fish Audio synthesis.
41. **`P9-SPEECH-WEBINAR-INTRO`** (order 8.54, script: `scripts/synthesize_full_speech.py`) -- audio-demonstration-specialist renders the webinarized speech audio (welcome + Q&A + crescendo close framing).
42. **`P9.1-SPEECH-PDF`** (order 8.55, script: `scripts/speech_pdf_chain.py`) -- presenters-speech-writer renders the teleprompter-print Presenter's Speech PDF.
43. **`P-SPEECH-QC`** (order 8.6) -- CONDITIONAL, defers when no speech QC report exists -- qc-specialist-speech-presentations independently reviews the speech (average >= 8.5).
44. **`P-QC-AGGREGATE`** (order 8.65, script: `scripts/qc_aggregate.py`) -- qc-specialist-presentations combines the six domain QC reports (Copy/Typography/Prompt/Image/Priority-Shift/Speech) into `working/qc/final_qc_report.json`, verifying independent-reviewer + anti-bypass provenance first.
45. **`P9.5-NOTES-SYNC`** (order 8.7) -- pptx-assembly-specialist syncs the notes pane AFTER the speech is finalized.
46. **`P-U-SALES-BUILD`** (order 8.75, script: `scripts/sales_checkout_builder.py`) -- CONDITIONAL, upsell branch -- DEFERS unless the client elects it (`intake/upsell-questions.json` `want_sales_checkout`, default YES; a decline is a logged client waiver in the client's own words, never inferred from silence) -- media-librarian-ghl-updater builds the sales page AND the checkout page in one invocation (copy -> kie GPT Image 2.6 Sunburst design -> HTML -> `06-ghl-install-pages/tools/ghl_rest_canvas.py` GHL funnel push-plan). Template: LOOP2C-VSL-SALES-CHECKOUT-WEBSITE.md.
47. **`P-U-CHECKOUT-BUILD`** (order 8.76, script: `scripts/sales_checkout_builder.py`) -- CONDITIONAL, upsell branch, same flag/waiver as `P-U-SALES-BUILD` -- re-invokes the same script with `--skip-design` (no fresh kie.ai spend) purely to give the checkout page its own tracked gate/AF code and step-count entry; `P-U-SALES-BUILD`'s single invocation already wrote `checkout.html`.
48. **`P-U-FORM-CHECKOUT`** (order 8.77, script: `scripts/checkout_form_builder.py`) -- CONDITIONAL, upsell branch, same flag/waiver as `P-U-CHECKOUT-BUILD` -- INTERIM PLACEHOLDER: re-verifies the same `build_receipt.json` P-U-SALES-BUILD produced; no dedicated payment/lead-capture form-wiring implementation exists yet (see `SALES-CHECKOUT-BUILDER-SOP.md` SS4 "THE CHECKOUT FORM" for the proposed follow-up).
49. **`P-U-COLLATERAL`** (order 8.8, CONDITIONAL -- defers unless `intake.want_sales_checkout == "yes" or intake.want_vsl_page == "yes"`) -- Upsell Collateral Backup (delivery/<SLUG>-FINAL/upsell/*). Owned by `delivery-concierge`. Produces `delivery/{deck_slug}-FINAL/upsell/*`. Full contract: the `P-U-COLLATERAL` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
50. **`P9.2-GHL-UPLOAD`** (order 8.9, script: `scripts/ghl_media_push.py`) -- media-librarian-ghl-updater uploads passed assets to the client's GHL media library.
51. **`P9.6-WEBINAR-VIDEO`** (order 8.92, script: `scripts/build_webinar_video.py`) -- media-librarian-ghl-updater builds the Ken Burns + xfade webinar video slideshow and pushes it to GHL's v3 500MB video tier.
52. **`P-U-VSL-BUILD`** (order 8.93, script: `scripts/vsl_builder.py`) -- CONDITIONAL, upsell branch -- DEFERS unless the client elects it (`want_vsl_page`, default NO, opt-in only; a decline is a logged client waiver) -- media-librarian-ghl-updater builds the video-sales-letter page (kie design -> HTML -> GHL funnel push). MUST run after `P9.6-WEBINAR-VIDEO` (order 8.92) -- `verify_video_dependency()` fails closed (`AF-VSL-NO-VIDEO`) if `{deck_slug}-WEBINAR.mp4` does not exist yet. Template: LOOP2C-VSL-SALES-CHECKOUT-WEBSITE.md.
53. **`P7-TELEPROMPTER`** (order 8.95, script: `scripts/build_teleprompter.py`) -- presenters-speech-writer builds the standalone scrolling teleprompter HTML app.
54. **`P9-DELIVER`** (order 9, script: `scripts/synthesize_full_speech.py`) -- delivery-concierge runs the postflight completeness gate and delivers to every destination (deliverables Trevor opens go to Downloads, clearly labeled).
55. **`P-U-QC`** (order 9.05, CONDITIONAL -- defers unless `intake.want_sales_checkout == "yes" or intake.want_vsl_page == "yes"`) -- Upsell QC + Playwright Verify (brand, logo, mirror, band, copy). Owned by `qc-specialist-presentations`. Produces `qc/upsell-scorecard.json`. Full contract: the `P-U-QC` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
56. **`P-BUNDLE-GATE`** (order 9.95, script: `scripts/bundle_gate.py`) -- Bundle-Completeness Gate (terminal; run_postflight_gate body via bundle_gate.py — exit 5 naming any missing/under-threshold deliverable). Owned by `pptx-assembly-specialist`. Produces `working/checkpoints/bundle_gate.json`. Gates: AF-BUNDLE-COMPLETE. Full contract: [`sops/pptx-assembly-specialist-sops.md`](sops/pptx-assembly-specialist-sops.md) and the `P-BUNDLE-GATE` row in [`PIPELINE-MANIFEST.json`](../../../../universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json).
<!-- END LEGACY-PRESERVED -->
