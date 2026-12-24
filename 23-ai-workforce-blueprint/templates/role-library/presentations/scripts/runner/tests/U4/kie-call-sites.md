# Every program that starts a KIE job — note for the Skill 75 builders

From U4 (skill 51, "One shared KIE counter, and pictures at the real limit"). Line
numbers are at the base commit `d89fe0484` unless the file is one U4 changed.

## Which build went first

Skill 75's own build has a lane for U03 ("One KIE pace number and one shared counter").
At the time U4 started its branch `ds/U03` sat on `d89fe0484` with no commit, and
`shared-utils/kie_counter.py` did not exist on main. **So U4 went first and lifted
`kie_acquire`.** Skill 75's U03 now imports the same function and adds no second file.

## How to start a KIE job (one call, never a second counter)

```python
# shared-utils/kie_counter.py  (repo root of openclaw-onboarding)
from kie_counter import kie_acquire
kie_acquire(key=api_key)      # waits for a turn; returns when this program may send ONE new job
```

- 20 starts per rolling 10 s for the whole account. `KIE_MAX, KIE_WINDOW_S` live there and nowhere else.
- File: `<DSAF_GOVERNOR_DIR or ~/.cache/drama-song-ad-factory>/kie-rate/<key_tag>/stamps.json`,
  lock `bucket.lock`. **`stamps.json` is the same plain list of numbers Skill 75 always wrote.**
- Optional: `line=` groups callers (e.g. `"presentations"`), `rank=` orders them inside the
  line, `front=True` for a job KIE just answered 429 to (waits for the window to roll, goes
  first in the new window), `sleep=/clock=` for tests, `timeout_s=`.
- `kie_room(key)` says how many starts fit right now (used to tell a key cap from a full window).
- `75-drama-song-ad-factory/scripts/core/load_governor/load_governor.py` now imports and
  re-exports it (`kie_acquire`, `key_tag`, `shared_dir`, `KIE_MAX=20`, `KIE_WINDOW_S=10.0`).
  `kie_request(..., generation=True)` draws from it; `kie_poll_acquire` is unchanged and free.
- Status checks (`recordInfo`), downloads and discovery never take a turn.

## Call sites found (Skill 51, 66, 67, 68, 74, 75)

### Skill 51 — presentations (this repo's department scripts)

| Program | Where | State after U4 |
| --- | --- | --- |
| `build_deck.py` | `CREATE_URL` :333; `submit_task` :2098 (POST at :2130); used by `render_slide`, `render_slides_batch`, `run_style_preview_samples` | **Calls the shared counter** through `presentation_job.governor.acquire("kie", poll=False)` (:1484). Kinds: look samples < re-renders < slides < page designs < workbook. 429 → front of line. |
| `kie_generate.py` (role-library) | `_submit_slide` :419 (POST); `main` → `kie_tasks.run` | **Calls it**: `kie_tasks.run(governor="auto")` → `governor.acquire("kie", poll=False)`; `submit_wave_cap=0`. |
| `presentation-render/kie_generate.py` (Skill 06 twin) | `_submit_with_counter` :703 → `_submit_slide` :453 | **Calls it** directly (`_import_kie_counter()`). |
| `kie_tasks.py` | `run()`: `_gov_acquire(poll=False)` :527 before `task["submit"]()` :529 | Calls the governor when `governor="auto"`. Still has its own `SUBMIT_WAVE_CAP=20 / SUBMIT_WAVE_WINDOW_S=15.0` (:185-187) and `max_429_streak=15` defaults — **not U4's file**; a later unit should delete the local count. |
| `workbook_builder.py` | `CREATE_URL` :101; `submit_page` :742 (POST ~:775) | **Calls the shared counter**: `submit_page` takes one turn (`governor.acquire("kie", kind="workbook", key=api_key)`) just before its POST unless the caller says `turn_taken=True` (lanes/extras.py, which takes the turn before `submitting`). An unusable counter refuses the start; no POST leaves. Wired by onb-kie-turn-1 (W0-D1). |
| `build_infographic.py` | `CREATE_URL` :141; `submit_task` :290 (POST :318) | **Calls the shared counter**: `submit_task` takes one turn (`governor.acquire("kie", kind="workbook", key=api_key)`) just before its POST unless the caller says `turn_taken=True` (lanes/extras.py). An unusable counter refuses the start; no POST leaves. Wired by onb-kie-turn-1 (W0-D1). |
| `presentation-render/render_deck.py` | `KIE_CREATE_TASK_URL` :119; `_submit_task` :239 (POST :252) | **NOT yet wired.** Older standalone renderer; same fix. |
| `live_qc_fix5.py` | wraps `build_deck.submit_task` :107 | Covered by `build_deck`. |
| `sales_checkout_builder.py` / `06-ghl-install-pages/tools/ghl_media.py` | shell a `kie_generate.py` copy | Covered by the two `kie_generate.py` copies. |

