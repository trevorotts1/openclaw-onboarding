# Movie Producer — Automated Video Production (Skill 47) — Instructions

## Rule-Zero workflow (MANDATORY before any paid call)

Every production run follows this order, regardless of pipeline:

1. **Read the brief** — intake the client's production brief or script.
2. **Select a pipeline** — choose a `pipeline_defs/*.yaml` that matches the brief (see table below).
3. **Announce before paying** — BEFORE executing any tool that calls a paid API, post:
   > "Preparing to call `{provider}` / model `{model}` — estimated cost `${estimated_usd}`. Approve to proceed."
   Then wait for explicit approval. This is enforced by `config.yaml: single_action_approval_usd: 0.50` and `require_approval_for_new_paid_tool: true`.
4. **Run the pipeline** — drive OpenMontage's stage skills via your AI coding assistant.
5. **Checkpoint approval** — honor `config.yaml: checkpoint.policy: guided` (stops at every checkpoint for human review).
6. **Validate the output** — run `ffprobe` on every rendered MP4 (see Validation section below).
7. **Check budget** — confirm total spend is within `config.yaml: budget.total_usd`.
8. **Hand off** — deliver the MP4 path + ffprobe receipt to the downstream skill (captions → Skill 26, TTS → Skill 30, editorial → Skill 27).

---

## Attestation spine (BINDING — the run is NOT valid without it)

