# Changelog — Skill 48 (Facebook & Instagram Ad Generator)

## v2.0.22 - 2026-12-29 - result test follows Skill 47 to happywan/video

- `scripts/test_kie_adapter_resultjson_decode.py`: the default video model is `happywan/video` (Skill 47 v15.2.28), and the legacy Veo check names `veo3_lite` (it named the retired `veo3_fast` and was failing on main).

## v2.0.21 - 2026-12-28 - model and price facts read from Skill 74

- `scripts/ad_build_check.py`: the image default model id (`IMAGE_MODEL_DEFAULT`), the credits-per-USD rate (`FBAD_CREDIT_PER_USD`), the balance floor multiplier (`FBAD_KIE_BALANCE_FLOOR_MULTIPLIER`) and the credit URL (`FBAD_KIE_CREDIT_URL`) are read from Skill 74's one list (74-kie-live-adapter/scripts/kie_live_adapter.py: KNOWN_DEFAULTS, PREFLIGHT_MULT, API, price evidence usd_per_credit) through the same sibling-skill lookup Skill 47 uses (KIE_SKILL74_DIR is the test hook). Skill 74 absent or broken: the old literals apply unchanged. Commands, outputs, pins, gates and defaults are exactly the same.
- New offline test `scripts/test_kie_skill74_source.py` (fake Skill 74 answer through KIE_SKILL74_DIR); `qc-facebook-ad-generator.sh` runs it.

## [2.0.17] - 2026-12-20

- Export the ten reviewed S2 primary texts to the PLAI brief verbatim in selection order, including Unicode and line breaks. S7 rejects placeholders, missing text, altered text and reordering; a failed rebuild removes a stale brief. Older receipts must be repaired from the reviewed copy, without regenerating images or changing publish approval.

### Superseded SOP excerpts

These excerpts document the v2.0.16 behavior. The current S2 and S7 SOPs govern the v2.0.17 receipt and handoff.

**Autofail ruleset**

```text
| AF-FBAD-PLAI-FIELDS | S7-DELIVER | JOB | auto:3 | the PLAI brief is missing a required builder field | `_chk_plai_fields`: every REQUIRED_PLAI_FIELDS field present |
```

**S2 receipt example**

```text
    { "hook_chars": 118, "cta_count": 3, "emoji_count": 4 },
```

**S7 delivery**

```text
included), plus a human paste-guide. A missing field fails the gate.
```

## [2.0.8] - 2026-10-08 - INF002

- Installer installs with or without a KIE key: a keyless box gets one note (install log + install-status.txt), a box with a key gets none. The self-test no longer fails on a box that holds a real key (the keyless proof now hides every store). The KIE lookup reads every store and alias (adds workspace/.env, workspace/secrets/.env, clawd/secrets, service-env, /home/node root), skips a placeholder in favour of a real key in another store, and the balance check stays a run-time check (INF002 A, G).

## v2.0.6 - 2026-10-06 - feat: image prompt richness uses the rule 12 band

- `ad_build_check._chk_prompt_richness` no longer carries `PROMPT_MIN_CHARS` 3500 and `PROMPT_MAX_CHARS` 18000. KIE prompt rule 12 (owner order 2026-10-05): prompt length is 95 to 100 percent of the model maxLength, hard floor 80 percent, hard ceiling 100 percent, measured by the one shared enforcer `shared-utils/kie_prompt_enforcer.py` (wraps Skill 74 `prompt-budget --check`); the gate keeps no band of its own and its rejection names the exact characters to add or cut. Each prompt in the S4 receipt is measured for its image model (`IMAGE_MODEL_DEFAULT` when the receipt names none).
- `AD-PIPELINE-MANIFEST.json` manifest_version 3, the MASTER-AD ruleset row and SOP-FBAD-06 restate the rule; the S4 receipt example carries a rule 12 sized `char_count`.

## v2.0.5 - 2026-10-06 - follow Skill 47's adapters onto the Skill 74 transport

- `scripts/test_kie_adapter_resultjson_decode.py` still imported `_decode_result_json` and the old poll methods (`_poll_gemini_omni`, `_poll_veo`, `_poll_task`), which Skill 47 v15.1.0 removed when its adapters moved onto Skill 74. It is now the same test as Skill 47's updated copy: it proves the result file comes out of a recordInfo response whose `resultJson` is a JSON string (image, gemini-omni-video, the veo3_fast legacy route) and that malformed or empty `resultJson` fails cleanly, over a fake Skill 74 transport (no network, no key).
- `qc-facebook-ad-generator.sh` now runs that test, so a future change to the Skill 47 adapters cannot silently break Skill 48 again.
- No other Skill 48 code or test uses a removed Skill 47 symbol (checked by parsing every Python file in the skill for imports, attributes, names and definitions of the removed names).
## v2.0.4 - 2026-10-05 - fix(image consumers): sunburst-first order, unified model ids and credit preflight

- Credit preflight: `_fetch_kie_balance` checks the BODY `code`; a short balance now reports the shortfall in credits; a paid run with no real `KIE_API_KEY` (unset or placeholder) now FAILS like Skill 47: `phase0_preflight` exits 4 and `kie_balance_preflight` returns the fatal AF-FBAD-KIE-BALANCE string so `--recover` parks it. Recovery fixtures use a stub key plus a stubbed `_fetch_kie_balance`; CI GOOD/BAD runs go through `test-fixtures/run-foreman-stubbed.py`. Credits per USD is 200 (verified kie.ai/pricing "1 credit ~= $0.005"), placeholder keys are rejected via the shared secret canon. New probe in `test_ad_preflight.py`.
- `GPT_IMAGE_MODEL_PREFIX` documented as the family gate; the dispatched id is Skill 66 `gpt-image-2-5-sunburst-*` (AGENTS.md N43). Docs and test labels aligned.

