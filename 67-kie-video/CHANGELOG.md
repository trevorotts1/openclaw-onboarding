# Changelog - kie-video

All notable changes to this skill are documented here.

---

## [v2.1.23] - 2026-12-29 - HappyWan validator refuses Prime and caps a new job at 720P

- `scripts/validate_payload.py`: `happywan/video-prime` is refused for a new job ("no longer used: send model happywan/video at 480P or 720P, 720P at most"); `happywan/video` takes only 480P or 720P (the `max_resolution` from `models.json`), not the list's 1080P. `validate(..., old_approved=True)` and `--old-approved` re-check a job approved before 2026-12-29 (it may keep 1080P or Prime). Self-tests: new-job refusals for Prime, 1080P and 4K added; the two old-job cases pass through the flag.
- `skill-version.txt`, `SKILL.md`: v2.1.22 -> v2.1.23.

## [v2.1.22] - 2026-12-29 - Gemini Omni is no longer used: every HappyWan name and old Gemini Omni name is happywan/video

- `models.json`: removed the `gemini-omni-video` row; 35 -> 34 models. The `happywan/video` row now carries `default_resolution` 480P, `max_resolution` 720P, its size rule and its `input_fields` list. KIE's own list is unchanged.
- `scripts/select_video_model.py`: the `happywan` family replaces `gemini-omni-video`; any HappyWan or Gemini Omni name (Prime, flash, 1.1, 1.2, slash ids) resolves to `happywan/video`, the character-consistency route too; HappyWan Prime is never selected. The result's `resolution` is 480P unless a size is asked for, 720P at most (a dearer size is brought down and a note says so). Self-test 56 -> 72 cases.
- `scripts/normalize_alias.py`: HappyWan and Gemini Omni aliases normalise to `happywan`; `FAMILY_OF` maps `happywan` to `happywan/video`.
- `scripts/validate_payload.py`: Gemini Omni payloads are refused with the HappyWan replacement named; a HappyWan payload must carry 480P or 720P in capitals, a whole-second duration, and only its own field names, and never a frame with references. 32 -> 43 cases.
- `scripts/validate_prompt.py`: an old Gemini Omni id is judged as `happywan/video` (20,000). Docs, `wire.sh` and `CORE_UPDATES.md` updated to 34 models.

## [v2.1.21] - 2026-12-26 - Runway retired from the picker; veo3_lite carries the 5,000 owner prompt cap

- `models.json`: removed the `runway` (Runway Dedicated) row (docs.kie.ai/runway-api/generate-ai-video says "Runway is no longer available on Kie.ai", deprecated: true). 36 -> 35 models. Added `"owner_prompt_cap_chars": 5000` to the `veo3_lite` row (same value the retired `veo3_fast` row carried; KIE says use veo3_lite, so the owner cap follows it). A live probe is no longer needed: no LIVE_PROBE_REQUIRED row remains.
- `scripts/select_video_model.py`: removed the Runway family, its aliases, the dedicated-route branch and the `choose_answer` block; a Runway-named request is refused with one plain sentence (KIE no longer sells Runway; choose again, MiniMax H3 remains recommended), alternative null, never swapped silently. Self-test: 42 -> 43 cases (case 32 now refused, case 32b plain runway added), total 55 -> 56.
- `scripts/normalize_alias.py`: removed the Runway aliases and `FAMILY_OF["runway"]`; self-test asserts "runway gen3" and "runway" now return None.
- `scripts/validate_prompt.py`: the Runway probe now asserts the retired row is refused as not in registry (same 20 rows).
- `scripts/validate_payload.py`: Runway dedicated payloads (with api_family, with named model) are asserted refused "not present in registry"; the two Runway-only duration fixtures are gone; a wrong-endpoint check now uses Wan 3.0. 34 -> 32 cases. The shared `api_family == "runway-dedicated"` branch in `validate()` stays (it routes to the registry lookup, which refuses it).
- `skill-version.txt`: v2.1.20 -> v2.1.21.

## [v2.1.20] - 2026-12-26 - Seedance and Veo Fast/Quality retired from the picker; Veo 3.1 Lite is the Veo default

