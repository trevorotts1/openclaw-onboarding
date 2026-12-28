### v1.0.34 -- the Kie credit probe reads its balance through Skill 74 (2026-12-28)

- **Change.** `scripts/anthology-smoke-test.py` asks Skill 74 (`74-kie-live-adapter/scripts/kie_live_adapter.py credits --json`, found as a sibling skill folder or via `KIE_LIVE_ADAPTER_PATH`) for the Kie balance before falling back to the direct `GET /api/v1/chat/credit` probe. Same provider registry, verdict classes, report fields, detail wording, spend guard and exit codes; no model, pin or default changed. The daily tick stays zero-cost and no key is printed or put on a command line.
- **Tests.** `self-test` (58/58 passed) stays hermetic with the Skill 74 bridge disabled; new `tests/test_smoke_kie74.py` drives the probe with a fake Skill 74 CLI answer (funded, zero, 402, 401, network) and proves the direct Kie URL is not called, plus the fallback when Skill 74 cannot answer.
- skill-version v1.0.33 -> v1.0.34; ENGINE-MANIFEST.json skill_version set in lockstep (was v1.0.32) and ENGINE-PIN.sha256 restamped with `verify.sh stamp-pin`.

### v1.0.32 -- G3 lockstep bump: version records reconciled (2026-12-26)

- ENGINE-MANIFEST.json skill_version v1.0.31 -> v1.0.32, lockstep with skill-version.txt and SKILL.md; ENGINE-MANIFEST.json is in the ENGINE-PIN enforcement set, so ENGINE-PIN.sha256 was restamped with `bash 59-anthology-engine/verify.sh stamp-pin`. No behaviour change.

### v1.0.31 -- word choices {a|b|c} are resolved before an SMS is sent (2026-12-25)

- `scripts/u23_modules/sms_sender.py` resolves `{a|b|c}` word choices through `shared-utils/ghl/spintax.py` before the send POST and before the read-back compare, so raw braces are never sent and the read-back still matches. Plain text and merge fields stay untouched.
- `scripts/u23_modules/sms_verifier.py` resolves `{a|b|c}` word choices through the same `shared-utils/ghl/spintax.py` resolver before the outbound send POST, so raw braces are never sent there either. Plain text and merge fields stay untouched.

### v1.0.25 -- ENGINE-PIN.sha256 restamped; pin drift now fails CI (2026-12-06)

- ENGINE-PIN.sha256 was stale since the G3 lockstep bump of ENGINE-MANIFEST.json skill_version (a pinned file). The updater's stamp-pin re-stamped the pin on the box, so the box copy no longer matched the source tree and the A2.5 early content-gate stopped the install. Pin restamped with `verify.sh stamp-pin`.
- ENGINE-MANIFEST.json skill_version v1.0.23 -> v1.0.25 (lockstep with skill-version.txt, which verify.sh requires; the manifest is in the ENGINE-PIN set). No behaviour change, no SOP or content removed.
- New fast-guards guard `engine-pin-guard` recomputes every skill ENGINE-PIN.sha256 with its own stamp-pin tool and fails the PR on drift.

### v1.0.20 -- G3 lockstep roll for the batch fold (no behaviour change) (2026-11-09)

- Version bumped so the folded content carries the version G3 requires above main. No functional change.

### v1.0.16 -- model doctrine cleanup: client choice or configured default (2026-10-13)

- INSTALL.md owner_pins example and the producer orchestrator role no longer pin named models: each role resolves to the model the client selected, or the client's configured default model, recorded in model-map.json; when neither exists the run stops and asks the client.
- skill-version v1.0.15 -> v1.0.16. ENGINE-MANIFEST.json skill_version bumped in lockstep and ENGINE-PIN.sha256 restamped with `verify.sh stamp-pin` (the manifest is in the ENGINE-PIN set).

### v1.0.15 -- the fourth argparse choices crash: live_fields_reader's empty default (2026-10-14)

- **Fix (u07 `live_fields_reader.py` `add_argument("cmd", nargs="?", default="", choices=[...])`).** On Python <= 3.13 argparse validates the EMPTY default against `choices`, so `main([])` raised `SystemExit(2)` instead of returning EX_STOP -- the CLI's own offline battery (`self_test()` calls `main([], environ=...)`) died on the fleet's Python 3.9.6. `default=""` -> `default=None`, semantically identical: `not args.cmd` still takes the STOP path (EX_STOP 2), the help text is unchanged, and an invalid verb is still refused with rc 2.
- **Sweep.** Every `add_argument` in `59-anthology-engine/scripts` was scanned for an empty default alongside `choices`: three hits, only this positional was a true positive. `u06_modules/find_legacy.py --legacy-name` and `u10_u13_modules/w7_release_chapter.py --sign-off` are OPTIONAL flags whose defaults argparse never validates against `choices` -- both parse clean (asserted), no change made. `fieldmap_loader.py` has an empty default with NO `choices` -- unaffected.
- **Proof.** `main([])` returns EX_STOP 2 with no SystemExit on BOTH Python 3.9.6 (`/usr/bin/python3`) and 3.14.7; `python3 -I scripts/u07_modules/live_fields_reader.py self-test` exits 0 on both; `list` without credentials still STOPS before any network; `verify.sh` PASS on the pristine tree and on the stamped tree.
- ENGINE-MANIFEST.json is in the ENGINE-PIN set, so ENGINE-PIN.sha256 was restamped with `verify.sh stamp-pin`.
- skill-version v1.0.14 -> v1.0.15.

### v1.0.14 -- three live-box defects: verify on a provisioned map, the list-vs-dict customFields read, the picklist on the single-field GET (2026-10-13)