## 1.2.5 — 2026-07-05
- scripts/ad_build_check.py (FIX-XC-03i): the independent-QC gate no longer lets a scorecard's SELF-DECLARED `average` override the value COMPUTED from its own category scores — the pass test always uses the computed average, and a declared-vs-computed disagreement > 0.05 is itself an autofail (a fabricated top-line, e.g. all categories 7.0 with a declared 9.9, is now caught instead of sailing through). The overlay count/wordcount gates now MEASURE the real `s1-overlays.md` deliverable (new `measure_overlays()`) and fail on any receipt-vs-measured mismatch, so a receipt that lies within-range can no longer pass. Unmeasurable judgment fields (on_mission, audience_wording_preserved, styleblock_ok) intentionally remain boolean.
- scripts/ad_build_check.py (FIX-S36-45 iii): `_chk_qc_independence` hardened — maker and grader must be REGISTERED role slugs (AD-PIPELINE-MANIFEST `roles[].id`, loaded via the new `registered_role_slugs()`), and the scorecard's `grader_session_id` is cross-checked against the run ledger's independently-recorded `qc_sessions[]` (same gate / session id / grader). A free-text reviewer or a grade the ledger never saw now fails closed.
- scripts/ad_run_ledger.py (FIX-S36-45 ii/iii): added `result_for()` (recover a stored event payload by key), `record_qc_session()` / `qc_sessions()` (the conductor's independent record of each dispatched grading session), and a `qc-session` CLI subcommand.
- scripts/ad_ghl_push.py (FIX-S36-45 ii): a resume where the receipt lost an already-hosted image now recovers that `delivered[]` entry from the durable ledger before `continue` (seeds `by_idx` from `ledger.result_for`) instead of dropping it — never re-uploading and never breaking the fan-out / GHL-URL gates.
- scripts/cc_board.py (FIX-S36-45 i): `create_campaign` always creates an `epic` rollup stage card (deduplicated), so the end-of-run `set_stage_status(job_id, "epic", "done")` targets a REAL card instead of a phantom the server never created.
- scripts/test_cc_board.py: new `test_epic_stage_always_created` case + updated stage-index assertions for the epic-first ordering.
- scripts/test_ad_preflight.py: `_good` fixture upgraded (registered-role graders, `grader_session_id`, ledger `qc_sessions[]`); new negative fixtures for the declared-average lie, the overlay measured-vs-receipt mismatch, an unregistered grader, and a missing ledger grading session.
- scripts/test_ad_recovery.py: new proof (E) — an already-hosted image is recovered from the ledger on resume, never re-uploaded.

## 1.2.4 — 2026-07-01
- tools/ghl_media.py: unified 11-alias GHL LOCATION-PIT resolver — `_PIT_ENV_NAMES` expanded from 2 to the full 11 canonical aliases (GOHIGHLEVEL_API_KEY, GHL_API_KEY, GHL_PIT, GHL_TOKEN, GHL_PRIVATE_INTEGRATION_TOKEN, PRIVATE_INTEGRATION_TOKEN, GHL_PRIVATE_TOKEN, PIT_TOKEN, GHL_PIT_TOKEN, GOHIGHLEVEL_LOCATION_PIT, GHL_LOCATION_PIT); first non-empty match wins.

## 1.2.3 — 2026-06-30
- tools/ghl_media.py: added bounded retry-with-backoff (`_send_with_retry`) to the two GoHighLevel media HTTP calls (`upload_media`, `create_media_folder`) so a transient blip (connection/timeout or HTTP 429/500/502/503/504) self-heals instead of parking an S7 hosting step. Retries the transient set only (exponential backoff, 3 attempts); a non-transient 4xx is re-raised on the first failure and a 2xx is never re-sent — no double-upload, fail-loud behavior and name-prefix fallback preserved exactly.
- tools/ghl_media.py: rewrote the stale module docstring to describe this skill's GoHighLevel media-hosting role and the CLIENT's own LOCATION credentials (removed the misleading Skill-06 funnel narrative and the "operator's own keys" claim that contradicted the client-keys contract); made the location-id docstring canonical-first (`GOHIGHLEVEL_LOCATION_ID`/`GHL_LOCATION_ID`).
- tools/ghl_media.py: removed dead Skill-06 funnel code unused by this skill (`build_prompts_json`, `generate_images`, `kie_generate_path`, `image_tag`, `build_image_manifest` and their dead constants/imports); the media host (`upload_media`, `create_media_folder`, `resolve_location_pit`, `resolve_location_id`, `verify_png`) is unchanged.
- INSTALL.md / DEPENDENCY-MANIFEST.md: canonicalized the documented location-id env var to `GOHIGHLEVEL_LOCATION_ID` (preferred) with the `GHL_LOCATION_ID` alias, matching the code's canonical-first resolution.

## [2.0.0] - 2026-09-03 - v23 major generation bump: no behavior change, version roll only

No functional changes. Version advanced to the next major generation alongside the v23.0.0 repo release.