- `models.json`: removed the `bytedance/seedance-2-5` and `bytedance/seedance-2-mini` rows (KIE no longer sells any Seedance video model; absent from its live 282-model list) and the `veo3` (Veo 3.1 Quality) and `veo3_fast` (Veo 3.1 Fast) rows (KIE: unavailable since 2026-12-09, use veo3_lite). 40 -> 36 models; `veo3_lite` stays.
- `scripts/select_video_model.py`: removed the ByteDance Seedance family (routes and its `seedance-2-5` default), its aliases, the long-form branch and the `choose_answer` block; a Seedance-named request is refused with one plain sentence (KIE no longer sells Seedance; choose again, MiniMax H3 remains recommended), never swapped silently. The Veo 3.1 family now routes only `veo3_lite` (default `lite`); a request naming Veo 3.1 Fast or Quality is refused with one plain sentence and `alternative: veo3_lite`, never swapped silently. Self-test: 41 -> 42 cases (total 54 -> 55).
- `scripts/normalize_alias.py`: removed the Seedance/Bytedance aliases and `FAMILY_OF["bytedance"]`; `FAMILY_OF["veo3"]` now lists only `veo3_lite`; self-test asserts Seedance aliases now return None.
- `scripts/validate_prompt.py`: removed 3 self-test rows probing the removed `bytedance/seedance-2-5` 30,000 cap (23 -> 20); the not-published Veo probe now uses `veo3_lite`.
- `scripts/validate_payload.py`: default model for a veo3-dedicated payload with no `model` field is now `veo3_lite`; self-test Veo fixtures moved from the retired `veo3`/`veo3_fast` tiers to `veo3_lite`, and the retired Quality tier is asserted refused in the registry (34 -> 34).
- `skill-version.txt`: v2.1.19 -> v2.1.20.

## [v2.1.19] - 2026-12-26 - an unknown explicit model id is a clear error, never a silent default (K7)

- `scripts/select_video_model.py`: when a request names an explicit slash-form model id that is in neither `models.json` nor the Skill 74 catalog (`ghost/never-heard-9`), `select` now refuses with `valid: false`, `selected_model_id: null`, a reason naming the id and a "no model substituted" note, instead of falling through to the autonomous default (`wan/3-0-video`). `_explicit_unknown_id` only treats a lettered first segment with a model-like tail (digit or hyphen, e.g. `ghost/never-heard-9`) as an id, so ratios, domains and `1080p/720p` size pairs are untouched. A static canonical id or alias still wins; a catalog model named explicitly still wins; all 52 prior self-test cases are unchanged and the unknown-id case is added (now 54/54).
- `SKILL.md`: registry section states an explicit model id that is not in the catalog is refused, never substituted.

## [v2.1.18] - 2026-12-25 - new KIE video models visible from the Skill 74 catalog; no default changes

- `scripts/adapter_bridge.py`: read-only catalog helpers `catalog_model` (`catalog --model ID`) and `catalog_discover` (`discover --modality video`); absent or broken adapter still returns None.
- `scripts/select_video_model.py`: when a request names a model the static registry does not carry (canonical id token, or a versioned title/id phrase such as "kling 4.5 preview" or "muse video 2.0"), the Skill 74 catalog is asked and the named model is selected as an explicit pick. Retired/unconfirmed, wrong-modality or unknown catalog rows are refused with a clear reason and no substitute. A static canonical id or alias still wins; nothing from the catalog is ever a default (Kling 4.5 Preview, Muse Video 2.0 and others become visible only when named). Clip-plan note reads the catalog duration maximum for catalog-only models. Ordinary requests never call the bridge (slash id token or uncovered dotted version required).
- `tests/test_catalog_visibility.py`: 7 tests with a fake Skill 74 CLI (no network, no key): visibility by id and title, image-to-video route pick, default unchanged, retired/unconfirmed refused, wrong modality refused, adapter-down static fallback, clip-plan note from catalog limit, and validate_payload routing a new model to Skill 74.

## [v2.1.11] - 2026-12-04 - correct H3 first/last frame capability

- KIE's [H3 image-to-video request example](https://docs.kie.ai/market/minimax-h3/image-to-video) includes both fields; the catalog now reports a paired request rather than only one endpoint image. The separate reference-to-video endpoint retains its nine-image maximum.

## [v2.1.10] - 2026-12-01 - models.json: the five end-frame notes name the current Skill 75 release

- `models.json`: the five notes that cite the live `lip_sync/references/kie-model-registry.json` input_fields said "Skill 75 v2.9.213"; they now say v2.9.217. Note text only, no field or value changed.

## [v2.1.9] - 2026-12-01 - models.json: end-frame fields for the image-to-video rows

- `models.json`: every image-to-video row records whether the model takes an end picture and which request field carries it, read by Skill 75 `frame_support` (a start AND an end picture for every clip; MiniMax H3 keeps the start picture only).