This skill is **not** a free-form invocation. Every production run is gated by the
deterministic **attestation spine** in `scripts/` (the analogue of the Presentation
department's `build_deck.py` chain). It is OUR code that gates *around* OpenMontage —
it never vendors upstream source. **You MUST drive the 5 DMAIC phases through the
driver, in order, and attest each one before the next can dispatch.** Skipping,
reordering, or forging a phase is structurally impossible: the driver refuses it with
`AF-VID-PHASE-SKIPPED` (exit 2).

Run each phase after its receipt has been produced (never before):

```bash
D=~/.openclaw/skills/47-movie-producer/scripts
RUN=~/.openclaw/openmontage-runtime/OpenMontage/runs/<job-id>

python3 $D/executive_producer.py --run-dir "$RUN" --plan          # see the phase plan
python3 $D/executive_producer.py --run-dir "$RUN" --phase V-DEFINE
python3 $D/executive_producer.py --run-dir "$RUN" --phase V-MEASURE
python3 $D/executive_producer.py --run-dir "$RUN" --phase V-ANALYZE   # paid jobs; free path uses a logged owner-authorized skip
python3 $D/executive_producer.py --run-dir "$RUN" --phase V-IMPROVE
python3 $D/executive_producer.py --run-dir "$RUN" --phase V-CONTROL
```

Binding rules:

- **Per-phase attestation is mandatory.** Each `--phase V-*` call checks that every
  lower-order phase is attested + its artifact present, VALIDATES the phase's receipt
  (e.g. V-IMPROVE requires `ffprobe_pass:true` + a real Kie task id when Kie was in
  scope), then appends an attestation to `working/checkpoints/video_process_manifest.json`.
- **No `--adhoc` without a logged owner authorization** (`working/checkpoints/adhoc_authorization.json`, `owner_approved:true` + approver + reason). Ad-hoc output is NOT a process-compliant client deliverable.
- **The free documentary-montage path** is exactly a logged owner-authorized skip of
  V-ANALYZE (Rule-Zero) in `working/checkpoints/phase_skip_approvals.json` — never an
  unlogged bypass.
- **Command Center carding is automatic and fail-soft.** When `MISSION_CONTROL_URL` is
  set, the driver lands the run as one campaign with 5 phase cards and walks each
  attested phase card `in_progress → review → done` (the QC `review` column is never
  skipped). A disabled board is a clean no-op; the run is unaffected.

The enforcement scripts live in `scripts/` (see the file inventory in `SKILL.md` /
`INSTALL.md`): `executive_producer.py` (driver), `video_build_check.py` (receipt
validators), `video_sync_check.py` (manifest↔code↔ruleset lockstep),
`video_gate_integrity_check.py` (Guard A), `test_video_preflight.py` (negative-test
suite), `cc_board.py` (fail-soft board caller) + `test_cc_board.py`.

---

## Pipeline selection guide

The pipelines below are the **real** `pipeline_defs/*.yaml` shipped by the pinned
OpenMontage tree (`OPENMONTAGE_PINNED_SHA` in `install.sh`, commit
`ce11f6a`). Run `ls pipeline_defs/` in the clone to confirm — this table is
generated from that tree, not invented. There are **13** pipelines.

Drama, microdrama, micro-drama, drama series and Drama Studio requests belong to Skill 75 (drama-song-ad-factory); never route them to a mini-movie skill or any other system. A drama request is not a pipeline choice here: it belongs to Skill 75 and never to a mini-movie skill or any other system.

| Brief type | Pipeline (`pipeline_defs/…`) | Cost |
|---|---|---|
| Documentary / educational / history — retrieval-first montage of real public-domain footage | `documentary-montage.yaml` | Free (public-domain stock) |
| Fully AI-produced explainer from a topic/idea (narration + visuals + music) | `animated-explainer.yaml` | Kie.AI usage |
| Motion graphics, kinetic typography, diagram-led / math-visual explainers | `animation.yaml` | Kie.AI usage |
| Presenter-led avatar: spokesperson, onboarding, sales intros, short scripted explainers | `avatar-spokesperson.yaml` | Kie.AI usage |
| Local, reusable cartoon character animation (SVG/Canvas/Remotion/HyperFrames) | `character-animation.yaml` | Free (browser-rendered) + optional Kie |
| Mood-led trailers, brand films, dramatic montages (best with supplied footage) | `cinematic.yaml` | Free + optional Kie |
| Long-form (webinar/stream/interview) → multiple short social clips | `clip-factory.yaml` | Free |
| Source footage + designed/generated support assets (interviews + diagrams, product + overlays) | `hybrid.yaml` | Free + optional Kie |
| Translated subtitles / dubbed audio / lip-synced language variants from a source video | `localization-dub.yaml` | Free + optional Kie |
| Podcast audio → audiogram/caption clips, quote assets, optional companion video | `podcast-repurpose.yaml` | Free + optional Kie |
| Screen recording (app demo, tutorial) — real capture or generated walkthrough | `screen-demo.yaml` | Free + optional Kie |
| Raw talking-head footage → transcribe, edit, subtitle, mix, compose | `talking-head.yaml` | Free |
| Framework smoke-test manifest (Phase-0 contract exercise — not a client deliverable) | `framework-smoke.yaml` | Free (internal) |

### The free documentary-montage path (zero API keys needed)

This is the default and preferred path. It assembles real footage from public-domain archives:
- Archive.org
- NASA image and video library
- Wikimedia Commons
- Library of Congress
- National Archives (NARA)
- NOAA
- ESA and JAXA
- Pond5 public-domain collection

Run it:

```bash
cd ~/.openclaw/openmontage-runtime/OpenMontage

# Edit documentary-montage.yaml with your brief and topic, then:
python3 -c "
from tools.tool_registry import registry
registry.discover()
# Drive the documentary-montage pipeline via stage skills
"
```

Budget cap: set `total_usd: 1.00` in `config.yaml` for the free path (stock sources are free; only narration TTS has cost, because cloud TTS is the default and Piper is opt-in).

---

## Driving pipelines via the AI coding assistant

OpenMontage has no binary orchestrator. Your AI coding assistant IS the orchestrator (README line 329: "There is no code orchestrator. Your AI coding assistant IS the orchestrator.").

Workflow:

1. Open the cloned directory in your AI coding assistant.
2. Load the target `pipeline_defs/*.yaml`.
3. Follow the stage sequence in the YAML (`stages:` list).
4. For each stage, the assistant invokes the corresponding stage skill from `skills/{core,creative,pipelines,meta}/`.
5. Paid tool calls go through `image_selector.py` or `video_selector.py`, which auto-discover available providers via the registry. With only `KIE_API_KEY` set, Kie.AI wins every selection.

### Setting `preferred_provider`

In `config.yaml`, add:

```yaml
preferred_provider: kie
```

This gives Kie.AI priority in scoring so it wins tool selection even if future keys are present.

---

## Kie.AI routing — how it works

When `KIE_API_KEY` is in `.env`:

- `tools/graphics/image_selector.py` calls `registry.get_by_capability("image_generation")`. Only `kie_image` has status `AVAILABLE` (native paid providers are UNAVAILABLE — their env keys are absent). Kie image is selected.
- `tools/video/video_selector.py` calls `registry.get_by_capability("video_generation")`. Only `kie_video` has status `AVAILABLE`. Kie video is selected.
- Free engines (FFmpeg, Remotion, HyperFrames, Piper, free stock corpus) are unaffected — they report AVAILABLE regardless of API keys.

**Kie image models:**
- `gpt-image-2-6/sunburst-image-to-image` — when source images are provided (edit mode)
- `gpt-image-2-6/sunburst-text-to-image` — when no source image (text-to-image)
- Output: 16:9 aspect ratio, 2K resolution (only schema-declared fields are sent; `output_format` is not one, so the saved file type follows `output_path`)

**Kie video models:**
- `happywan/video` (default, owner order 2026-12-29) — text-to-video or up to 50 reference picture URLs, 2 to 45 seconds, 480P unless `resolution` is `720p` (never above 720P), with sound. Any Gemini Omni name runs as `happywan/video` and says so in `result.data.warnings`. The credit check uses the listed price for the size and length sent, times 1.30.
- `veo3_lite` (fallback) — text-to-video, POST `/api/v1/veo/generate`. KIE retired `veo3` and `veo3_fast` on 2026-12-09: a request naming either runs as `veo3_lite` and says so in `result.data.warnings`.

**One KIE path (v15.1.0):** `kie_image.py` and `kie_video.py` are thin wrappers. Upload, live-schema validation, prompt-budget, credit preflight (price x 1.30), createTask, wait and save all run through Skill 74 (`74-kie-live-adapter`), called per call in `active` mode. The client comes from the installed sibling skill when present, otherwise from the embedded copy of Skill 74's client (with the shared files it needs) at the bottom of `kie_image.py` (generated by `scripts/embed_kie_client.py`, hash-locked by `scripts/test_kie_embedded_client_hashlock.py`; `kie_video.py` reads it from there). Each run prints `[kie-47] path=skill74` or `path=embedded`, and `result.data.kie_client_path` records it. Prompt length is Skill 74's prompt-budget: a descriptive prompt over the model maximum OR under 80 percent of it is a HARD REJECT before any paid call (owner rule 12), and the refusal names the exact characters to cut or add; write 95 to 100 percent of the model maximum. A prompt refused for length never falls back to another model. `veo3_lite` (and the retired names `veo3` / `veo3_fast`, which run as `veo3_lite`) is the one exception: it uses KIE's legacy Veo route, which Skill 74 does not model, so the body and the successFlag poll live in `kie_video.py` while the transport under them is still Skill 74's `Adapter`. happywan/video falls back to veo3_lite only after a DEFINITE failure (KIE reported the task failed or the request was rejected). If the run times out, the task status cannot be read, or the createTask answer is lost to a network error, no second paid job is started: the result is `success=False` with `data.needs_repoll`, `data.kie_task_id` and `data.kie_task_state` for the Dispatcher to re-poll (Skill 74 `wait --task-id`). The key gate (`looks_like_real_key`) comes from `shared-utils` when present and from a second embedded, hash-locked block in `kie_image.py` in a bare clone or the Docker image, so a well-formed key is AVAILABLE there too. A third generated, hash-locked block carries what the client loads from disk before a paid job (`shared-utils/prompt_policy.py`, `shared-utils/kie_counter.py` and the pace file `75-drama-song-ad-factory/references/speed-limits.json`); installed copies always win. The Phase-0 credit check (`video_build_check._fetch_kie_balance`) reads the balance through Skill 74 with the same installed-or-embedded selection. After changing `74-kie-live-adapter/scripts/kie_live_adapter.py`, `shared-utils/secret_helper.py` or any of those three files, run `python3 47-movie-producer/scripts/embed_kie_client.py` and commit the regenerated `kie_image.py`.

**Model ids and prices:** the image ids above are the same ids Skill 66 (`66-kie-image/models.json`) lists, and AGENTS.md N43 pins the fleet to `gpt-image-2-6/sunburst-*`. Skill 66 is authoritative for image model ids. Prices are not stated in this document: read the live price with `python3 74-kie-live-adapter/scripts/kie_live_adapter.py price --model <id>` (live `pricingDesc`, snapshot fallback `74-kie-live-adapter/references/kie-model-registry.json`). The constants in `kie_image.py` `estimate_cost` are only the runtime fallback. Canonical KIE rules: `07-kie-setup/references/kie-common-rules.md`.

### Credit preflight (Phase-0, AF-VID-KIE-BALANCE)

Before any paid dispatch, `executive_producer.py` checks the live balance with `GET https://api.kie.ai/api/v1/chat/credit` (Bearer `KIE_API_KEY`). Required balance = estimated cost x 200 credits per USD (1 credit is about $0.005, kie.ai/pricing) x **1.30** (the fleet-wide rule; this skill used 1.25 before v15.0.2). The BODY `code` must be 200: an HTTP 200 whose body carries another code (for example 401) is an unverifiable balance, not "enough". A paid job with no `KIE_API_KEY`, or with a balance below the floor or unverifiable, HARD-ABORTS with exit 4. Skill 48 applies the same 1.30 rule but PARKS the run (recoverable) instead of aborting; both name the shortfall in credits.

---

## Output validation (ffprobe — mandatory)

Every rendered MP4 MUST be validated before handoff:

```bash
ffprobe -v error \
  -show_entries "format=duration,format_name:stream=codec_type" \
  -of json \
  /path/to/output.mp4
```

Accept the output only if:
- `format_name` contains `mp4` or `mov`
- `duration` is a positive number > 0
- At least one stream with `codec_type: "video"` is present

Example passing output:
```json
{
  "streams": [{"codec_type": "video"}, {"codec_type": "audio"}],
  "format": {"duration": "32.4", "format_name": "mov,mp4,m4a,3gp,3g2,mj2"}
}
```

If validation fails (zero duration, no video stream, corrupt format): do NOT deliver to the client. Re-run the pipeline or file a bug against the failing stage.

---

## TTS (narration) - Fish Audio primary, cloud fallbacks, Piper optional

Per `SKILL.md` and the v14.3.0 change: the primary narrator is Fish Audio Drama-3 (`drama-3`); Gemini TTS, OpenAI TTS and MiniMax (Mimo) are the cloud fallbacks; Piper is an OPTIONAL, opt-in (`SKILL47_INSTALL_PIPER=1`), offline-only fallback that is NOT installed by default. OpenMontage's TTS auto-discovery uses the cloud providers installed in `tools/audio/` when Piper is absent. For premium TTS, hand off to Skill 30 (`fish-audio-api-reference`) instead of adding new API keys here.

---

## Motion inserts from Skill 72 (this skill stays the parent)

When a VSL this skill produces needs motion graphics, Skill 72 (`motion-video-plus`) makes the insert and this skill remains the parent: narration, music, captions, slot timing, and final assembly stay here, and the insert contributes no audio of its own. The working bridge is `scripts/vsl_handoff.py` (request, consume, assemble) under the contract in `72-motion-video-plus/references/vsl-desktop-handoff.md`; mobile inserts are recomposed for vertical by Skill 72, never cropped from the desktop insert. Status for a motion job rides this skill's board and attestation manifest through `scripts/motion_status.py` under `72-motion-video-plus/references/status-and-delivery.md`: the insert reports under the parent's task identity, attestations land under `phase_attestations`, and the board stage reaches done only when the motion job's delivery receipt is filed with nothing mandatory missing.

---

## Handoff boundary vs Skill 27 (Video Editor)

**This skill (Skill 47):** autonomously produces a finished video FROM a brief or pipeline manifest. It is an AI-driven render pipeline — it does not accept pre-existing footage for editorial cuts.

**Skill 27 (Video Editor):** hands-on editing of supplied footage — cuts, trims, transitions, color grade, timeline work.

If the client supplies raw footage to edit, use Skill 27. If the client wants a video produced end-to-end from a brief (no supplied footage), use this skill.

---

## Config reference

Key `config.yaml` fields for client boxes:

```yaml
budget:
  mode: cap                         # hard cap — stops when reached
  total_usd: 5.00                   # set low; adjust per client
  single_action_approval_usd: 0.50  # gate on every action > $0.50
  require_approval_for_new_paid_tool: true

checkpoint:
  policy: guided                    # stops at every pipeline checkpoint

preferred_provider: kie             # belt-and-suspenders Kie routing
```

For the free documentary-montage path, set `total_usd: 1.00` - the only potential cost is cloud TTS (the default narrator path; Piper is opt-in).
