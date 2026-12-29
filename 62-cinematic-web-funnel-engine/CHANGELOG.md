# Changelog — Cinematic and Web Funnel Engine (Skill 62)
## v2.1.16 - 2026-12-29 - Gemini Omni is no longer used: HappyWan Video, 480P by default, 720P at most

- `providers/model-registry.json`: `kie-gemini-omni-video` replaced by `kie-happywan-video` (`happywan/video`, wire schema `happywan`). Sizes 480p (preferred) and 720p only, priced $0.05/s and $0.10/s from Skill 74's listed rates; duration 2-45 s; first and last frame fields. `model_aliases` maps `kie-gemini-omni-video` and `gemini-omni-video` to it, so a saved scene plan keeps working.
- `providers/kie.py` `_happywan_input`: the HappyWan createTask body (capital size, whole-second duration, `audio`, `first_frame_url` / `last_frame_url`); an unlisted size, out-of-range length or unknown aspect ratio refuses before any HTTP call. `providers/base.py` `price_for`: a size outside the model's offered sizes gets no price, so 1080p (a size KIE sells and this skill does not use) still fails the paid gate.
- `scripts/generate_videos.py`: draft and final clips use the model entry's `preferred_resolution` (480p); a scene plan naming the old id is billed and recorded as `kie-happywan-video`. Final video is now priced and passes the gate.
- Tests: draft and final both priced and sent as `happywan/video` 480P; an unlisted size refused; old alias resolves; body fields all in Skill 74's HappyWan schema.

## v2.1.15 - 2026-12-28 - Use listed Skill 74 rates and availability

- Unlisted rows are deprecated. Missing lists cannot verify a local price. Read exact per-image and per-second rates; token-billed images remain unverified for paid calls.
- Per-second rates copied from Skill 74's list are marked verified (`price.verified=true`, `source="Skill 74 model list"`) so a listed per-second model prices and passes the strict gate; an unpriced resolution still refuses.

## v2.1.14 - 2026-12-28 - Skill 74's one list replaces the local copies

- `providers/_kie_legacy.py` DELETED: Skill 62 has no local Kie client or fallback. `providers/kie.py` now refuses any media call when Skill 74 is absent (`path=missing`); every call goes through Skill 74 (`path=skill74`).
- `providers/base.py` `ModelRegistry`: Skill 74's `references/kie-model-registry.json` is read as the PRIMARY source of model presence, availability and prices (a row missing or marked retired/unconfirmed_absent becomes deprecated; per-resolution prices and per-picture/clip prices are parsed from the Skill 74 pricing text). `providers/model-registry.json` keeps only Skill 62's policy (tiers, model ids, wire schema) and the fallback pins used when Skill 74 is absent (`ModelRegistry.source` = `skill74` or `local-pins`). Defaults, tiers, pins and commands unchanged.
- Tests: `tests/unit/test_skill74_registry_source.py` proves a Skill 74 list change reaches Skill 62's price and state, and an absent Skill 74 falls back to the pins. `tests/unit/test_providers_kie.py` asserts the no-fallback refusal.

## v2.1.13 - 2026-12-28 - Model and price source moves to Skill 74's one list

- `providers/adapter_bridge.py`: stdlib bridge to the sibling Skill 74 (`kie_live_adapter.py`, `references/kie-model-registry.json`), same shape as skills 66/67/68. Absent or broken -> None, local pins stay.
- `providers/base.py` `ModelRegistry`: overlays each model's Skill 74 row (availability, credits, pricing text) and its per-resolution prices from the one list; a row Skill 74 marks retired becomes deprecated and is refused. Local registry values remain the fallback wherever Skill 74 has no parseable figure; pins, tiers and defaults unchanged.
- Tests: `tests/unit/test_skill74_registry_source.py` (offline fake Skill 74 answer: price and retired row read, absent Skill 74 keeps pins).

## v2.1.7 - 2026-11-09