## [v2.1.8] - 2026-11-10 - fix: retired house band removed from wire.sh, CORE_UPDATES.md and models.json (INST-001 #21)

- `wire.sh` (the AGENTS.md block written to the box) and `CORE_UPDATES.md`: "house band 5K-19K" replaced by the rule 12 budget (95-100% of the verified max, never below 80%, limit from Skill 74).
- `models.json`: `registry_policy.house_band_chars` changed from 5000/9000/19000 to 16000/19000/20000 (same as Skill 66 v2.2.15); every model's `house_prompt_min/target/max_chars` is now 80/95/100 percent of its `vendor_hard_cap_chars` (rounded up), null when the cap is not published. Skill 75 `video_router.py` reads only the registry max (19000 -> 20000), a warn-only unknown-cap threshold.
- New `tests/test_house_band.py`. No change to `validate_prompt.py`.

## [v2.1.7] - 2026-11-10 - docs: retired band wording in INSTRUCTIONS.md and references/prompt-policy.md reworded to KIE prompt rule 12 (INST-001 #21)

- Prose only; no executable, mapping, cap or test changed.

## [v2.1.6] - 2026-11-09 - fix: retired 5,000/9,000/19,000 prose band now states KIE prompt rule 12 (INST-001 #21)

- `SKILL.md` Registry & Prompt Doctrine: the stale house-band sentence now states rule 12 (95-100% of verified max target, 80% floor, enforced by `validate_prompt.py` via the shared enforcer); no executable, mapping, cap or test changed. Self-test 23/23.

## [2.1.2] - 2026-10-06 - feat: `validate_prompt.py` uses the rule 12 length band (merged with the capability fix)

- KIE prompt rule 12 (owner order 2026-10-05): prompt length is 95 to 100 percent of the model maxLength, hard floor 80 percent, hard ceiling 100 percent, measured by the one shared enforcer `shared-utils/kie_prompt_enforcer.py` (wraps Skill 74 `prompt-budget --check`); the gate keeps no band of its own and its rejection names the exact characters to add or cut. Models with no limit anywhere (NOT_PUBLISHED, LIVE_PROBE_REQUIRED) are UNKNOWN with no floor; the policy-owner cap in models.json applies when the adapter has none. Exit 1 below the 80 percent floor, exit 2 above the max. Self-test: 23 of 23.

## [v2.1.1] - 2026-10-06 - fix: an explicitly named unknown model must be a video model

- `validate_payload.py`: a model not in `models.json` that Skill 74 validates is accepted only when its capability matches "to video" (text, image, video or speech to video); a non-video or unknown capability is refused. Two new self-test cases (image model, unknown capability); self-test 32/32 became 34/34. Version roll to v2.1.1 (`SKILL.md`, `QC.md`, `skill-version.txt`).

---

## [v2.1.0] - 2026-10-06 - feat: dispatch runs through Skill 74 (validate, preflight, submit), registry is the curated policy

- `INSTRUCTIONS.md` Step 5 and `SKILL.md`: Market dispatch first runs `kie_live_adapter.py validate` (live schema, registry fallback) and `preflight --units <seconds>` (balance must cover price x 1.30), then `submit --mode active` (production batches add `--callback-url` of the Skill 46 relay), then multi-frame QC. `skipped` (adapter off or shadow) falls back to the curl path; adapter absent skips the first two steps with a note.
- `validate_payload.py` (same wiring Skill 66 got in v1.1): a Market model that is NOT in `models.json` is validated by Skill 74 against its live schema (registry snapshot fallback) instead of being rejected outright, with a warning that it is an explicit pick only. Adapter absent or silent: the old "not present in registry" rejection. Dedicated Runway and Veo payloads are never routed this way. New `scripts/adapter_bridge.py`. Self-test 29/29 became 32/32.
- No auto-latest for video: a new live model is DISCOVERED (`discover --modality video`), never selected or made a default.
- `models.json` is described as the CURATED POLICY and verified-override registry (`registry_policy.role`).

### Open item (owner decision, not changed here)
- KIE's live catalog (Skill 74 registry snapshot, 2026-10-06) lists `runway`, `veo-3-1` and `veo/*` whose schema declares `/api/v1/jobs/createTask`, while this skill's curated route is the dedicated `/api/v1/runway/generate` and `/api/v1/veo/generate` routes. This change keeps the curated route as the dispatch route and only adds `price` and `preflight` for the matching catalog id. Which route is authoritative is the owner's call.
- Version roll to v2.1.0 (`SKILL.md`, `QC.md`, `skill-version.txt`, three script `VERSION` constants). Select 43/43, `validate_prompt` 17/17, normalize PASS.