- **Fix (verify.sh rc=4 on EVERY provisioned box).** The offline self-test batteries asserted that `config/field-map.json` is the committed TEMPLATE (every resolved slot null). A box that has run the provisioner carries the STAMPED map instead (38 rows x field_key/field_id/verified_at/location_masked = 152 leaves resolved), so six tooling CLIs' self-tests reported drift and `verify.sh` exited 4 on a legitimately provisioned tree. Both disk states are now legal and both verify; a half-stamp, a drifted field_key or a blank field_id still fails. `anthology_registry.self_test` judges the template-SHAPE law (both states legal, half-stamp refused) instead of a template-VALUES law; its `_tmp_field_map` fixture normalizes to template state so every "nothing may be stamped" assertion keeps its meaning on any box; `u03_modules/verify_after` proves both stamp states and builds its half-stamp attack from the template copy; `u02_modules/fields_check` derives its golden listing ids from the map's own field_id stamp so the golden fixture is internally consistent on both states, and gained a stamped-map PASS plus a deleted-inventory-row refusal; `u03_modules/test_verify_after.py` asserts the on-disk map verifies in whichever legal state it is.
- **Fix (u07 live_fields_reader.py).** `rows_from_read` refused the rail's BARE record array ("customFields read is not a JSON object") while `anthology_registry.CafClient.list_custom_fields` returns exactly that array -- the list-vs-dict contract mismatch that HELD every live run (756 rows read fine, the reader rejected the shape). Both shapes now parse to the same inventory; the self-test fixture matches reality (envelope AND bare array) and the malformed set no longer counts a bare array as malformed.
- **Fix (u08_u09 dropdown_module.py).** The picklist check read `options` off the LIST rail, which carries no options key for any field (measured 0 of 756 on the live box), so every live run recorded "carries no options list". The options are now read from the SINGLE-FIELD GET (`GET /locations/{id}/customFields/{fieldId}` -> `picklistOptions`), one paused read per dropdown field (`PICKLIST_READ_PAUSE_S`), never a sweep; an inline `options` is still honored (fixture/legacy compatibility). `anthology_registry.CafClient.get_custom_field` (+ the rail fallback client's read-only twin) is the new single-field surface, and `CafClient.list_custom_fields` also tolerates a bare-array body.
- **Tests.** Self-tests extended: live_fields_reader (bare-array golden, 8 malformed refusals), fields_check (14 fixtures, stamped-map both ways, deleted inventory row), verify_after (both stamp states), dropdown_module (23 fixtures, single-field picklist PASS / diverged FAIL / absent FAIL, exactly one single-field read per dropdown), registry (template-shape law + normalized temp fixtures). Verified: pristine tree PASS, stamped tree PASS, and a corrupted value or a deleted key in field-map.json still fails verify (rc 4).
- ENGINE-MANIFEST.json is in the ENGINE-PIN set, so ENGINE-PIN.sha256 was restamped with `verify.sh stamp-pin`.
- skill-version v1.0.13 -> v1.0.14.
### v1.0.11 -- INF002 credential gate asks the shared lookup (2026-10-08)

- **Change.** Credential gate asks the shared lookup when its own stores lack the Convert and Flow location id or token (every store and name; pit- token to its location through the GHL API). install.sh installs with a note when only the Convert and Flow pair is missing (INF002 C).

### v1.0.8 -- feat(kie): the cover render runs on the Skill 74 transport (2026-10-06)
- **Change.** `scripts/cover_render.py` (S7 render leg) no longer carries its own KIE HTTP client. Submit, wait and download are the CLI of Skill 74 (`74-kie-live-adapter/scripts/kie_live_adapter.py submit | wait | save --mode active --json`), found as a sibling skill folder; the key travels in the child environment only. If Skill 74 is not installed the render HOLDS (exit 3, `held_reason` `kie_transport_missing`); there is no fallback client.
- **Policy kept here.** The GPT-image-2.5 text-to-image model, the 2:3 portrait override and landscape refusal, the four named styles, the result-host allowlist (now passed to Skill 74 as `--allow-host`), the browser User-Agent the result CDN requires (now `--user-agent`, an option added to Skill 74 v1.1.1 for this), the render-state sidecar and resume, the PNG read-back that proves a portrait file, and the exit 0/2/3 contract and held reasons.
- **Removed (duplicate KIE client).** `_request` and `_Resp` (own urllib calls), `_kie_headers`, `_create_task` (own createTask POST), `_poll_record_info` (own recordInfo loop), the own result download, `_extract_result_urls`, and the createTask, recordInfo and credit path constants and the default KIE host. `--base-url` and the `KIE_BASE_URL` label now only matter for a localhost test mock (Skill 74 owns the KIE host and refuses any other).
- **Tests.** `--self-test` now drives the whole render through an injected Skill 74 stub (submit, wait, save order; browser agent and allowlist arguments; idempotent replay; resume without re-submit; typed holds for 402, 401, network, timeout, task failure, off-list host). New `tests/test_cover_render_kie74.py` runs the REAL Skill 74 CLI against a local mock whose CDN returns 403 to urllib's default agent (proves the browser User-Agent reaches the download), plus the landscape, off-list host, credits and missing-transport cases and a guard that the module holds no KIE client.
- No ENGINE-PIN-covered file touched; ENGINE-PIN.sha256 unchanged.
- skill-version v1.0.7 -> v1.0.8.

### v1.0.7 -- JUDGE fallback chain: one-main-model boxes install (2026-10-02)
- **Fix (root cause, preflight.sh).** Skill 59's install failed closed (exit 2, AF-AE-JUDGE-INDEPENDENCE) on any box whose configured models collapse to one main model: JUDGE auto-resolved onto the SAME model as HEAVY-WRITER, and preflight refused -- even when the box carried a working DeepSeek Flash or Agnes key. Resolution now walks the standing fallback order when the AUTO-resolved JUDGE primary collides with the HEAVY-WRITER primary: (1) DeepSeek Flash on Ollama Cloud, (2) DeepSeek Flash on OpenRouter, (3) DeepSeek Direct (deepseek-flash), (4) Agnes. First provider the client has BOTH configured (their OWN inventory) AND keyed wins; a rung whose model IS the writer is skipped and the walk continues; the client's own resolved links stay behind it as ordered fallbacks; no provider outside the four is ever added. Identifiers resolve from the fleet's own classifier (shared-utils/select_model.py) against the client's own inventory -- never invented. An explicit JUDGE owner_pins entry is never silently rewritten (a pin collapsing JUDGE onto the writer still fails closed). No rung both configured and keyed -> the old fail-closed refusal stands.
- **Tests.** New `tests/test_judge_fallback_chain.py` (10 checks): first available rung wins; an earlier rung beats a later one; an unkeyed provider is skipped; the writer's own rung is skipped; the fallback map still passes deny / residual-placeholder / --check; an explicit colliding JUDGE pin still fails closed; the HEAVY-WRITER chain is untouched. Falsification control: swapping rungs 2<->3 flips the winner and fails the suite (order-bound, not order-tolerant). Existing `tests/test_model_map_resolution.py` stays 15/15; `tests/unit/updater-preserves-skill-box-state.test.sh` 39 passed / 0 failed.
- No ENGINE-PIN-covered file touched; ENGINE-PIN.sha256 unchanged.
- skill-version v1.0.6 -> v1.0.7.

### v1.0.3 -- ISSUE-08: cloud-tagged model ids resolve; owner pins survive a roll; the gate-token secret is generated (2026-09-17)

- **Fix (root cause, shared-utils/select_model.py).** Every Ollama chain pattern was anchored `^ollama/...(?::cloud)?$`, so the model ids the fleet ACTUALLY runs matched NOTHING: date-tagged cloud builds (`ollama/deepseek-v4-pro:0813-cloud`, `ollama/kimi-k2.6:0711-cloud`, `ollama/deepseek-v4-flash:0731-cloud`) and any `ollama-cloud/` prefixed id. `tier_of_model` already accepted both shapes; the chain regexes were never brought to that contract. Two anchors now carry it: `_OLLAMA` (the `ollama/` or `ollama-cloud/` prefix) and `_CLOUD_TAG` (no tag, `:cloud`, or a compound `:<variant>-cloud` tag). KIMI_OLLAMA, DEEPSEEK_PRO_OLLAMA, DEEPSEEK_FLASH_OLLAMA and MINIMAX_OLLAMA are rebuilt on them, keeping group(1) as the family version so highest-version-wins is unchanged, and a family SUFFIX still never fills its base slot (`ollama/kimi-k2.7-code:cloud` is not the Kimi chat model). New GLM_OLLAMA slot for GLM on Ollama Cloud (`ollama/glm-5.3:cloud`), placed in CHAINS mid after MINIMAX_OLLAMA. FORBIDDEN_PREFIXES untouched (byte parity with the Command Center TypeScript twin).
- **Cascade closed.** With every Ollama slot empty, `59-anthology-engine/preflight.sh` client_best() fell from heavy to mid, HEAVY-WRITER and JUDGE both resolved to the same model, AF-AE-JUDGE-INDEPENDENCE failed closed exit 2, and install.sh reported it as GATE 1b MISSING PREREQUISITE. Reproduced at head and proven fixed: a config of six real cloud-tagged ids now resolves rc 0 with HEAVY-WRITER and JUDGE on different provider/model pairs.
- **New: `_best_match_in_position` provider guard.** An optional `providers` key on a chain entry constrains which provider prefixes its provider-verified (F31 inventory) pass-1 match may carry. Two slots can share one family across providers (Ollama Cloud GLM and OpenRouter GLM are both family `glm`), and a family-only pass 1 would let the Tier-1 slot claim a Tier-2 slug and mislabel it. An entry with no `providers` key behaves exactly as before.
- **New: owner pins (preflight.sh RESOLVE).** RESOLVE rewrote model-map.json unconditionally and update-skills.sh re-runs preflight on every roll, so a hand-tuned chain was clobbered by the next update. A top-level `owner_pins` object in an existing model-map.json now maps a role (HEAVY-WRITER, LIGHT, JUDGE, LONGCTX) to one of the CLIENT's OWN model ids. Each pin passes the SAME checks an auto-resolved link passes (Anthropic-deny, to_link provider support, membership in the client's own openclaw.json inventory), takes ORDER 1 of that role's chain with the auto-resolved links kept behind it as ordered fallbacks and the template maxTokens moved onto it, logs `owner pin honored: <role> -> <id>`, and is carried forward verbatim so the next roll honors it again. An invalid pin FAILS CLOSED (exit 2, AF-AE-UNRESOLVED-MODELMAP) naming the role; never silently dropped. IMAGE is a Kie cover route and is not pinnable. An UNREADABLE existing map is not fail-closed: it self-heals exactly as it did before pins existed, with a loud warning that any pins it carried are gone. Pins apply BEFORE the independence invariant, so a pin that collapses JUDGE onto HEAVY-WRITER is caught at resolve, not mid-run at S9 Gate B. Documented in INSTALL.md section 5a and the model-map template schema note.
- **New: install.sh STEP 3 generates ANTHOLOGY_GATE_TOKEN_SECRET.** It is a REQUIRED family of caf_credential_gate.py, but the only generator was provision-anthology-client.sh step 7, which runs AFTER the bootstrap, so a fresh box always failed STEP 3 until someone hand-generated the value. STEP 3 now asks caf_credential_gate.py itself whether the label resolves (its own `--json` resolution over the live process env plus every client env store, so there is ONE definition of SET), and when it does not, generates `openssl rand -hex 32` straight into the gate's OWN first canonical store at 0600. The value never reaches stdout, a shell variable, the process table, or the log; the step logs only `generated ANTHOLOGY_GATE_TOKEN_SECRET (value not shown)`. Idempotent: an already-resolving secret is left untouched and nothing is appended; a store with no trailing newline is not spliced.
- **Tests.** `tests/unit/model-selector.test.py` 26 -> 37 (new TestOllamaCloudIdShapes: date tags, size tags, the ollama-cloud prefix, the GLM slot, the code-variant exclusion, highest-version across tag shapes, the provider guard, and a full real-fleet inventory resolving heavy/mid/fast to three distinct models). `59-anthology-engine/tests/test_model_map_resolution.py` 8 -> 15 (the real-fleet end-to-end case plus owner-pin survival, the forbidden pin, the out-of-inventory pin, the unknown-role pin, the pin that breaks judge independence, and the unreadable-map self-heal). The six defect-covering 59 tests were proven to FAIL against the pre-fix files and pass after.
- skill-version v1.0.2 -> v1.0.3. No ENGINE-PIN-covered file touched (anthology-engine-entry.sh, ENGINE-MANIFEST.json, and the four guard scripts are byte-identical), so ENGINE-PIN.sha256 is unchanged.

### v0.1.27 -- U15 absorb: 10 live fields absorbed into the contract, 28→38 (2026-08-13)

