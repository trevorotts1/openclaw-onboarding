## [1.3.75] - 2026-12-29 - kie-prompt-enforcer pin re-stamped after HappyWan core (batch resolution)

- `references/external-authorities.json`: the `kie-prompt-enforcer` pin now holds the blob SHA of `shared-utils/kie_prompt_enforcer.py` after HappyWan core (#5135) changed it (Gemini Omni video ids resolve to HappyWan Video). The drift appears only when #5135 and #5134 meet in the 2:28 batch: #5135 changed the enforcer without restamping this pin, and #5134 is the change that makes Skill 71's strict pin check run. Value from `check_authority_pins.blob_sha`; checked_on 2026-12-29.
- Version bump 1.3.74 -> 1.3.75: `VERSION`, `skill-version.txt`, `SKILL.md` frontmatter.

## [1.3.74] - 2026-12-29 - Skill 74 pin re-stamped for adapter v1.1.42 (Gemini Omni video runs as happywan/video)

- `references/external-authorities.json`: the `skill-74-kie-live-adapter` pin now holds the blob SHA of `74-kie-live-adapter/scripts/kie_live_adapter.py` at v1.1.42 (Skill 74 pull request #5134: a Gemini Omni video request runs as `happywan/video`, 480P default, 720P at most, or is refused before any spend). Value computed by `scripts/check_authority_pins.py` `blob_sha`, never typed; `checked_on` 2026-12-29. Every other pin is unchanged. Verified against that adapter: `tests/run_tests.py` passes every module that runs offline in a plain checkout (test_validate_page.py needs a Playwright browser, not installed under the empty test HOME); the strict pin test passes after this re-stamp.
- Version bump 1.3.73 -> 1.3.74: `VERSION`, `skill-version.txt`, `SKILL.md` frontmatter.

## [1.3.73] - 2026-12-29 - HappyWan replaces Gemini Omni

- Owner order 2026-12-29: Gemini Omni is no longer used; HappyWan at 480P, 720P at most. `references/BlackCEO-Page-Brand-Law.md`: rule 5 is a word-for-word quote, so it is unchanged and the order is written under it.

## [1.3.72] - 2026-12-29 - A dated model id counts as its family

- `scripts/page_model.py`: `_family` drops a release date behind the name (`-20261017`, `-2026-10-17`, `-261017`, `-1017`) before comparing, so a dated `deepseek-v4.1-flash` is the proven `deepseek-flash` and a dated `deepseek-v4-pro` is refused like the undated one. An unknown name, and a number that is not a date, still match nothing. No measurement, threshold or check changes. Funnel Studio's `engine/host/page_models.py` needs the same line.
- `tests/test_swarm_runner_session_id.py`: a table of dated, unknown and not-a-date names, and two dated ids through the runner.
- Version bump 1.3.71 -> 1.3.72: `VERSION`, `skill-version.txt`, `SKILL.md` frontmatter.

## [1.3.71] - 2026-12-28 - Require model evidence when a default is needed

- Missing or unreadable Skill 74 lists stop default selection with a plain reason. Image Editing selects the listed route; explicit model choices continue to work.
- `tests/test_kie_model_source.py`: exercises `build_production_request.main` and `verify_installed_e2e.check_build` model resolution from the list, and both stop cleanly when the list is missing.

## [1.3.70] - 2026-12-28 - default model ids read from Skill 74's one model list

- `scripts/kie_model_source.py` (new): Skill 71's default KIE image model ids are read from Skill 74's one model list, `74-kie-live-adapter/references/kie-model-registry.json` (newest GPT Image generation, Sunburst variant only per N43, readable schema). `KIE_LIVE_REGISTRY` overrides the list path as in Skill 74. The pinned fallback is today's default, returned when the list cannot be read; no default changed.
- `scripts/validate_prompt.py`, `scripts/build_production_request.py`, `scripts/verify_installed_e2e.py`: their model defaults call `kie_model_source.default_model(...)` instead of a literal id. Commands, outputs and default values unchanged.
- `tests/test_kie_model_source.py` (new): offline test with a fake Skill 74 list (fake Kie answer).
- Version bump 1.3.68 -> 1.3.70: `VERSION`, `skill-version.txt`, `SKILL.md` frontmatter (1.3.69 is open PR 5064's number).

## [1.3.69] - 2026-12-28 - a later look packet names its earlier round by exact bytes

- `scripts/visual_repair.py`: when the repair loop narrows a packet to the failed lines, `make_packet` binds the one earlier `round-N.json` the kept marks come from into the packet as `prior_round` (`file`, `sha256` of its exact bytes), so the next look carries proof of where its scores came from.
- `scripts/visual_check.py`: `prior_round_file` reads that named round only after its digest matches the packet; a round missing or changed since the packet was made is refused ("the earlier round this packet names is missing or changed since the packet was made; make a new packet and score every line") instead of trusting its marks. A packet with no `prior_round` keeps the existing behaviour.
- `tests/test_visual_check.py`: one test - a packet naming the round it keeps passes, and a round edited after the packet named it is refused.
- Version bump 1.3.68 -> 1.3.69: `VERSION`, `skill-version.txt`, `SKILL.md` frontmatter.
## [1.3.68] - 2026-12-28 - the measured model name matches through its version and cloud tag

- `scripts/page_model.py`: `words_for` strips a `:tag` suffix (Ollama cloud tag) and a `v<digits>.` version before comparing, so `ollama/deepseek-v4.1-flash:cloud` and `openrouter/deepseek/deepseek-v4.1-flash` count as the proven `deepseek-flash`, and `ollama/deepseek-v4-pro:cloud` is refused like `deepseek-v4-pro`. Funnel Studio's `engine/host/page_models.py` changed the same way. No measurement, threshold or check changes.
- `tests/test_swarm_runner_session_id.py`: the model-case table adds the versioned flash names (go on, no words) and the tagged v4 pro name (stopped, cannot see pictures).
- Version bump 1.3.67 -> 1.3.68: `VERSION`, `skill-version.txt`, `SKILL.md` frontmatter.

## [1.3.67] - 2026-12-28 - Skill 71's own copy review sees the line under each button

- `scripts/swarm_runner.py`: `short_texts_from_manifest` adds each manifest CTA's `reassurance` line and each `[CTA MICROCOPY: ...]` line under a section in `copy/internal-manuscript.md` to the copy review brief as "line under the button" short texts, so Skill 71's standalone copy review sees the same short texts without Skill 86's desk.
- `tests/test_short_texts_rule.py`: the manuscript microcopy line and the manifest reassurance line are both in the review brief, and a long text stays out.
- Version bump 1.3.66 -> 1.3.67: `VERSION`, `skill-version.txt`, `SKILL.md` frontmatter.

## [1.3.66] - 2026-12-28 - external authority re-pinned after the Skill 74 loader-path change

- `references/external-authorities.json`: `skill-74-kie-live-adapter` (`74-kie-live-adapter/scripts/kie_live_adapter.py`) re-stamped to blob 71b4cd89f5d8f5bf5647ddee37eaf303317ce85b (checked_on 2026-12-28). The adapter changed after 9d3094fc7 (embedded loader and policy roots now resolve through `Path(here).resolve().parents`); pin was last stamped at b1eca8694. Skill 74 version is v1.1.38 (bumped in 58d56d2af). No Skill 71 code change.
- Version bump 1.3.65 -> 1.3.66: `VERSION`, `skill-version.txt`, `SKILL.md` frontmatter.

## [1.3.65] - 2026-12-26 - external authorities re-pinned again after the 74 live price snapshot refresh, the max_mode request field and the veo3_lite family mapping

- `references/external-authorities.json`: `kie-prompt-enforcer` (`shared-utils/kie_prompt_enforcer.py`) re-stamped to blob e4feb4e3824d83851cc9c33f22e0b1ac9075f01a (checked_on 2026-12-26). The regenerated enforcer table now carries `veo-3-1`: 5000, read from the Skill 67 `veo3_lite` owner prompt cap.
- `references/external-authorities.json`: `skill-74-kie-live-adapter` (`74-kie-live-adapter/scripts/kie_live_adapter.py`) re-stamped to blob b8233a0055517606184bf8d68ad670671a359185 (checked_on 2026-12-26). The adapter changed after the KIE live price snapshot refresh and the `max_mode` request field (031903b6, 728fe309) and the `veo-3-1` -> `veo3_lite` owner-cap family mapping.
- Version bump 1.3.64 -> 1.3.65: `VERSION`, `skill-version.txt`, `SKILL.md` frontmatter. No code change.

## [1.3.64] - 2026-12-26 - external authorities re-pinned to the current blobs (Skill 74 adapter and the shared prompt enforcer)

- `references/external-authorities.json`: `kie-prompt-enforcer` (`shared-utils/kie_prompt_enforcer.py`) re-stamped to blob 67c661859f9d01b443f0b8aba029297959099129 (checked_on 2026-12-26).
- `references/external-authorities.json`: `skill-74-kie-live-adapter` (`74-kie-live-adapter/scripts/kie_live_adapter.py`) re-stamped to blob 602555b9628d5f884b44267e24abc24b908e5630 (checked_on 2026-12-26).
- Version bump 1.3.63 -> 1.3.64: `VERSION`, `skill-version.txt`, `SKILL.md` frontmatter. No code change.

## [1.3.63] - 2026-12-25 - the missing 1.3.60 changelog entry is added and the version markers stay in step

- `VERSION`, `skill-version.txt` and the `SKILL.md` version line stood at 1.3.60 when the batch merge shipped 1.3.60, while the top of this file still named 1.3.58; the 1.3.60 entry below brings the changelog in step with them, and 1.3.63 raises the version for this changelog repair. No page rule, check or script changes.
- 1.3.60 holds the 1.3.59 rules together with the 1.3.58 words: a page average just under 8.5 fails, a missing automatic-failures list is named, a fresh reviewer finishes only the missing second look, a headline and a step line are finished sentences, and the sign-up popup says what happens to the visitor's details.

## [1.3.62] - 2026-12-25 - Skill 71's own copy review reads the short texts rule on a box without Skill 86's desk

- `references/short-texts-rule.md` (new): the short texts rule in one file. Every short text, like the line under a button, an eyebrow or a title in a list, is finished English that the client would sign: one whole sentence, or a short phrase people really say, about one thing, with no word left out and no two scraps joined by a semicolon, a colon or a dash; a headline or a numbered step line is one finished sentence too. The reviewer reads each short text by itself and scores them all in one criterion named `finished_words`; one line that breaks a rule makes it 5 at most and the verdict fail, and the defects quote that line.
- `references/stage-contract.json`: the copy stage's `reads` name `references/short-texts-rule.md` and `copy/copy-manifest.json`, so Skill 71's own copy writer and reviewer get the rule and the manifest.
- `scripts/swarm_runner.py`: the copy review brief lists the short texts of the page from `copy/copy-manifest.json` (every string of 60 characters or fewer with a letter, and every button's words), the same list the writing desk writes to `writing/small-texts.md`.
- `tests/test_short_texts_rule.py` (new): the rule file is in the copy stage reads, the Skill 86 desk reads the same one file, and the copy review brief carries the short texts from the manifest.
- The Skill 86 writing desk (`86-ultimate-funnel-ai/ufa/adapters/skill71/desk.py`) reads the same `references/short-texts-rule.md`, so the rule has one copy. No mark, threshold or check changes.


## [1.3.61] - 2026-12-25 - run-event shipping never follows a redirect

- `scripts/stage_gate.py`, `scripts/ship_run_events.py`: the optional run-event bearer POST uses shared-utils/safe_http.py `open_keyed` and does not send the event or token to a redirect target (the gate spools or warns as before).
- `references/external-authorities.json`: the Skill 74 adapter pin follows the repaired `74-kie-live-adapter/scripts/kie_live_adapter.py` (blob f26c30a4, 2026-12-25).
- Versions 1.3.54 to 1.3.60 belong to main and other branches; 1.3.61 is this branch's number.

## [1.3.60] - 2026-12-25 - a mean just under 8.5 fails, a missing automatic-failures list is named, a fresh reviewer finishes only the missing second look, a headline and a step line are finished sentences, and the sign-up popup says what happens to the visitor's details

- `scripts/visual_check.py`: the pass rule compares the unrounded mean: a page average just under 8.5 (8.49995) fails and is shown as 8.4999, never rounded up to 8.5 (Trevor's page rule 2). 8.5 and above still pass.
- `scripts/visual_check.py`: a receipt whose `automatic_failures` is missing or not a list is refused with "the model left out its list of automatic failures" instead of the generic "not a complete Review Receipt v2" message; a line really not scored keeps its own reason.
- `scripts/visual_repair.py`: a reviewer that fails after writing `visual-check-1` is followed once by a fresh reviewer in a session of its own that writes only the missing `visual-check-2` on the same packet; `visual-check-1` stays byte for byte what the first session wrote, and the fresh reviewer is asked only once (Trevor's page rule 1). A failing fresh reviewer ends the look blocked instead of refused after one start; `test_a_score_that_was_given_stands` follows the new rule (its 6 still stands).
- `shared-utils/signature_launch/design/conversion/conversion_plan.py`: a headline (a section's, the closing one, or the popup's) or a step line that is two scraps joined by a semicolon, a colon or a dash is refused, as a line under a button already is (Trevor's page rule 4, approved 1:50 PM Eastern). Those two places only: body text is never checked. A good short headline passes.
- `shared-utils/signature_launch/design/conversion/conversion_plan.py`: the form popup's heading and one line, from `copy/copy-manifest.json` `parts.popup`, go into the plan's form as `heading` and `intro`; each must be a whole sentence of the approved copy or is refused.
- `shared-utils/signature_launch/design/assemble.py`: the built sign-up popup renders the plan's heading and line as its heading and its intro paragraph (the selected-fields consent line still follows when present).
- `shared-utils/signature_launch/design/interest_popup/interest_popup.py`: a popup given no heading shows its button's words, never the generic "Get the details".
- No page check, mark, limit or number of rounds changes.


## [1.3.58] - 2026-12-25 - a headline and a step line are finished sentences, and the sign-up popup says what happens to the visitor's details

- `shared-utils/signature_launch/design/conversion/conversion_plan.py`: a headline (a section's, the closing one, or the popup's) or a step line that is two scraps joined by a semicolon, a colon or a dash is refused, as a line under a button already is (Trevor's page rule 4, approved 1:50 PM Eastern). Those two places only: body text is never checked. A good short headline passes.
- `shared-utils/signature_launch/design/conversion/conversion_plan.py`: the form popup's heading and one line, from `copy/copy-manifest.json` `parts.popup`, go into the plan's form as `heading` and `intro`; each must be a whole sentence of the approved copy or is refused.
- `shared-utils/signature_launch/design/assemble.py`: the built sign-up popup renders the plan's heading and line as its heading and its intro paragraph (the selected-fields consent line still follows when present).
- `shared-utils/signature_launch/design/interest_popup/interest_popup.py`: a popup given no heading shows its button's words, never the generic "Get the details".
- No page check, mark, limit or number of rounds changes.
## [1.3.59] - 2026-12-25 - a mean just under 8.5 fails, a missing automatic-failures list says so, and a fresh reviewer finishes only the missing second look

- `scripts/visual_check.py`: the pass rule compares the unrounded mean: a page average just under 8.5 (8.49995) fails and is shown as 8.4999, never rounded up to 8.5 (Trevor's page rule 2). 8.5 and above still pass.
- `scripts/visual_check.py`: a receipt whose `automatic_failures` is missing or not a list is refused with "the model left out its list of automatic failures" instead of the generic "not a complete Review Receipt v2" message; a line really not scored keeps its own reason.
- `scripts/visual_repair.py`: a reviewer that fails after writing `visual-check-1` is followed once by a fresh reviewer in a session of its own that writes only the missing `visual-check-2` on the same packet; `visual-check-1` stays byte for byte what the first session wrote, and the fresh reviewer is asked only once (Trevor's page rule 1). A failing fresh reviewer ends the look blocked instead of refused after one start; `test_a_score_that_was_given_stands` follows the new rule (its 6 still stands).
- No other mark, limit or number of rounds changes.
- Versions 1.3.55 and 1.3.56 belong to other branches (XMAS-PAGE-WORDS and the small-fixes part 2), 1.3.57 is on main (XMAS-APPROVAL-CALLERS) and 1.3.58 belongs to XMAS-PAGE-WORDS after its merge of main; 1.3.59 is this branch's number.

## [1.3.56] - 2026-12-25 - a Linux box makes the text logo too, and three red tests are repaired

- `scripts/brand_colors.py`: the font folders are searched with the folders below them, so a Linux box finds its fonts (`truetype/dejavu`, `truetype/liberation`) and the brand's own font in a subfolder. `DejaVuSerif.ttf` and `LiberationSerif-Regular.ttf` stand at the end of the fallbacks. A Mac picks the font it picked before.
- `assets/brand/brand.schema.json`: the written rule names the logo fields `scripts/brand_colors.py` writes (`origin`, `sha256`, `size`, `font`, `font_sha256`, `color`, all optional) and the optional `logo_unproduced` text, so a brand file made from the client's answers passes its own schema. Before, every such brand file broke the rule that allows no unknown field.
- `tests/test_lane_builders_roles.py`: the stand-in for `subprocess.run` takes the runner's calls with options (`scripts/run_page_role_stages.py` line 110, `scripts/no_pitch_scan.py` line 56), and the same class standing twice is one copy.
- `tests/test_review_pdf_stage.py`: the page count uses the product's `validate_review_pdf.py` `count_pages` and no longer needs `pypdf`.
- No mark, limit or number of rounds changes.
- Version 1.3.55 is taken by the open branch XMAS-APPROVAL-CALLERS.

## [1.3.54] - 2026-12-25 - a slip in a reader's paper ends no page, and no mark moves

- `scripts/visual_check.py`: "top-of-page", "Top of page" and "the top of the page" are one place. Before, a page that both readers had marked 8 or more in every line was thrown out for the hyphens. Where nothing but reasons is refused, `result.json` names them under `notes_to_write_again`.
- `scripts/visual_repair.py`: that reader is then asked once more, for those reasons only, with why each was refused. `SKILL71_REVIEWER_TASK` says `reasons` to the reviewer command (it says `look` otherwise). A receipt that moved a mark, a verdict or an automatic failure is put back. Reasons that are refused again leave the page refused, as before.
- `scripts/swarm_runner.py`: the same for the reviews of the words and the other stages. A review whose paper is refused (a note under 40 characters, a failed review without its defects, a scores file that cannot be read) is asked for once more with the exact reason. A review that comes back with other marks blocks the stage, and so does a second refusal.
- `scripts/swarm_runner.py`: the writer of a page's words (stage `copy`) has 30 minutes instead of 15. The first draft of a real sign-up page was cut off at 15 with its last file still to write, and the second try then took 11 more. Every other worker keeps its time. The runner tells each worker how many seconds it has (`SKILL71_WORKER_SECONDS`), so it asks for no repair that cannot end in time.
- No mark, no other limit and no number of rounds changes.
- This entry also brings the changelog in step with `VERSION`, which stood at 1.3.53.
## [1.3.56] - 2026-12-25 - a paid picture remake's yes comes from Command Center

- `scripts/visual_repair.py`: a paid-picture remake read a JSON record from the run folder (`private/approvals/`, `private/receipts/`, `private/approvals.json`) and trusted its own `status: approved`, so a file the run could write unlocked a remake for any account or tenant. It now verifies the id live with the shared `approval_record.py`: kind `paid_asset_budget`, the sha256 of `responsive-html/index.html`, and the run's own account (this box's account when the run names none) with the picture slot named in the request. Unknown, expired, taken back, another account, another page or another slot is refused; no local file counts. `references/design-system-2.md` and `references/artifact-contracts.md` state the flow.

## [1.3.55] - 2026-12-25 - the client's yes to the design board is recognized

- `design_board.py approve --approval-id` asked Command Center's record for the bare word `design_board` and for a typed company name, so every honest yes was refused and the page stopped at its board. It now compares the record's account with the run's own (this box's account when the run names none) and the company with the one this box's Command Center serves. A yes for another account, another board or another kind, one that ran out or was taken back, is still refused.

## [1.3.51] - 2026-12-25 - a picture beside the words keeps its own shape, and a line under a button says what the visitor gets

- `shared-utils/signature_launch/design/blocks/close/close.css`: the picture beside the founder's letter keeps its own shape. It stood in a frame of 3 to 4, so an owner's wide photo of an open notebook lost its left side. On a wide screen it stays beside the letter's headline and no longer follows the reader down, which left a hole above it.
- `shared-utils/signature_launch/design/blocks/story/story.css`, `blocks.json`: the same for the two sections with a picture in one half and the words in the other. Pictures that words stand on, and the round, arched and cut ones, are framed as before.
- `shared-utils/signature_launch/design/conversion/conversion_plan.py`: a line under a button whose whole message is our checkout page or the next page ("You pay on the next page.", "Your next step is the checkout page.") is refused. A line that names it and says what the visitor gets passes.
- No page check, mark or limit changes.
## [1.3.52] - 2026-12-24 - the pin of Skill 74's KIE adapter follows the file

- `references/external-authorities.json`: Skill 71 pin re-stamped to bffdd75a (2026-12-24), veo alias verified harmless to Skill 71.

## [1.3.50] - 2026-12-24 - the average of a look covers every line, one misread word ends no look, and the client hears first when a model cannot make a page

- `scripts/render_page.py`: a page's pictures are taken with reduced motion, as the motion kit asks of picture tools. On a busy computer the scroll outran a part that appears on sight, and its logo or photo was missing from the picture.
- `scripts/visual_check.py`: the reviewer is given each open form as its first screen, readable, instead of one picture as tall as the whole page. The packet keeps the fingerprint of the whole picture too (`cut_from`), and `scripts/blind_compare.py` compares that one.
- `scripts/visual_repair.py`: a reviewer that stopped before its first score, a misread sight-test word included, is followed by a second reviewer in a session of its own, on a new packet with a new word: once in each round, in every round. A second stop ends the look as before. A score that was given stands.
- `scripts/visual_check.py`: the word is never drawn with the same letter twice in a row (a reviewer that sees read `ZPXXAM` wrong), and it has seven letters. A model that only guesses passes one word in 38,817,792 (it was one in 4,826,809), so two tries in a round are together harder than one was. One try for each packet, unchanged.
- `scripts/write_review.py`: a look that scored every line it was asked for, and one more, is refused before it is written, with the words `visual_check.py verify` uses, so the reviewer that gave the scores writes the look again. One line too many had ended a whole install. A look with a missing line is written as before and `verify` refuses it, and no score is kept or made up.
- Trevor's decision of 2026-12-24. `scripts/visual_check.py`: in rounds 2 and 3 only the repaired lines are scored again, and the average was taken over those lines alone, so a page repaired to a good 8 was refused for "the average is 8, needs 8.5". The average now covers every line of the page, with the newest score of each line from each look. `result.json` and `round-N.json` hold those scores under `scores`.
- Nothing else in the rule moves: every line still needs 8, the average still needs 8.5, an automatic fail still fails, and a line scored again never keeps its old score. A packet that asks for some lines only, with no earlier round that holds the others, is refused.
- The packet's steps tell the reviewer to leave the average to `verify`.
- New `scripts/page_model.py`: names the model OpenClaw or claude-nine starts a worker with, and says what was measured of it. `deepseek-flash` is proven. `deepseek-chat` never passed the page checks in 12 tries, and `deepseek-v4-pro` cannot see pictures. Any other model is used and called not proven.
- `scripts/swarm_runner.py`: a design system 2 run starts no worker with a model that is known to fail, and says what to connect instead. A worker command of the caller's own is not asked.
- `SKILL.md`: this is said before the first question. No page check changes.
- The third look is decided as before, on the lines scored in that round: it is asked for when the two looks' averages of those lines are more than 1.5 apart, and those averages choose the middle look. Only the 8.5 is over every line.

## [1.3.49] - 2026-12-24 - a reader for the run's page brief

- New `scripts/read_page_brief.py`: reads the run's page brief for Skill 71 from the run's work folder and prints it as JSON.
- `references/external-authorities.json`: the recorded blob SHAs follow the files as they now stand.
- `VERSION`, `skill-version.txt` and the `SKILL.md` version line moved to 1.3.49; this entry brings the changelog in step with them.

## [1.3.48] - 2026-12-24 - the offer photo keeps its place around a web-copy picture

- `shared-utils/signature_launch/design/blocks/offer/offer.css`: the offer photo keeps its place when it sits inside a picture with web copies. No page check changes.

## [1.3.47] - 2026-12-24 - a worker starts while OpenClaw's Gateway is running

- `scripts/openclaw_worker.py` (new), `scripts/visual_repair.py`, `scripts/swarm_runner.py`: a worker and a reviewer start with `openclaw agent exec`, which runs beside the box's Gateway. `openclaw agent --local` refuses there since OpenClaw 2026.8.1. An older OpenClaw, which has no `agent exec`, still gets `--local`, and one that can do neither is told to update.
- `scripts/swarm_runner.py`: under OpenClaw the worker and its reviewer no longer share one session name.

## [1.3.46] - 2026-12-24 - four repairs of the page check, so a right page can pass

- `scripts/validate_page.py`: the check reads the client's design style, so a style A page is no longer asked for the shaped photos its style forbids.
- `scripts/validate_page.py`: a section is measured on its own pixels only, and a button's words against the button, not against what shows around its round corners.
- `shared-utils/signature_launch/design/image_slots.py`: a small web copy made from the approved picture is known, and its bytes must have the copy's own fingerprint. A changed or unlisted picture is still refused.

## [1.3.45] - 2026-12-23 - the changelog names 1.3.44

- `VERSION`, `skill-version.txt` and the `SKILL.md` version line had moved to 1.3.44 without an entry here. No page rule or script changes.

## [1.3.44] - 2026-12-23 - Skill 66 model registry fingerprint

- `references/external-authorities.json`: the recorded fingerprint of Skill 66's image model registry follows the registry's new picture models.

## [1.3.43] - 2026-12-23 - blind comparison kit (claim not yet proven), claude sessions that start, and an earlier look that no longer counts

- D19 `scripts/blind_compare.py` (`prepare`, `vote`, `report`): takes one finished run of each design system for each of three frozen briefs, refuses them unless both were built from the same frozen copy, brand file and pictures, runs the measured checks on all six pages, pictures them at phone and desktop width, shuffles them into six pairs and six look packets, and seals the answer key with its fingerprint recorded before the first vote. The key is opened only when every vote and every look is in.
- D19 `references/blind-compare-protocol.md`: how the proof run is done, the four conditions, how it stays blind and what it does not show. D19 `tests/fixtures/blind_briefs/`: the three frozen briefs, fictional and TEST-ONLY. Tests in `tests/test_blind_compare.py`.
- **The comparison claim is not yet proven.** D19 adds the kit only; Trevor's proof run has not happened, and a rehearsal can never print the claim. Nothing here says that design system 2 pages are better.
- D16FU2 `scripts/visual_repair.py`: under claude-nine and claude-code every reviewer start now gets its own new session ID in the form claude accepts (a UUID); before, claude refused the start. Each round's record lists the reviewer sessions it used. The OpenClaw command and custom commands are unchanged. `repo-integration/skill71-999-route-section.md` now says that the 999 installer provides `caf`. `tests/test_design_system_switch.py` compares the version markers with each other instead of with a fixed number.
- D16FU3 `scripts/visual_repair.py`: a new look starts by removing the records an earlier run left for the same stage, so an old pass can never be read as this run's result. If they cannot be removed, the look stops with exit 2. Pictures, reviewer receipts and other stages are not touched. A look that is refused at the start also ends the earlier one: closing the stage then asks for a new look.
- D16FU4 `scripts/swarm_runner.py`: a claude-nine or claude-code worker gets a new UUID session at every start, and that ID is the recorded session, also after a timeout. The OpenClaw command and custom commands are unchanged. Known limit, not fixed here: the claude worker command still hands over the text `$(cat` and the path of the brief instead of the brief itself. Tests in `tests/test_swarm_runner_session_id.py`.
- `VERSION`, `skill-version.txt`, the `SKILL.md` version line and this entry move together to 1.3.43.

## [1.3.42] - 2026-12-23 - design system 2: look and repair loop, measured design checks, web pictures, page assembler and Version B

- D10 `scripts/web_images.py`, `references/image-web-rules.md`: small, fast web copies of the approved pictures, recorded as derivatives of the source picture.
- D11 `references/visual-standard.json`, `references/visual-standard.md`, `scripts/visual_check.py`, `assets/visual-standards/sight-test/`: written visual standard, sight test and scoring packet for the look; a look whose sight-test picture was changed or removed is refused.
- D12 `scripts/validate_design.py`: measured design checks, no model asked: heading order, alternative text and size on every picture and code size per section from the source; the page measured at 390 and 1440 wide against the client's own design foundation.
- D13 `scripts/assemble_page.py`: builds the responsive page, the paste-ready text, the mockup page and the design record from one run; design system 2 only.
- D14 `scripts/wireframe_spec.py`: layout named in the design system 2 wireframe and mockup prompts.
- D15 `scripts/build_version_b.py`, `shared-utils/signature_launch/design/version_b/` and `learning/`: Version B builder, diff receipt and Skill 71 caller.
- D16 `scripts/visual_repair.py`, `references/design-system-2.md`, `scripts/write_intake.py`, `references/stage-contract.json`, `SKILL.md`: look and repair loop with written rules, repair bounds, paid picture approval, and Skill 71 wiring (`--design-system`, `--traffic-temperature`, `--ad-match`).
- `scripts/launch_context.py`: the recorded `design.css` hash follows the shared file.
- `VERSION`, `skill-version.txt` and the `SKILL.md` frontmatter already carry 1.3.42; this entry brings the changelog in step with them.

## [1.3.40] - 2026-12-13 - the preflight dry run follows the spec CTA map (B20)

- `scripts/preflight_installed.py` `check_dry_run`: the generated manuscript carried one `[CTA BUTTON: Continue]` in every section, including standard-v6 sections 6, 7, 8, 9, 11 and 12 whose `cta.standalone` is `forbidden`. `build_production_request.py` correctly refused section 6, so the dry run GAPed on every fresh install before it could prove the runtime. The manuscript now adds the button only where the spec does not forbid it, read from `references/copy-specs/standard-v6.json`. Section 6 copy is unchanged: the standard forbids a button there and the completed example carries none. Test added in `tests/test_preflight_dry_run_cta_map.py` (fails on 1.3.39).
- Version bump so the pull request carries a version above main (G3).

## [1.3.38] - 2026-11-13 - the launch record schema carries a price's billing interval

- `references/launch.schema.json` (byte copy of Skill 49's) gains `recurring_interval` (week, month, quarter, year) on a price, so a launch record with a monthly, quarterly or yearly offer passes `scripts/launch_context.py` instead of being refused as an unknown key. No other change to this skill.

## [1.3.37] - 2026-11-12 - the Design Board is approved in chat, by button, or in Command Center

- `scripts/design_board.py approve --approval-id <id>` records a Command Center `design_board` approval (minted whether the client answered in chat, by button or on the link), re-verified live and bound to the board sha256; `--by/--evidence` still works. The record carries the fields Skill 83's package check needs. `SKILL.md`, `references/design-board.md` and the production SOP say the board goes into the client chat and is approved there. Tests added in `tests/test_design_board.py`.

## [1.3.36] - 2026-11-12 - local reference images are uploaded before the paid call, and inline copy links print their label only

- `scripts/stage_executor.py` `hosted_references` / `_AdapterTransport.upload`: KIE accepts only http(s) or data:image `input_urls` ("Invalid input_urls format. Only http/https URLs or data:image base64 are supported."), so every later-stage job that attaches an earlier stage's slice from disk (mobile-tablet's desktop pixel-mate, the mockup's wireframe slices) was refused. Before the request is frozen and written, each local reference is uploaded through Skill 74's own `upload --file` and replaced by its download URL, in the same order; URLs pass unchanged. A failed upload, or a local path that is not a file, refuses before any reservation or paid call.
- `scripts/build_production_request.py` `section_copy`: a manuscript link written inline in prose (`[Choose your seat](https://...)` in the founder letter's invite) reached the copy block verbatim, and the wireframe printed the brackets and the URL. The copy block now carries the link's label only.
- Tests: a local slice reaches the provider as its uploaded URL beside an unchanged hosted reference; a failed upload or missing file reserves and submits nothing; an inline link prints its label and never its URL. All fail on 1.3.35.
- Version bump so the pull request carries a version above main (G3).

## [1.3.35] - 2026-11-12 - the composition budget, height floor and thank-you steps follow the page's own style and structure

- `scripts/composition.py` `style_forbidden` / `composition_cues(brand, style_id)`: a design style whose photos are rectangles only (`circle_slots: forbidden`, Style A Block: "No circle crops, no rounded corners on photos") forbids the shaped-crop treatments (mask-circle, mask-arch, mask-pill, mask-diagonal). The budget then waives the shaped-crop and circle minimums, as it already does for a brand-forbidden treatment, instead of demanding a crop the client's style refuses; a declared mask on a Style A page fails by name. `scripts/validate_wireframe.py` and `scripts/stage_executor.py` (`request_cues`) pass the run's design style, so a Style A page is never assigned or required a mask. Style B and C are unchanged.
- `scripts/validate_wireframe.py`: a page role with its own section spec in `references/copy-specs/roles/` (checkout) is no longer held to the twelve-section landing sheet's 16,736 px floor; a five-section checkout could never reach it.
- `references/copy-specs/thank-you-v1.json`: the What happens next steps follow the client's design style (Style A full-width numbered rows with square-cornered number blocks and hairline rules; Style B and C circle badges on a dotted line), matching `design-styles.md` ("Numbered lists run in full-width rows separated by rules"). The manage-purchase button, whose destination exists only at render time, is drawn as a grey bar labelled MANAGE PURCHASE, and no behaviour note names an undrawn element.
- Tests: a Style A plan passes without shaped crops while Style B still needs them; a checkout run asserts no landing floor; the thank-you steps and manage-purchase wording reach both wireframe stages. All fail on 1.3.34.
- Version bump so the pull request carries a version above main (G3).

## [1.3.34] - 2026-11-12 - the thank-you order summary and access cards never invent purchase data

- `references/copy-specs/thank-you-v1.json` sections 2 and 3: the layout told the image model to draw "one row per purchased item" with a Total paid row, and "draw three as the pattern" for the access cards. The rows and cards come from the verified order at render time (Skill 82 `layout-and-copy-profiles.md` 2.2 and 2.3), so a wireframe drew invented items, amounts, a failed line, a pending line and a monthly product the funnel does not sell. Each layout now says that any row value or card the copy does not supply is drawn as a grey bar labelled with its column (or ITEM NAME / WHAT IT UNLOCKS), never as a name, a figure or a currency sign, and never an invented product, bonus or membership. Structure unchanged: still a real table and one card per purchased item.
- `tests/test_page_role_thank_you.py`: both rules reach the desktop wireframe, mobile wireframe and visual mockup prompts (fails on 1.3.33).
- Version bump so the pull request carries a version above main (G3).

## [1.3.33] - 2026-11-12 - a wireframe slice is offered type captions only for the copy it carries

- `scripts/wireframe_spec.py` `_type_specs`: the INLINE TYPE SPECS line listed the full house scale (EYEBROW, H1, SUBHEAD, H2, BODY, CTA, CTA MICROCOPY) on every section "for the elements this section has". A section whose copy has no headline (the numbered steps, the founder letter) was offered a headline caption, and the model drew an invented headline to sit beside it ("HOW IT WORKS: 7 SIMPLE STEPS", "A PERSONAL MESSAGE From Your Founder") on three attempts running. `_type_elements` now lists only the roles the section's own copy carries (headline when its first line is a short unnumbered line, subhead, body, and CTA with its microcopy when the section or the closing band has a button). A section's own `type_specs` (the font map) still wins.
- `references/wireframe-build-spec.json` `type_specs`: one added sentence forbidding an eyebrow, headline, subhead or button added to give a caption something to label.
- `tests/test_wireframe_build_spec.py`: a steps section is offered BODY only, the letter with a closing band BODY and CTA, the hero H1, BODY and CTA (fails on 1.3.32).
- Version bump so the pull request carries a version above main (G3).

## [1.3.32] - 2026-11-11 - the copy stage validates a priced page against its own section structure

- `scripts/stage_gate.py`: the copy stage's structure validator uses the page role's own spec. A checkout, upsell or downsell run records the landing form its images are drawn from (`copy_version: standard`), so the copy stage validated a five-section checkout against the twelve-section sales page spec and could never close. `copy_spec_for_role` now selects `references/copy-specs/roles/checkout.json`, `upsell-v6.json` (upsell_1, upsell_2) or `downsell-v1.json` (downsell_1). Landing, long-form, thank-you and product-selection runs are unchanged.
- `scripts/validate_copy_structure.py` `load_spec`: a page-role spec is structure only, so it is read with the landing specs' counting convention, its role as the copy version, and each section's name as its framework name.
- `tests/test_validate_copy_structure.py`: checkout copy passes its role spec and fails the landing spec; every role spec loads; the gate selects each role's own spec (all three fail on 1.3.31).
- Version bump so the pull request carries a version above main (G3).

## [1.3.31] - 2026-11-11 - the no-price rule applies to the landing page only

- `scripts/stage_gate.py` `launch_profile_active`: the `signature_launch_landing` profile engages `validate_public_copy.py --no-offer-pricing` only when the run's page role is `landing`. The launch import stamps the profile on every page of a launch, so the checkout page, whose role spec exists to show the exact price (Skill 79 CHK-13), could never close its copy stage. Checkout, upsell, downsell and thank-you copy is no longer checked against the landing page's no-price rule.
- `tests/test_launch_profile.py`: a priced page role leaves the validator command unchanged (fails on 1.3.30).
- Version bump so the pull request carries a version above main (G3).

## [1.3.30] - 2026-11-11 - Harmony-95 Batch R: deleted-manuscript test (FC-5)

- `tests/test_thank_you_no_pitch.py` pins that a clean receipt does not close copy once the manuscript is deleted. Tests only. Version bump so the Batch R pull request carries a version above main (G3).

## [1.3.29] - 2026-11-10 - Harmony-95 Batch P: the 71 side of WP-02, WP-09a, WP-11a, WP-12 and WP-14

- Stage executor refuses an ungated stub run outside a test harness and the governed stage runner admits through the stage gate (WP-02); `--no-pitch-scan` and the thank-you copy-close receipt (WP-11a); prompts receipt that reads Skill 45 read-only (WP-12); strict authority pins, copy forms for every role, routing guard receipt fields and the page-result role echo (WP-14).
- `references/external-authorities.json`: the pin of Skill 74's `kie_live_adapter.py` is re-stamped to the git blob of the Batch P tree (X-97 changes that file); `check_authority_pins.py --strict` passes.
- Version bump so the Batch P pull request carries a version above main (G3).

## [1.3.28] - 2026-11-10 - merge-train integration of PRs 3065 and 3068: type-only sections get no generated images, prompt policy reads the owner cap

- PR 3065 (MOCK-001 B8): `scripts/stage_executor.py` plans no generated-image slots for a type-only section; `tests/test_mockup_slot_coverage_floor.py` covers it.
- PR 3068 (fix plan G-6, G-11, G-15, G-18): `references/prompt-budget-policy.json` and `scripts/validate_prompt.py` read the owner cap, preserving exact owner-cap refusals and routing the GPT Image 2.6 fallback through the mockable owner registry reader; generated images reach the final-mockups draw; the pre-spend freeze gate is guarded.

## [v1.3.26] - 2026-11-09

- Resolve the missing-policy GPT Image owner cap from the canonical Skill 66 registry. Refuse unknown or invalid owner caps instead of duplicating a numeric limit in the prompt gate.

## [1.3.25] - 2026-11-09 - GPT Image 2.6 cap reads the 66 owner cap, fails to 20,000

- `references/prompt-budget-policy.json`: 2.6 entry is `OWNER_RULED`, one source `66-kie-image/models.json` `owner_prompt_cap_chars`. `cap_for_model` and `stage_executor.prompt_budget` fail to 20,000 on lookup miss, never 32,000.

## [1.3.26] - 2026-11-09 - MOCK-001: plan every image slot, hand the generated images to the mockup, fail a short mockup

- `references/copy-specs/standard-v6.json`, `long-form-v6.json`: each image-bearing section declares `default_slots` (slot id, ratio, art direction), derived from the "Default slots" cell of its row in `references/section-image-prompt.md` (9 slots standard, 12 long-form; sections 6, 7 and 11 are type-only). `image_slots_source` records that derivation.
- `scripts/build_production_request.py`: the slot fallback is no longer gated on `page_role`, so a landing spec's `default_slots` reach the request; `SLOT CANON` now names the section's own planned slots (id, ratio, art direction) instead of pasting the skeleton table's prose cell, whose private labels had kept the hero and founder-portrait canon out of the prompt.
- `scripts/stage_executor.py`: `prior_slices('final-mockups', ...)` now also returns the section's generated, QC'd images from `image-generation-qc`, so the mockup composites the run's real photography.
- `scripts/validate_mockup_slots.py`, `shared-utils/signature_launch/design/image_slots.py`: reverse-coverage floor — every PLANNED slot must appear in the rendered mockup; a miss is an ERROR naming the slot. The plan is the run's request, else the copy spec for the run's `copy_version`, so a short plan cannot pass its own check.
- Tests: `tests/test_mockup_slot_coverage_floor.py`, `tests/test_section_count.py`, `shared-utils/signature_launch/tests/test_image_slots_tokens.py`.

## [1.3.24] - 2026-11-09 - G3 lockstep roll for the ENT-001 gate-removal recut (no behaviour change)

- Version bumped so the recut content carries a version G3 requires above main. No functional change.

## [1.3.23] - 2026-11-09 - G3 lockstep roll for the batch fold (no behaviour change)

- Version bumped so the folded content carries the version G3 requires above main. No functional change.

## [1.3.22] - 2026-11-08 - batch merge: W26 fold content landed (F14 governed runner, F16 intake provenance); version stamped above main for G3

Version stamped above `main` (1.3.21) so G3 sees the bump for the folded content in the same batch. No change beyond the folded content itself.

# CHANGELOG

## 1.3.21 - 2026-11-09 - F16 S2 policy work: one style vocabulary, brand hash binding, creative-direction precedence (BLD-004)

- `scripts/write_intake.py`: style source resolves in the shared vocabulary (`recommended_accepted` for an accepted proposal, never `client_choice`; unproven stays `client_choice`, unconfirmed default stays `default_to_confirm`); brand hash binding (`--brand-sha256`/`--brand-version` refuse on mismatch/unreadable); creative-direction precedence (`--creative-direction-kind`/`--creative-direction-grade-mode`/`--creative-direction-approval-ref`); palette status in the one vocabulary (`unknown` when missing/unrecognized, never omitted).
- `scripts/stage_gate.py`: F16 rule updates. Tests: `tests/test_f16_intake_provenance.py`, `tests/test_stage_gate.py`.
- Version bumped to 1.3.21 (`VERSION`, `skill-version.txt`, `SKILL.md` frontmatter) for the G3 content-change gate.


- `scripts/stage_executor.py`: the F21 lifecycle self-check's fixture request named the retired
  `gpt-image-2-5-sunburst-text-to-image` id; it now builds the request with
  `gpt-image-2-6/sunburst-text-to-image`, the slash form that is live (the hyphen form returns
  HTTP 422). The check measures identity, reservation and resume behaviour, never the model, so
  its assertions and the F18 prompt band are unchanged.
- Version lockstep: `skill-version.txt`, `VERSION` and the `SKILL.md` frontmatter all move to
  1.3.21 together.
- Restored from main (lost by the stale-snapshot commit f1e231cd0): ANNOT-001's
  `scripts/validate_annotation_leak.py`, `tests/test_annotation_leak.py`, its six fixtures, the
  `run_tests.py` registration, the two `references/stage-contract.json` invocations and the
  annotation sentence in `scripts/build_production_request.py`. Its `--model` default and the
  annotation_leak fixture name `gpt-image-2-6/sunburst-image-to-image`.
- Restored from main (also lost by f1e231cd0): POL-001's warn-and-expand band in
  `scripts/validate_prompt.py` (80 to below 95 percent passes and surfaces the warning with its ADD
  count), `references/prompt-budget-policy.json` band wording, and the `tests/test_validate_copy_prompt.py`
  assertions on `WARNING:`, `ADD 2000 chars`, `ADD 200 chars`, BELOW_TARGET and `add_chars`. Only the
  model ids moved to 2.6.
- Risk: LOW. One literal inside a self-check fixture.


## 1.3.18 - 2026-11-08 - one prompt-band rule: owner rule 12 governs (POL-001)

- `scripts/stage_executor.py`: the paid path's hard floor moves from the strict 95 percent reading to owner rule 12's 80 percent. `prompt_budget()` now carries `hard_floor_chars` (ceil(0.80 x max)) beside the 95 percent target; below the hard floor the paid path refuses (naming the ADD to the floor and to the target), and 80 to below 95 percent PASSES with a warn-and-expand ADD on stderr. Basis: owner Decision 1 (2026-10-15) adopted the rule 12 band and Q1 (2026-10-17) confirmed it governs in all contexts; F18 (2026-11-07) introduced the strict reading without an owner ruling.
- `scripts/validate_prompt.py`: below the 80 percent floor is exit 3, above the maximum exit 4, and BELOW_TARGET is no longer a band failure. The warn-and-expand message is now carried into the printed notes so a passing 80-to-below-95 percent prompt never looks like a silent pass.
- `references/prompt-budget-policy.json`: the band block records floor 80 / target 95 to 100 with the rule 12 semantics; the F18 strict-band wording is withdrawn.
- tests: `tests/test_validate_copy_prompt.py` (85 and 94 percent pass with the ADD named; 79 percent still fails exit 3), `tests/test_stage_executor_prompt_contract.py`, `tests/test_section_count.py`.
- Version bumped to 1.3.18 (`VERSION`, `skill-version.txt`, `SKILL.md` frontmatter).

## 1.3.12 - 2026-10-26 - oct-25 fix batch: l01-l08 install, preflight, handoff and intake hardening

- `scripts/install_local.py` (l01): the installer no longer truncates a registry that resolves back to the same file it is writing, refuses symlinked registry leaves, honours dry-run failures, and applies the terminal-evidence rule to the executor exit. Tests: `tests/test_scripts.py`.
- `scripts/preflight_installed.py` (l02): preflight requires positive proof - only demonstrated client-data refusals may pass, composed-prompt proof is required, the asset gate is layout-aware, and `scripts/check-skill71-parity.py` verifies the real installed runtime.
- `scripts/build_production_request.py`, `scripts/page_role.py`, `scripts/run_page_role_stages.py`, `scripts/run_page_type.py`, `scripts/stage_executor.py` (l03): one page role and one section-sequence rule across builder, executor and runner; completion is honest and utility CTA treatment is enforced.
- `scripts/validate_handoff.py` (l04): the page handoff is derived from the page kind; an undeclared handoff route fails closed and the form-route message no longer drifts. `references/page-kinds.json` and `references/stage-contract.json` extended.
- `scripts/write_intake.py`, `scripts/launch_context.py` (l05): both copy selectors are derived with a recovery owner for refusals; refusal registers are split and one copy selection is enforced.
- intake engine (l06, shared `shared-utils/client_intake/`): page-only profile, one colour policy, page-kind choices, the page ask list enforced at the engine boundary (findings 18, 19, 23, 46), and the payment flag derived from the bank's own billing text.
- `signature_launch/experience/render_question.py` (l07): style examples render before the A/B/C question with QC-hardened disclosure.
- docs and stamps (l08): honest entry path and accessibility criterion in INSTALL.md / START-HERE.md, real three-stamp lockstep (VERSION, skill-version.txt, SKILL.md) proven non-vacuously.

## 1.3.4 - 2026-10-20 - batch: a zero-image generation run is FAILED, never success (SPF002)

- `scripts/shared_page_service.py`: `--pipeline-command` is no longer optional for a generation run. `--validation-only` is the labelled admit-and-stage mode (prints `MODE=validation-only: no artifacts generated`); a generation run without `--pipeline-command` FAILS with exit 2. Before this change a run that generated nothing returned 0 and read exactly like a generated run.
- `scripts/stage_gate.py`: new `verify_generated_images()` wires generation success to image files on disk. Zero images is FAILED regardless of exit codes; a stage that ran (`stage-executor-record.json`) with no image, or a mockup part that is unreadable or not 1440 (desktop) / 390 (mobile) wide, also fails. It checks only the stages the run executed (wrappers run three stages; final-mockups follow client approval).
- `scripts/run_page_type.py`, Skill 49 `scripts/checkout_wrapper.py` and Skill 78 `scripts/run_image_stages.py` pass the new mode through. Tests: `tests/test_shared_page_service_generation.py`.

## 1.3.3 - 2026-10-20 - batch: LANE-49 repair: a folded-levels sales page gets its levels panel in a real run

- `scripts/build_production_request.py`: for a sales-kind request the builder reads `<run_dir>/launch.json` (staged by `write_intake.py --launch-context`) and, when its `journey_mode` is `folded_levels`, stamps `folded_levels` = the number of main offers into the production request. `wireframe_spec.py` already closes the last wireframe slice on an N-card levels panel when the request carries it; before this change nothing in a real run set it. The visual-mockup prompt now closes on the same levels panel: `stage_executor.py` passes `levels=request.get("folded_levels")` to `page_kinds.mockup_line` (a bad count is refused as an executor error), so the wireframes and the mockups of a folded-levels sales page end on the same N level cards. Tests: `tests/test_lane49_folded_levels.py`.

## 1.3.2 - 2026-10-20 - batch: signature funnel page types (sales page, landing, order form) and clear desktop/mobile labels

### order form (checkout) page type support

- `references/copy-specs/roles/checkout.json` and `scripts/role_spec.py`: a page role can have its own canonical section sequence; checkout has five. `stage_executor.check_section_count`, `build_production_request.py --page-role`, `composition.py` (composition roles), `wireframe_spec.py` (page type layout block) and `shared_page_service.py --design-style` read it. Landing behaviour is unchanged. Tests: `tests/test_role_section_spec.py`.

### clear desktop/mobile labeling on every wireframe and mockup

- New `scripts/deliverable_labels.py`: one helper (page_role + stage + device -> human label and file slug) used by `combine_review_pdf.py` and `build_overview_board.py`. Every review PDF carries ONE title band at the very top of page 1 only (`DOWNSELL 1 · DESKTOP WIREFRAME · 8 SECTIONS`: page type, DESKTOP or MOBILE, WIREFRAME or MOCKUP, section count) added at compose time, never inside the AI image; pages 2 and on are the bare section image, so there are no notes between sections and the PDF reads as one continuous page (Trevor order 2026-10-20). The rule is a permanent guard: `validate_review_pdf.py` measures page geometry and FAILS any PDF with a label band anywhere but the page-1 title (it runs in the stage contract for all four image stages and inside `--deliver`, so a failing PDF is deleted and never delivered). PDFs, section images and boards are named by those labels (`upsell-1_DESKTOP_WIREFRAMES.pdf`, `upsell-1_desktop_wireframe_s03-of-08_offer.png`, `upsell-1_DESKTOP-and-MOBILE_WIREFRAME-BOARD.png`); client deliveries use the `desktop-wireframes`, `mobile-wireframes`, `desktop-mockups`, `mobile-mockups` folders. Board titles, column headers and tile captions carry the same words. `stage-contract.json` mockup PDF globs follow the new names. Approval and gate behavior unchanged.
- Sales page labels (SPF035 repair): a run with `page_role` landing and `page_kind` sales is named by its kind, not as a landing page. `deliverable_labels.declared_page_role` returns `sales_page` for it, so the review PDF title band, PDF and image file names and overview boards read `SIGNATURE SALES PAGE` and `sales-page_*`, matching the Design Board. Test: `tests/test_review_pdf_stage.py`.

### signature sales page and signature landing (opt-in) page are two page kinds (SPF030)

- `references/page-kinds.json` and `scripts/page_kinds.py`: the landing role has two kinds, `sales` (Standard 12 or Long-Form 15 sections, buttons go to checkout) and `opt_in` (Long-Form 15 only, buttons open the form). The canonical section sequence is the copy spec's own; a kind that does not allow the declared copy form is refused.
- `write_intake.py --page-kind sales|opt_in`, enforced for production runs by the new intake validator `gate:intake_page_kind` (test runs exempt). `build_production_request.py --page-kind`, `stage_executor.py` (kind check, `PREFLIGHT_PAGE`, kind line in the mockup prompts), `wireframe_spec.py` (kind head on every slice, closing checkout panel or registration strip on the last), `design_board.py` (label, emphasis and record by kind) and the run report all carry the kind. The wireframe, mockup, PDF and overview-board pipeline is unchanged and shared.
- Routing: "signature sales page" is a Skill 71 trigger and a Skill 56 anti-signal; the Skill 49 bridge now requires `landing.page_kind`. The department map no longer claims Skill 56's sales page uses the shared image service.
- `tests/test_page_kinds.py` (new, 24 tests, no provider call).
- Closing band button (SPF030 repair 1): the closing band sits on the last slice, the founder letter, which both copy specs forbid a CTA of its own, so it used to ask for a button "reading the section's CTA label" that never exists while the same prompt said "no CTA". It now reads the page's last given CTA label (`page_kinds.closing_label`), prints that label as its own `CLOSING BUTTON LABEL` verbatim line, replaces the "no CTA" item and behaviour note on that slice only (wireframes) and ends the mockup slice on the panel or strip with the same label; the builder's `BUTTON` line says the same. A page that gives no CTA label at all is refused. The new tests run on the real example copy, where the founder letter has no CTA.

## 1.3.1 - 2026-10-19 - sync allowlist test passes in the 999 edition

- `tests/test_sync_allowlist.py`: the file that exists only in this repo must be absent in the 999 edition, so the same test passes in both. Version bumped so the G3 gate sees the skill content change. No production behavior changed.

## Unreleased - 2026-10-19 - test honesty: fixture-dependent modules report SKIPPED, not PASS; mobile anchor floor 18px

- `tests/`: two fixture-dependent modules (browser hygiene, swarm runner) now report SKIPPED with a named reason instead of a false PASS when their fixtures are not shipped; `test_validate_page.py` pins the 18px mobile anchor floor. Suite: 40 passed, 2 skipped. No production behavior changed.

## 1.3.0 - 2026-10-19 - signature page fidelity batch: design board, brand colors, reference use, review PDFs

One batch of the signature page fixes from the SPF020, SPF025 and SPF026 test runs, plain-English summary:

- Reference images are structure only. Pictures a client likes are used to copy layout and composition, never their content, and a bleed check fails the run when reference content shows up in a delivered image. A typed reference catalog with media-library links backs this.
- Brand colors are resolved first. The client's palette is looked up (exact owner match) and read from one place before any wireframe, mockup or image stage starts, and every later check reads that same palette.
- Go Full Page framework. A page color system, an image grade and a page pixel check are required; the hypersaturation step is never optional, a missing palette is refused, and colors outside the palette are refused in prose.
- Section count. One request section per canonical copy section; a mismatch fails closed, and prompts no longer carry "Pain N" framework names or slot canon text for slots that are not planned.
- Design Board. One client-approved board per page is made from the page's real images, after the image chain and before any wireframe; it sends only its own pictures and checks each declared text on the image.
- Design style choice. The client picks A Block, B Circle or C Hybrid, and the chosen style is checked against the image inventory (a circle check needs a real PNG).
- Composition library. Words over images, shaped crops and light fields, with flags, a light-field check and catalog URLs.
- Wireframe standard. Wireframe stages send the owner's liked sheets and an annotated build-spec prompt in the client's colors; a prompt that names no color is refused only when the plates are its subject; a half-delivered wireframe sibling skips the combined board instead of failing the stage.
- Combined overview boards. Every image stage also produces one all-in-one board (desktop page, guide and mobile parts), with the mobile head sized from the subtitle.
- Client PDF. Each image stage combines into validator-gated desktop and mobile review PDFs automatically; `validate_review_pdf.py --delivered` proves the client's section images and the delivered PDF are the exact validated build, and `--deliver` copies and re-validates it.
- Prompt budget. Composed prompts reach the 16,000 character floor, truncated copy is always refused, and with every new block added the composed prompts still fit the 20,000 maximum by dropping superseded palette and style prose.
- Tests: new modules for each unit are registered in `tests/run_tests.py`, and older tests follow the merged gates.
- Version bumped to 1.3.0 (`SKILL.md` frontmatter, `skill-version.txt`, `VERSION`).

## 1.2.24 - 2026-10-19 - fidelity wire: copy-source CTA, tier strip, prompt budget

- `scripts/stage_executor.py` carries the generation-wire repairs from 757ce86c0 and 770086e57, plus this repair round:
  - Request templates render the double-brace form first (`{{section_number}}`, `{{section_name}}`), so the values substitute instead of becoming literal `{token}` text; any leftover token-shaped placeholder fails closed before a provider call.
  - CTA recovery accepts the section payload (a label string or `{label, microcopy}`) and resolves the copy source through every real layout in authority order: the request's top-level `copy_source`, then `metadata.copy_source`, then `<run_dir>/inputs/copy.json`, then `<run_dir>/copy.json`; the first existing file wins. Labels are keyed by the canonical copy-source section id, never the request's band label. When an inline CTA and the copy source both carry a label and disagree, the copy source wins and a `WARN cta_conflict` names both; an inline label with no copy-source counterpart is used as before. A section marked `cta_required` with no resolvable label fails closed by section name.
  - `sanitize_prompt` strips cross-client project names derived generically from the visual-standards manifest basenames (no hardcoded client), every sentence carrying a tier verdict regardless of preceding tokens (named-sheet forms such as `Ref Tier H` and `AA Tier H`, and standalone forms such as `Tier H (flat, sparse)`, `Tier R (layered, photo-dense)` and the template heading `Tier R rich mockup, M4`), and every full-page WxH dimension pair; current-client content is untouched.
  - `prompt_budget()` reads `references/prompt-budget-policy.json`: below the 80 percent floor warns and names the deficit, above the maximum fails hard, and a per-section prose budget reserves the verbatim copy and contract blocks first so design-rules prose cannot crowd them out. Records carry `prompt_sizes`.
- `references/generation-execution.md`: states the accurate geometry story. Canvas geometry is per-image via `target_ratio()` with the `geometry_mismatch` warning; `stitch_sections.py` and `build_hybrid_board.py` are unchanged (already content-height), and no assembly-canvas fix is claimed.
- `tests/test_stage_executor_prompt_contract.py`: contract tests pin the double-brace render, the leftover refusal, CTA from the payload/copy source/required refusal, the two cross-client leak shapes plus dimension pairs, the below-floor warning, the per-section prose budget, the three real copy-source layouts (top-level, `metadata`, `<run_dir>/inputs/`) with the conflict warning and the `cta_required` refusal, and the standalone tier shapes. Registered in `tests/run_tests.py` `MODULES`, so the suite actually runs the repair's own tests.
- Version bumped to 1.2.24 (`SKILL.md` frontmatter, `skill-version.txt`, `VERSION`).

## Unreleased - 2026-10-17 - S71-06-Q1: the band governs in all contexts; two stale doctrine surfaces reconciled (Signature Launch room S71, B-19)

- Q1 ruled (MAIN, 2026-10-17, under owner Decision 1): the KIE rule 12 band governs in ALL contexts, including Signature Launch runs; packet doc 07 section 6 is reconciled as an erratum wherever it conflicts; there is no prompt_policy_id selector and no context split.
- `references/qc-contract.md`: erratum paragraph appended to the Style fidelity enforcement section. The section's former closing sentence (prompt length never passes or fails a prompt; element completeness governs; length is telemetry; a VERIFIED cap is the only hard ceiling) is recorded as superseded by the band: below the 80 percent floor fails (budget exit 3), above the maximum fails (budget exit 4), cap_status is provenance only. No gate, validator, threshold, or schema changed; the sentence itself is retained above its erratum for the record.
- `references/external-authorities.json`: erratum appended to the gpt-image-2-cap-divergence resolution. Its warn-only overflow clause for the NOT_PUBLISHED GPT Image 2.5 figure is recorded as superseded (band applies to the recorded maximum in full; overflow fails, budget exit 4). No cap value, pin, or checked_on changed; the divergence itself still routes to the owning rooms (matrix Q4).
- No version bump: the version pair is bumped once at candidate assembly (Lane B convention).

## 1.2.10 - 2026-10-15 - Decision 1: the rule 12 band is the native authoring target (update plan Items 4 and 23)

- `scripts/validate_prompt.py`: the KIE rule 12 band governs prompt length again, adopted as this skill's native authoring target by owner Decision 1 (2026-10-15), superseding Amendment 6 Part C wherever the two conflict. `band_numbers()` calls the shared enforcer's `budget()` for the verdict math (fallback arithmetic identical). Below the 80 percent floor fails (budget exit 3, naming the characters to ADD and the count to the 95 percent target); above the maximum fails (budget exit 4, naming the characters to CUT); floor-to-target passes with a warning; in band passes. Telemetry carries characters, percent_of_max, the budget block, and `ratio_confirmation`: the requested ratio is confirmed at validate time against the model's aspect-ratio enum in Skill 74's registry snapshot (confirmed / not_in_enum, which fails by name / unverified / not_recorded). The 2,000-character tripwire is retained for models with no recorded maximum; token-limited models render no character verdict. Part C's supersession is recorded in the module docstring's RETIRED section.
- `references/prompt-budget-policy.json`: carries the band block (floor 80 percent, target 95 to 100 percent; GPT Image 2.5 maximum 20,000, floor 16,000, target 19,000); cap_status survives as provenance only.
- `scripts/stage_gate.py`: `_prompt_budget_record()` records the validator's budget block on prompt-stage item close entries (best-effort; never blocks a passed close).
- `tests/fit_prompt.py`: restored to real fitting (grows fixtures to 97 percent of the policy maximum; synthetic test filler only, never a production authoring method).
- SOP Stage 7A/7B: the band is named as the native authoring target, reached by genuine specification across all nine categories, with padding a named failure; Stage 7B names the in-validator budget check and the ratio confirmation alongside the Skill 74 adapter check.
- Guide and SKILL.md (P2 surfaces, Decision 7): the guide's rule 12 paragraph presents the band as this skill's own authoring target with the Part C supersession recorded in the paragraph; the appendix prompt-length row and its note record the reconciliation; the lesson instruction authors all ten elements to the band by genuine specification; SKILL.md's Non-negotiables carry the same doctrine.
- Version bumped to 1.2.10 (SKILL.md frontmatter and skill-version.txt; the skill-local VERSION file is untouched).

## Unreleased - 2026-10-14 - Ruling 6: Signature Grade Block conformed to selective saturation

- `assets/brand/signature-grade-block.txt`: saturation prose conformed to the Secret Super Sauce doctrine (Image Guide v5 Sauce sections 2, 3, 23.2, 23.10; Guide section 8) under owner Ruling 6 (2026-10-14): the hero color and its one supporting accent are pushed to roughly 140 percent of natural while neutrals, skin, whites, blacks, and shadow detail stay protected; the former instruction to push global saturation is removed. The block's opening, structure, single-paragraph form, and closing lines are unchanged, and the verbatim mechanism (the block must START Element F in `SECRET_SAUCE_ONLY`) is unchanged.
- `tests/fixtures/prompt_good.txt`: the embedded copy of the block conformed identically (byte-identical to the canonical file, verified).
- `references/BlackCEO-Page-Brand-Law.md`: Signature Grade Block section annotated with the Ruling 6 conformance and the supersession of the archived global-push wording.
- No gate, validator, threshold, or schema changed; grade thresholds stay `null`.

## 1.2.7 - 2026-10-09 - operator wording scrub

- Wording scrub, behavior identical: the two-strike gate block in SKILL.md says the unlock is operator-only (no personal name).

## 1.2.5 - 2026-10-06

- `verify.sh`: the prompt validator sanity fixture failed under the 1.2.4 KIE rule-12 gate — `tests/fixtures/prompt_good.txt` is 6,795 characters, below the 16,000 hard floor of the GPT Image 2.5 Sunburst band. verify.sh now grows the fixture into the band with `tests/fit_prompt.py` (the same helper `tests/run_tests.py` uses, matching the 999-setup copy of this skill) before running the sanity check; a fit failure is reported as its own line. `--runtime-max 19000` dropped — accepted and ignored since 1.2.4.
- Version bumped to 1.2.5 (SKILL.md frontmatter, skill-version.txt, VERSION).

## 1.2.4 - 2026-10-06

- `scripts/validate_prompt.py`: the 5,000 to 20,000 house band and the 19,000 runtime warning are retired. KIE prompt rule 12 (owner order 2026-10-05): prompt length is 95 to 100 percent of the model maxLength, hard floor 80 percent, hard ceiling 100 percent, measured by the one shared enforcer `shared-utils/kie_prompt_enforcer.py` (wraps Skill 74 `prompt-budget --check`); the gate keeps no band of its own and its rejection names the exact characters to add or cut. New `--model` (default GPT Image 2.5 Sunburst); `--runtime-max` is accepted and ignored.
- `tests/fit_prompt.py` grows the fixture prompts into the band for the tests that need a passing prompt.
- Version bumped to 1.2.4 (SKILL.md frontmatter, skill-version.txt, VERSION).

## 1.2.3 - 2026-10-06

- The image-engine question now has an agent-facing step: SKILL.md "Image and video engine routing" and the SOP intake step tell the agent to run `scripts/write_intake.py ... --image-engine kie|agnes`. The intake stage reads `references/artifact-contracts.md` and closes only when `intake.json` carries `image_engine` (new `gate:intake_engine`; test i16).
- Model-source `evidence` also needs at least 3 words and may not be one repeated character.
- Version bumped to 1.2.3 (SKILL.md frontmatter, skill-version.txt, VERSION).

## 1.2.2 - 2026-10-06

- `scripts/write_intake.py` writes `intake.json` including `image_engine` (`kie` default, `agnes`), so a real Agnes run satisfies the stage gate; documented in `references/kie-generation-route.md` and `artifact-contracts.md`. Test i15.
- `stage_gate.py`: `evidence` for an explicit-request or department-pin model source must be at least 12 characters, not a placeholder and not the model id; test i14 extended.
- Version bumped to 1.2.2 (SKILL.md frontmatter, skill-version.txt, VERSION).

## 1.2.1 - 2026-10-06

QC fixes on the KIE integration (PR 1527).

- **M2** `stage_gate.py` transport check no longer trusts the receipt alone: each Skill 74 `task_id` must be unique and have its own successful, active result file in `receipts/kie74/`; two result files may not share a task id; the Agnes route requires `intake.json` `image_engine: "agnes"`; an `explicit-request` or `department-pin` model source needs `evidence`. Tests i10 to i14 added.
- Version bumped to 1.2.1 (SKILL.md frontmatter, skill-version.txt, VERSION).

## 1.2.0 - 2026-10-06

KIE integration (owner order: the landing page skill must work flawlessly with the KIE rules, and Skill 74 is the one approved KIE path).

- **KIE-1** New `references/kie-generation-route.md`: every image or video request routes policy owner (Skill 66 images, Skill 67 video, Skill 63 only when Agnes is selected) then Skill 74 transport (validate, preflight at price x 1.30, prompt-budget check, `submit --mode active`, wait, save immediately). GPT Image default via `latest-family`; N43 ratio rules; account limit 20 createTask per 10 seconds; no hard-coded prices, model ids or endpoints.
- **KIE-2** `scripts/stage_gate.py` + `references/stage-contract.json`: `image-generation-qc` now has `transport_required`. The stage closes only when the receipt carries a `transport` block (Skill 74, mode active, per-file task id, model id and source, preflight ok, budget exit 0, N43 ratios) and `cost.provider` matches the route. A hand-rolled createTask has no such receipt and cannot close the stage. Tests: `tests/test_stage_gate.py` i1 to i9.
- **KIE-3** Prompt length text now points to `07-kie-setup/references/kie-common-rules.md` rule 12 (95 to 100 percent of the model maximum, never below 80 percent) instead of the older 5,000-20,000 house band, the 8,000-14,000 working target and the 19,000 ceiling: SKILL.md, `references/authority-map.md`, the Production and QC SOP (Stage 7 and 8), the image guide v5 (start, section 1, section 12), EVALUATION-CHECKLIST. The length validator code in `scripts/validate_prompt.py` is not changed here; if its check disagrees with `prompt-budget`, the budget wins.
- **KIE-4** Submission limit corrected from 20 per 15 seconds to 20 per 10 seconds (rule 3) in `references/swarm-plan.md`, the SOP and the image guide. Retention (save immediately, links can expire within 24 hours) and the single-attempt 401/403 rule are stated in the route file.
- **KIE-5** `references/BlackCEO-Page-Brand-Law.md` notes that model names inside the quoted brand-law rule 5 are never typed by Skill 71; the policy owners resolve them. `references/artifact-contracts.md` documents the generation receipt. `verify.sh` requires the new reference.
- Version bumped to 1.2.0 (SKILL.md frontmatter, skill-version.txt, VERSION).

## 1.1.1 - 2026-10-05

Font fallback: "if a person doesn't provide a font, the system figures out the best for
the job" (Trevor, 2026-10-05). Brand fonts move from BLOCKED to DERIVE-AND-DOCUMENT;
every other MUST_SUPPLY value stays BLOCKED.

- **FONTS-1** `assets/brand/blackceo-brand.json` + `assets/brand/client-brand.template.json` carry a `font_policy` object (`when_brand_fonts_missing: "derive-document"`, `requires_rationale`, `requires_reviewer`, context note); the TREVOR_MUST_SUPPLY font values are unchanged — the policy, not invented names, is what ships. `assets/brand/brand.schema.json` allows `font_policy` (optional, same shape).
- **FONTS-2** `scripts/validate_visual_direction.py`: brand `fonts.*` placeholders no longer FAIL when `font_policy` authorizes derive-document. Instead the bible must be derived-and-documented: `fonts_source == "derived"`, non-empty `font_rationale`, `font_reviewer` named (FAIL, one reason per line, when any is missing); a MUST_SUPPLY or banned font inside `bible.fonts` still FAILs; every non-font MUST_SUPPLY key (logo, masthead, founder_photos, page references) still FAILs naming each key. Exits stay 0/1/2.
- **FONTS-3** `scripts/validate_page.py`: `brand_fonts()` returns a derived flag; under derive-document the "not a brand font"/"not loadable" font checks become WARN lines (`WARN font (derived): ...`) instead of FAIL, while a banned font still FAILs. Exit codes stay 0/1/2.
- **FONTS-4** `scripts/stage_gate.py`: `gate:must_supply` no longer blocks intake when the only missing keys are `fonts.*` under derive-document (logo/photos still block); `gate:brand_fonts` accepts a derived font map (real families not in the placeholder brand list pass; a placeholder in the font map fails; banned fonts fail). Also fixes a latent `"fonts" and "utf-8"` encoding-arg quirk in `find_must_supply_keys`.
- **FONTS-5** Docs: `references/BlackCEO-Page-Brand-Law.md` "Fail closed" gains the font carve-out (derived-and-documented, never blocked; banned fonts still bound; everything else still blocks). SKILL.md brand bullet and the "pending means BLOCKED" line get the same carve-out. SOP Stage 3 font map states the derive-rationale-review flow.
- **FONTS-6** Tests: `tests/test_validate_visual_direction.py` (12 tests — derived pass, missing fonts_source/rationale/reviewer fail, placeholder font in bible fails, banned font fails, non-font key still fails) and `tests/test_validate_page.py` (9 tests — derived policy WARNs not FAILs). All 32 existing tests stayed green before the new ones were added.
- Version bumped to 1.1.1 everywhere (SKILL.md frontmatter, skill-version.txt, VERSION).


## 1.1.0 - 2026-10-05

Enforcement fixes after the failed 2026-10-01 page test (order:
BLACKCEO-SKILL-71-ENFORCEMENT-FIX-ORDER.md). Every item ID from that order is
listed in the entry.

- **A1.4-6** Brand is now a machine-readable file every stage loads: `assets/brand/blackceo-brand.json`, `assets/brand/brand.schema.json`, `assets/brand/client-brand.template.json`, `references/BlackCEO-Page-Brand-Law.md`; SKILL.md "Read only what the current stage needs" opens with the brand bullet; SOP Stage 3 and Stage 6 read fonts/palette from the brand file exactly; `authority-map.md` names the brand file and Page Brand Law the top authority for page colors, fonts, logo, and founder imagery.
- **A2.1-2** No direction at intake means `SECRET_SAUCE_ONLY` — never agent-delegated style choice; SKILL.md states it and the v5 image guide's selection step 4 requires explicit owner delegation (`creative_direction: "delegated"`); `scripts/validate_visual_direction.py` enforces it with color/font/placeholder checks.
- **A3** Signature Grade Block restored as a constant: `assets/brand/signature-grade-block.txt` (byte-for-byte from the archived IMPROVED-FRAMEWORK-v2 section 2.4); required verbatim in every `SECRET_SAUCE_ONLY` prompt via `validate_prompt.py --sauce-only`; image guide section 8 states it.
- **A4** `assets/page-references/README.md` lists the three REQUIRED page-layout reference files; `authority-map.md` marks `BlackCEO-Master-Visual-Reference-Guide.png` an image-style menu only, never a page-layout/page-color reference.
- **B1** A mockup is a real rendered image: SOP Stage 6 and Stage 11 outputs are `mockup.html` plus `part-*.png` renders by `scripts/render_page.py`; Stage 12 adds "the final mockups are the visual target"; `validate_page.py --mode mockup` brand-checks the mock before any image work.
- **B2** `scripts/stage_gate.py` is mandatory: check/close/report; `references/stage-contract.json` owns stage IDs, artifacts, validators, review and score requirements; SKILL.md states the gate cannot be bypassed and `validate_state.py` remains for back-compat.
- **B3** Stage order owned by the gate; SKILL.md: "If a run order lists fewer stages than `references/stage-contract.json`, follow the contract and record the order's omission in the report."
- **C1-C6** (scripts, other lane) `render_page.py`, `compare_sheet.py`, `html-qc-rubric.md`, `validate_page.py`, extended `validate_public_copy.py`, extended `validate_prompt.py`, extended `validate_image_manifest.py`, `validate_image_grade.py`.
- **D1** `references/swarm-plan.md` — one agent per item, per-image fan-out, reviewers start when their item lands; stage contract fan-out deps.
- **D2** Stage-contract `reads` field is the only reading list per stage; SOP:154 narrowed to the image guide's crop/face/hair requirements section.
- **D3** SKILL.md + swarm-plan: agents write receipts; the orchestrator learns results only from `stage_gate.py check/close` output, never chat replies; no recovery lanes.
- **E1** `stage_gate.py report` writes `REPORT.md`; SKILL.md: report to the owner by pasting REPORT.md's overall line, stage table, and cost line — no self-written stage-status summary.
- **E2** "Nothing marked 'pending confirmation' may ship; pending means BLOCKED." in SKILL.md; invented tokens fail `validate_visual_direction.py`.
- **F1** Installed-only 1.0.2 fixes and files ported into this repo copy (CHANGELOG, EVALUATION-CHECKLIST, START-HERE, VERSION, adapters/, agents/openai.yaml, references/runtime-adapters.md, scripts/install_local.py, tests/); SKILL.md merged to one text (installed 1.0.2 fix wording wins, repo OpenClaw seam sections kept); verify.sh now runs `python3 tests/run_tests.py`.
- **F2** Five dead links to the removed `BlackCEO-Signature-Image-Prompt-Creation-Guide-v1.md` re-pointed to `BlackCEO-Signature-Image-Intelligence-and-Prompt-Creation-Guide-v5.md` (SOP x3, Standard v6, Long-Form v6).
- **F3.1** `authority-map.md`: qc-contract thresholds win over style libraries (average >=8.5, each >=8, 3 repair attempts).
- **F3.2** Photographers library section 6 heading: "Not used by Skill 71 — one style per page."
- **F3.3** Image guide: "this v4 master" -> "this v5 master".
- **F3.5** `artifact-contracts.md` stage names now point to `references/stage-contract.json`; stage IDs live in SKILL.md.
- **F3.6** SOP scope note: OpenClaw direct-response/VSL sales-page stacks route to Skill 56; SOP sales-page notes apply only to an explicitly assigned single BlackCEO Signature page.
- **F3.7** SOP:302 links `references/html-qc-rubric.md` for the "every required criterion >=8" rule.
- Version bumped to 1.1.0 everywhere (SKILL.md frontmatter, skill-version.txt, VERSION).


## 1.0.2 - 2026-10-01

Compatibility, safety and documentation fixes found by the Opus review of the landing-page
skill window plus the full page test. No methodology, writing, visual, QC, threshold or
production-order change.

1. `SKILL.md` intake: paid providers (Kie, Agnes, GHL, Vercel) use ONLY the client's own keys from that client's own `secrets.env` — never an operator's or another client's key; if a key is absent, the stage is marked BLOCKED. The same intake list now asks for a per-job image cap (count) — a cap, never an approval gate.
2. Large references note in `SKILL.md`: the style libraries are large — run the copy and image stages in separate sessions or subagents, and grep a style library by Style-ID (`VDL-nnn` photographic, `CIS-nn` cinematic, `ART-nn` visual artist) instead of reading it whole.
3. Adapter READMEs (`adapters/claude-code/README.md`, `adapters/claude-nine/README.md`, `adapters/codex/README.md`): Windows command line using `py scripts/...`, and the Pillow prerequisite noted where the PDF review test is documented.
4. `references/`: five dead links to the removed "Image Prompt Creation Guide v1" (`SOP-v1.md` x3, `Standard-v6.md`, `Long-Form-v6.md`) re-pointed to the v5 image guide; the image guide now states that when the onboarding repository is absent, the rules in that guide apply and nothing is fetched; `SOP-v1.md` GHL test-form step now requires a named test contact the owner approved for testing and never fires a live client automation.
5. Script fixes: `scripts/install_local.py` continues past a Codex-root conflict and creates absent roots instead of returning early on the first one; `scripts/validate_state.py` no longer crashes on a non-object stage; `scripts/validate_image_manifest.py` no longer crashes on an unhashable id and no longer false-fails authoring dialects against map-dialect schema; `scripts/validate_prompt.py` no longer false-fails on the ordinary English word "placeholder" (the bracketed marker and the bare `PLACEHOLDER` token still fail).
6. 999-setup installers: `setup-macos.sh` and `setup-windows.ps1` install Pillow the safe way (`python3 -m pip install --user Pillow` on macOS CLT python, `py -m pip install Pillow` on Windows) and link the bundled skills into `~/.codex/skills` and `~/.agents/skills` when `~/.codex` exists. `--break-system-packages` is never used.

The page-test artifact also carries the wireframe Section 3 overlap fix (the image frame no longer covers the text and CTA in `desktop-part-B.png`).

## 1.0.1 - 2026-10-01

Two compatibility fixes. No methodology, writing, visual, QC, threshold or production-order change.

1. `python` -> `python3` in `adapters/claude-code/README.md`, `adapters/claude-nine/README.md`, `adapters/codex/README.md`, and `references/runtime-adapters.md`. On macOS only `python3` exists; the documented `python` commands fail with exit 127.
2. `scripts/install_local.py` now knows both Codex skills roots. `DEFAULT_ROOTS["codex"]` was `~/.agents/skills` only; it is now `~/.agents/skills` and `~/.codex/skills`, and the installer links into every root listed.

## 1.0.0 - initial

First packaged release of the BlackCEO Signature Page skill.