---

## [v2.0.4] - 2026-10-05 - docs: wording fix in the v2.0.3 entry

- The v2.0.3 entry said the `sync` change was listed as investigate-only in the "release notes"; it was the PR #1492 text. Corrected. Version roll to v2.0.4 (`SKILL.md`, `QC.md`, three script `VERSION` constants). Self-tests unchanged: select 43/43, `validate_prompt` 17/17, `validate_payload` 29/29, normalize PASS.
- Archive decision (applies to 07, 46, 66, 67, 68): the `NN-*.skill` zips are not rebuilt. See the PR for the evidence: `install.sh` Step 5 (lines 3772-3802) copies every file in each skill folder as a plain file and `update-skills.sh` (line 6148) runs `cp -r` on the whole folder; neither unzips a `.skill`.

---

## [v2.0.3] - 2026-10-05 - docs: record the sync flag change truthfully

### Corrected record
- v2.0.2 flipped `sync` from `true` to `false` on all 37 `models.json` entries, but PR #1492 text listed it under "investigated, not changed". It WAS changed. This entry is the accurate record.
- How `sync` is consumed: none of the four scripts in this skill (`select_video_model.py`, `validate_payload.py`, `validate_prompt.py`, `normalize_alias.py`) reads the field, and no 67 document depends on it, so the flip changes registry data only and no behaviour here. Consumers elsewhere in the repo could not be searched, so they are undetermined.
- Why `false` is correct: every KIE video route in this registry (Market `createTask`, Runway `generate`, Veo `generate`) is asynchronous (create, then poll or callback), which `SKILL.md`, `INSTRUCTIONS.md` and `references/api-patterns.md` all state. The sibling registries use `false` for asynchronous work (66: 32 of 32; Agnes Video: 2 of 2). `true` would mean "result in the create response", which none of these models does. Verified: 37 of 37 entries are `false`.
- Version roll to v2.0.3 (`SKILL.md`, `QC.md`, three script `VERSION` constants). Self-tests unchanged: select 43/43, `validate_prompt` 17/17, `validate_payload` 29/29, normalize PASS.
- The prebuilt `67-kie-video-1.0.0.skill` archive is not rebuilt (no packaging script in `scripts/`, archive already stale).

---

## [v2.0.2] - 2026-10-05 - fix: version drift, registry sync flag, api_family spelling, retention prose

### Fixed
- Version drift: `SKILL.md` carried a nested `metadata.version` of 1.0.0 and `QC.md` asserted v1.1.1 while `skill-version.txt` said v2.0.1. `SKILL.md` now has top-level `version: v2.0.2` (nested rolled), `QC.md` asserts v2.0.2, and the `VERSION` constants in the three validator scripts follow.
- Registry data defect: all 37 `models.json` entries had `sync: true`, yet every KIE video task is asynchronous (SKILL.md, INSTRUCTIONS.md, api-patterns.md) and the sibling registries use `sync: false` for asynchronous work (66: 32 of 32; Agnes Video 64: 2 of 2). No script in this skill reads the field, so the change is data only; all 37 are now `sync: false`.
- Docs said `api_family: "veo-dedicated"` (`INSTRUCTIONS.md`, `references/api-patterns.md`); the registry and validator use `veo3-dedicated`. Docs corrected.
- `references/api-patterns.md` success example used a result host (`file.aiquick.net`) that is not a documented KIE result host; it now uses `tempfile.aiquickdraw.com` and shows the parsed `response.resultUrls` copy next to the `resultJson` string.
- Retention: Result retention prose now reads: KIE documents 14 days for generated media but its task-detail page says result URLs typically expire after 24 hours; download/persist immediately. Edited in `SKILL.md`, `INSTRUCTIONS.md`, `QC.md`, `CORE_UPDATES.md`, `wire.sh`, `references/api-patterns.md`.

### Migration Notes
- `CORE_UPDATES.md` and the `wire.sh` TOOLS block changed (retention line); re-run `bash wire.sh` on existing boxes (idempotent).
- The prebuilt `67-kie-video-1.0.0.skill` archive was not regenerated here.
- Risk level: LOW.

---

## [2.0.0] - 2026-08-31 - fix: QC.md version expectation matches skill-version.txt after media-limits repack