- `providers/model-registry.json`: corrected the `legacy_note` on both `kie-gpt-image-2-*` entries. It claimed the GPT-Image 2.6 route does not support aspect ratios 3:1, 1:3 and 9:21; per the vendor enum 2.6 supports those ratios natively, so the legacy entry is no longer required solely for them. Note text only: no model rows, aspect-ratio lists, tiers or prices changed.

## v2.1.6 - 2026-11-09 - G3 lockstep roll for the batch fold (no behaviour change)

- Version bumped so the folded content carries the version G3 requires above main. No functional change.

## v2.1.4 - 2026-10-06

Final QC minor gaps on the prompt builder.

- The 95 to 100 percent target now holds for ANY direction shape. Very short direction (four words per field) landed at 91.6 to 92.7 percent at the 20000 maximum; three more scene-applied still topics (negative space, lighting ratio, accent discipline) and three clip topics (easing and frame rhythm, foreground elements for parallax, ending hold) top it up. Measured for four-word fields: stills 0.951 to 1.0 and clips 0.951 to 1.0 of the maximum across 20000, 12000, 8000, 5000, 2500 and 1000.
- Planner defaults respect the world: the `time_of_day` defaults no longer say sunrise, sunset, daylight, morning or afternoon (they describe a relative moment of the project's day), and the "architecture or landscape" wording is now "structure and surroundings". Test: planner direction and the expanded prompts for an indoor world contain none of sunrise, sunset, architecture, landscape, daylight, dawn, dusk, midday, morning, afternoon, sky or horizon, for all 13 section types and a custom section.
- The band test is parametrized over the maxima 20000, 12000, 8000, 5000, 2500 and 1000, for stills, clips and connectors, and for five input shapes (no scene, no direction, concise operator direction, four-word direction, full planner direction), each across the 13 section types. Cross-scene sentence overlap stays under 50 percent (stills 0.35, clips 0.40 worst pair).
## v2.1.3 - 2026-10-06

Delta QC round 3 on the prompt builder.

- Stills reach the 95 to 100 percent target, not just the 80 percent floor. Eight new genuine still topics (depth planes and parallax readiness, micro-detail under the grade, tonal range and exposure latitude, silhouette, figure and ground separation, camera height and perspective, supporting story detail, synthetic artefacts) and three clip topics (shutter and motion rendering, hand-off between depth planes, motion artefacts, ready for web encoding) are applied to each scene's own fields. Measured at the 20000 maximum: stills 19009 or more and clips 19003 or more for the full planner direction, for a scene with no direction, for concise 60 to 90 character operator direction, and for a project-level still with no scene. Tests assert at least 95 percent and at most 100 percent for all three shapes, 13 section types, stills and clips.
- `generate_images.py`: the concept board and the final anchor now pass the first scene of the scene plan into `image_sections` (new `_anchor_scene`), so the project-level stills are built around the hero scene's own direction instead of generic text.
- World-neutral wording: sky, horizon, vegetation, weather, foliage and clouds are gone from the shared topics and the planner direction (main horizontal lines, natural materials and any visible daylight, small conditions such as sheen, condensation, dust or haze). A reverse test (an indoor bakery world) now guards against outdoor wording, next to the existing outdoor-world test against indoor props.
- Medium wording: "stock imagery" is now "stock photography" for stills and "stock footage" for clips (`{stock}`), and the clip test also rejects "imagery".
- Setting phrase: the long setting text appears at most twice per paragraph (the subject at most three times); other mentions use "that place" or "the place". Test: counts per paragraph for all 13 section types. Cross-scene sentence overlap stays under 50 percent and no sentence repeats inside a prompt.
## v2.1.2 - 2026-10-06

Delta QC round 2: the long prompts now carry scene-specific direction, not repeated house text.

- Planner: every scene gets `production_direction` (subject, setting, time of day, light, materials, motion, camera blocking, mood, continuity), a new optional property in `structure/scene-plan.schema.json`. `plan_visual_journey.py` derives it per page section from a world-neutral library (13 section types plus a fallback for custom sections); an operator or agent may replace it with direction written for the exact scene.
- `providers/prompt_depth.py` rewritten: each craft topic (subject, setting, composition, lens, light, color, materials, atmosphere, continuity, layout, mood, scale, wear, time and weather, background, finish, exclusions; for stills pose, hierarchy, crop, boundary, detail, reference; for clips camera path, parallax, temporal consistency, subject motion, endpoints, scrub, lens and light during the move, pacing; for connectors the bridge, the hand-off and the entering scene) is a short house rule plus sentences that apply it to THIS scene's own fields (and its crop rules, camera, duration, conversion purpose). Two different scenes now share under 50 percent of their sentences (measured 38 to 41 percent worst pair, by characters lower still), and no sentence repeats inside a prompt.
- `{medium}` replaces still-image wording, so a clip prompt never says "image" (and a still never says "clip"); examples are world-neutral (no drawers, lamps, chairs or rooms in an outdoor world).
- Tests: `test_prompt_depth.py` rewritten (band for all 13 section types at 20000, 12000, 5000, 2500; pairwise sentence share under half; no repeated sentence; no medium leakage; no domestic examples; the 79 / 80 / 95 / 100 / 101 percent boundaries through a real `KieProvider` call and Skill 74's budget math, replacing a vacuous arithmetic test; the real pipeline templates refused bare and accepted expanded).
## v2.1.1 - 2026-10-06

QC follow-up: owner rule 12 (prompts 95 to 100 percent of the model maximum, never under 80 percent) is now a HARD REJECT here, not a report.

- `providers/kie.py`: a prompt under 80 percent of the model maximum raises `ProviderTaskError` with the exact characters to add (Skill 74 prompt-budget), as one over the maximum already did with the characters to cut. New `KieProvider.prompt_budget(model_id)` returns Skill 74's numbers (None for an unknown limit, a verbatim field or no Skill 74).
- Template audit: the P6 to P9 templates were one sentence long (about 300 to 600 characters against a 20000 maximum, so a floor of 16000 would have rejected every real run). New `providers/prompt_depth.py` carries real production direction (composition, lens, light, color, materials, atmosphere, continuity, people and brand safety, finish, layout safety for the web page, what must not appear, plus still-specific and motion-specific sections for camera path, parallax, temporal consistency, start/end frame fidelity and scroll scrubbing), filled in from the project's style contract and the scene. `generate_images.py` and `generate_videos.py` (concept, anchor, scene and boundary stills; draft, final and connector clips) pass their templates and sections through `fit_prompt`, which adds whole sections (then sentences) until the prompt is in the 95 to 100 percent band of the live maximum, reserving room for the negative-prompt clause. If the library cannot reach the floor, the short prompt goes to the provider, which refuses it. Models with no known limit (Veo 3.1) and verbatim fields are untouched.
- Tests: `test_providers_kie.py` (79 percent refused with the characters to add, 80 and 95 pass, 101 refused with the characters to cut); new `test_prompt_depth.py` (the band at 20000, 12000, 5000 and 2500, the negative-prompt reserve, no-limit and verbatim exemptions, the real pipeline templates refused bare and accepted expanded, direction specific to the project and not repeated filler). The offline fixture schema now carries the real 20000 prompt maximum so every unit, e2e and self-test run exercises the floor.

## v2.1.0 - 2026-10-06

Consolidation: Skill 62 no longer has its own Kie HTTP client. `providers/kie.py` calls Skill 74
(`74-kie-live-adapter`, the one fleet KIE transport) in `active` mode per call and keeps only this
skill's policy.

- Removed from `providers/kie.py`: the createTask/recordInfo/upload URLs and polling loop, the
  `resultJson` decoder, the live `/price` GET, and the hand-rolled upload and download. Skill 74 now
  does validate (live schema), prompt-budget, upload, createTask, wait, save and price. Prompt length
  comes from `prompt-budget` (no band is hard-coded): over the model maximum is refused before any
  paid call; under the 80 percent floor is reported (the floor is enforced by the policy owner Skill 66).
- Kept in `providers/kie.py`: model registry and tier policy, the Veo 3.1 wire shape, the
  quality-tier refusal (`kie-veo3-quality` stays `planned`), per-mode/per-resolution price-table
  parsing (the row is chosen here; the live text comes from Skill 74 `price`, catalog source only),
  the 46-kie-callback-relay HMAC wiring and the injectable `KieTransport` test seam.
- Fallback: when Skill 74 is not installed, `providers/_kie_legacy.py` (the old plumbing, quarantined)
  runs and the provider logs `path=legacy`; every other run logs `path=skill74 mode=active`.
- `generate_image` now sends the documented sunburst image-to-image field `input_urls` (was Nano Banana
  `image_input`) and no longer sends the undeclared `output_format`.
- Tests: `test_providers_kie.py` runs the real Skill 74 client against a routed fake transport
  (catalog, schema, credit, createTask, recordInfo, upload); new tests cover the path log, schema
  refusal, prompt-budget refusal and report, upload, and the legacy fallback. The offline fixture
  transports in `generate_images.py` and `generate_videos.py` answer Skill 74's catalog/schema reads
  via `providers/_fixture_support.py` (test support only).
- Not ported: the speculative `data.info.resultUrls`, `videoUrl` and `images[].url` poll fallbacks;
  the documented recordInfo route returns `resultJson.resultUrls`, which Skill 74 reads.

## v2.0.3 — 2026-10-05

Fix: Veo on `POST /api/v1/jobs/createTask` aligned with the live KIE catalog and schema.
Evidence (free GETs, 2026-10-05): `GET /api/v1/models?q=veo` lists `veo-3-1`, `veo/extend`,
`veo/get-1080p-video`, `veo/get-4k-video` and NO `veo3` / `veo3_fast`; `GET
/api/v1/models/veo-3-1/schema` is code 200, path `/api/v1/jobs/createTask`, input `prompt`
(required), `image_urls`, `generation_type`, `aspect_ratio` (16:9|9:16|Auto), `resolution`
(720p|1080p|4k), `duration` (integer 4|6|8), `watermark`, `enable_translation`,
`enable_fallback` (deprecated); `/models/veo3/schema` and `/models/veo3_fast/schema` answer
code 404 "model name ... not supported".

- `providers/kie.py` sends model `veo-3-1` with the schema-exact body (`image_urls`, integer
  `duration`, lowercase `resolution`, `generation_type`, no `generate_audio`).
- Tier selector: neither the live schema nor the docs page names a field that picks
  Lite/Fast/Quality. So `kie-veo3-fast` is the one explicit tier this skill sends, and
  `kie-veo3-quality` is `status: "planned"` and refuses to submit (it would be byte-identical
  to Fast). Which tier KIE actually bills for a `veo-3-1` request remains unproven without a
  paid call.
- Price authority is the live catalog: `KieProvider.estimate_cost` reads `GET
  /api/v1/models/veo-3-1/price` (`pricingDesc`) first, and only falls back to the registry
  constants, which are now dated and labeled and equal the live numbers read 2026-10-05 (Fast
  720p/1080p/4k $0.30/$0.325/$0.90, Quality $1.25/$1.275/$1.85; Lite $0.15/$0.175/$0.75 not
  wired). They replace the stale 2026-07-14 figures ($0.40/$2.00). Same figures:
  `python3 74-kie-live-adapter/scripts/kie_live_adapter.py price --model veo-3-1`. Note
  `scripts/estimate_cost.py` and the budget gate stay offline and use the registry fallback
  constants.
- Result route: documented unified `GET /api/v1/jobs/recordInfo` (`resultJson` is a JSON
  string `{"resultUrls": [...]}`, states waiting|queuing|generating|success|fail); callback
  shape `data.info.resultUrls` (list or JSON string) is parsed by `result_urls_from_callback`.
  Not exercised on a live veo-3-1 task (no paid call).
- Docs: SKILL.md and INSTRUCTIONS.md state `providers/kie.py` is a standalone client pending
  consolidation onto Skill 74. Skills 47 and 37 untouched (legacy `/api/v1/veo/generate` live).
- Entry shell `cinematic-web-funnel-entry.sh` aborted every run (`expected major 1.x` against
  `v2.0.2`). Now expects major 2, accepts only `^v2\.[0-9]+\.[0-9]+$` (rejects `v2.0.1-junk`),
  keeps the frontmatter lockstep check, adds `--check-version` and
  `scripts/test_entry_version.py`. Not hash-pinned.

## 1.0.2 — 2026-07-18

Fix (carry-forward of PR #602, `ce6aab7a`): `prove_conversion.py` JSON extraction is now
robust to braces inside string values — `raw_decode`-based object extraction replaces the
naive brace counter that mis-terminated on payloads like `{"text": "{"}` — plus regression
test `test_extraction_is_robust_to_braces_inside_string_values`. QC-judged 8.4 with the
only blockers being this missing version bump and draft state; the bump trio
(`skill-version.txt` + `SKILL.md` frontmatter + this entry) is the fix. Landed as PR #626
after PR #627 (below); re-bumped from the originally-proposed 1.0.1 to 1.0.2 at merge time
to resolve the version collision with #627's 1.0.1, which merged first.

## 1.0.1 — 2026-07-17

Add (carry-forward of PR #601, `0a1576c4`): U16 lockfile —
`templates/nextjs-app/package-lock.json` (lockfileVersion 3, 493 packages) so the Next.js
template installs reproducibly (`npm ci`, 47/47 template vitest suite green per the QC
judge's independent run). QC-judged 8.4 with the only blocker being this missing version
bump; the bump trio (`skill-version.txt` + `SKILL.md` frontmatter + this entry) is the fix.

## 1.0.0 — 2026-07-15

Initial skeleton (build unit U2, branch `skill62/cinematic-engine`).

Added:

- `SKILL.md` with frontmatter `name`/`description`/`version: 1.0.0`.
- `skill-version.txt` (`1.0.0`, lockstep with frontmatter per
  `scripts/qc-assert-skill-frontmatter-version.sh`).
- `CWFE-MANIFEST.json` — the P0-P16 phase spine (17 phases) and 22 `AF-CWFE-*` autofail
  codes (17 per-phase + 5 cross-cutting: front-door, paid-gate, restart-duplicate,
  content-duplicate, secret-leak), mirroring the `AF-FUN-*` pattern established in
  `49-signature-funnel/FUNNEL-MANIFEST.json`.
- `cinematic-web-funnel-entry.sh` — fail-closed front door (ADR-6): dependency check,
  version-lockstep check, run-scoped 0600 nonce mint/export, then orchestrator
  invocation. Mirrors the entry-shell pattern of Skills 49 and 56.
- `run_cinematic_web_funnel.py` — manifest-driven, no-skip orchestrator. Refuses to run
  without a nonce matching the front door's nonce file (`AF-CWFE-FRONT-DOOR`); walks
  `CWFE-MANIFEST.json` phases in order; emits `PROCESS-CERTIFICATE.json` only when every
  phase gate passes.
- `MASTERDOC.md`, `INSTALL.md`, `INSTRUCTIONS.md`, `QC.md` (this changelog's siblings).

Not yet included (later build units): phase gate scripts, provider adapters, schemas,
state engine, budget gate logic, content-methodology router, intake, scene/journey
planner, image/video generation flow, FFmpeg pipeline, seam QC, Next.js template, GHL
integration, Vercel deployment adapter, iframe embed package, accessibility/performance
paths, tests, and every registry/department-map registration (`skill-department-map.json`,
`06-ghl-install-pages/funnel-engines/registry.json`, `cc-compat.json`).

## Unreleased — registration wiring (build unit U22, branch `skill62/cinematic-engine`)

Closes the "every registry/department-map registration" gap named in the 1.0.0 entry
above. On-branch only — not merged, not deployed, no version/tag ripple (deferred to
U25/U27 per the ledger). Frontmatter/`skill-version.txt` stay at `1.0.0` (no engine
behavior changed, wiring-only).

Added, in the shared fleet registration files (outside this skill directory):

- `23-ai-workforce-blueprint/skill-department-map.json` — Skill 62 client-facing entry:
  `departments: ["web-development"]`, primary role `funnel-builder-specialist`,
  10 plain-language intent triggers (spec §3.4), `execution_sops: ["funnel-craft",
  "website-craft", "video-pipeline-craft"]`. Closes the orphan check
  (`check-skill-department-map.py`: skill folder 62 existed on disk but was not in the
  map; now 0 violations, 62 skills / 28 client-facing).
- `06-ghl-install-pages/funnel-engines/registry.json` — third STEP-0 funnel-engine
  selector entry (`cinematic-web-funnel-engine`, priority 8, confidence_threshold 0.55),
  following the exact template Skills 49/56 already used. Proven not to hijack ordinary
  funnel/webinar/static requests or the other two engines' explicit names, and to route
  cinematic/animated/immersive/scroll requests correctly (see U22 ledger evidence).
- `cc-compat.json` — standard registration note: NO new Command Center endpoint, NO
  `mission-control.db` schema change, minVersion/pinnedTag UNCHANGED (v4.59.1 / v6.0.2).
- Generated/re-stamped from the map (idempotent, marker-guarded; no hand edits):
  `templates/role-library/web-development/funnel-builder-specialist.md` ("Skills You
  Operate" block), `templates/role-library/web-development/how-to-use-this-department.md`
  ("Skills This Department Can Operate For You" block), and the Intent-triggers headers
  in `universal-sops/funnel-craft/README.md`, `universal-sops/website-craft/README.md`
  (new block), and `universal-sops/video-pipeline-craft/README.md`. Content-hash
  manifests re-stamped clean (`23-ai-workforce-blueprint/scripts/hash-content-manifest.py`,
  `scripts/hash-universal-sops-manifest.py`).

Command Center generic-discovery no-change proof and any justified Command Center
enhancement are separate, later build units (U23/U24) — not part of this entry.

### QC fix — artifact-coverage SKILLS-COUNT gate (post-U22)

An independent QC pass flagged that the artifact-coverage consistency gate
(`23-ai-workforce-blueprint/scripts/qc-assert-repo-consistency.py --only artifact`,
the `SKILLS-COUNT` dimension, wired as a hard, non-`continue-on-error` step in
`.github/workflows/qc-static.yml`) failed rc=6: `install.sh`'s two "active skill
count" prose statements ("`(56 active + 5 archived)`" and "`The 56 active skills`")
still read 56, while the skill-dir tree has carried 57 active skills since this
unit added the `62-cinematic-web-funnel-engine/` client-facing registration. The
drift pre-dated U22 (present since U2 created the folder) and was not part of this
unit's original "Verified green" evidence list, which was an omission — the
1.0.0/U22 entries above explicitly deferred it as install-wave-sequencing work,
but the gate checks a simple count-of-active-skill-directories fact, unrelated to
which install wave a skill is assigned to.

Fixed: both `install.sh` prose occurrences bumped 56 → 57 (matching the tree and
the already-correct `README.md` count). No install-wave assignment changed —
Skill 62 is still not listed under any `Wave N` section; that remains a later
merge/install unit decision (U25/U27), unchanged by this fix.

Re-verified: `qc-assert-repo-consistency.py` (both the 5-dimension gate and
`--only artifact`) → rc=0, 10/10 artifact dimensions OK; adversarial fixture
suite `test-artifact-coverage.sh` → 10/10 passed; full skill test suite
re-run clean: unit 672/672, integration 44/44, e2e 23/23,
`prove_certificate.py --self-test` → PASS.

## Unreleased — whole-engine QC blocker fixes (branch `skill62/cinematic-engine`)

Closes the five whole-engine blockers an independent QC pass found (engine
scored 6.5; gate is 8.5). On-branch only — no version/tag ripple (frontmatter /
`skill-version.txt` stay at `1.0.0`; behavior/blocker fixes, no new public
surface). No live paid call and no live deploy (the U26 live proof stays held).

Fixed:

- **P12-CRM gate was missing** (the orchestrator broke at P12, so a run could
  never reach certificate emission). Added `scripts/prove_conversion.py` — the
  17th and final phase gate (`py_symbol prove_conversion.evaluate`,
  `AF-CWFE-P12-CRM`), consistent with the other 16 gates (uniform
  `--run-dir` exit-code contract, `--self-test`, `crm-integration-status.json`
  evidence on every invocation). It re-derives the conversion verdict from the
  LOCKED `content-manifest.json` `cta_map` (parsed with exact parity to
  `templates/components/conversion-map.ts`) and the materialized site's own
  wiring + `site-data.generated.ts` `ctaMap`, never trusting the receipt's own
  booleans (spec 17.6 / 14.3): every wired CTA, required conversion capability,
  UTM propagation, success AND fail-closed error state, and a no-secret-values
  scan (reusing `build_site.SECRET_PATTERNS`). Added
  `structure/crm-integration-receipt.schema.json` for the P12 artifact.
- **Broken certificate emission** — `run_cinematic_web_funnel.py` signed its own
  weak nonce-keyed sha256 "seed" hash after the phase loop and OVERWROTE the
  real HMAC-SHA256-signed certificate the P16 prover
  (`scripts/prove_certificate.py`) had already written. Replaced
  `_emit_certificate()` with `_finalize_certificate()`: the prover is now the
  SOLE certificate emitter, and the orchestrator only PRESERVES + independently
  re-verifies it through the prover's own `--verify` path. ONE certificate, ONE
  signing scheme.
- **Front-door self-test check #4 was stale** —
  `cinematic-web-funnel-entry.sh --self-test` grepped for `GATE-SCRIPT-MISSING`,
  an outdated skeleton-era condition (all 17 gates now exist). It now validates
  the real current behavior: a bare run-dir fail-closes at P0-ENVIRONMENT
  (`AF-CWFE-P0-ENVIRONMENT`) and emits no certificate. Self-test exits 0.
- **Stale manifest** — `CWFE-MANIFEST.json` `build_status` said `SKELETON` /
  "every phase resolves GATE-SCRIPT-MISSING"; updated to reflect the complete
  offline pipeline (all 17 gates present, one prover-signed certificate) while
  explicitly recording that the live U26 proof run remains held.
- **End-to-end certification never proven** — added
  `tests/e2e/test_certified_funnel_e2e.py`: drives the REAL front door +
  orchestrator + prover to produce ONE genuine HMAC-SHA256-signed
  PROCESS-CERTIFICATE for a passing run (offline, all-pass fixture phase gates
  per spec 19.2), proves the finale preserves (not overwrites) it, and
  independently re-verifies the signature — the regression guard for the
  clobbering-placeholder bug. Updated `tests/e2e/test_full_pipeline_e2e.py`
  (P12 now committed → all 17 gates tracked; P12-CRM added to the consolidated
  phase-self-test sequence) and `tests/e2e/test_breakit_adversarial.py`
  (missing-gate framing → synthetic-only, since no gate is genuinely absent).
  Added `tests/unit/test_prove_conversion.py` (29 offline unit tests).

Verified: `prove_conversion.py --self-test` PASS (1 consistent-pass proof + 11
fail-closed proofs); `run_cinematic_web_funnel.py --self-test` PASS;
`cinematic-web-funnel-entry.sh --self-test` PASS; `prove_certificate.py
--self-test` PASS; the offline certified-funnel e2e emits a genuine HMAC-SHA256
PROCESS-CERTIFICATE that `prove_certificate.py --verify` accepts. Full unit
suite: 728/728 (was 699).

## Unreleased — Command Center ZERO-CHANGE discovery proof (build unit U23, branch `skill62/cinematic-engine`)

Proves the spec §2.2 "Default ruling" / §21.2 "Conditional Command Center changes"
requirement: Command Center's existing generic skill matcher (`matchSkillsForTask()`
in `blackceo-command-center/src/lib/context-pack.ts`) discovers and correctly ranks
this engine's real, unmodified, shipped `SKILL.md` with **zero changes to the Command
Center repository**. On-branch only — not merged, no version/tag ripple.

Added:

- `scripts/prove_command_center_discovery.py` — standalone prover (not a
  `CWFE-MANIFEST.json` phase gate; same family as `funnel_engine_selector.py
  --self-test`, U22). `--self-test` runs fully offline (no Node, no network, no
  external checkout). `--cc-repo <path> --run-dir <dir>` is the live mode: builds a
  fixture skill root from this skill's real `SKILL.md` plus two real neighbor skills
  (`49-signature-funnel`, `25-video-creator`) and a real copy of
  `23-ai-workforce-blueprint/skill-department-map.json`, points the operator-supplied
  Command Center checkout at that fixture via its already-documented env overrides
  (`CC_SKILL_ROOTS` / `CC_SKILL_DEPARTMENT_MAP`), and writes
  `cc-discovery-evidence.json` on either outcome. Never clones, assumes, or mutates
  the external repository — the caller supplies a throwaway checkout with its own
  `npm install` already run.
- `scripts/lib/cc_discovery_harness.mjs` — the Node/`tsx` harness the Python prover
  shells out to for live mode. Imports the target checkout's real
  `matchSkillsForTask()` / `renderMatchedSkillsSection()` / `buildContextPack()` /
  `renderContextPackSection()` by absolute path (read-only; never writes under
  `CC_REPO_PATH`) and runs 23 checks: all 10 real spec-3.4 intent triggers surface
  the skill (department-scoped to `web-development`), a keyword-disjoint task returns
  no match, and the strongest positive match round-trips through both the manual-
  dispatch ("SKILLS AVAILABLE FOR THIS TASK" block) and auto-dispatch
  (`buildContextPack`/`renderContextPackSection`) paths with a resolvable on-disk
  `SKILL.md` location. Also records two non-gating, pre-existing, catalog-wide
  observations (not this registration's defect, not asserted pass/fail): the real
  `skill-department-map.json` ships `skills` as an array of skill-record objects,
  a shape `context-pack.ts`'s `loadSkillDeptMap()` doesn't recognize, so department
  scoping is currently a no-op for all ~30 client-facing skills; and the zero-config
  keyword-overlap fallback can co-match genuinely video-adjacent tasks across skills.
- `tests/unit/test_prove_command_center_discovery.py` — 27 fast, fully offline unit
  tests covering `onboarding_repo_root()`, `sha256_file()`, `build_fixture()` (byte-
  identical real-file copies plus three independent fail-closed paths: bogus root,
  missing department map, missing neighbor skill), `validate_cc_repo()`'s five
  fail-closed checks (nonexistent path, missing `context-pack.ts`, missing
  `package.json`, wrong package name, missing `node`/`tsx`) plus one pass-path
  variant, `run_harness()`'s stdout/JSON parsing and pass/fail rollup (driven by a
  fake `subprocess.run`, including an embedding-key env-leak check), and
  `evaluate()`'s usage-error / pass / fail / evidence-write paths.

Verified: `python3 scripts/prove_command_center_discovery.py --self-test` → `RESULT:
PASS` (12 offline checks). Live proof against a fresh, throwaway clone of
`trevorotts1/blackceo-command-center` (`git clone --depth 1`, `npm install`, never
`~/command-center/app`): `python3 scripts/prove_command_center_discovery.py --cc-repo
<throwaway-clone> --run-dir <dir>` → `[PASS] Command Center discovery — 23/23 checks
passed; overall=PASS`; `git status --porcelain` in the throwaway clone confirmed zero
tracked-file changes before and after the run. Full skill test suite re-run clean
with the new tests included: unit 699/699 (was 672), integration 44/44, e2e 23/23.
No Command Center change was made or is justified by this proof — no real gap was
found (spec §2.2 lists the qualifying gap conditions; none apply). Build unit U24
(independent QC) and any separately-justified Command Center enhancement (U25 per
the checklist's item 25, deferred unless a future unit proves a real gap) are not
part of this entry.

## [2.0.0] - 2026-09-03 - v23 major generation bump: no behavior change, version roll only

No functional changes. Version advanced to the next major generation alongside the v23.0.0 repo release.
