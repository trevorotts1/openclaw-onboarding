# Stage runbook

Source: manual 02 B1 step 4; stage ids are `batch_mode/batch.py:112-125` STAGES. One
row per stage: the exact command to run for that stage and what it produces. The
`factory.py next` subcommand returns these rows; the agent loops next -> run -> register -> next.

Run each command from this skill's root (`75-drama-song-ad-factory/`). Substitute
`{RUN}` (the run dir), `{RUN_ID}` (the run id) and the other `{...}` placeholders
before running; the `{...}` names are the ones in
`scripts/core/intake_preflight/stage_commands.json`.

This table is a human copy. The control tool reads
`scripts/core/intake_preflight/stage_commands.json`. A test fails when the two disagree.

| stage id | command | produces |
|---|---|---|
| research | `python3 scripts/core/research_engine/research.py --brief '{RUN}/brief.json' --outdir '{RUN}'` | `research/{market,audience,competitors}.md` + `evidence.json` with every claim source-cited. |
| creative-strategy | `python3 scripts/core/story_arc/story_arc.py --story '{RUN}/creative/story.json'` | Validated twelve-beat story arc (agent authors `creative/story.json`; missing beats fail). The story plan also names its VILLAIN (person or not a person: cancer, debt, a layoff, a lie, burnout, fear, the inner critic, a system) - see FU-U16 below. |
| script-lyrics | `python3 scripts/core/lyric_writer/lyric_writer.py --lyrics '{RUN}/creative/lyrics.json' --brief '{RUN}/brief.json'` | Sung lyric script passing sung-copy rules (first-person, pronunciation, CTA). STOP RULE: at most 3 validator rounds (lyric_writer, check_lyric_sheet, words_fit); still failing -> stop, report the exact gate and ask the client ONE question; never grid-search, never exceed about 10 minutes, never edit a validator. |
| music | `python3 scripts/core/song_choices/song_choices.py generate --run-dir '{RUN}' --request '{RUN}/music/req.json' --ledger '{RUN}/spend.sqlite3' --run-id '{RUN_ID}'` | Suno song master and timing map for the approved lyrics, on a reserved ledger attempt. This ONE command is the music stage on a clean install: it supplies the production transports itself (`scripts/core/song_transports.py` -- measurements decoded off each take's own audio, every paid take kept under `$RUN/music/takes/<variant>/take-NN/`, the one word-timing step, and the pace order), attaches the run's recorded four-pick card receipt, and hands the `script_words` gate the approved sheet's lyric lines. When the card's SONG APPROVAL answer is Yes it makes three labelled versions of the same sheet in parallel lanes (`generate_choices`), not one; orchestrated runs pass `--variant <variant_id>` or `--unit-id WW-00N` to make exactly ONE. The lower-level row below describes the one-song case only: `kie_dispatch.py dispatch --model <suno-model-id> --request "$RUN/music/req.json" --save-dir "$RUN/music" --ledger "$RUN/spend.sqlite3" --run-id "$RUN_ID" --logical-key suno --attempt-id "" --cost "$COST_MINOR"` still works for a single hand-built job, but it supplies no transports, no receipt and no sheet words -- the `generate` row is the one to run. |
| music-offer | `python3 scripts/core/song_choices/song_choices.py offer --run-dir '{RUN}'` | Checks and delivers the three saved versions after `generate`: rebuilds the three delivery results from the run's own saved takes, computes D4 (three audibly different versions) once across them, writes/refreshes each take's acceptance record and delivers the offered versions (`SONG-CHOICES/` folder, title tags, README.txt, client message). `generate` alone never offers anything. The stage holds at the pick until `song_choices.py pick --run-dir "$RUN" --reply <1|2|3>` records the client's choice; the picked file is `$RUN/music/picked-song.mp3`. |
| continuity-bible | `python3 scripts/core/character_continuity/stage.py advance --run-dir '{RUN}' --run-id '{RUN_ID}'` | Continuity-bible stage runner (one executable step, never a separate manual action): typed load of the agent-authored Character DNA + product DNA + style bible records (`continuity/qc-records.json` LIST shape with legacy dict-wrapper migration, `continuity/makers.json`), the `qc_gate` stage gate always against the DECLARED required evidence (`character_continuity.stage.REQUIRED_CHECKS`, never derived from the records that arrive), then the guarded `state_store` advance of the `continuity-bible` row and the seven downstream stages' rows reported back. `--action check` evaluates without advancing, `--action downstream` lists the seven downstream rows. The registry reconciler predicate is `character_continuity.stage.proven` (`register()` wires it into factory's `_RECONCILIERS`). |
| storyboard | `python3 scripts/core/shot_planner/speaker_check/speaker_check.py check --env '{RUN}/storyboard/shot-list.json'` | Speaker-visible shot list bound to lyric timing; fail-closed before storyboard approval (planner binding via `shot_planner.shot_planner.bind_plan`, import-only). Every villain carries its OWN shots tagged `villain` (or `villain_visibility` outside `none`); the shot's pain and rise tags ride the same shots (FU-U16). |
| image-keyframes | `python3 scripts/core/kie_dispatch/kie_dispatch.py dispatch --model '{MODEL}' --request '{RUN}/generation/req.json' --prompt-file '{RUN}/generation/req.prompt.txt' --save-dir '{RUN}/generation' --ledger '{RUN}/spend.sqlite3' --run-id '{RUN_ID}' --logical-key keyframes --attempt-id '' --cost '{COST_MINOR}'` | Keyframe images for every planned shot, delivered only after `final_assembler`-independent QC records exist. Every image-to-video clip has a START picture (`storyboard/stills.json`) and an END picture (`storyboard/end-stills.json`), so 10 clips = 20 pictures; a non-H3 model that takes no end frame keeps the start picture and the plan names it `END_FRAME_UNSUPPORTED` (`frame_support`). |
| video-generation | `python3 scripts/core/kie_dispatch/kie_dispatch.py dispatch --model '{MODEL}' --request '{RUN}/generation/req.json' --prompt-file '{RUN}/generation/req.prompt.txt' --save-dir '{RUN}/generation' --ledger '{RUN}/spend.sqlite3' --run-id '{RUN_ID}' --logical-key 'video-{SHOT}' --attempt-id '' --cost '{COST_MINOR}'` | Per-shot video clips on reserved KIE attempts, one logical key per shot (`video-<shot>`) so each clip is its own initial ledger job (model id from `video_router`). The lip-sync windows keep THIS row verbatim on the Agnes path too. MiniMax H3 (`minimax-h3/*`) refuses a hand-written prompt: build its request with `python3 scripts/core/prompt_templates/make_h3_request.py --spec <spec.json> --characters <chars.json> --first-frame-url <start link> --last-frame-url <end link> --start-upload-receipt <start.json> --end-upload-receipt <end.json> --out "$RUN/generation/video-req/shot-NN.json" [--card-receipt ...] [--storyboard-plan ...] [--storyboard-review ...]`, which assembles through `prompt_templates.assemble_h3`, measures the model's own band (5,000-6,800 of a 7,000 cap) and attaches the matching `prompt_receipt`; never substitute another model to get a prompt through. |
| agnes-keyframes | `python3 scripts/core/agnes_dispatch/agnes_dispatch.py image --request '{RUN}/generation/segments/segment-{SEGMENT}-{ROLE}-req.json' --prompt-file '{RUN}/generation/segments/segment-{SEGMENT}-{ROLE}.prompt.txt' --save-dir '{RUN}/generation/segments/segment-{SEGMENT}' --ledger '{RUN}/spend.sqlite3' --run-id '{RUN_ID}' --logical-key 'keyframe-seg-{SEGMENT}-{ROLE}' --attempt-id '' --aspect-ratio 9:16 --run-dir '{RUN}' --stage image-keyframes` | Agnes path only (`agnes.answer == "yes"`): the keyframes from Agnes Image 2.5 Flash at 2K, no words in the picture (`onscreen_text.no_text_block()` in the prompt, bake or overlay per `onscreen_text.decide`). TWO pictures per clip (Trevor 2026-12-01): `next` hands out one job per segment and role (`{ROLE}` is `start` or `end`), so 10 clips = 20 pictures and a 90 s ad = 9 clips = 18 pictures. Each picture is `generation/segments/segment-{SEGMENT}/keyframe-seg-{SEGMENT}-{ROLE}.png` (or `.jpg` when Agnes sends a JPEG; every reader takes either), logical key `keyframe-seg-{SEGMENT}-{ROLE}`, one spend_ledger row at cost 0 plus one quota row. **If Agnes answers busy (`AGNES_IMAGE_BUSY`, HTTP 429 `rate_limit_exceeded`): nothing was spent and the refusal does not use up the picture's attempt budget. Wait, then run this SAME command again with the SAME logical key and a new attempt id (leave `--attempt-id` empty); never invent a new logical key such as `keyframe-seg-{SEGMENT}-{ROLE}-r2`.** The door already paces its own picture calls (one at a time, backoff with jitter, `Retry-After` honoured), so no outside throttling is needed. A picture already saved under a `-rN` retry name is found by every reader and never remade. Replaces the `image-keyframes` row; every other row is untouched. |
| agnes-video-segment | `python3 scripts/core/agnes_dispatch/agnes_dispatch.py video --request '{RUN}/generation/segments/segment-{SEGMENT}-req.json' --save-dir '{RUN}/generation/segments/segment-{SEGMENT}' --ledger '{RUN}/spend.sqlite3' --run-id '{RUN_ID}' --logical-key 'video-segment-{SEGMENT}' --attempt-id '' --seconds 10 --poll-s 15 --pool-dir '{RUN}/control/agnes-pool' --run-dir '{RUN}' --stage video-generation` | Agnes path only: ONE fixed 10-second clip for segment `<segment>` (`segments = ceil(delivered / 10)`), made from that segment's approved START picture (`first_frame`) and approved END picture (`last_frame`) sent together in keyframe mode; both links are read from `generation/segments/segment-{SEGMENT}-req.json` and a clip missing either one is refused `AGNES_END_FRAME_MISSING`. Run as a background job with at most 2 in flight, polling no faster than every 15 seconds, cost 0. `next` hands out one segment at a time and answers `waiting` (`agnes-video-running`, or `agnes-quota-next-day` until the next 00:00 UTC reset) while they run. Lip-sync windows never use this row: they keep `video-generation`. |
| qc-retakes | `python3 scripts/core/retake_manager/retake_manager.py --request '{RUN}/qc/retake-request.json'` | Targeted retake plan naming only failed units, capped at 2 attempts per unit. |
| assembly | `python3 scripts/core/final_assembler/assembler.py '{RUN}/edit/timeline.json' '{RUN}/edit/ad.mp4'` | Frame-exact ffmpeg master render of `blackceo.timeline/v1`. |
| clips | `python3 scripts/core/clip_cutdown/clip_cutdown.py '{RUN}/edit/timeline.json' --length '{LENGTH_S}' --master '{RUN}/edit/ad.mp4' --outdir '{RUN}/edit/clips'` | 3, 5 and 10 minute ads only: the 60-second and 90-second clips cut from the master on whole lines, hook placement kept (FFmpeg only, no spend). Prints `[]` for 60/90 s. |
| lip-sync | `python3 -m lip_sync run --run-dir '{RUN}'` | Lip-sync windows only, after the `clips` row: the whole lip-sync chain in one command for every approved shot that carries `lip_sync_line_ids` - the measured picture gate and its sha256-bound upload, the own-line whole-sentence piece cut from the track the Voice Map names for its role (`split_stem` lead/backing tracks), the piece uploaded under its own receipt, the paid `omnihuman-2-0` job (one picture plus audio, no prompt, watermark off) through `kie_dispatch`, then `lip_gate.run_gate` (the 2-try rule, the attempt ceiling, `load_governor.kie_request`). Writes one evidence row, one dispatch receipt and one eye record per clip under `$RUN/control/lip-sync/`; `final_assembler`'s `check_plan` reads the receipt each row's `artifact.provenance.receipt_path` names and REFUSES when the command was never run. This row is a module invocation: run it from `scripts/core` (or with `scripts/core` on `PYTHONPATH`). The lip-sync windows keep the plain `video-generation` row for everything that is not a mouth: nothing here re-plans clips. |
| trailers | `python3 scripts/core/clip_cutdown/clip_cutdown.py '{RUN}/edit/timeline.json' --length '{LENGTH_S}' --master '{RUN}/edit/ad.mp4' --outdir '{RUN}/edit/clips'` | Campaign runs only (`method.json` purpose `campaign`): `next` presents THIS row as the `clips` stage in front of `delivery`, and keeps presenting it until `$RUN/edit/clips` holds its cut files. Same `clip_cutdown.py` command as `clips`, read one way more: on a method campaign timeline `clip_cutdown.plan_clips` returns `trailer.plan_trailers` + `ad_clip.plan_ad_clips`, so the run gets two 60/90 s trailers (episode destination, "watch the full episode" end card) and two ad clips (offer destination), each recording its own source in/out and destination. Never a second command: one call makes both. |
| final-qc | `python3 scripts/core/qc_gate.py evaluate --run '{RUN_ID}' --stage final-qc --records '{RUN}/qc/records.json' --makers '{RUN}/qc/makers.json' --required '{REQUIRED_CHECKS}'` | Approved final-QC verdict records on the rendered master (independent reviewer, UNAVAILABLE never passes). |
| delivery | `python3 -m delivery_package package --run-dir '{RUN}'` | Packages the run into `$RUN/delivery` through the run's own resolved obligations (the twelve numbered items, or eleven when the chosen length owes no clips) and prints one JSON envelope (`ok`, `items`, `missing`, `problems`); exit 0 only when `contract.verify_folder` opens every owed file. This row is a module invocation: run it from `scripts/core` (or with `scripts/core` on `PYTHONPATH`). A missing packaging input is refused by STAGE (`music/word-timings.json` and the two stems -> the music stage, `edit/timeline.json` -> the edit stage). Then the delivery gate record: `python3 scripts/core/qc_gate.py evaluate --run "$RUN_ID" --stage delivery --records "$RUN/qc/records.json" --makers "$RUN/qc/makers.json" --required <required-checks>`; board event follows via `cc_sync` (import-only). |
| platform-fit | `python3 -c 'import json,sys; sys.path.insert(0,'"'"'scripts/core'"'"'); from platform_fit import platform_fit as pf; print(json.dumps(pf.check(pf.probe_file('"'"'<delivered-file>'"'"'), '"'"'<placement>'"'"'), indent=2, sort_keys=True))'` | Paid and social runs only (`method.json` purpose `paid_ad` or `short_post`), and `next` carries this command on the `delivery` presentation so it runs before the delivery gate. One verdict for the delivered file against the researched spec row: `PASS`, `FLAG`, `UNDETERMINED` or `NOT_AVAILABLE`, with the row's source URL and read date. A row past its re-verify window answers `STALE_SPEC`, which is a FLAG naming the URL to re-read and never a PASS; nothing here is a second copy of the spec table (`platform_fit/platform-specs.json` is the one). |

