## [v2.1.10] - 2026-12-29 - the proof 11 checks keep to their own temporary folder

- `test/security.test.mjs`: the proof 11 section was the one place that did not pass its temporary folder as `dataRoot`, so it failed on a machine with no `~/.openclaw` and wrote job folders into the real `~/.openclaw/data/kie-jobs` on a machine that has one. It now passes `dataRoot` like every other section. The path itself was never the problem: a folder name with spaces works. Test-only change.

## [v2.1.9] - 2026-12-28 - Read the presentations prompt band from Skill 74

- The opt-in gate checks both the authored prompt and the final prompt with the spelling pin. No verified band means no submit.

## [v2.1.8] - 2026-12-28 - proof 11: expiring link never called finished, several outputs kept

- `kie-slide-submitter.js`: `_downloadFirst` skips a 200 answer whose body is empty; a zero-byte body is not a saved output and must not count as 'done' (the file was written 0 bytes and reconciled as done).
- `test/security.test.mjs`: new section drives the real `_downloadFirst` against a faithful stubbed fetch (`ok: status===200`): a 410 expired link -> `failed`, never `done`, no file; all links expired -> failed; one good link among several -> done with the good file on disk; a 200 with an empty body -> failed (fails on pre-fix code: got done).
- Version v2.1.8.

## [v2.1.7] - 2026-12-28 - stale 9,000-18,000 wording and old labels follow Skill 74 rule 12

- `SUBMITTER-SOP.md`, `SKILL.md`, `kie-slide-submitter.js`: the legacy-route labels now state rule 11 (`gpt-image-2-6` serves 3:1, 1:3, 9:21 natively; the retained legacy route is not dispatched by necessity); the status-query rate reads 10 per second per taskId (rule 3, `kie-common-rules.md`); the `MODEL_TIMEOUTS` comments are labelled against rule 11; the opt-in presentations prompt gate band moves from the retired 9,000/18,000 to rule 12 for the 20,000-character pin (floor 16,000, ceiling 20,000, target 19,000 to 20,000). Wording and the opt-in gate constants only: no callback, signature, replay, identity or polling behaviour changed; `test/security.test.mjs` unchanged, 132 assertions PASS.

## [v2.1.5] - 2026-12-28 - K-proof statement 10: duplicate / wrong-client callback and unsafe redirect tests

