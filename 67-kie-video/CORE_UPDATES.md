# KIE Video (67) - Core File Updates

Update ONLY the files listed below. Use the EXACT text provided.
Do not update files marked NO UPDATE NEEDED.

**These updates are PERFORMED by `wire.sh`, not pasted.** `wire.sh` writes each block
behind its `<!-- BEGIN/END skill:67-kie-video:<target> -->` marker REPLACE-IN-PLACE,
with `[MASTER_FILES_FOLDER]` resolved to this box's absolute master-files path, and
stamps `<!-- skill:67-kie-video:core-update-applied -->`. Earlier versions had no
installer, so the generic merger copied this section VERBATIM and every box ended up
with the literal word `Add:`, a markdown code fence, and an unresolved relative
pointer in its AGENTS.md. Never paste the instruction — run `bash wire.sh`.

---

## AGENTS.md - UPDATE REQUIRED

Add:

```
## Media Generation Routing
- generic image -> provider router -> Agnes Image (63) or KIE Image (66)
- generic video -> provider router -> Agnes Video (64) or KIE Video (67)
- KIE audio/music/TTS -> KIE Audio (68)
- explicit model/provider wins; department manifest wins; chosen provider remembered for the task
- validators run before API dispatch
- detailed model tables live in skill references/, not here

## KIE Video (67)
- KIE.ai API video generation across 34 models. Key: KIE_API_KEY (env var NAME per repo convention).
- Create (Market): POST https://api.kie.ai/api/v1/jobs/createTask (async — 200 = task CREATED, not finished).
- Dedicated route: Veo 3.1 Lite (POST /api/v1/veo/generate). Runway is no longer sold by KIE.
- Query: GET https://api.kie.ai/api/v1/jobs/recordInfo?taskId=<TASK_ID> (state: waiting/queuing/generating/success/fail).
- Default picks: Long-form (>15s) -> Wan 3.0 (wan/3-0-video); Multi-shot -> Kling 3.0 Omni; 2K -> MiniMax H3; characters -> HappyWan (happywan/video, 480P, 720P at most); explicit user model wins.
- Validators run before dispatch: scripts/validate_prompt.py, scripts/validate_payload.py, scripts/select_video_model.py, scripts/normalize_alias.py.
- Prompt bands: rule 12 budget on every model (95-100% of the verified max, never below 80%, limit from Skill 74): Wan 3.0/HappyWan (20K cap); MiniMax/PixVerse/Wan 2.7 (5K-7K caps); Kling Omni (3,072 cap); others NOT_PUBLISHED.
- Full registry + per-family tables: [MASTER_FILES_FOLDER]/67-kie-video/models.json, [MASTER_FILES_FOLDER]/67-kie-video/references/
```

---

## TOOLS.md - UPDATE REQUIRED

Add:

```
## KIE Video API (Skill 67)
- Auth: Bearer <KIE_API_KEY>
- POST https://api.kie.ai/api/v1/jobs/createTask (asynchronous; response 200 = task created with taskId)
- Dedicated API: POST https://api.kie.ai/api/v1/veo/generate (Veo 3.1 Lite; Runway no longer sold)
- GET https://api.kie.ai/api/v1/jobs/recordInfo?taskId=<TASK_ID> (state enum: waiting/queuing/generating/success/fail; resultJson.resultUrls on success)
- Callbacks: callBackUrl field; HMAC-SHA256 scheme base64(HMAC-SHA256(taskId + "." + timestampSeconds, webhookHmacKey)); headers X-Webhook-Timestamp / X-Webhook-Signature; ack {"code":200,"msg":"success"}
- Rate: 20 new generation requests/10s; 100+ concurrent. Retention: KIE documents 14 days for generated media but result URLs typically expire after 24 hours; download/persist immediately.
- Registry: [MASTER_FILES_FOLDER]/67-kie-video/models.json + [MASTER_FILES_FOLDER]/67-kie-video/references/ (37 models, limits, durations, resolutions, reference caps)
- Validators: scripts/validate_prompt.py, scripts/validate_payload.py (run before dispatch; never after)
```

---

## MEMORY.md - UPDATE REQUIRED

Add:

```
## KIE Video (67) — installed
- KIE.ai Market API + Dedicated Veo endpoint; async createTask -> recordInfo polling or Skill 46 callback (never treat 200 as done)
- Key: KIE_API_KEY; autonomous routing by capability hierarchy, explicit model wins
- Registry + tables: [MASTER_FILES_FOLDER]/67-kie-video/models.json, [MASTER_FILES_FOLDER]/67-kie-video/references/
```

---

## IDENTITY.md - NO UPDATE NEEDED

---

## HEARTBEAT.md - NO UPDATE NEEDED

---

## USER.md - NO UPDATE NEEDED

---

## SOUL.md - NO UPDATE NEEDED