### Skills 66, 67, 68 — payload validators only

No sender program exists in the repository at this commit: `66-kie-image/scripts/validate_payload.py`,
`67-kie-video/scripts/validate_payload.py`, `68-kie-audio/scripts/validate_audio_request.py`
and the three `wire.sh` files only build and check payloads. Sends happen through Skill 74.

### Skill 74 — the one KIE sender

| Program | Where | State |
| --- | --- | --- |
| `74-kie-live-adapter/scripts/kie_live_adapter.py` | `JOB_PATH` :45; `Adapter._submit` :1116; POSTs at :1205 and :1234 pass `job=True` to `call()` | **Calls the shared counter.** `call(job=True)` takes a turn via `_take_slot()` (:907, before every send, a re-send after a 429 included); `_take_slot` (:922-931) loads `shared-utils/kie_counter.py` and calls `kie_acquire(key=self.key, sleep=self.sleep, clock=self.now)`, raising `KieError` (no job sent) if the counter is missing or unusable. The local `KIE_LIVE_MIN_SPACING` (default 1.1 s) spacing now paces discovery calls only (`_pace`, :904), not job submits. |

### Skill 75 — drama song ad factory

All Skill 75 sends funnel through `load_governor`/`kie_dispatch`, so they now reach the
shared counter without further edits:

- `scripts/core/kie_dispatch/kie_dispatch.py` :65 imports `load_governor`; the runner it builds
  sends through `kie_request(generation=True)` → `kie_acquire` (shared).
- `scripts/core/lane_planner.py` :212 `SharedGovernor.submit` → `_LG.kie_request(generation=True, ...)`.
- `scripts/core/lip_sync/chain.py` :303, `lip_sync/lip_gate/lip_gate.py` :53,
  `lip_sync/lip_gate/picture_gate.py` :528-537 — through `kie_dispatch` / `kie_request`.
- `audio_c3/suno_recipe/suno_recipe.py` :272 (`KIE_MUSIC_TASK_ENDPOINT`),
  `audio_c3/soundtrack.py` :75, `audio_c3/sfx_off.py` :49, `audio_c3/extend/suno_extend.py` :212,
  `qc_reverb_tail/qc_reverb_tail.py` :98 build the createTask envelope; the send is `kie_dispatch`.
- `scripts/core/song_dispatch/song_dispatch.py`, `music_director/__init__.py` — envelopes, sent by dispatch.
- Any Skill 75 code that POSTs `api.kie.ai` without `kie_request` would bypass the counter; the
  scan above found none outside `kie_live_adapter.py`.

## Can KIE find a task again by our own tag? No.

Read free at https://docs.kie.ai on 2026-12-23 (`llms.txt`, `market/common/get-task-detail`,
`1973359m0`):

- The only lookup is `GET /api/v1/jobs/recordInfo?taskId=<id>` — "The unique task identifier
  returned when you created the task." There is no list, search, history-by-tag or
  idempotency endpoint on the API, and createTask has no custom-id / tag / metadata field
  documented (only `model`, `input`, optional `callBackUrl`).
- The "logs" page KIE mentions is the web console at kie.ai/logs (a person's page), not an API.
- So **a task cannot be found by our own tag** (spec 02 R5, R-UNDETERMINED resolved: no). On
  restart after the crash gap the unit is sent once more and the ledger writes
  `possible_double_pay`; the fallback branch of R5/AT64 is the one that applies.

## Stale numbers U4 left alone (not owned by U4)

`kie_tasks.py` (local wave 20/15, 15-streak bounds), `workbook_builder.py` (5 min first
wait :146), `build_infographic.py`, `presentation-render/render_deck.py` 429 handling,
and the two `load_governor` docs (`75-drama-song-ad-factory/SKILL.md:1020` says 20 per 15 s;
`references/speed-limits.json` says 15 s) — Skill 75's U03 owns those files.
