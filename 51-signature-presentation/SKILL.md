---
name: signature-presentation
description: Builds a Trevor Otts Signature Presentation — the 4-phase, minimum-100-slide signature-talk methodology (Avatar → Signature Story → Transformational Teaching → Purpose Pitch) — as a governed deck TYPE that runs THROUGH the existing Presentations department engine. Gates the sacred method with three fail-closed provers: the 8-Questions intake (asked one at a time, recorded as one atomic block) gate, the sacred-structure ledger (phase ranges, ≥100 floor with client-exact override, ≤2 case studies, 3–7 teaching steps, suggested-image-per-slide, central-hook + section-hooks, N.E.E.I.T./4-Quadrant), and Phase-3 no-pitch hygiene. Ships four client-facing teaching frames — The Rulebook, The Vault, The Quest, The Original. Never forks the render path; the department's canonical entry gate (presentation-canonical-entry.sh) runs the fail-closed gates and dispatches the presentation_job engine, which does all rendering, assembly, delivery, and Kanban.
version: v2.1.21
---

# Signature Presentation (Skill 51)

The methodology layer for the Trevor Otts **"How To Create A Signature Presentation"** — a
4-phase, minimum-100-slide signature talk — added to the Presentations department as a new
governed **deck type** (`deck_type: signature_presentation`). This skill owns the *IP and the
gates*; the department engine owns *execution*. It never builds a deck itself and never forks
`build_deck.py`. `433_Deck_Data.json` — the 4x3x3 offer-book deck-data artifact — is produced by
Skill 53 (Book Writer) and consumed here as the offer-deck data source.

> The method captured in `MASTERDOC.md` is **SACRED** — never floored, reordered, or
> reinterpreted. Every rule below is machine-enforced by a fail-closed prover, never advisory.
## 999 host profile (this tree)
This copy ships inside `trevorotts1/999-setup` at
`.claude/skills/signature-presentation/`. The tree is vendored byte-for-byte from the
onboarding Presentations department (`VENDORED.md` records the source commit, 564 files
and the tree digest). Three things are 999-only and are not vendored copies: this
`SKILL.md` front door, `host/999_paths.py`, and `bin/presentation-999`.
**One entry:** `bin/presentation-999`.
python3 .claude/skills/signature-presentation/bin/presentation-999 --plan
python3 .claude/skills/signature-presentation/bin/presentation-999 --deps
python3 .claude/skills/signature-presentation/bin/presentation-999 \
--interview --run-dir <RUN_DIR> --next
--interview --run-dir <RUN_DIR> --answer <ID> "<text>"
--interview --run-dir <RUN_DIR> --complete
--build --run-dir <RUN_DIR> --slides <slides.json> --out <out.pptx>
--start --run-dir <RUN_DIR>       (the new builder, in the background)
--status --run-dir <RUN_DIR>      (progress, open questions, newest error)
--decide --run-dir <RUN_DIR> --id <ID> --unit <UNIT> --choice <LETTER>
- **Read `host/FRONT-DOOR.md` before you start or show a run.** Show progress, every open
question and every error to the person: use the host's own question box
(`AskUserQuestion`), or print the choices. Never write slides, prompts or the speech with
helper agents. When nobody is typing, the builder sends a notice on this computer.
- **Department root** is this vendored tree. `host/999_paths.py` creates a workspace shim
under the user's chosen project folder so the vendored `bin/presentation` exit-61
materialization check is satisfied without `~/.openclaw`.
- **Run folders** live under the user's chosen project folder
(`--project-dir`, default the current directory): `<project>/presentation-runs/<stamp>`
unless `--run-dir` is stated.
- **Notify transport** is the file queue: the wrapper always exports
`PRESENTATION_NOTIFY_CMD` to this tree's `bin/presentation-outbox-queue`, and rows land
in `<RUN_DIR>/working/outbox.jsonl`. This Claude Code session reads that file and shows
the rows to the user. The OpenClaw gateway is never required.
- **Command Center board mirror** is OFF unless the caller has configured
`COMMAND_CENTER_URL` or `MISSION_CONTROL_URL`; the wrapper never invents a board address.
- **Image key** is read by name (`KIE_API_KEY`, `KIE_AI_API_KEY`, `KIE_APIKEY`) from the
user's own `API docs.md` (searched in the project folder, `<project>/docs`,
`~/Downloads`, then `~`; or pass `--api-docs`). The value goes only into the child
environment and is never printed; `--plan` reports name, presence and length.
- **Delivery** is the run folder (`<RUN_DIR>/delivery/`) plus the user's `Downloads`
folder; `--plan` prints both.
- **The interview runs in this Claude Code chat through the same driver**
(`scripts/deck-intake-driver.py`). Pass `--owner-msg-id <the session's own user message
id>` once; it is recorded as the run's requester identity and owner message id.
- **Dependency gate:** `--deps` names exactly the missing tools, using
`scripts/presentation-deps.json` as the one canon; it exits 1 when a required tool is
missing.
- **Teleprompter:** no waiver is recorded. When the operator Cloudflare credential pair is
absent, `build_deck.publish_teleprompter` records `warned_no_credentials` (WARN, not a
stop) and the teleprompter is delivered as a local file with no web link; do not claim a
public URL was made.
Everything below documents the vendored Skill 51 methodology and engine; it is unchanged.