- `test/security.test.mjs` (132 -> 156 assertions) adds the missing proof for "double, forged or
  wrong-client callback and unsafe redirect refused": duplicate `/cb` for the same `taskId` is
  idempotent (`idem:<taskId>`: one result write, first result kept, a second `submitId` for the
  same `taskId` gets no result write); a forged wrong-client callback is refused 403 (another
  client's derived key cannot mint `s=` for this slug; a valid callback re-addressed to another
  client's slug fails) with a correct-client control; and an unsafe redirect is refused by
  `KieKvPoller._fetch`/`_pollKv` and `KieSlideSubmitter._kiePost` (a loopback 302: the call
  rejects, `_pollKv` returns null, and the redirect target receives nothing, so bearer/preimage/key
  never travel to the new address).
- No Worker or box code changed; the existing per-client validator, `idem:<taskId>` and
  `redirect: 'error'` guards are exercised, not weakened.
## [v2.1.3] - 2026-11-09 - G3 lockstep roll for the batch fold (no behaviour change)

- Version bumped so the folded content carries the version G3 requires above main. No functional change.

## [v2.1.2] - 2026-11-08 - batch merge: W26 fold content landed; version stamped above main for G3

Version stamped above `main` (v2.1.1) so G3 sees the bump for the folded content in the same batch. No change beyond the folded content itself.

# Changelog - kie-callback-relay

All notable changes to this skill are documented here.

---

## [v2.1.1] - 2026-11-08 - F21 items 10 and 11: one job identity, one durable data root

- **F21 item 10 — a callback reuses the existing job identity.** `prepareCallback()` used to mint a
  fresh 128-bit `submitId` on every call, so a retry after a crash, a timeout or an uncertain submit
  created a SECOND job identity for one slide — a second paid job — while the first provider task was
  still running and no longer addressable from that slide. It now scans the durable registry for the
  job (client + deck + slide + model) and returns the SAME `submitId` and the SAME `callBackUrl`,
  with `state` `new` / `uncertain` / `accepted` and `resubmit` true only for `new`. A changed model is
  a different job: the earlier row is marked `superseded` with the reason recorded. `adoptAdapterTask()`
  now proves the identity is IDENTICAL across the callback: a `task_id` that differs from one already
  recorded for that `submitId` is refused (never rebound over a paid job), and a `task_id`-less answer
  for a recorded job keeps the recorded id and reports `failed` / `identity-missing` instead of a
  silent success.
- **F21 item 10 — one paid transport per mode.** Callback mode (deck above the threshold) must submit
  through the Skill 74 route; `submitDeck()`'s own createTask POST is the legacy direct-submit and now
  refuses callback mode unless the caller passes `allowLegacyDirectSubmit: true` (or
  `KIE_ALLOW_LEGACY_DIRECT_CALLBACK=1`) to replay an old deck deliberately. A deck at or below the
  threshold keeps its documented exemption and needs no callback deployment.
- **F21 item 11 — the durable data root.** Registry, taskId index and done markers were built with
  `path.join(workspaceDir, '.kie', …)` in TWO files, so paid-work evidence lived wherever a caller's
  working folder pointed — including inside replaceable skill trees. All of it now comes from ONE
  resolver, `shared-utils/durable-data-root.sh` (Skill 74's Python adapter executes the same file), at
  `<root>/data/kie-jobs/<clientSlug>/{registry,index,done,receipts}`. New `data-root.js` locates the
  resolver and returns the layout; the submitter resolves it ONCE and passes the same layout to the KV
  poller. A root that cannot be resolved is refused by name rather than guessed. Registry and index
  writes are now atomic (temp + rename).
- `workspaceDir` is accepted but no longer decides where state lives; `dataRoot` is the explicit pin.
- Docs: `SKILL.md` ("Production Route via Skill 74", new "Durable State"), `SUBMITTER-SOP.md` (durable
  paths, the reuse contract, and the no-`taskId` row now says reconcile — not "re-submit").
- Tests: `test/security.test.mjs` 106 -> 132 assertions, including the id-reuse matrix (both ids
  printed), the refused rebind, `identity-missing`, the durable-root layout, the poller inheriting the
  submitter's layout, and the refusal of an unresolvable root. `qc-kie-callback-relay.sh` QC PASS.
  Both new checks fail on `origin/main` and pass here (7 failed -> PASS each).

---

## [v2.1.0] - 2026-10-06 - feat: Skill 74 handoff for production batches

- `kie-slide-submitter.js`: `prepareCallback()` mints the per-task secret and signed `/cb` URL and writes the registry row before submit; `adoptAdapterTask()` accepts Skill 74's normalized task metadata (`task_id`, `model_id`, `callback_url`, via `data.callback_url` or flat), records the taskId and index, and waits through the same KV poller, download and file-on-disk rule as `submitDeck`. A callback URL not minted on this box (j= has no registry row, URL differs, other client) is refused with no wait; a skipped or failed submit returns `failed` without waiting. New export `normalizeAdapterTask`. URL building moved into `_makeCallback()` shared with `submitDeck` (same output).
- `SKILL.md` and `SUBMITTER-SOP.md`: "Production route via Skill 74" documents `kie_live_adapter.py submit --callback-url <relay URL> --mode active` as the production submit path (Skill 74 v1.1.1 adds the flag). `submitDeck` is unchanged.
- Worker unchanged: `worker/src/index.js`, `worker/package.json`, `/healthz` (2.0.4) and `DEPLOY.md` keep their version, so no Worker redeploy is needed for this release.
- Tests: `test/security.test.mjs` 90 assertions before, 106 after (handoff: shapes, minted URL, registry before submit, adopt and wait, tampered and missing URL refused, shadow skip, missing secrets). `qc-kie-callback-relay.sh` QC PASS.

---

## [v2.0.4] - 2026-10-05 - fix: poller falls through to resultUrls when every images item is empty

### Fixed
- `box-kv-poller.js` `_extractResultJsonUrls` returned early with an empty list when `resultJson.images` was present but every item was null or had no `url`, so a result that also carried `resultUrls` was recorded failed. It now only returns the images list when it yields at least one URL, otherwise it continues to `resultUrls`, `resultImageUrl`, `result_urls` and Suno `data[].audio_url`. New test: `images:[null, {}]` with `resultUrls` resolves `done` through the poll path, guarded by a 5 second race so a hang fails the test instead of stalling it.
- Version roll to v2.0.4 across `SKILL.md`, `skill-version.txt`, Worker `/healthz`, `worker/package.json`, `DEPLOY.md`, `SUBMITTER-SOP.md` and the test. The Worker file only changed its version string; the owner redeploy action from v2.0.2 still stands.

### Tests
- `test/security.test.mjs`: 88 assertions before, 90 after. `qc-kie-callback-relay.sh` QC PASS.

---

## [v2.0.3] - 2026-10-05 - fix: poller no longer throws on null items in resultJson.images; exact allowlist hosts in SKILL.md

### Fixed
- `box-kv-poller.js` `_extractResultJsonUrls` called `resultJson.images.map(i => i.url)`, which threw a TypeError on a null item (`images:[null]`); the poll loop swallowed it and retried until the 10 minute ceiling. It now uses `.map(i => i && i.url).filter(Boolean)`. New test: `images:[null]` resolves `failed` through the poll path (no throw), and `images:[null, undefined, 5, {url}]` still resolves `done` with the one real URL.
- `SKILL.md` "Unverified Items" said "*.aiquickdraw.com hosts"; it now lists the exact allowlisted hosts: `tempfile.redpandaai.co`, `tempfile.aiquickdraw.com`, `tempfileb.aiquickdraw.com`, `static.aiquickdraw.com`, `file.aiquickdraw.com` (matching is exact host or true subdomain).
- Version roll to v2.0.3 across `SKILL.md`, `skill-version.txt`, Worker `/healthz`, `worker/package.json`, `DEPLOY.md`, `SUBMITTER-SOP.md` and the test. The Worker file only changed its version string; the earlier OWNER ACTION still stands: the Worker must be redeployed by the owner (not done here), after which `/healthz` reports 2.0.3.

### Tests
- `test/security.test.mjs`: 86 assertions before, 88 after. `qc-kie-callback-relay.sh` QC PASS. The new null-item case was not run against the pre-fix poller because the old code retries for 10 minutes by design.
- No `.skill` archive exists for this skill.

---

## [v2.0.2] - 2026-10-05 - fix: read the real KIE Market result shape (resultJson.resultUrls) and the Suno audio shape

### Fixed
- Result parsing defect. The Worker (`worker/src/index.js` `extractResultUrls`) read only `data.info.result_urls`, `resultImageUrl` and `originImageUrl`; the box poller (`box-kv-poller.js` `_extractResultJsonUrls`) read only `images[].url`, `resultImageUrl` and `result_urls`. Neither read the live Market success shape documented in the KIE contract and in skills 07, 66 and 67: `data.resultJson` is a JSON STRING `{"resultUrls":[...]}` and `data.response` is the parsed copy. A genuine Market success could therefore be recorded `failed` (EMPTY-RESULT). Both sides now accept `response.resultUrls`, the parsed `resultJson.resultUrls`, Suno `response.data[].audio_url` (callbacks: `data.data[].audio_url`) and the existing `images:[{url}]` and legacy `info.result_urls` shapes, de-duplicated.
- The poller also re-derives URLs from the callback `rawData` when an older Worker returned `resultUrls: []`, so the box fix works even before the Worker is redeployed.
- Result-host allowlist: added `file.aiquickdraw.com` (the Veo 4K callback result host in the 07 first-party reference). `tempfile.redpandaai.co`, `tempfile.aiquickdraw.com`, `tempfileb.aiquickdraw.com` and `static.aiquickdraw.com` were already present. Matching is unchanged (exact host or true subdomain); a look-alike such as `file.aiquickdraw.com.evil.com` and bare `redpandaai.co` stay rejected. Suno audio hosts are NOT confirmed; if one is rejected the loud `ALLOWLIST-MISMATCH` log fires and the operator sets `KIE_RESULT_HOSTS`.
- Version drift: `SKILL.md` frontmatter said 1.1.4 and `skill-version.txt` v2.0.1, so this skill's own QC script failed on the version gate (a real drift, not a stale check). `SKILL.md` now has top-level `version: v2.0.2`; Worker `/healthz` and `worker/package.json` now report 2.0.2 (they said 1.1.0), `SUBMITTER-SOP.md` and `DEPLOY.md` follow. A redeployed Worker is now provable by its `/healthz` version. Live probe 2026-10-05 (known-good and fake-path controls): GET /api/v1/chat/credit, POST /api/v1/jobs/createTask, GET /api/v1/models and GET /api/v1/veo/record-info answered; /api/v1/account/balance, /api/v1/user/credits, /api/v1/jobs/create and /api/v1/veo/task returned HTTP 404.

### Tests
- `test/security.test.mjs`: 67 assertions before, 86 after (19 new). New fixtures use the real Market shape (resultJson string, response copy, each alone), the Suno `response.data[].audio_url` shape, KV-path recovery from `rawData`, Worker `/cb` extraction (Market, Suno, legacy), and strict-allowlist cases. 12 of the new assertions fail against the pre-fix code. `qc-kie-callback-relay.sh` now passes (was FAIL: 1 gate).

### OWNER ACTION REQUIRED
- The Worker code changed (`worker/src/index.js`). It must be REDEPLOYED to Cloudflare by the owner (`cd 46-kie-callback-relay/worker && npx wrangler deploy --name kie-callback-relay`, see `DEPLOY.md`). This change set did NOT deploy it. Until then boxes still work through the box-side recovery above, and `/healthz` keeps reporting 1.1.0.
- Risk level: MEDIUM for the Worker (live edge code), LOW for the box poller.

---

## [2.0.0] - July 21, 2026

### Fixed
- **ONB-46-001 (BLOCKER) — the Kie recordInfo FALLBACK wrote a permanent `done`
  marker with ZERO downloadable URLs.** `_kieRecordInfoFallback` hard-coded
  `status: 'done'` on `state === 'success'` no matter how many result URLs
  survived the host allowlist, while the callback-KV path ~90 lines above already
  refused exactly that (fix 35). A generation run that produced nothing was
  permanently recorded as complete, and because the marker is durable the resume
  path counted the slide as finished forever after.
- **The rule now has ONE implementation.** Both resolution paths call the new
  `KieKvPoller._resolveOutcome(rawUrls, code, taskId, source)`; neither branch
  decides the status itself, so they cannot diverge again. A provider "success"
  with zero allowlisted URLs is `failed` with a LOUD, distinctly tagged
  `console.error` (`EMPTY-RESULT` when nothing was carried, `ALLOWLIST-MISMATCH`
  when URLs were carried but all dropped) — never a silent skip, never `done`.
- **`kie-slide-submitter.js` — the same single-rule treatment for "is this slide
  really done?".** The fresh-wait path and the resume/already-resolved path both
  call the new `_reconcileDoneStatus(status, localPath, slideId)`, so a marker
  left on disk by a pre-fix poller (`done` with no file) is reconciled to `failed`
  instead of re-entering a run as a success.

### Tests
- `test/security.test.mjs` — six new sections: fallback success with zero URLs
  (marker on disk asserted NOT `done`), fallback with only non-allowlisted URLs,
  fallback with a real URL still resolving `done`, the KV path still resolving a
  real URL as `done`, `_resolveOutcome` unit cases (including `undefined` URLs),
  and a source-level assertion that BOTH call sites delegate and exactly one
  executable `status: 'done'` literal exists — inside `_resolveOutcome`.
  57 assertions pass; 10 of them fail against the pre-fix tree.

---

## [v1.1.0] - July 5, 2026

Security-hardening + reliability pass (merge-train T-46, fixes FIX-S36-31..37).
The Worker was already hardened; this train brings the docs, the box modules, and
the tests up to the same contract, and adds per-client credential derivation.

### Security
- **FIX-S36-31** — Rewrote `SUBMITTER-SOP.md` to the hardened contract (random
  128-bit `submitId`, `s=` callback validator, `h=` per-task-secret HMAC, Bearer
  auth, `X-Kie-Preimage` header). Removed the pre-hardening `&s=<perTaskSecret>`
  URL that leaked the raw secret into Kie's logs; fixed the same URL in
  `07-kie-setup/SKILL.md` and corrected the per-model timeouts.
- **FIX-S36-34** — `box-kv-poller.js` `_validatePerTaskSecret` now requires an
  EXACT `submitId` match (was: any non-empty string), closing the confused-deputy
  gap where a wrong-task result could land on a slide.
- **FIX-S36-36** — Per-client credential derivation. `KIE_CALLBACK_HMAC_KEY` and
  `KVREAD_TOKEN` are now fleet MASTER keys held only by the Worker; each box holds
  `HMAC-SHA256(clientSlug, master)`. One compromised box exposes one client, not
  the fleet. Blast radius disclosed in `SKILL.md`.
- **FIX-S36-37(ii)** — The `perTaskSecret` preimage moved from the `&p=` query
  param to the `X-Kie-Preimage` header on `/kv-read`, so it is no longer captured
  in edge access logs on every 2s poll.

### Fixed
- **FIX-S36-32** — `DEPLOY.md` now provisions all three Worker secrets
  (`KIE_WEBHOOK_HMAC_KEY`, `KIE_CALLBACK_HMAC_KEY`, `KVREAD_TOKEN`) + per-client
  box distribution; the Step-6 smoke test passes the required per-client
  credentials; expected `/healthz` version corrected to `1.1.0`.
- **FIX-S36-33** — Small decks (≤ threshold) skip the KV phase entirely and
  batch-poll Kie `recordInfo` directly instead of burning ~5 min waiting on a
  callback that was never requested. Worker secrets are now optional below the
  threshold (validated lazily in `submitDeck`, not the constructor).
- **FIX-S36-35** — A callback with `code 200` but zero allowlisted result URLs is
  now `failed`/`allowlist-rejected`; a slide counts as `done` only when the file
  actually exists on disk.
- **FIX-S36-37(i)** — Resume dedup: a crash between the createTask POST and its
  response no longer risks a paid double-submit. `_loadRegistryByLabel` prefers the
  row with a non-null `taskId` (else newest `submittedAt`) and marks orphan
  duplicates `superseded`.

### Added
- **FIX-S36-37(iii)** — `test/security.test.mjs`: stubbed-fetch regression suite
  covering signature verify/replay, `/kv-read` 401/403/found, per-client token
  isolation, submitId mismatch, empty-result, and the small-deck path. Wired into
  `qc-kie-callback-relay.sh`.
- `worker/package.json` set to `"type": "module"` (v1.1.0) so the Worker is
  importable by the test suite.

---

## [v1.0.x] - June 2026

- Initial centralized Cloudflare Worker + KV-pull architecture (Candidate B,
  transport B2), with the 2026-06-14 security-hardening pass in `worker/src/index.js`.

## [v2.0.0] - 2026-09-03 - v23 major generation bump: no behavior change, version roll only

No functional changes. Version advanced to the next major generation alongside the v23.0.0 repo release.