- U15 (Trevor GO "let's absorb"; delete disproven by the live reference check — 7 of 10 load-bearing, so all 10 kept per "Are they harming anything?"): config/field-map.json carries the 38-key contract (36 LARGE_TEXT + 2 SINGLE_OPTIONS: the U8 cover choice + the U15-absorbed review decision), with the review_decision_field MAP-OWNED block; every contract-count pin swept across 17 files (u07/u02/u03/u20 modules, provision scripts, the qc-snapshot gates, docs) — 28→38, 27+1→36+2, 14→19 everywhere, residual sweep CLEAN.
- Snapshot re-cut through the Firebase-JWT rail: fixtures/snapshot/anthology-engine-v1.0.0.json counts 38/4/8/4/8, 8 release workflows (6 trigger_active True / 2 False — Final Chapter + Book Delivered OFF per the Section C design), sha256 d266c5e5a7780794c8fb33312ec6c8128a2347120436bfe021833b114c20d9c4.
- Gates: qc-snapshot-contract.sh PASS, qc-snapshot-fixture.sh PASS, verify.sh PASS (ENGINE-PIN intact — prose files outside the 6-file pin); pytest 418 passed / 1 pre-existing KIE image-tier failure (proven pre-absorb); 126 u07-module tests PASS. ENGINE-PIN.sha256 re-pinned 1750afa98f67f32e798bd37e5a8570e07a9136e3c901ba8fb611a0821d1cf975 (skill-version bump 0.1.25→0.1.27: skill-version.txt + ENGINE-MANIFEST.json skill_version + SKILL.md frontmatter, then verify.sh stamp-pin). Nothing written to GHL; nothing deleted on GHL. Fresh-import re-verify into a throwaway sub-account remains the U15 box's own completion clause — named, not claimed.
- skill-version 0.1.25 -> 0.1.27

### v0.1.26 -- U10/U13 Trevor gate: the workflow-template BUILD is --execute-gated (2026-08-11)

- Fix (QC finding 5): scripts/build_anthology_workflows.py -- the BUILD (13 template documents + the manifest-pending stage) is the family's ONE write surface and it is now Trevor-gated: a plain `build` WITHOUT --execute is a usage STOP (exit 2, AF-AE-U10-U13-NO-EXECUTE) that writes NOTHING -- never a silent rewrite; WITH --execute the build generates, validates, writes the 13 files, and stages manifest-pending/u10_u13.json exactly as before. The gate lives at the CLI surface (the same main() the operator runs), is pinned by the offline self-test (the battery drives a bare `build` into a temp --out and asserts exit 2 plus zero bytes written in both the temp dir and scripts/u10_u13_workflows/ -- a refused build that writes anything is an exit-4 self-test FAIL), and is mirrored in the family data (docs_workflows.AF_CODES / EXIT_CODES / DOCTRINE, main_skeleton plan note) plus the ENGINE-MANIFEST autofail table (AF-AE-U10-U13-NO-EXECUTE, 75 rows now; row 61 exit contract updated); ENGINE-PIN.sha256 re-stamped.

### v0.1.25 -- U10/U13 tooling: workflow-template assembly dispatcher (2026-08-11)