- `QC.md` checklist no longer asserts `skill-version.txt` reads `v1.0.0` (it
  has been `v1.1.0` since the media-limits repack); the expectation is now
  `v1.1.1`, matching the current `skill-version.txt`.

---

## [v1.0.0] - 2026-08-26 - feat: new KIE Video skill (Skill 67) — model selection, validation, async dispatch, and multi-frame visual QC for KIE.ai video families

### Added
- Initial release covering 37 video models across all major families on the KIE.ai API:
  - Wan 3.0 Video (`wan/3-0-video`, `wan/3-0-video-prime`)
  - Kling 3.0 Omni (`kling-3.0-omni/text-to-video`, `image-to-video`, `transformation`, `reference-to-video`)
  - Kling 3.0 Single/Multi (`kling-3.0/video`) & Motion Control (`kling-3.0/motion-control`)
  - Kling 2.6 Motion Control (`kling-2.6/motion-control`)
  - Kling 2.5 Turbo (`kling/v2-5-turbo-text-to-video-pro`, `image-to-video-pro`)
  - ByteDance Seedance (`bytedance/seedance-2-5`, `seedance-2-mini`)
  - PixVerse V6 (`pixverse-v6/text-to-video`, `image-to-video`, `transition`, `extend`, `reference-to-video`)
  - MiniMax H3 (`minimax-h3/text-to-video`, `image-to-video`, `reference-to-video`)
  - Wan 2.7 Video (`wan/2-7-r2v`, `wan/2-7-videoedit`, `wan/2-7-text-to-video`, `wan/2-7-image-to-video`)
  - HappyHorse 1.1 (`happyhorse-1-1/text-to-video`, `image-to-video`, `reference-to-video`)
  - HappyHorse 1.0 (`happyhorse/text-to-video`, `image-to-video`, `reference-to-video`, `video-edit`)
  - Gemini Omni Video (`gemini-omni-video`)
  - Runway Dedicated (`runway`)
  - Google Veo 3.1 Dedicated (`veo3`, `veo3_fast`, `veo3_lite`)
- `models.json` machine-readable registry: 37 entries with exact first-party endpoints (`createTask` vs dedicated `/api/v1/runway/generate` and `/api/v1/veo/generate`), duration windows, resolution enums, media reference caps, and verified prompt caps.
- Alias normalization (`scripts/normalize_alias.py`): Kling Omni variations, Wan 3.0/Prime variations, Seedance, PixVerse, MiniMax/Hailuo, HappyHorse, Gemini Omni, Runway, and Veo aliases.
- Model selector (`scripts/select_video_model.py`): natural-language video request to canonical model ID and task mode; capability hierarchy routing (long-form >15s -> Wan 3.0/Seedance 2.5; multi-shot -> Kling Omni; 2K -> MiniMax H3; character slots -> Gemini Omni; puppet -> Kling Motion Control; video edit -> Wan 2.7; short+cheap -> Kling 2.5 Turbo); deterministic `--self-test` covering >30 test cases.
- Prompt validator (`scripts/validate_prompt.py`): spec 5 rules A–E adapted for video — verified ≥20K (Rule A, Wan 3.0/Gemini Omni/Seedance 2.5), verified 5K–19,999 (Rule B, MiniMax/PixVerse/Wan 2.7/HappyHorse), verified <5K (Rule C, Kling Omni 3072, Kling 2.5/motion 2500), NOT_PUBLISHED/LIVE_PROBE_REQUIRED (Rule E). Exit code 0/1/2 semantics.
- Payload validator (`scripts/validate_payload.py`): endpoint matching (createTask vs dedicated), duration window checks, resolution enums, media reference limits, Runway 1080p 5s constraint, and auth_env validation.
- References: `models.md` (golden limits matrix and routing guide), `prompt-policy.md` (17-part video prompt structure and compression examples), `api-patterns.md` (generic createTask/recordInfo, dedicated Runway/Veo APIs, webhook HMAC verification, and polling backoff), `qc.md` (multi-frame sampling: Frame 0, Midpoint, Final Frame, and 5-step controlled retry ladder).
- Core documentation: `SKILL.md`, `INSTRUCTIONS.md`, `INSTALL.md`, `EXAMPLES.md`, `CORE_UPDATES.md`, `QC.md`, `PREREQS.json`, `skill-version.txt`, and idempotent `wire.sh`.

## [v2.0.0] - 2026-09-03 - v23 major generation bump: no behavior change, version roll only

No functional changes. Version advanced to the next major generation alongside the v23.0.0 repo release.