**Stage 3 stop rule (script-lyrics, v2.9.70).** Run the lyric validator (`lyric_writer.py`), the hook/recipe check (`suno_recipe.check_lyric_sheet`) and the words-fit check (`words_fit.preflight`) at most **3 rounds**. If a gate still fails after round 3, STOP: report the exact gate, its reason code and the failing lines, and ask the client ONE question with the concrete choices, numbered, in one message (in a Claude Code session use the AskUserQuestion tool; on an OpenClaw box send it on the client's own channel with `openclaw message send` and wait for the reply) (for example: use these client words as written, pick a longer length, cut the named lines). Never grid-search word counts or rewrites, never spend more than about 10 minutes on this stage, and never edit, bypass or monkey-patch a validator during a run -- a gate that contradicts another gate is a skill defect to report, not a puzzle to solve.

Storyboard approval point: after `image-keyframes` and before `video-generation`. The stills are made first (cheap), then the client sees each shot's written card AND its still together (`storyboard_director/approval_package.py`: `build` the message, `approve` to open the 14.1 gate, `revise_shot` to redo one shot). `kie_dispatch` refuses any video job until the shots are `storyboard_approved`.

Wiring (live run): `factory.py next` returns outcome `waiting`, reason `storyboard-approval-required`, instead of the video command until the gate is open. Run `python3 scripts/core/intake_preflight/factory.py storyboard --run-dir "$RUN" --target <chat id>`: with STORYBOARD APPROVAL = Yes it sends the message, then each still as an image in shot order, through `openclaw message send --channel telegram` (the sender the choice card uses), records the stage `WAITING_APPROVAL` and stops; calling it again with no `--reply` sends nothing (resume-safe). `--reply GO` approves and writes `$RUN/storyboard/gate.json` (the request's `storyboard` block); `--reply "shot 2: change ..."` redoes only that shot (put the new picture at `$RUN/storyboard/redo/<shot_id>.png`, then call again) and re-sends only that shot. With = No the same command approves silently once the stills pass. Inputs: `storyboard/{shot-list,contracts,stills}.json`, answer in `control/card-receipt.json` key `storyboard_approval`. Code: `storyboard_director/approval_runner.py:run`.

Script approval (card question SCRIPT APPROVAL): between `script-lyrics` and `music`, automatic. `factory.py next --run-dir "$RUN" [--target <chat id>]` runs it when `music` is next and the card answer (`$RUN/card-answers.json`) is Yes: story and lyric checks, `request_approval`, the script sent through the client-delivery path, the run recorded as waiting, outcome `waiting` (exit 2, the `factory.py` row of the `Exit codes by tool` table in `references/cli-contract.md`), no music command. The client's reply: `factory.py script-reply --run-dir "$RUN" --reply "<words>"` (approve -> `next` hands out `music`; anything else: apply the edit to `creative/script.json`, run `script-reply` again, it re-checks and re-sends). Resume never re-sends a delivered script. The music dispatch finds the record in the run folder itself. When the client answered No there is no pause.

Story arc rule (FU-U13): every ad's story runs struggle -> what changed -> the
product is why -> get the product. The product is named and connected inside
the lyrics AND on screen (cover, title, link), never only on an end card. The
script-lyrics stage plans the spoken-word parts and the struggle motion shots
from the source material; the plan carries `product_connection` (seconds and
percent of runtime). The aim is 10-15% of runtime connecting story to product
-- a TARGET, not a hard cap: the planner computes it, the final-qc delivery
checklist measures it (row `PRODUCT_CONNECTION` in `delivery_checklist`), and
outside the band is a FLAG with the measured seconds and percent, never a
blocker by itself. The choice card shows the planned seconds and percent.

Music stage lifecycle (state store owner): `next` only reads `control/state.sqlite3`; the music row is moved by `python3 scripts/core/intake_preflight/factory.py music --run-dir "$RUN" --owner <worker id> --action <start|wait-provider|wait-approval|resume|complete|fail|park|reopen>` (`next` returns these under `data.lifecycle`). `start` claims music BEFORE any generation (NOT_STARTED -> READY -> RUNNING; the live owner calling it again heartbeats and resumes, another live owner is refused, an expired waiting lease is reconciled first, never resubmitted). `complete` needs the live lease, the existing song gate (`SONG_PICK_MISSING` parks the row in WAITING_APPROVAL, any other hold is FAILED_BLOCKED), non-empty audio in `$RUN/music`, and an independent `qc_gate` PASS (`--records`, `--makers`, `--required`); only then RUNNING -> QC -> COMPLETE and `continuity-bible` becomes eligible. One parent worker owns the music lease; the three variant units own their take folders, never a second claim. The command never buys or regenerates.

The client decides (WW-21, updated 2026-12-01). When the client keeps or approves a song, in any clear words, record it with `song_choices.py keep --run-dir "$RUN" --variant N --reply "<their words>" --who <client chat id>` (client-kept is written automatically) and carry on. The take's measured notes stay on record as information. Show them to the client once in plain words, and never use them to block or to force a redo. The operator-decision route below is only for operator-run sessions with no client, and it is never mentioned to a client.

Operator-run sessions only (no client in the chat): when a gate fails on MEASURED evidence and the run owner decides to advance anyway, record the decision FIRST as `music/acceptance/operator-decision.json`:

```json
{"decision": "ACCEPTED_RISK", "operator": "<who>", "at_utc": "<ISO-8601 UTC>",
 "gates_not_proven": ["D5"], "measured_evidence_digest": "<sha256>",
 "reason": "<what was decided and why>"}
```

Then complete with `--operator-decision "$RUN/music/acceptance/operator-decision.json"`. The take-level records are untouched and no measured gate is rewritten. A hand-set label (`MANUAL_RELABEL`) is not evidence, so the operator re-measures the delivered audio instead. None of this is ever said to a client.

Song choices (FU-SONG-APPROVAL): when the card's SONG APPROVAL answer is Yes, the `music` stage makes three labelled versions instead of one: `song_choices.build_requests` -> `generate_choices` (parallel, each take judged by `song_dispatch`, a fail regenerated once) -> `deliver_choices` (`SONG-CHOICES/` in the delivery folder, title tags, README.txt, client message). The stage order then holds at the pick: `factory.py next` and `kie_dispatch` refuse every later stage (picture timing, images, video, lip-sync) with `SONG_PICK_MISSING` until `python3 scripts/core/song_choices/song_choices.py pick --run-dir "$RUN" --reply <1|2|3>` records the client's choice; the picked file is `$RUN/music/picked-song.mp3`. The card answer is written to the run when the recap is confirmed (`factory.py card --step --run-dir "$RUN" ...`); `deliver_choices(..., target=<chat id>)` sends the message and the three files together (`send_choices`). On No nothing changes.

Reconciled music direction (WW-29), before any `music` dispatch: do not mandate wordless held-note openings or a premature hook. The opening vocalise is OPTIONAL — one short note when a sheet uses one, never a forced lead-in — and the hook is the payoff, so `music_director.build_generate_request(..., true_at_beat=...)` emits the sheet's hook plan and the gate measures the first hook at or after `true_at_beat` (`sung_hook/hook_placement`). R&B Flow directs rhythmic speech-rhythm rap verses contrasted with a fully sung melodic R&B hook (`references/prompt-templates/music/rnb-flow.json`). The FINAL style text is `suno_recipe.style_text(style_id, sheet, vocal_gender, pace_plan)`, built from the style's own `style_parts`; over the 1000-character cap the skill shortens it itself, never dropping a required clause and never changing the style the client chose (`STYLE_TOO_LONG` is logged only; the client is asked nothing). `song_dispatch.validate_request` reads the required directions and the transmitted `negative_tags` from the createTask envelope's nested `input` and refuses anything missing before spend. Delivered-audio acceptance has five gates only (WW-21, `song_dispatch.accept_audio_results`); nothing regenerates until the client asks for it (their recorded answer funds the redo).

Song files (H14): before the delivery gate, build the audio-only deliverables with `delivery_variants.build_song_files(mix, $DELIVERY, <ad name>, instrumental)` then `write_song_docs($DELIVERY, rows)` (MP3 320 kbps + WAV named after the ad, plus the instrumental pair if one exists; both listed in `delivery-receipt.json` and `README.md`). Gate it with a `song_files` QC record (`python3 scripts/core/delivery_variants/song_files.py check $DELIVERY <ad name>`, exit 5 = a song file is missing); include `song_files` in the delivery `--required` list.

Caption file (DEL-10): the same delivery folder also ships the caption file so the client can clean it up in an editor. Build it from the cues the run already measured: `cues, _ = caption_timing.captions(<approved sheet>, <timing receipt>)`, then `delivery_variants.export_captions_srt($DELIVERY, cues)` writes `10 - Captions.srt` — the SRT text is `captions_burn.build_srt`, the same builder the caption burn uses, so the file and the burned captions cannot drift. No measured cues is a refusal receipt and NO file: no clock is ever invented. Gate it before delivery: `python3 scripts/core/delivery_variants/caption_srt.py check $DELIVERY` (exit 5 = the file is missing or not valid SRT).

Cover image / thumbnail (DEL-08): also before the delivery gate, build the ONE cover image with `python3 scripts/core/delivery_variants/cover_image.py build --run "$RUN" --delivery "$DELIVERY" --ad-name "<ad name>"` then `write_cover_docs` (the CLI already does both). It picks ONE still from the run's own frame selection (`$RUN/storyboard/stills.json`, gated by the storyboard approval, face-visible shot first) and puts the approved script's title on it: exactly one image lands in the delivery folder as `08 - Cover Thumbnail.png`, default 1280x720 (16:9), title inside the same title-safe inset the variant engine uses. The title rides `drawtext=textfile=` with `expansion=none`, so it is data — never parsed as filter syntax — and the render goes through `load_governor.run_ffmpeg`. Gate it with a `cover_image` QC record (`python3 scripts/core/delivery_variants/cover_image.py check $DELIVERY <ad name>`, exit 5 = the cover is missing, its sha256 does not match, or its pixels do not measure 1280x720); include `cover_image` in the delivery `--required` list. A build with no `drawtext` filter in its ffmpeg refuses with `COVER_DRAWTEXT_UNAVAILABLE` (point `--ffmpeg` at a build that has libfreetype) — a cover without its title is never shipped.

Three audio versions (DEL-01): the same delivery folder also ships the song three clearly-labelled ways, from the audio the run already produced (the finished mix, the instrumental the run made, the vocal stem saved for every take -- never re-synthesised here): `delivery_variants.build_audio_versions(mix, $DELIVERY, instrumental, vocal_stem)` encodes `01 - Full Song.mp3`, `01 - Instrumental.mp3` and `01 - Voice Only.mp3` (MP3 320 kbps each) and writes `01 - About These Audio Files.txt`, a short plain-English note on how the three differ, then `write_version_docs($DELIVERY, rows)` lists them in `delivery-receipt.json` and `README.md`. Every source is required: a missing mix, instrumental or vocal stem is a refusal (ValueError), never a two-version delivery dressed up as three. Gate it before delivery: `python3 scripts/core/delivery_variants/song_files.py check-versions $DELIVERY` (exit 5 = a version or the note is missing); include `audio_versions` in the delivery `--required` list.

Parallel minute-lanes (W-G-008): a song under 120 s runs the table above unchanged (one lane). At 120 s and up, `scripts/core/lane_planner.py` cuts the shot list into N = ceil(L / 60) lanes of about 60 s, every cut on a shot boundary (`plan_lanes(shots, song_length_s)`); shared steps (song + song checker, plan/shot list, character, close-up picture gate) run once before the split, the per-lane stages above (`image-keyframes`, `video-generation`, lip-sync) then run in every lane at the same time, and the fan-in (one edit, one independent checker, one repair) runs once after. ONE `SharedGovernor` paces all lanes: at most 20 new generation requests per 15 s in total, per-lane share floor(18 / N), 429s resubmitted through `load_governor.kie_request`; heavy ffmpeg stays at most 2 at once across all lanes (`heavy_slot`). `classify_tag(db, run_id, tag)` polls a ledger-known tag and reuses a finished file, so a re-run never pays twice; all lanes plan against the ONE run's ledger.
Song mp3 part of the deliverable (FU-U14): every delivered ad folder must ALSO hold the final song named `<Author> - <Title> - Song.mp3` (320 kbps, the exact song used, full length; plus the wav when one exists) beside the captioned and clean-master mp4s. Gate it before delivery: `python3 scripts/core/delivery_checklist/song_mp3_cli.py --ad-dir '<AD_DIR>' --ad-audio '<AD_AUDIO>' --title '<Title>' --author '<Author>'` — rows `SONG_MP3_FILE` / `SONG_MP3_DURATION` / `SONG_MP3_CORRELATION`, fail closed (missing file, duration off by more than 0.1 s, or correlation under 0.95 is a FAIL); exit 5 = a row failed. When a book/batch campaign finishes, build one zip per client: `python3 scripts/core/batch_zip/batch_zip.py <manifest.json>` (`build_batch_zip(client, ads, out_path)`) — one folder per author with the three files per ad plus a README listing every file, duration, resolution and banner link.

Storyboard as a delivered grid (DEL-04): the approved storyboard becomes one client PDF. `python3 scripts/core/storyboard_grid/storyboard_grid.py --run-dir "$RUN" --out "$DELIVERY"` writes `04 - Storyboard.pdf` (`storyboard_grid.DELIVERY_NAME`) — every scene picture in a page grid, each captioned with its shot number and timecode, the lyric line it plays over and what happens, in song order, so the client can read the video before it is made. It reads only the approval records (`storyboard/gate.json`, `contracts.json`, `stills.json`) and builds them through `storyboard_director.approval_package`, so a missing still or an incomplete card refuses with that gate's own code and `STORYBOARD_NOT_APPROVED` refuses when the client never approved. The drawing is `core/pdf_kit` (standard library only, 12 pt floor, bright white page); `storyboard_grid.forbidden_text` refuses a model or tool name, a dollar amount or an income promise before a byte is written (`CLIENT_TEXT_FORBIDDEN`). Run: `python3 scripts/core/storyboard_grid/test_storyboard_grid.py`.

Video delivery, two cuts (DEL-05): the last thing that lands in the delivery folder is the video, twice — `delivery_variants.build_video_delivery(master, $DELIVERY, <ad name>, lines, cues=..., provenance=...)` writes `05 - Video Captioned.mp4` and `05 - Video Clean.mp4`, numbered so the pair is obvious on sight. Both go through `final_assembler/captions_burn` — the captioned cut burns captions_burn's plan, the clean cut is the SAME plan with `style.enabled` False, so neither variant invents words or a look — and both must clear `delivery_audio.check_delivery_audio()` (AAC-LC, 48 kHz, faststart, not silent) before either is called delivered: a refused pair is deleted and the step raises, so a half-delivered pair never reaches the client. `write_video_docs($DELIVERY, rows)` lists both in `delivery-receipt.json` and `README.md`; the returned `captioned` / `clean_master` keys are the two `batch_zip.build_batch_zip` already consumes; the caption SRT rides the receipt and is not shipped as a third file (that is DEL-10's job). Gate it: `python3 scripts/core/delivery_variants/video_delivery.py check $DELIVERY <ad name>` (exit 5 = a video is missing, unlisted in the receipt or README, or fails the audio gate); include `video_delivery` in the delivery `--required` list.

Short clips in the delivery folder (FU-DEL-06): the 3, 5 and 10 minute ads ship TWO clip files inside the delivery folder with clear numbered names — `06 - Clip 60s.mp4` and `06 - Clip 90s.mp4` (item 6 of the delivery package; both files share the slot). Build them with `python3 scripts/core/delivery_clips/delivery_clips.py "$RUN/edit/timeline.json" --length <chosen-seconds> --master "$RUN/edit/ad.mp4" --delivery <delivery folder>` (`deliver_clips(timeline, chosen_length_s, master, delivery_dir)`): it picks the windows with `clip_cutdown.plan_clips`, cuts them with `run_clips`, renames each cut to the numbered name, runs `delivery_audio.check_delivery_audio()` on the FINAL file before it is ever listed, then merges the rows into `delivery-receipt.json` and `README.md` (merge, never clobber). Fail closed: no window, an ffmpeg failure or a refused clip raises and leaves NO clip file in the folder. Gate it with `... --length <s> --delivery <folder> --check` (`check_clips`, exit 5 = a promised clip is missing, unlisted or fails the audio gate); 60 s and 90 s ads owe none.

Note: `music`, `image-keyframes` and `video-generation` share one command shape (the
Skill 74 `kie_dispatch` route); only the model id, request file and logical key differ.
Video model ids come from `python3 scripts/core/video_router/video_router.py --request <request.json>`.

## Waiting for a background stage job

Use the one waiter. Never write a shell loop, never match a process name.

    python3 scripts/core/intake_preflight/wait_for_stage.py --run-dir "$RUN" --stage <stage id> \
      [--artifact "<file the job writes last>" --min-bytes <n>] --timeout-seconds <job estimate x 2>

Exit 0 = finished. Exit 2 = still not finished at the timeout: stop and report what the job's own log and
the stage row say. Exit 4 = the stage is blocked or parked and waiting will never finish it. Exit 1 = the
state file could not be read.

## Stop on 3 identical structural failures — L4, v2.9.73

Live proof: 65 lip-sync attempts, every one FAIL FACE_COUNT ("0 faces found"),
~8 h of paid retries on stills that could never pass. Rule: after 3
consecutive identical STRUCTURAL failures (the deciding measured field is the
same — the same face count, the same shape of unmeasurable — anything a re-try
of an unchanged input can only repeat), STOP and report the cause instead of
retrying:

```sh
python3 scripts/core/lip_sync/lip_gate/ceiling_cli.py --history "$RUN/lipsync/attempt-history.json"
```

`ceiling_cli.py` inserts its own folder on the import path, loads the file, prints `ceiling_check(history)` as JSON and exits 4 when `stop` is true, 0 otherwise.

`stop: true` names the cause — for the stills case, "no face in these stills —
choose a face-visible format" — and names the measured value every attempt
agreed on. The remedy is a HUMAN change (face-visible shot format, a different
source picture format), never a further auto-attempt. A transient failure
(provider 429/5xx, a changed measured value) breaks the streak and never
counts. Module: `scripts/core/lip_sync/lip_gate/attempt_ceiling.py`
(`structural_key`, `consecutive_identical`, `ceiling_check`, ceiling 3).

## Cost / approval forks with a safe default — L4, v2.9.73

A run must not sit for hours on a small money question. When `next` meets a
cost fork whose paid branch is bigger than the remaining ledger balance (or of
unknown cost), the recorded decision is the FREE branch ("wait") and the
decision — cost, remaining balance, declared budget, reason, UTC timestamp —
is appended to `control/fork-decisions.json` and carried on the envelope under
`data.cost_fork`. Never a default spend above the remaining balance or above
the run's declared budget; a fork whose cost fits both records "proceed" with
the paid command standing. Reader: `factory.py` `_remaining_ledger_balance`
(the run's own `spend.sqlite3` via `spend_ledger.summary`); writer:
`factory.py` `cost_fork` (test:
`scripts/core/intake_preflight/test_cost_fork_v2973.py`).

## FU-U16 story doctrine: villain, pain, rise (Trevor order 2026-10-08)

> "People don't care about the hero until they meet the villain." - Trevor Otts

These are not music videos: compelling true stories through animation, music
and lyrics, songs strong enough to sell as a soundtrack. The arc is hook ->
the world -> the villain arrives -> the pain deepens -> the lowest point ->
the turn (the product as the key) -> the rise -> the call to action.

**Clarification (S75X-W1-U2).** "True" in this section means emotionally true
and dramatically honest, not factually verified. There is no blanket rule
against invented catastrophic events in fictional or composite drama: a
composite character may lose a house, a job, a marriage or a business, and that
invented event may be the opening. What is never allowed is presenting an
invented event or outcome as a verified fact about a real person or a real
product (no real client or official as the villain, no "verified"/"real
customer"/"actual results" label over fiction, no invented testimonial,
statistic, award or licence). Label invented events `FICTIONAL_PLOT_EVENT` and
invented characters `COMPOSITE`; see `references/sensational-openings.md` §7.

- The story plan NAMES the villain (person or not a person); the shot plan
  gives it its own shots tagged `villain`; the lyrics name it in the verses,
  carry the pain line, then the rise in the hook.
- Planner check: `length_formula.plan_villain_doctrine(plan, shots,
  lyric_lines)`. It fails CLOSED on no villain named, and on a villain with
  no shot - the only two hard cases. Pain share of runtime: target 20-35%;
  outside is FLAG with the measured seconds, never a block.
- Checker row: `delivery_checklist.measure_villain_doctrine` reports
  `VILLAIN_DOCTRINE` (villain shots, villain seconds, pain seconds, rise
  seconds). Evidence only, never repair_scope.
- Card line: `Villain: <name>, shown in N shots`.
- Prompt guidance lives as constants in `product_style_bible/bible.py`
  (`VILLAIN_SHOT_TYPE`, `VILLAIN_SHOT_GUIDANCE`, `VILLAIN_LYRIC_GUIDANCE`);
  those strings carry into U15's template system unchanged.

### H3 approved request recipe

1. Route the shot before storyboard approval. Image-to-video uses the shot's
   own start and end stills. For the reference route record
   `model: minimax-h3/reference-to-video` and `reference_image_urls` on the
   exact shot in `storyboard/shot-list.json`: one to nine distinct approved
   picture links. Assemble the composition still for the storyboard; include
   it in that list only if it helps and counts toward nine. Do not spend to
   fill empty slots. Review the reference list with the shot.
2. Approve the storyboard through its normal approval runner. For H3 I2V
   use `upload-storyboard-frame --role start` and `--role end` on the same
   approved shot; save the two JSON receipts. Pass both links and both receipt
   files to `make_h3_request.py`. The end must be this clip's own.
3. For H3 R2V, pass the approved links in the approved order through repeated
   `--reference-image-url`; do not add either frame flag. Dispatch refuses a
   changed set before planning spend. The KIE surcharge above five is built into
   the minimum spend estimate from that exact list.