- U10/U13: scripts/build_anthology_workflows.py -- the WORKFLOW-TEMPLATE ASSEMBLY DISPATCHER assembled from the u10_u13_modules files (the family's 16-module catalog: main_skeleton dispatcher + copy_rules + webhook_body + the eleven catalog template generators w1..w12 + docs_workflows, PLUS the W6 release-outline generator that resolves the family's PENDING seat 13 -- 17 files on disk), imported BY NAME (importlib, never exec'd from a path; a missing module STOPS, never a silent skip). GENERATES the 13 workflow-template JSON documents OFFLINE to scripts/u10_u13_workflows/*.json (one file per seat 1..13; seat 12 Anthology Intake Fire is DOCUMENTED, never generated -- its template is the live webhook-to-route mapping owned by the U02/U05 tooling), every file validated before it is written: trigger type present, the EMAIL + SMS action pair on every client-facing seat (the w12 Chapter Approval Ready producer notification is EMAIL ONLY by the family law), zero banned byline actors (editors never AI), zero em-dashes, zero code fences, zero secret-shaped fragments, the per-stage PDF view + Doc edit link pair (and SMS link) inventory present on the assembly record, and the webhook url + Authorization header riding ONLY the REPLACE-ME location custom-value merges -- never a real URL, never a real token, never a form id VALUE (masked markers only). OFFLINE BY CONSTRUCTION: no network, no credential, nothing ever sent -- the BUILD (13 files + the manifest-pending stage) is the family's ONE write surface and it is Trevor-gated: without --execute it is a usage STOP (exit 2, AF-AE-U10-U13-NO-EXECUTE) that writes nothing, never a silent rewrite; a live-verify request is a usage STOP (exit 2, AF-AE-U10-U13-OFFLINE), never a silent network probe. The generated documents are the contract-description DATA for the Skill 44 caf build rail (config/anthology-snapshot-contract.json workflows.release_notifications + tag_to_notification), never an n8n/GHL workflow JSON export (scan-no-json-exports.sh stays CLEAN over the generated directory -- proved by the self-test). Self-test = every module's own golden PASS / attack FAIL + the skeleton dispatcher battery + the docs drift gate + the 13-file validation + the Trevor-gate refusal (a bare `build` exits 2 and writes nothing; exit 4 on any failure). --dry-run (offline plan) and --self-test are OFFLINE -- no token, no network. After a PASS the tool writes manifest-pending/u10_u13.json (fail-closed: FAIL/HELD/STOP writes nothing).
- Fix: u10_u13_modules/w7_release_chapter.py Anthropic-guard violation (guard-no-anthropic-runtime.py AF-AE-ANTHROPIC) -- the BANNED_WORDS tuple carried the bare quoted scalars "claude" / "anthropic" with no enforcement-context marker the static gate recognizes, so the deny definition itself was flagged (exit 4). Renamed to DENY_WORDS (the deny-symbol naming the guard's enforcement-context allowlist recognizes); the guard now scans CLEAN over the whole u10_u13_modules tree, and the module's own self-test still PASSes.
- ENGINE-MANIFEST.json row 61 (build_anthology_workflows.py, authored_by U10/U13) + AF-AE-U10-U13-ASSEMBLY-INCOMPLETE / AF-AE-U10-U13-OFFLINE / AF-AE-COPY-LAW / AF-AE-TEMPLATE-ATTACK autofail entries (44 rows now); ENGINE-PIN.sha256 re-stamped; skill-version 0.1.24 -> 0.1.25

### v0.1.24 -- U07 tooling: live field-map compliance dispatcher (2026-08-11)

- U07: scripts/provision_fields.py -- the LIVE FIELD-MAP COMPLIANCE DISPATCHER assembled from the u07_modules files (main_skeleton dispatcher + fieldmap_loader + live_fields_reader + missing_finder + type_checker + byte_verifier + golden_all_present + the two attacks attack_missing_14 / attack_text_drift + house_rules + example_usage + docs_u07 + the empty package init + the three sibling pytest batteries test_missing_finder / test_type_checker / test_byte_verifier), imported BY NAME (importlib, never exec'd from a path; a missing module STOPS, never a silent skip). Gates the MASTER-SPEC U07 LIVE CUSTOM-FIELD INVENTORY LAW: every one of the field-map's 28 contact custom fields must be present on the Convert and Flow location by byte-exact derived key at its byte-exact declared data type -- 27 LARGE_TEXT free-text fields (the every-text-input-field-is-multi-line law, PRD Gap G11) plus the ONE SINGLE_OPTIONS cover-choice field (contact.anthology_cover_choice) carrying exactly the four named cover styles byte-exact in order (Signature / Bold Editorial / Fine Art / Pure Type) -- and CREATION is the Trevor-gated --execute ACTION of the family. Live gates in the FIXED order: the 28-key field-map contract gate (fieldmap_loader; a map that drifted from its own contract is a STOP, never a blind load), the golden all-present census (golden_all_present; absent / renamed / duplicated / foreign / wrong-size / malformed listing REFUSED exit 5, never a blind pass; the WRITE ACTION provision is --execute-gated), the two attack boundaries (the missing-14 deep strict-subset read and the one-TEXT-drift inventory each MUST fail their byte-exact judge exit 5 with the golden control PASSING -- the pass/fail splits discriminate the boundaries, never a broken instrument), the ONE PIT-gated live read (live_fields_reader via GET /locations/{locationId}/customFields, the W0.5-verified rail; an EMPTY field set is a truthful PASS, a malformed read is HELD exit 3; read-only by construction), the missing-field presence law (missing_finder; without --execute a location with missing fields is a STOP exit 2 that lists them; name-squat drift is a MISMATCH exit 5, never created), the live type law (type_checker; a live field of the WRONG type is never re-created and never re-typed -- a FAIL exit 5), and the post-create read-back (byte_verifier; the SAME live read the create used, re-read and confirmed byte-exact; the verify ACTION is Trevor-gated and READ-ONLY). CREATION IS TREVOR-GATED: a CREATE ACTION without --execute is a STOP (exit 2, AF-AE-U07-CREATE-NO-EXECUTE), never a silent no-op and never a silent create; even WITH --execute creation is create-only-missing with a byte-exact read-back -- a field already present live is verified, never re-created. Credential/location resolved BY LABEL never printed; CAF_BROWSER_UA on every request (CF 1010); bare 401/403 HELD exit 3, never mislabeled as scope. Self-test = every module's own golden PASS / attack FAIL (both U07 attacks REFUSED with their golden controls PASSING) + the dispatcher battery + the field-census law gate + the three sibling pytest batteries (exit 4 on failure). --dry-run (offline plan) and --self-test are OFFLINE -- no token, no network. After a PASS the tool writes manifest-pending/u07.json (fail-closed: FAIL/HELD/STOP writes nothing).
- Fix: u07_modules/attack_text_drift.py self-test drift fixtures now DEEP-copy the shared ATTACK_RECORD rows ([dict(r) for r in ...]) -- the double-drift / cover-drift / wrong-direction-swap fixtures previously mutated the module-level record in place via shallow list copies, so a second battery run in the same process (the dispatcher's contract) saw 3 TEXT rows instead of 1 and failed with "the attack must drift EXACTLY one key". The fixture is now idempotent (a battery that poisons its own module is a broken instrument).
- ENGINE-MANIFEST.json row 59 (provision_fields.py, authored_by U07) + AF-AE-U07-CREATE-NO-EXECUTE and AF-AE-FIELD-KEY-MISMATCH autofail entries (39 rows now); house_rules / docs_u07 mirrored (the family row PENDING set is now empty; U07_MANIFEST_ROW = 59); ENGINE-PIN.sha256 re-stamped; skill-version 0.1.23 -> 0.1.24

### v0.1.23 -- U02 tooling: GHL template live re-verify (2026-08-11)

- U02: scripts/live_verify_template.py -- live re-verify of the operator's OWN Anthology Convert and Flow TEMPLATE location (2HIKGNgsixWx0yds7Qnx) against the engine's sources of truth, documenting every delta as JSON output. The live READ is GHL-gated; the tooling ships now. Verifies EVERY item of the MASTER-SPEC U02 ALREADY-DONE list: pipeline name BYTE-EXACT "Anthology Engine" + nine stages BY NAME IN ORDER with contiguous positions (MASTERDOC floor 11 find-and-bind is BY NAME); 28 custom fields BYTE-EXACT vs config/field-map.json provisioning.fields (27 LARGE_TEXT + 1 SINGLE_OPTIONS cover choice, options drift fails); the four location custom values as REPLACE-ME placeholders (a real-looking value REFUSES -- never-a-real-token); forms count + field mapping (1 universal author-intake + 3 contract-bound gate forms, universal hidden fields contact_id/anthology_id/stage); the eight release-notification workflows in the folder "Anthology Engine" with contact_tag triggers ACTIVE on their contract tags; Intake Fire trigger scope (route-template 'anthology-intake' mapping + the {{ custom_values.anthology_webhook_url }} merge target, no workflow inlining a real URL past the box route). Workflow/forms live reads ride the internal rail (Firebase refresh token BY LABEL); without it those items are DEFERRED and the aggregate is fail-closed (exit 5) unless --allow-deferred -- never fabricated. PIT + refresh token resolved BY LABEL never printed; CAF_BROWSER_UA on every request (CF 1010); bare 401/403 HELD, never mislabeled as scope. Self-test = golden + 16 attack fixtures (mutation proof, exit 4 on failure).
- ENGINE-MANIFEST.json row 54 (live_verify_template.py, authored_by U02) + AF-AE-TEMPLATE-* autofail entries (PIPELINE-MISSING / STAGE-DRIFT / FIELD-MISSING / KEY-MISMATCH / CUSTOM-VALUE-REAL / INTAKE-FIRE); ENGINE-PIN.sha256 re-stamped; skill-version 0.1.22 -> 0.1.23

### v0.1.22 -- U23 tooling: GHL-gated SMS phone provisioner (2026-08-11)

- U23: scripts/provision_sms_phone.py -- LeadConnector SMS phone provisioner for the client's Convert and Flow location (GET /phones/numbers first, provision only when NO SMS-capable number exists -- idempotent no-op on already-provisioned, never a second number; bounded send-test-message verification, HELD never a false pass). The provisioning ACTION is GHL-scope-gated: the module NEVER POSTs without --execute (AF-AE-PROVPHONE-NO-EXECUTE, exit 2); --dry-run and --self-test are OFFLINE; credential labels resolved via anthology_registry (never printed); scope-vs-edge-block discrimination held on every read AND write (bare 401/403 is HELD, never mislabeled as a scope problem); exit-4 self-test with golden + attack listings (unmarked SMS entry never silently trusted), create/verify refusal ladders, read-back mismatch exit 5.
- ENGINE-MANIFEST.json row 53 (provision_sms_phone.py, authored_by U23); ENGINE-PIN.sha256 re-stamped; skill-version 0.1.21 -> 0.1.22

### v0.1.21 -- unit batch U16/U17/U19 QC-gap fixes (2026-08-11)

- U16: snapshot_cut REPLACE-ME custom values are CONTRACT-DRIVEN (key set + secret flags from anthology-snapshot-contract.json location_custom_values.required, never a hardcoded tuple); the extraction gate runs BOTH directions like the fieldKey gate (missing contract key -> SnapshotMissing, renamed/extra/real-valued key -> KeyMismatch) -- a contract key rename FAILS the cut instead of silently dropping the key. New attack fixtures custom-value-key-renamed / custom-value-extra; self-test FAILURE is exit 4 (enforced violation), never 'unexpected error'.
- U16: copy_qc_workflows deliverable_fields drift lock -- every contract release_notifications link field (email_link_fields AND sms_link_field) must resolve into field-map deliverable_fields by bare key before any export is judged; unresolved keys are a located FAIL of the stage_links check, exit 4 (AF-AE-COPY-FIELD-DRIFT), naming the contract row + missing field; block-vs-inventory cross-check catches the one-sided re-key the union would mask. Self-test force-observes the rename attack.
- U17: qc-snapshot-fixture pins ENGINE-MANIFEST stage NAMES byte-exact (S0..S9, the ten dispatchers' STAGE_NAME constants) -- a manifest-name rename previously passed the gate; --self-test force-observes both directions (untouched PASS, S8-name tamper DRIFT). verify.sh now runs the drift gate + its mutation self-test on every self-verify (exit 4 on DRIFT).
- U19: provision_snapshot_import / push_snapshot_to_subaccounts self-test FAILURE is exit 4 (AF-AE-SNAPIMPORT-* / AF-AE-SNAP-PUSH-*), never exit 1; push gains a first-check field-map<->contract coherence assert so a tampered map cannot self-confirm.
- U19: operator-probe report self-signature (deterministic sha256 chain over report body + state ledger, digests only) + --verify-report (VALID 0 / INVALID 4; refuses a DEFERRED check without the deferred-live note); report always carries the stage-level note; committed report re-persisted signed (02:07Z, repo-relative state_dir); probe-run/state/ gitignored.
- U19: E10 engine-script-drift baseline re-stamped for the four shared scripts changed on main history after the baseline was frozen (58-podcast delivery_report 574d89bd + guard-no-anthropic-runtime 9ab5ce73, 59-anthology alert-dedup + delivery_report 33e2dbed) -- the committed baseline was stale and failed the drift guard on an untouched tree.
- ENGINE-MANIFEST.json rows 45/46/49 exit-4 contracts; ENGINE-PIN.sha256 re-stamped; skill-version 0.1.19 -> 0.1.20

### v0.1.20 -- unit batch U16/U17 (2026-08-11)

- U16: client-box snapshot IMPORT + fieldKey re-verify -- provision-anthology-client.sh step 7.5 now runs provision_snapshot_import.py (NEW-2) BEFORE the verify/fill/stamp tail (idempotent GET-check-by-name, PUT snapshot.override with the agency PIT, bounded snapshot-status poll, resolved field-map + provision_report.json); fixture from --snapshot-fixture / ANTHOLOGY_SNAPSHOT_FIXTURE / the repo fixture, absent fixture + push required STOPS fail-closed AF-AE-SNAPIMPORT-NO-FIXTURE; verify/fill tail re-verifies every fieldKey (anthology_registry.py verify-fields, all 28 keys byte-exact, exit 5 on any unresolved/mismatch) before stamping snapshot-version.json. references/anthology-snapshot-guide.md rewritten to the box-side import model.
- U17: ship the versioned snapshot fixture fixtures/snapshot/anthology-engine-v1.0.0.json + scripts/qc-snapshot-fixture.sh CI drift gate (every fieldKey / pipeline-stage name / form-field name byte-exact vs config/field-map.json + ENGINE-MANIFEST.json; exit 0 agree / 1 DRIFT / 2 gate went blind)
- U18 (operator probe): persist the operator probe run artifact probe-run/reports/PROBE-REPORT.json (verdict PASS, one complete S0-S9, 2026-08-11T01:10:44Z)
- ENGINE-MANIFEST.json row 52 (qc-snapshot-fixture.sh); ENGINE-PIN.sha256 re-stamped; skill-version 0.1.18 -> 0.1.19

### v0.1.19 -- unit batch U18/U21/U25/U26 (2026-08-10)

- U18: one-complete-S0-S9 operator probe (probe_e2e_test.py, NEW-4, 38-check self-test)
- U21: confirm-then-pull Doc read-back -- gate_engine pullback-revalidate callback + prove_aw_doc_pullback.py prover (NEW-5, advisory never blocking, Trevor D3)
- U25: n8n Drive broker create_book_tree FAILS CLOSED -- producer editor share not optional (422 up-front email gate, 502 on double share failure, 200 only when the share is confirmed; the 200-with-warning contract is removed)
- U26: operator snapshot + CC-door toolchain -- snapshot_cut (NEW-1), provision_snapshot_import (NEW-2), push_snapshot_to_subaccounts (NEW-3), copy_qc_workflows (NEW-6), guard_cc_anthology_door (NEW-7)
- ENGINE-MANIFEST.json rows 45-51 + AF-AE-SNAPSHOT-KEY-MISMATCH / AF-AE-SNAPSHOT-EMPTY; ENGINE-PIN.sha256 re-stamped; verify.sh manifest-parse hardening + enforcement-set DRIFT recompute; skill-version 0.1.17 -> 0.1.18

### v0.1.18 -- QC-cycle-2 FIX-1: broker create_book_tree fails closed (2026-08-10)

U25 fail-closed for the n8n Drive broker's `create_book_tree` (the producer editor
share is NOT optional):

- `scripts/drive_adapter.py::broker_create_book_tree` now raises `DependencyError`
  when the broker response carries `producer_editor_shared != true`, a
  `warning.code == "producer_editor_share_failed"`, or an unconfirmed `ok` -- the
  engine never receives a book tree the producer cannot edit (was: 200-with-warning
  accepted silently).
- `config/n8n/anthology-drive-broker.workflow.json` (now 54 nodes):
  - `Authorize & Dispatch` rejects `create_book_tree` up-front with **422**
    `producer_email_not_shareable` when the producer email is not a Google
    Workspace / Drive-shareable account (no half-provisioned trees).
  - `Build Response` + new `Share Confirmed?` IF gate: a double share failure now
    responds **502** `producer_editor_share_failed` through Respond Rejected; a 200
    is returned ONLY when the share is confirmed. The 200-with-warning contract is
    removed.
- Tests: `tests/test_drive_broker.py` gains fail-closed DependencyError cases (+
  happy-path guard); `tests/test_drive_broker_workflow.py` asserts the 422 gate and
  the Share Confirmed? non-200 wiring.
- `config/n8n/README.md` Contract section documents the fail-closed contract.

### v0.1.17 -- warfix batch 6 (2026-08-03)

Re-stamped ENGINE-PIN.sha256 (verify.sh stamp-pin). Batches 4 and 5 bumped the pinned
ENGINE-MANIFEST.json without re-stamping, so GATE 3 (AF-AE-HASH-PIN) failed on main.
Pin now matches the enforcement set; entry --plan GATE 3 passes.

### v0.1.16 -- warfix batch 5 (2026-08-03)

Landed FIX-4 (GHL-PIT): internal-rail fallback wired into probe_write_scope/provision_pipeline;
PIT_LABELS byte-identical (5 labels) across registry/caf_delivery/gate. Probe now reads the
client's pipeline via the internal rail when the public GHL v2 surface is edge-blocked (HTTP 403),
using the client's existing Firebase refresh token + the GHL Firebase web-app key restored to the
secrets file per the original design.

### v0.1.15 -- warfix batch 4 (2026-08-02)

Landed 2 more Skill 59 warfix fixes (operator-driven recovery):
FIX-17 (ENV-ONLY, store-aware adapters; store fallback blocked for explicit-environ self-tests), FIX-21 (A5-CAP, cross-process fcntl.flock per-provider concurrency cap + preflight CONCURRENCY ADVISORY).

### v0.1.14 -- warfix batch 3 (2026-08-02)

Landed 4 more Skill 59 warfix fixes:
FIX-20 (model_router retry-with-backoff on transient failures), FIX-30 (install.sh honest ready-PENDING-provisioning), FIX-7 (ENGINE-PIN.sha256 shipped, AF-AE-HASH-PIN gate armed), FIX-24 (all 42 scripts accept --self-test standalone + positional aliases).

### v0.1.13 -- warfix batch 2 (2026-08-02)

Landed 3 more Skill 59 warfix fixes:
FIX-11 (S9 assembly hermetic per-run frozen chapters + distinct FROZEN-MISSING), FIX-12a (participant preview: cmd_status emits outline_text + preview_urls), FIX-14 (gate_engine deep-links point at /participant/<token> + /workspace/anthology).

### v0.1.12 -- warfix batch 1 (2026-08-02)

Landed 20 Skill 59 warfix fixes (wave 1, batch 1):
FIX-1 (Firebase key removed, label-based + fail-closed), FIX-2 (GATE-TOKEN-SECRET provisioned + documented, required), FIX-3 (n8n Drive Broker reconciled: shipped 53-node asset sole active on anthology-drive), FIX-5a (mc_board surfaces 409 distinctly), FIX-6 (SKILL.md frontmatter block scalar), FIX-8 (exceptions selftest 25/25 + standing-gate 3-tier), FIX-9 (install.sh honors gate exit codes), FIX-10 (IMAGE tier gated on KIE_API_KEY), FIX-13 (unreported model = trust failure), FIX-15 (manifest version 3-way check), FIX-16 (inventory +5 scripts), FIX-18 (Airtable docs), FIX-19 (cc-compat Skill 59), FIX-23 (strike-alert failing checks), FIX-25 (distinct participant-key exit), FIX-26 (set -uo comment convention), FIX-27 (subprocess timeouts), FIX-28 (cc-prod probe), FIX-29 (CONTROL-file substitution note), FIX-31 (allowlist reconciled).

# Anthology Engine (Skill 59) -- Changelog

### FIX-15 -- version drift repair: ENGINE-MANIFEST skill_version synced to 0.1.11; verify.sh cross-checks skill-version.txt == SKILL.md == ENGINE-MANIFEST, exit 4 on drift (skill-version 0.1.10 -> 0.1.11, 2026-08-02)

### T2-05 -- one durable run directory across the authoring stages: S2 could never reach tone authoring (skill-version 0.1.9 -> 0.1.10, 2026-07-21)

Every stage dispatcher resolved its OWN working directory:

    d = SKILL_DIR / "state" / "runs" / STAGE / safe        # s0, s1, s2, ... s8

and then handed exactly that directory to the downstream authoring core:

    bash 54-anthology-writer/anthology-entry.sh --run-dir <that dir> --upto <PHASE>

`54-anthology-writer/run_anthology.py::run()` walks `PHASE_ORDER` from `P0-INTAKE`
on EVERY invocation and fails closed at the first phase whose required preflight
checker rejects the run dir. The artifacts those early gates read --
`working/intake.json`, written only by `stage_s1_avatar._write_intake_bridge`, and
`working/avatar.md`, written by the S1 Layer-1 call -- landed in the **S1**
directory. A normal S2 dispatch therefore handed Skill 54 an **empty** directory
and stopped at `P0-INTAKE`, before tone authoring began. Every later stage had the
same shape, and `stage_s9_assembly.py` read frozen chapters from a hardcoded
`state/runs/s5/<safe>/working/chapter.md`.

**The fix:** one canonical per-participant directory,
`state/runs/participants/<safe_key>`, resolved identically by `s0` through `s8`,
and read by the new module-level `stage_s9_assembly.participant_chapter_path()`.
`"participants"` is a fixed literal, never a stage name, so it can never collide
with the anthology-level assembly directory at `state/runs/s9/<anthology_id>` that
`gate_engine.py::_s9_run_dir` must keep resolving identically -- S9's own
`_run_dir_for` is deliberately unchanged.

**Both columns, measured on the branch** with
`59-anthology-engine/tests/test_stage_run_dir_shared.py`:

    stage scripts at origin/main  ->  0 passed, 5 failed
        "the authoring stages resolve 9 different working directories for one key"
        "Skill 54's P0-INTAKE gate rejected the S2 run dir: missing working/intake.json"
    stage scripts fixed           ->  5 passed, 0 failed

The suite drives Skill 54's **real** `P0-INTAKE` gate (`run_anthology._chk_intake`,
which shells the real `prove_aw_intake.py`) in BOTH directions: it must pass on the
shared directory and still fail on a directory that lacks the artifact. It is
hermetic -- each stage module's `SKILL_DIR` is redirected into a tempdir, so
nothing is written inside the checkout.

**A test that encoded the defect was tightened, not deleted.**
`tests/test_s9_assembly_runner_confirm_order.py` seeded frozen chapter bodies at
`state/runs/s5/<safe>/working/chapter.md` -- the stage-scoped layout -- and was
green throughout. Its three path literals now read
`state/runs/participants/<safe>/...`, and the module docstring says so, so a
regression back to a stage-scoped path turns that suite red as well. The literal is
deliberately spelled out rather than imported from `participant_chapter_path()`:
the fixture must not be produced by the code under test.

Full engine suite after the change: `171 passed`.

New CI guard: `.github/workflows/anthology-shared-run-dir-guard.yml`.


### GK-17/U79 (A7) -- the S0->mc_board silent mirror drop: root cause + a converging reconcile repair (skill-version 0.1.7 -> 0.1.8, 2026-07-16)

Root-caused the S0->mc_board silent-drop defect class (A7): `intake_router.py`'s
`spawn_stage_detached()` launches the rest of S0 (including the `mc_board.py
ensure` card mirror at `stage_s0_intake.py` WIRING[2]) as a fully detached,
fire-and-forget, never-retried subprocess. If that process dies before reaching
the mirror step, the participant's ledger row is already durably committed but its
board card is never created, and nothing surfaces the drop -- the webhook caller
already received `200 routed`. The only pre-existing recovery was the once-daily
`mc_board.py reconcile` tick, whose daily-tick wrapper (`reconcile_board()` in
`anthology-smoke-test.py`, finding A2) reported "reconciled" from the subprocess
exit code alone -- which `mc_board.py` always returns `0` for by design
(fail-soft), even when a subject could not actually be repaired. Detection (the
shipped v5.4.0 `checkAnthologyBoardProjection()` / `BoardDriftBanner.tsx` on the
Command Center side) and repair were never linked by any machine-checkable signal:
"detection is not repair," per the unit's own framing. Full trace with exact
file:line citations: `references/gk17-a7-selfheal.md`.

**The fix (ONB side only -- the CC-side banner wiring is a separate unit, see the
reference doc's "What is still owed"):** `mc_board.py`'s `cmd_reconcile` is
refactored into a pure `_reconcile_sweep()` helper that returns an explicit
`converged` boolean (true iff zero subjects ended the sweep `deferred`/`error`) --
the single source of truth for "did the repair actually converge," as opposed to
"did the subprocess merely exit 0." `anthology-smoke-test.py`'s `reconcile_board()`
now captures and reads that field back, reporting the daily tick's
`board_reconcile.status` as `"unconverged"` (never `"reconciled"`) when the sweep
ran but did not fully converge -- backward compatible: a legacy 2-tuple runner
(no stdout) still reports the pre-existing `"reconciled"` with `converged: None`
(unknown, never a false escalation).

Tests (all green, run foreground): `mc_board.py --self-test` extended for the
converged/unconverged/empty-sweep cases; `anthology-smoke-test.py self-test`
extended for the legacy-2-tuple and both new capture-runner cases (58/58 pass);
new `tests/test_a7_selfheal_reconcile.py` proves the GK-17 BINARY acceptance
scenario end to end against a stateful `FakeBoard` that dedupes by
`idempotency_key` exactly like the real Command Center route: an induced drop is
repaired within one reconcile pass with the already-mirrored participant's card
untouched, a second pass creates zero duplicate cards, and a deliberately-broken
repair path converges to `False` (the only condition a drift-detector banner
should escalate on) while a healthy subject in the same sweep still lands. Full
repo test suite (166 tests across `59-anthology-engine/tests/`) confirmed green
after this change. Rolled `skill-version.txt` / `SKILL.md` frontmatter /
`ENGINE-MANIFEST.json` `skill_version` 0.1.7 -> 0.1.8 per this repo's lockstep
precedent (commit `62daa0f3`).

### P3-03 QC fix-loop round 2 -- SKILL.md frontmatter `version:` lockstep (0.1.5 -> 0.1.7, 2026-07-12)

**FIX-LOOP addendum (round 2):** the round-1 fix-loop rolled `skill-version.txt`
0.1.6 -> 0.1.7 but left `SKILL.md`'s frontmatter `version:` at the stale `0.1.5`,
which put THIS skill's own directory in violation of the two mechanisms it ships
and relies on: `verify.sh`'s own "version agreement" check (`skill-version.txt`
must equal the `SKILL.md` frontmatter `version:`), which exited 4 with
`DRIFT: skill-version.txt=0.1.7 != SKILL.md=0.1.5`; and the repo-wide CI gate
`.github/workflows/skill-frontmatter-version-guard.yml`, which runs
`scripts/qc-assert-skill-frontmatter-version.sh` and named `59-anthology-engine`
in its INVARIANT VIOLATED output. Both are now confirmed clean for this skill:
`verify.sh` reports `PASS`, and the frontmatter gate no longer lists
`59-anthology-engine` among its violations. Per the same `62daa0f3` lockstep
precedent this changelog already invokes, and per SUPER-SPEC 2.6 (SKILL.md
frontmatter is a lockstep version marker alongside `skill-version.txt`): rolled
`SKILL.md` `version:` 0.1.5 -> 0.1.7 to match `skill-version.txt`.

Also rolled `ENGINE-MANIFEST.json`'s `skill_version` field (0.1.1 -> 0.1.7) for
full three-marker agreement. This third marker is pre-existing drift dating to
before this branch (it was never kept in lockstep with the other two), is not
read by `verify.sh`'s version-agreement check, and is not checked by any CI gate
found in this repo -- so it was not a QC blocker -- but the same lockstep
precedent applies to it once noticed, so it is rolled here for consistency.

Unrelated, pre-existing drift on 7 other skills (49, 50, 53, 54, 55, 56, 57) was
found by the same CI gate scan and is OUT OF SCOPE for this unit: none of those
skill directories were touched by this branch (confirmed via
`git diff main..HEAD --stat`), and the drift is present on `main` independent of
this branch's changes.

### P3-03 (c)4 -- G23 confirmed + regression-locked: MISSION_CONTROL_URL env resolution (skill-version 0.1.6 -> 0.1.7, 2026-07-12)

**FIX-LOOP addendum (2026-07-12):** the prior QC pass on this unit failed on two
items. (1) The sibling-parity sentence below was verified FALSE by reading all seven
`mc_board.py` siblings directly and has been corrected in place (see the
"Correction" paragraph). (2) `skill-version.txt` was left unbumped after this unit's
test-only + changelog-only change; this repo's own precedent (commit `62daa0f3`,
"scrub Airtable base-id-shape token from Skill 59 intake-transform comment" -- a
COMMENT-only diff -- still rolled `skill-version.txt` 0.1.0 -> 0.1.1 in lockstep)
establishes that ANY change to a skill directory rolls its `skill-version.txt` under
this repo's doctrine, with no test-only exemption on record anywhere in the repo.
SUPER-SPEC 2.6 ("changed skills roll their skill-version.txt") is read accordingly:
rolled here, 0.1.6 -> 0.1.7. (No `_index.json`/role-library `content_sha` restamp
is required -- this diff touches neither role-library content nor personas.)

SUPER-SPEC-2026-07-11 P3-03 (c)4 asked to confirm `mc_board.py` honors the
`MISSION_CONTROL_URL` env override before its `http://localhost:4000` default, and to
document that :4000 is the correct fleet-standard default. Read the resolution order
in `BoardConfig.__init__` (`mc_board.py`): the live-process env is consulted FIRST, in
priority order (an explicitly-named `board.base_url_env` config override, then
`MISSION_CONTROL_URL`, then `MC_URL`), THEN a literal `board.base_url` in config, and
`http://localhost:4000` fires only when none of those are present. **Confirmed
correct as shipped -- no code change was required.** This was previously untested:
added `tests/test_mc_board_base_url_resolution.py` (10 tests, hermetic, no network)
locking in the full precedence order, including a fail-first proof
(`test_env_priority_order_is_load_bearing`) that a naive "default/config-first"
resolver -- the regression shape G23 exists to prevent -- diverges from the real
`BoardConfig` on the exact case that matters (a live `MISSION_CONTROL_URL` override
present). **Documented:** `:4000` is the Command Center's pinned fleet-standard port
(per SUPER-SPEC 2026-07-11 G23, "correct per the :4000 pin"), so Skill 59's literal
default is correct as shipped; a box that legitimately runs the board on a different
port or host sets `MISSION_CONTROL_URL` (or `MC_URL`, or names its own env var via
`board.base_url_env` in `engine-config.json`) and that override is never shadowed.
**Correction (verified by reading all seven files directly, not by re-asserting a
prior claim):** this is NOT because "every box's `mc_board.py` sibling shares this
same default" -- that claim was false and has been removed. The `mc_board.py`
siblings in Skills 49 (`49-signature-funnel/scripts/mc_board.py`), 50
(`50-email-engine/mc_board.py`), 53 (`53-book-writer/scripts/mc_board.py`), 54
(`54-anthology-writer/mc_board.py`), 55 (`55-product-bio/scripts/mc_board.py`), 56
(`56-sales-page-assets/scripts/mc_board.py`), and 57
(`57-social-media-in-a-box/scripts/mc_board.py`) each read `COMMAND_CENTER_URL` or
`MISSION_CONTROL_URL` and, when NEITHER is set, disable the board entirely (a clean
no-op -- "board disabled (no-op); run continues", per their own comments) rather than
falling back to any `http://localhost:4000` literal. None of the seven siblings
defines that default. Skill 59's `http://localhost:4000` default is a deliberate
design difference (fail-open to the fleet-standard port instead of fail-closed to a
no-op), justified on its own by the :4000 pin -- not by sibling parity.

## Unreleased (2026-07-09)

Integration branch consolidating the Anthology Engine feature units (U5, U6, U7, U8,
U9, U10, U19, U20, U21) under one Unreleased heading. Version intentionally left
unbumped (see skill-version.txt / SKILL.md) until the release cut.

### E9: per-Doc Drive credential broker implemented end-to-end (skill-version 0.1.3 -> 0.1.4, 2026-07-11)

Closes the E9 gap where the per-Doc Google Drive broker path was unimplemented on pure
client boxes: `drive_adapter.broker_stub` raised "not yet implemented via the broker"
for the per-Doc ops and `drive-tree-provision.provision` raised in broker mode, so a
client box (which holds NO Google key) dead-ended mid-run at S0 (participant tree) and
S7/S8 (cover upload, Doc create/share, confirm-then-pull). Now the WHOLE S0..S8 Drive
path runs through the n8n credential broker.

Added / changed:
- `scripts/drive_adapter.py`: implemented the four per-Doc broker actions
  (`broker_create_doc`, `broker_upload_media` [`upload_pdf`], `broker_share`
  [`share_doc_edit`], `broker_pull_doc_text`) plus `broker_provision_participant_tree`
  (`create_participant_tree`). `deliver_doc` / `deliver_media` / `do_share` /
  `pull_doc_text` now SELECT the broker whenever `broker_configured()` (else the local
  SA on the operator's own box), normalizing every broker response to the local-SA shape
  so the stage runners consume either path identically. Split `_broker_post` into a
  classify-friendly `_broker_request` + the fail-loud `_broker_post`. Removed the
  `broker_stub`/`BROKER_STUB_ACTIONS` dead end; added `BROKER_DOC_ACTIONS`,
  `BROKER_PARTICIPANT_ACTION`, `BROKER_REQUIRED_ACTIONS`.
- SHORT preflight: `broker_capabilities()` + `broker_preflight()` + a `broker-preflight`
  CLI that probes the broker's `capabilities` (with a side-effect-free `probe:true`
  fallback for an older broker) and HOLDs (exit 3) naming any missing REQUIRED action.
  Wired into `provision-anthology-client.sh` STEP 5 so an under-provisioned (stale)
  broker HOLDs at provisioning by name (AF-AE-BROKER-ACTIONS-MISSING) instead of
  dead-ending mid-run.
- `scripts/drive-tree-provision.py`: the per-participant `provision` path is now brokered
  (`create_participant_tree`) instead of raising in broker mode.
- `config/n8n/anthology-drive-broker.workflow.json`: the route template now dispatches
  `create_participant_tree`, `create_doc`, `upload_pdf`, `share_doc_edit`,
  `pull_doc_text`, and `capabilities`/`probe` (via a Switch router). The per-Doc branches
  use Drive-scope-only endpoints (`files.create` + `uploadType=media` update +
  `files.export`), so the single Google Drive OAuth2 credential suffices (no Documents
  scope). Ships INACTIVE; operator imports/activates it (README updated).
- Tests: `tests/test_drive_broker_per_doc.py` (per-Doc routing, base64 relay, byte-exact
  pull, participant tree, preflight capability/probe HOLD-by-name) and
  `tests/test_drive_broker_workflow.py` (route-template structure/contract) added;
  `tests/test_drive_broker.py` stub assertion updated. drive_adapter + drive-tree
  self-tests extended.
- LIVE (operator, NOT in this repo change): import + activate the workflow in n8n,
  connect the Google Drive credential + set `ANTHOLOGY_DRIVE_BROKER_TOKEN` /
  `ANTHOLOGY_DRIVE_ROOT_FOLDER`, then confirm `drive_adapter.py broker-preflight` exits 0
  on a client box. No live n8n/Drive write is performed by this branch.

### Snapshot: eight tag->notification release workflows built + snapshot contract updated (2026-07-10)

Closes the release-bus gap: the engine EMITS `anthology-release-*` / `anthology-delivered`
tags, but the GHL automation that turned a release tag into the author's email + SMS did not
exist. Built the eight per-stage tag->notification workflows in the operator's OWN template
location `2HIKGNgsixWx0yds7Qnx` (folder `Anthology Engine`) via the Skill 44 caf Convert and
Flow Firebase build rail, and recorded them in the snapshot contract so a re-cut snapshot
carries them.

Added:
- `config/anthology-snapshot-contract.json` -> `workflows.release_notifications`: the eight
  release-notification workflows as a CONTRACT DESCRIPTION (not a banned workflow JSON export)
  -- `Anthology Release: Avatar / Tone / Outline & Blurb / Chapter / Rewrite / Cover Picks /
  Final Chapter` and `Anthology: Book Delivered`, each a contact_tag trigger on one release
  slug -> producer-branded email (per-stage PDF-view + Doc-edit links from
  `field-map.json deliverable_fields`) -> link-only SMS. Plus `workflows.copy_law`
  ("editors" never "AI", zero em-dashes, `{{ custom_values.producer }}` merge),
  `workflows.publish_state_note`, and `workflows.per_client_sms_phone_flag` (Gap G15).
- `references/anthology-snapshot-guide.md`: Section 1 item 5 and Section 2 item 5 now
  describe the eight workflows, the per-stage links, the copy law, the publish + enable order
  (LIVE avatar/tone/outline first), and the SMS phone-number requirement.

Changed:
- `snapshot_version` bumped `anthology-engine-snapshot-20260710` ->
  `anthology-engine-snapshot-20260710-r2`: the first `-20260710` cut PREDATED these eight
  workflows and is STALE. The snapshot MUST be RE-CUT (or push-updated) so it carries them.

Notes:
- The drift gate `scripts/qc-snapshot-contract.sh` does not assert the `workflows` block, and
  no new tag slugs were introduced (the eight slugs were already in `tags.slugs`), so the gate
  and the hardcoded `EXPECTED_TAG_SLUGS` / `LIVE_SLUGS` are unaffected.
- Publish state: the caf Firebase rail builds these as drafts with triggers created ACTIVE;
  each needs one Publish toggle in the Convert and Flow UI to fire live.

### Release bus: the chapter / rewrite / cover producer gates are now LIVE

Promotes the s5 (chapter), s6 (rewrite) and s7 (cover) producer RELEASE gates from
wired-ahead to LIVE, so a committed board-door producer approve fires the
`anthology-release-chapter` / `-rewrite` / `-cover` tag through the SAME release bus
as the avatar / tone / outline gates. The release-tag slugs were already defined in
`gate_engine.py` (`GATE_RELEASE_SLUG`) and seeded in the snapshot contract; only the
`GATE_BY_CURSOR` entry + the sole writer's gate vocabulary were missing.

Changed:
- `scripts/gate_engine.py`: `GATE_BY_CURSOR` now maps the producer-review cursors
  `s5_chapter` -> `s5_producer`, `s6_rewrite` -> `s6_producer`, `s7_cover` ->
  `s7_producer` (board-door producer gates, actions approve/hold/exclude/escalate).
  `release_slug_for` fires each stage's slug on a committed BOARD approve and nothing
  else. Self-test extended to prove all three fire on approve and never on
  hold/exclude/escalate, the token door, or an uncommitted decision.
- `scripts/anthology_state.py`: adds `s5_producer` / `s6_producer` / `s7_producer` to
  `APPROVAL_GATES` as RELEASE-ONLY producer gates. A committed producer approve is
  recorded append-only so the release tag can fire, but owns NO cursor edge -- the
  pipeline advance stays with the stage runners + the `s5_participant` gate (no
  title-lock / rewrite-budget / chapter-freeze guard applies). Existing gate edges,
  the rewrite budget, and the S9 assembly rules are untouched.
- `scripts/stage_s5_chapter.py` / `stage_s6_rewrite.py` / `stage_s7_cover.py`: docstring
  + wiring notes describing the now-live board-door producer release gate for each
  stage's artifact.

Added:
- `tests/test_release_bus_producer_gates.py`: 12 hermetic tests -- pure
  `release_slug_for` proofs plus end-to-end walks through the real gate machine
  proving each producer approve fires its tag (release-only, cursor unchanged) and
  hold/exclude/token-door never release; the three original live gates regress clean.

The snapshot contract's WIRED-AHEAD -> LIVE status flip + the tag->notification GHL
workflow are owned by the concurrent snapshot unit landed just above (this change is
engine-only).

### U9: S9 assembly transitions + brand-new Grand Finale + ordering data

Adds the three assembly-finale pieces the current engine did not do. All LLM calls
mocked in tests; no live model, no ledger schema change (the sole writer is untouched).

Added:
- `assets/prompts/ae-05-inter-chapter-transition.md`: the editors' 150-300 word
  bridge for one seam, naming the NEXT chapter's LOCKED title verbatim, zero
  em-dashes, "editors" never "AI". Pinned in ENGINE-MANIFEST.json.
- `assets/prompts/ae-06-grand-finale.md`: a BRAND-NEW closing chapter with its own
  title, transitioned in from the last co-author, referencing every included
  chapter, ending with a `## Where Do You Go From Here` action-steps section,
  14-point floor, zero em-dashes, "editors" never "AI". Pinned in ENGINE-MANIFEST.json.
- `scripts/stage_s9_assembly_logic.py`: `write_transitions` (N-1 bridges, one per
  seam) and `write_finale` (the Grand Finale, written only after the set is
  finalized/approved/ordered); `compile_manuscript` now interleaves the bridges and
  appends the finale as sentinel-wrapped INSERTIONS in the compiled edition only,
  leaving every frozen chapter byte-untouched. Two provers: `prove_transitions`
  (exactly N-1 seams, each names the next locked title, zero em-dashes, byte-diff
  proves no frozen chapter changed) and `prove_finale` (references every chapter,
  action-steps section, 14pt floor, zero em-dashes). `build_ordering_view` /
  `ordering_view` expose the proposed order + a one-line rationale per slot for the
  Command Center assembly cockpit (U9c). New CLI subcommands: `transitions`,
  `finale`, `ordering`, and a standalone dual `prove`.
- `tests/test_s9_assembly_transitions_finale.py`: 17 hermetic tests exercising both
  provers end-to-end (mocked router) plus their negative (fail-catch) paths.

Changed:
- `scripts/stage_s9_assembly.py`: on the producer's "Confirm the finalized set &
  order" (request `confirm_order`), writes the transitions + Grand Finale and passes
  them to `compile_manuscript`; persists the cockpit ordering view to the run dir.
- `scripts/qc-tier1-anthology.py`: widened the stage-tag leak detector to `ae-0[1-6]`
  so a leaked ae-05/ae-06 tag is caught in deliverables too (33-check self-test green).
- `ENGINE-MANIFEST.json`: registered the two new pins; S9 row records the two new
  provers and persona `ae-01..06`.

### U10 / B4: chapter-rewrite preservation + LARGE_TEXT alignment (Gaps G10, G11)

Rewrite-preservation build. A chapter rewrite no longer overwrites the base chapter
fields; the original and every rewrite now coexist in Convert and Flow. The field-map
also stops lying about the field dataType. Repo-only; no live GHL write.

Changed:
- `config/field-map.json`: added two rewrite-preservation deliverable pairs,
  `rewrite1` (`contact.anthology_chapter_rewrite1_doc_url` / `_pdf_url`) and `rewrite2`
  (`..._rewrite2_doc_url` / `_pdf_url`), plus their four provisioning rows (G10). The
  base `chapter` pair keeps the original; a rewrite lands in its own pair. Flipped every
  free-text key from `TEXT` to `LARGE_TEXT` (19 -> 23 keys) to match live and the
  every-text-field-is-multi-line law (G11). `total_keys` 19 -> 23. SINGLE_OPTIONS fields
  (review decision, cover choice) are deliberately not in this map.
- `scripts/caf_delivery.py`: `FieldMap.deliverable_for_rewrite(n)` + a `rewrite_number`
  arg on `deliverable_for_artifact_type()`; a `rewrite` artifact now routes to
  `rewrite1`/`rewrite2` by the participant's rewrite_count and REFUSES a slot-less or
  out-of-budget rewrite, so the base chapter is never overwritten. Self-test updated.
- `scripts/stage_s8_deliver.py`: reads the ledger rewrite_count and routes the rewrite
  to its preservation slot; writes it with byte-for-byte read-back; surfaces the count +
  `contact.anthology_rewrite_count` control field.
- `scripts/stage_s6_rewrite.py`: now delivers the rewrite (via S8) into rewrite1/rewrite2;
  the strike-gate step's budget-exhausting exit 4 is treated as the *legal final rewrite*
  at authoring time (previously it wrongly blocked the second rewrite). The hard
  "no third rewrite" refusal remains owned by `anthology_state` at the request gate.
- `scripts/anthology_registry.py`: create-default dataType `TEXT` -> `LARGE_TEXT`;
  self-test asserts the 23-key inventory and that a fresh location provisions LARGE_TEXT.
- `scripts/provision-anthology-client.sh`: operator surfaces say 23 keys / LARGE_TEXT.
- `tests/test_rewrite_preservation.py` (new): mock-GHL proof that the original survives
  both rewrites with read-back, a fresh location provisions LARGE_TEXT, and a third
  rewrite is refused by the real ledger with the count surfaced.

### Integration note (field-map key count)

U10 above describes its isolated delta (19 -> 23 keys). Merged with U8's cover-style
block, the field-map now carries **28** provisioning keys: 19 base + 4 G10 rewrite +
5 U8 cover-style (four `anthology_cover_sample{1..4}_url` LARGE_TEXT + one
`anthology_cover_choice` SINGLE_OPTIONS). The cover-choice SINGLE_OPTIONS field IS in
the provisioning inventory (U8); the universal-review decision field remains out of it.

## 0.1.1 (2026-07-08) -- intake-transform comment scrub (guard-prompt-pins)

Patch fix, no runtime behavior change.

Changed:
- `config/hooks/transforms/anthology-intake.mjs`: reworded the CONTRACT comment so
  it no longer contains a token matching the Airtable base-id shape (`app` + 14
  base62 chars). The token was an incidental camelCase code-identifier (a gateway
  hook-mapping function name) referenced in documentation, NOT any Airtable base id,
  and never a runtime value -- but the shipped `guard-prompt-pins.py` runtime-surface
  scan (check 4a, AF-AE-PROMPT-PIN) matched its shape and failed W5.8. The comment
  now describes the same dist/hooks-*.js hook-mapping applier without the matching
  token. The transform still resolves its router purely from environment
  (`ANTHOLOGY_INTAKE_ROUTER` / `ANTHOLOGY_SCRIPTS_DIR`) and never carries a base id;
  the engine reaches its state base by the `ANTHOLOGY_STATE_BASE_ID` label only.

## Unreleased (2026-07-08) -- pipeline auto-create via Skill 6 browser control

provision_pipeline no longer STOPS-only when the standard "Anthology Engine"
pipeline is absent: GoHighLevel / Convert and Flow has NO public API to create
a pipeline (the UI is the only create surface), so a LIVE run now attempts ONE
browser-control creation through Skill 6's pipeline builder
(06-ghl-install-pages/tools/ghl_pipeline_builder.py, invoked as a subprocess
in exact-name mode with the 9 standard stages from the field-map contract --
the Skill 54 sibling-skill convention), then RE-READS the location's pipelines
and binds ONLY what the API read surface shows. This fulfills PRD 3.12
(locked): the standard pipeline is AUTO-PROVISIONED, never a manual operator
step by default.

Fail-closed contract (unchanged exit codes 0/2/3/5):
- A failed, lying (rc 0 but nothing readable), or unavailable walk STOPS with
  the same honest AF-AE-PIPELINE-UI-CREATE operator surface as before, now
  carrying the attempt receipt (attempted/rc/detail). NOTHING is stamped.
- An unreachable post-create verify read is HELD (exit 3, retryable) with
  nothing stamped; the re-run re-reads and binds by name (idempotent).
- Dry runs never invoke the browser. ANTHOLOGY_PIPELINE_BROWSER_CREATE=0
  restores the STOP-only behavior.
- Self-test additions: bind-on-verified-read, fail-closed STOP, lying-builder
  STOP, verify-read HELD, opt-out, dry-run-no-attempt, missing-builder
  receipt, and the exact --no-dry-run --exact-name argv (all with a MOCKED
  creator -- the self-test never launches a browser).

NOTE: the Skill 6 pipeline walk itself is RESEARCH-SEEDED (SELECTORS-LIVE-
pipeline.md), not yet live-locked; the first live creation run is a separate,
explicitly-operator-scheduled step.

## 0.1.0 (2026-07-07) -- initial skeleton (Wave 1, unit W1.1)

Establishes the certified house layout and the interface contracts every other
build unit authors against. This unit ships the orchestrator scaffold; the module
logic (ledger, router, adapters, gates, guards, QC) lands from sibling Wave 1 and
Wave 2 units and is wired by the serial integrator.

Added:
- SKILL.md runbook: S0 to S9, the four layers and their code-contract boundaries,
  the silence doctrine, the Skill 54 call contract via anthology-engine-entry.sh,
  and the sibling boundaries versus Skills 53 and 54.
- ENGINE-MANIFEST.json: the single source of truth (draft for the integrator to
  finalize) with the S0 to S9 stage machine, the gate table, the AF-AE-* autofail
  table with the enforcing script and py_symbol per code, the engine-owned prompt
  pins (ae-01 to ae-04, sha256 pending from W1.18), the field-map reference, and the
  complete 32-row shipped-script inventory with purpose and exit-code contract.
- INSTRUCTIONS.md (operator), HOW-TO-USE.md (producer, Convert and Flow naming),
  MASTERDOC.md (the SACRED floors mirrored from PRD Section 3, rule to code), and
  REPAIRS.md (the legacy defect register).
- anthology-engine-entry.sh: the ONE sanctioned entry, four fail-closed gates
  (deps, model-map pre-gate, run-dir bypass scan, enforcement hash pin), a run-scoped
  nonce, then dispatch of a stage runner.
- install.sh, preflight.sh (engine tier-map resolver plus a --check pre-gate),
  verify.sh (read-only self-verify scoped to this unit's artifacts), verify-deps.sh.
- config/: engine-config.template.json, model-map.template.json (five tiers, no
  Anthropic-family id, ollama-cloud baseUrl slotting), field-map.json (the exact PRD
  Section 6 keys, the ONLY place field keys are spelled), the three sanctioned
  nudge templates (em-dash-free, fence-free), and the pdf-house-style scaffolds
  (house.css at the 14-point floor plus seven per-deliverable templates for W1.12).
- scripts/stage_s0_intake.py through scripts/stage_s9_assembly.py: ten thin stage
  dispatchers, each carrying its ordered wiring contract (--plan), a fixed
  exit-code classification, and a --self-test.

Doctrine held throughout: nothing Anthropic-family in any file; credentials by
label only; Convert and Flow naming; contact_id keying; move in silence.

## [1.0.0] - 2026-09-03 - v23 major generation bump: no behavior change, version roll only

No functional changes. Version advanced to the next major generation alongside the v23.0.0 repo release.