## What this skill produces / owns

- `MASTERDOC.md` — the anonymized canonical methodology (Prime Directives, the 8 Questions,
  the four phases, N.E.E.I.T., the 4-Quadrant method, the hook doctrine).
- `intake/sp-8-questions.json` — the 8-Questions + frame-selection spec. The owner CONVERSATION is
  choice-first (a QUICK vs IN-DEPTH interview) and asks **one question at a time**, never a wall of
  questions (dumping the batch is **AF-INTAKE-BATCH**); the answers are then recorded as ONE atomic
  machine block that the intake prover validates before slide authoring unlocks.
- `frame-templates/the-rulebook.md`, `the-vault.md`, `the-quest.md`, `the-original.md` — the four
  client-facing teaching frames, each mapped to the 4 phases and slide ranges.
- `structure/sp_structure.json` — the sacred-structure ledger CONTRACT the structure prover loads.
- `scripts/prove_sp_intake.py`, `prove_sp_structure.py`, `prove_sp_no_pitch.py` — the three
  fail-closed provers (installed into the department's `scripts/` at wire time).
- `scripts/intake_trace_check.py` — the AF-INTAKE-BATCH conversation-trace scanner: a
  **fail-closed, GATING** deterministic scan over the intake transcript
  (`<RUN_DIR>/working/interview/intake_transcript.json`, written mechanically by the driver's
  turn-gate). It is wired into the department engine as the required preflight
  `P-SP-INTAKE-TRACE` (`build_deck._chk_sp_intake_trace`, phase order 0.16) and DEFERS for
  every non-signature deck. A batched or choice-less intake CONVERSATION now blocks the build,
  and an ABSENT transcript is a fail — otherwise the cheapest way past a conversation gate is
  to record no conversation. The QC Specialist / Healer still run it out-of-band as a
  post-hoc scan (SOP 9.1 / SOP 9.13); that duty is unchanged.
  > FIX-3 (2026-08-06 Gauntlet Loop): the transcript is now a **SIGNED DRIVER ENVELOPE** —
  > `deck-intake-driver.py --signature`'s turn-gate writes `working/interview/
  > intake_transcript.json` as `{"format":"sp-intake-transcript-v1","qid_sequence":[...],
  > "turns":[{...,"qid":...}],"driver_signature":...}`. A hand-written bare-list transcript
  > (the shape ERROR 3 of the E2E audit fabricated) FAILS the scanner as
  > `NO-DRIVER-ENVELOPE` / `NO-DRIVER-SIGNATURE`, and the canonical door GATE 0b requires
  > the transcript with **NO owner override** — a hand-written `intake_ledger.json` with no
  > driver-produced transcript can no longer satisfy the front door.
  > Corrected in A10 / T0-12: this scanner was previously documented as advisory and
  > non-gating on the same page that declares every rule machine-enforced and never advisory.
  > The rule that defines this skill's value — choice-first, one question per turn — was the
  > one rule nothing enforced, so a batched eight-question interaction that afterwards
  > produced a structurally valid intake RECORD passed every preflight and reached a signed
  > certificate. The run supplied its own record as the only evidence of how the intake had
  > been conducted.

## The methodology in one screen

**Gather the 8 Questions choice-first, ONE at a time — before writing anything** (Prime Directives
6–7, under Trevor's ruling that one-question-at-a-time wins). Open by offering the owner a QUICK vs
IN-DEPTH interview, then ask exactly **one question at a time** and wait for each answer — never a
wall of questions (dumping the batch, or opening with no quick-vs-in-depth choice, is
**AF-INTAKE-BATCH**, an intake-conversation autofail enforced by the required preflight `P-SP-INTAKE-TRACE` (`build_deck._chk_sp_intake_trace`, phase order 0.16), which is fail-closed and blocks the build — an absent transcript is a fail. The QC/Healer scan runs the same scanner out of band as an additional post-hoc pass. The answers are then assembled into ONE atomic machine RECORD
(`working/copy/sp_intake.json`) — that assembled block is what the intake prover validates. Once
every answer is locked, write all slides at one time (Directive 8). The eight, verbatim ids `q1..q8`:

1. Title of the Signature Presentation
2. Do you want alternate titles proposed first?
3. Specific pain points for the avatar section?
4. Key elements of your story to weave into the personal-story section?
5. What to teach in the transformational-teaching section ("7 Secrets to ___", "The ___ Blueprint to ___")?
6. Do you want alternate teaching-section titles proposed?
7. What product(s) will you offer at the end?
8. Anything else to consider before writing?

A **frame-selection question** is asked as its own turn in the same one-at-a-time flow (additive to
the 8, never replacing one): The Rulebook / The Vault / The Quest / The Original.

### The four phases (labeled with name + purpose before each phase's slides — Directive 10)

| # | Phase | Slide range (per-phase floor) | Method |
|---|---|---|---|
| 1 | **Avatar Section** — "Mastering the Audience Avatar" | 1–11 (≥11) | N.E.E.I.T. + 4 Quadrants. First you tell THEIR story, then you tell yours. |
| 2 | **Signature Story** — "Crafting Your Personal Story" | 12–24 (≥13) | Relatability, vulnerability, pain→purpose, legacy. End on a gripping "why". |
| 3 | **Transformational Teaching** | 25–60 (≥36) | 3–7 steps. **FORBIDDEN to pitch.** The final step bridges to the offer (transition, not pitch). |
| 4 | **Purpose Pitch** | 61–100 (≥40) | N.E.E.I.T. + 4 Quadrants. Purpose pitch, not profit pitch. |

Phase bands are **contiguous floors** starting at slide 1: when a phase expands past its band to
hit the ≥100 floor (Directive 11), later phases shift by the same amount, still in order.

### The hard rules (all fail-closed — see `structure/sp_structure.json`)

- **≥100 slides** by default (Prime Directives 3 + 11). **Client-exact override:** if the client
  states an EXACT slide count, the client's number wins — the floor is skipped ONLY when the
  override is logged (`client_overrode_slide_floor: true`) and noted on the process certificate.
  (Client-exact count is the fleet-wide absolute law; the ≥100 floor is the DEFAULT, not a cap.)
- **≤2 case studies** per deck (Directive 12); floor of 1 from the department's proof battery → band 1–2.
- **Suggested image on every slide** (Directive 4) — the authoring seed the Prompt Author expands
to the full rich image prompt, sized to the pinned model's prompt budget (rule 12 of `07-kie-setup/references/kie-common-rules.md`, read with `kie_live_adapter.py prompt-budget --check`; 16,000 to 18,000 characters for the current pin while the renderer's own 9,000 to 18,000 gate stands, which is the range the frame templates quote); it never replaces that budget. Each frame template
  to the full rich image prompt, sized to the pinned model's prompt budget (rule 12 of `07-kie-setup/references/kie-common-rules.md`, read with `kie_live_adapter.py prompt-budget --check`; for the current pin the hard floor is 16,000 characters, the target is 19,000 to 20,000, and the ceiling is 20,000; the renderer enforces this same band, and any older 9,000 to 18,000 figure quoted elsewhere is retired); it never replaces that budget. Each frame template
  carries a **"Visual identity & suggested-image seed craft"** section (v1.0.4): the six seed
  anchors (archetype + subject/emotion + setting + light + STYLE-BLOCK palette + copy zone) plus
  the frame's controlling visual motif and series discipline — author seeds to that contract.
- **One central hook repeated like a chorus + four section hooks** that ladder up to it (distinct lines).
- **N.E.E.I.T. + 4-Quadrant markers** present in Phases 1, 2, 4.
- **Phase 3 never pitches** — no price, offer name, enroll/scarcity/guarantee language in slides 25–60.

## The four teaching frames

Each frame runs the identical 4-phase skeleton; only the teaching devices, refrains, and close change.

| Frame | Phase-3 signature | Phase-4 close |
|---|---|---|
| **The Rulebook** | Numbered non-negotiable Rules (3–7), each = teaching + affirmation + 3-step action plan; recap of all Rules; a teased bonus Rule | Purpose-vs-profit framing; roll-call ending "…AND YOU!" + the offer URL |
| **The Vault** | Numbered Secrets unlocked one at a time, each = a famous quote + a numbered affirmation; one running metaphor motif deck-wide; a personal-manifesto triad | A blessing close ("My Prayer for YOU") |
| **The Quest** | A named Blueprint organized as Quests (steps + named affirmations); the richest hashtag-driven narrative; riddle / definition-pair / literary-passage devices | A poetic manifesto with a fill-in-the-blank affirmation close (**Directive 13 singles out this ending**) |
| **The Original** | The client's own methodology chunked into 3–7 steps, devices designed fresh | A manifesto-grade emotional close designed fresh |

## How it runs — THROUGH the engine, never a second build path

This skill is a **methodology + gate** layer. It authors `slides.json` and the machine ledgers,
then hands off to the department's ONE sanctioned build command — it does **not** render, assemble,
or deliver anything itself:

```
bash 23-ai-workforce-blueprint/scripts/presentation-canonical-entry.sh \
    --run-dir <RUN_DIR> --slides slides.json --out <OUT>.pptx
# resume an interrupted engine job instead of starting fresh (no --slides needed):
bash 23-ai-workforce-blueprint/scripts/presentation-canonical-entry.sh \
    --run-dir <RUN_DIR> --resume
```

That entry is the department's **engine entry** — the single-sourced
`presentation-canonical-entry.sh` (canonical source:
`23-ai-workforce-blueprint/templates/role-library/presentations/scripts/`; the
`23-ai-workforce-blueprint/scripts/` copy install.sh deploys is a byte-identical generated
mirror — never edit the mirror). It runs the six fail-closed gates (GATE 0 intake ledger,
GATE 0b signed intake transcript, GATE 1 deps, GATE 1b GHL module co-location, GATE 2
bypass-scan, GATE 3 version/hash pin), then resolves `working/interview/intake_ledger.json`
through `presentation_job/resolve_intake.py` and starts the department's runner through the
box switch **`runner/engine_switch.py` `start_new_runner`** (default `new`; it runs
`python -m runner.runner --run-dir <RUN_DIR>` — the only slide maker the department installs;
on the 999 host the front door is `bin/presentation-999 --start --run-dir <RUN_DIR>` and
`--status --run-dir <RUN_DIR>`). A run the installed engine refuses is a **blocking failure
(exit 9, `ENGINE DISPATCH FAILED`) — never a silent downgrade**;
`run_signature_deck.py` runs ONLY as a loudly announced fallback when the engine component is
genuinely absent from the box, and that fallback is recorded in
`working/checkpoints/.fallback-legacy-runner-used`. Rendering (kie.ai through the department's image pin in `presentation_job/model_catalog.json`, today GPT Image 2.6 Sunburst, bumped only by an operator catalog change; every
word baked into the image; zero native on-slide text) is done by the engine's render phases
through `build_deck.py`. Writing and running your own per-deck driver — `python3 working/*.py`
— is the **ungoverned path and is FORBIDDEN** (`AF-CANONICAL-RENDER-BYPASS` /
`AF-LOCAL-CANVAS`). All rendering, PPTX assembly, speech/guide/audio, delivery, and the
Command Center Kanban card belong to the engine; this skill only adds the sacred-method gates
on top.
**What the engine gives us for free (no new code):** the rich-prompt gate (9,000 to 18,000 characters in the renderer today; the authoring target is the rule 12 prompt budget),

**What the engine gives us for free (no new code):** the rich-prompt gate (owner rule 12: 80 to 100 percent of the pinned model's maximum, which is 16,000 to 20,000 characters for the current pin),
phase-skip impossibility (the runner's unit ledger: a piece counts done only when its last ledger line says done and its file is on disk — `runner/run_folder.py` `update`), the delivery-blocking process certificate
(`prove-deck.py`), and the full existing auto-fail battery (hook, one-big-idea, density, typography,
logo, canonical-render, image-QC). The three SP provers add ONLY the sacred-method rules and install
as manifest phases + thin `_chk_sp_*` preflight wrappers that DEFER unless
`deck_type == "signature_presentation"`.

## Integration surface

- `PIPELINE-MANIFEST.json` — three SP phases + `AF-SP-*` autofail rows + a manifest_version bump.
- `build_deck.py` — three ≤6-line thin `_chk_sp_*` wrappers appended to `PREFLIGHT_REQUIRED`,
  each deferring when the deck type is not signature_presentation.
- `phase_verifiers.py`, `prove-deck.py` (declared steps), `test_preflight.py` (golden + adversarial),
  `SOP-SLIDE-00-MASTER-QC-AUTOFAIL-RULESET.md` rows — the full SOP-SLIDE-06 lockstep, so
  `sync_check.py` stays green.
- Command Center — one keyword (`signature presentation`) + one `sops` row; no schema change, no new
  lane, no new persona table.

## Voice governance (Skill 6 U98, D1 binding ruling)

The deck's **written voice** (word choice, cadence, register) is GOVERNED by the blended persona
directive — never advisory, no exemptions, per the D1 ruling. `scripts/blend_voice_governance.py`
resolves one governing blend bundle PER PHASE (all four: Avatar Section, Signature Story,
Transformational Teaching, Purpose Pitch) through the shared U1 seam
(`shared-utils/persona_for_job.py`, `blend=True`) before slide authoring. This is **additive
governance**, never a structural change: `MASTERDOC.md`, the four `frame-templates/*.md`, and
`structure/sp_structure.json` remain SACRED and byte-identical (pinned in
`scripts/sacred-structure-hashes.json`, re-hashed and diffed by
`blend_voice_governance.py --hash-structure` / `--prove`) — the N.E.E.I.T./4-Quadrant methodology,
the phase bands, and the per-quadrant "Tone:" craft notes baked into MASTERDOC.md are untouched;
only WHO governs the actual written voice changes. Flag-guarded: `SKILL51_BLEND_GOVERNS=0` reverts
to intake-tone-only governance (director-of-presentations-sops.md's pre-existing rule — nothing to
re-implement, it was never removed).

## Host hooks (PRES-051): one silent start hook, never a gate

The skill ships a **supported plugin hook package** — `.claude-plugin/plugin.json` plus
`hooks/hooks.json` and bounded handlers in `scripts/hooks/` (`sp-hook.sh` dispatcher,
`sp_session_start.py`, `sp_pre_tool_use.py`, `sp_post_tool_use.py`, `sp_stop.py`,
`sp_hook_common.py`, `sp_doctor.py`). One skill folder per host carries the plugin file
(`signature-presentation`). Contract, one line each:

- **Registration** — `hooks.json` registers **only SessionStart**, with an install-relative
  `"${CLAUDE_PLUGIN_ROOT}"` path. The PreToolUse, PostToolUse and Stop handlers stay in
  `scripts/hooks/` for explicit or manual use; `hooks.json` does not register them.
  `sp_doctor.py --install/--uninstall` records owned registrations plus a settings backup,
  never touches a user's global settings or hooksPath, preserves unrelated hooks, and removes
  only owned entries (deduplicated, idempotent).
- **SessionStart** — silent when no run is bound: it prints nothing, adds nothing to the
  model's context, writes one line to its own log
  (`scripts/hooks/__pycache__/sp-session-start.jsonl`), and exits 0. When a run is bound it is
  bounded local-only readiness: reads stdin JSON, validates the schema, resolves the selected
  session's explicit runtime context (`PRESENTATION_COMPANY_ID` + `PRESENTATION_ID` +
  `PRESENTATION_RUN_DIR`, or a `.presentation-session.json` with schema
  `sp-session-context-v1` in the cwd). Never installs dependencies, starts paid work, restarts a
  gateway, or merges code because Claude started. Reattachment validates lease + pinned manifest
  revision before claiming any worker.
- **PreToolUse / PostToolUse / Stop (not registered by default)** — the handlers remain in
  `scripts/hooks/` for explicit use. PreToolUse: for the relevant supported entry tools only
  (Bash containing the canonical door `presentation-canonical-entry.sh`; the handler's
  declared prefix list in `scripts/hooks/sp_pre_tool_use.py` is the source of truth),
  delegates to the engine validator and surfaces state;
  never blocks, unknown/malformed relevant requests are never certified, unrelated tools pass.
  PostToolUse: records observed tool_use_id/status digests locally; a successful shell exit is
  never a fabricated uploaded/complete receipt. Stop: bounded corrective feedback with the
  `stop_hook_active` guard plus a persisted reentry budget (3) and a state-hash reentry guard;
  never an endless loop, never ignores cancellation, never retries a missing credential; if the
  supervisor is not configured to outlive the host, the hook says suspended. A plain session
  runs none of these because `hooks.json` does not register them.
- **Enforcement** — prerequisite, lease, persona, artifact/QC and completion gates stay in
  the runner's own transactions (`runner/runner.py`, `runner/run_folder.py` `tick` / `update`).
  Hooks delegate read-only (the handler's own read-only allow-list is the only engine
  invocation allowed) and surface state; direct CLI or disabled hooks cannot waive a gate.
  Async hook output never approves a transition.
- **Doctor** — `python3 scripts/hooks/sp_doctor.py --skill-dir <skill> --handshake` classifies
  files-present, registered, event-observed and engine-gate-tested separately on each actual
  host; `--check-registration --settings <path>` proves owned registrations (SessionStart
  only); tests live in `scripts/tests/test_pres051_hooks.py` (27 hermetic checks).

## Install / Wire / Verify

This skill does **not** ship its own `install.sh` or `wire.sh` — it installs via the main installer
and wires via the department lockstep. The three legs:

- **Install** — the main `install.sh` function `install_skill_51_signature_presentation()` copies
  this skill into the box (`$SKILLS_DIR/51-signature-presentation`) and marks the provers executable.
  Skill 23 (the Presentations engine) is the prerequisite and installs alongside it.
- **Wire** — the **SOP-SLIDE-06 lockstep** (`universal-sops/presentation-slide-craft/SOP-SLIDE-06-EXTENSION-AND-SYNC.md`).
  It installs the three SP manifest phases (`P-SP-INTAKE` / `P-SP-STRUCTURE` / `P-SP-P3-HYGIENE`),
  the `AF-SP-*` autofail rows, and the ≤6-line `_chk_sp_*` preflight wrappers into the department
  engine (`build_deck.py`, `phase_verifiers.py`, `prove-deck.py`, `PIPELINE-MANIFEST.json`,
  `test_preflight.py`, the MASTER QC ruleset). The wiring is already in the engine; `sync_check.py`
  stays green. There is **no** separate `wire.sh` — re-running the lockstep is how the wiring is
  changed, per SOP-SLIDE-06.
- **Verify** — `51-signature-presentation/verify.sh` (idempotent, read-only): runs the five
  fail-closed provers in `--self-test` mode — including the AF-INTAKE-BATCH scanner
  (`scripts/intake_trace_check.py --self-test`), added in A10 / T0-12 — plus the engine
  wire-presence assertion (all five `_chk_sp_*` wrappers defined AND registered in
  `PREFLIGHT_REQUIRED`) and the `register-library-additions.py --check` sanity (both SP roles
  registered in `role-library/_index.json`). Exits nonzero on any failure, so it can gate a
  merge / CI / a post-install check. Run it with `bash 51-signature-presentation/verify.sh`.
  The intake-conversation guard (`tests/unit/presentation-intake-conversation.test.sh`) is
  self-tested separately in CI. The scanner remains a QC Specialist / Healer duty out-of-band
  (SOP 9.1 / SOP 9.13) **in addition to** being a build gate, not instead of it.

## Prerequisites

- Skill 07 (Kie.ai setup) — the render provider for the canonical pipeline.
- Skill 74 (KIE live adapter) — read-only price, prompt-budget and latest-family tooling, run from the Skill 74 folder and never copied into a run directory (the render guard blocks it).
- Skill 23 (AI Workforce Blueprint) — materializes the Presentations department on the box.
- The Presentations department (role library) present and SOP-locked.

## Client-provider rule (binding)

On a client box the skill uses the **client's own configured providers and keys** — never the
operator's, never Anthropic model ids. Role files and SOPs name client-provider tiers only (e.g. the
department already pins client-side QC to `qwen3-vl:235b-cloud` primary with a DeepSeek fallback on
the client's own keys). This SKILL is provider-neutral by construction.

<!-- BEGIN LEGACY-PRESERVED: older frontmatter lines kept verbatim (no-shrink rule); not frontmatter -->
description: Builds a Trevor Otts Signature Presentation — the 4-phase, minimum-100-slide signature-talk methodology (Avatar → Signature Story → Transformational Teaching → Purpose Pitch) — as a governed deck TYPE that runs THROUGH the existing Presentations department engine. Gates the sacred method with three fail-closed provers: the 8-Questions-in-one-block intake gate, the sacred-structure ledger (phase ranges, ≥100 floor with client-exact override, ≤2 case studies, 3–7 teaching steps, suggested-image-per-slide, central-hook + section-hooks, N.E.E.I.T./4-Quadrant), and Phase-3 no-pitch hygiene. Ships four client-facing teaching frames — The Rulebook, The Vault, The Quest, The Original. Never forks the render path; the department's canonical entry gate (presentation-canonical-entry.sh) runs the fail-closed gates and dispatches the presentation_job engine, which does all rendering, assembly, delivery, and Kanban. In the trevorotts1/999-setup repository this tree is the vendored 999 host profile: `bin/presentation-999` is the front door and no OpenClaw installation is required.
version: v2.1.9
<!-- END LEGACY-PRESERVED -->
