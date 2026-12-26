# Council of Wise Elders (77): Changelog
## v1.0.94 - 2026-12-25 - the model-list call refuses a redirect

- `runtime/src/service/route-choice.ts`: the GET {baseUrl}/models call that carries the provider bearer now sets `redirect: 'error'`, so a redirect is refused and the key goes to the first address only (same-origin redirects included). The runtime is rebuilt and the package regenerated. Test: `runtime/tests/route-choice.test.ts`.
- `scripts/ghl-client-emails.py`: the GoHighLevel bearer call uses shared-utils/safe_http.py `open_keyed` and never follows a redirect.

## v1.0.91 - 2026-12-10 - G3 lockstep toward current main: PR 4304 content now differs from main v1.0.90, so the version moves once more

- Main already shipped v1.0.90 (R21 lockstep roll). This PR changes skill content again, so G3 requires a fresh bump relative to main; 1.0.91 keeps every version marker in step. No behaviour change beyond PR 4304 itself.

## v1.0.90 - 2026-12-08 - the interview bypass covers what the interview page itself loads, and a bypass app from an earlier release is extended, not reported as drift; G3 lockstep roll for R21 home-delete guard test fix (no behaviour change)

- The interview page's own script fetches `/api/logo` and the page links `/favicon.svg`. Both sat behind the Cloudflare login: measured 2026-12-09 from outside with a phone identity, `https://trevor.zerohumanworkforce.com/api/logo` and `/favicon.svg` answered 302 to the Access login while `/interview` answered 200. The path list now matches the Command Center's own `setup-access-app.sh` (`/interview /onboarding /owner-login /api/interview /api/auth /_next /api/logo /favicon.svg`).
- A host converted by 1.0.85-1.0.89 already holds an "Interview bypass - <slug>" app built from the six-path list. That app covered some interview paths, so the script reported DRIFT and could never add the rest. It is now EXTENDED: the missing public destinations are appended, every existing destination stays in order, the bypass policy and the whole-address login app are untouched, and a read-back proves the additive change before EXTENDED is printed. A bypass app this script did not create is still DRIFT and is never edited.
- New `CC_BYPASS` word `EXTENDED`; the bypass counts line and the run receipt gain `bypass_extended`. No credential, provider or box setting is touched.
- Version bumped so the R21 test-trap fix in scripts/tests/ensure-cc-access-bypass.test.sh carries the version G3 requires. No functional change. (Main lockstep note merged 2026-12-10; both v1.0.90 entries combined, no duplicate version header.)
## v1.0.89 - 2026-12-07 - the installer no longer fails on Docker boxes or Macs with a removed Node

- Docker client boxes put an npm-global `unzip` shim first on PATH. It ignores `-Z1` and `-p`, so the selected-tree gate saw an archive with no runtime entry and the installer exited 1 on every roll. The gate now reads the archive with python3 zipfile (real `unzip` only if python3 is absent).
- When `active.json` recorded a Node that has since been removed (an uninstalled nvm version), `wire.sh` failed its entry check with "does not load". It now uses the Node it resolved and says so.
- The skill's own QC (`qc-council-of-wise-elders.sh`) failed on every box with "entry point missing: runtime/dist/blackceo-council.mjs": `runtime/dist` is generated and gitignored, so no installed or checked-out copy has it. `verify-bundles.mjs` now reads the built executable from the shipped `council-of-wise-elders.skill` archive (whose SHA-256 it has just verified), checks it byte for byte against `manifest.json` `runtime_entry`, and loads it. A folder with neither a build nor a verified archive still fails.
- The same QC failed with "em dash character found in package files" for `extensions/council-before-dispatch/INSTALL.md` and `CONTRACT.md`, the two fixture samples and `INSTRUCTIONS.md`. Those em dashes are now plain hyphens (wording unchanged).
## v1.0.88 - 2026-12-07 - G3 lockstep roll for PR 4099 (no behaviour change)

- Version bumped above main so the version-sync of the interview-path bypass release (1.0.87) passes G3. No functional change.

## v1.0.87 - 2026-12-06 - G3 lockstep roll for the DEC 6 fixes (no behaviour change)

- Version bumped so the interview-path bypass work in scripts/ensure-cc-access.sh carries the version G3 requires above main. No functional change.

## v1.0.86 - 2026-11-09 - G3 lockstep roll for the batch fold (no behaviour change)

- Version bumped so the folded content carries the version G3 requires above main. No functional change.

## v1.0.85: model-id migration release

The GPT Image 2.5 references were migrated to 2.6 across the skill library. This
skill's shipped content changed (manifest and archive rebuilt to match), so the
version moves. No behaviour change in the Council itself: no session was run, no
provider call made, and no box was written.

## v1.0.84: the resolver-copy refresh release (the install step that was missing)

In plain English: the roll maintains `~/.openclaw/skills`, but the OpenClaw agent on some boxes reads a different copy (`~/.agents/skills/council-of-wise-elders`). Nothing in the roll ever wrote that copy, so it kept the PREVIOUS release's `.skill` archive while every version carrier said the new one — measured on a client box, where four copies all reported 1.0.80 and the agent-resolved copy still carried archive `33e4063d…` against the release's `4d921542…`. The selected-tree gate correctly refused it, which is why boxes stopped at 77/79 or 78/79 and the operator box only reached 79/79 after a hand rsync. `wire.sh` now converges the copy the resolver selects from the shipped tree and re-runs the SAME gate, so a box reaches readiness without a human step. The gate is unchanged. Source only: no box was written, no provider or Telegram call made, and no paid Council session run.

- New install step: `scripts/selected-tree-refresh.mjs` converges the resolver-selected copy from the tree this update ships. A plain copy is mirrored file-for-file (manifest included); a 999 distribution copy, which differs from the canonical tree by design, has only the release archive replaced — the one artifact it may never keep from a previous release — while its own `manifest.json` and `DISTRIBUTION-RECONCILIATION.json` are preserved.
- Never destructive: nothing is deleted, no symlink is followed or written through, no copy is created where none exists, and a git checkout is never rewritten. Files the copy alone carries are reported, not removed.
- `wire.sh` converges before it verifies, for `COUNCIL_AGENT_SKILL_DIR`, for the `openclaw skills info` resolver answer, and for the copy the gate's own summary names; the gate itself is not relaxed and still refuses a genuinely stale or modified payload.
- Tests: `scripts/tests/selected-tree-refresh.test.mjs` reproduces the measured defect (same version, same canonical aggregate, the previous release's archive), proves the same gate refuses it and then passes after the refresh, and adds the negative control that a modified archive is still refused after a refresh, plus the symlink and owner-data cases.
- Version carriers: `version`, `skill-version.txt`, `SKILL.md` frontmatter and the regenerated manifest all read 1.0.84.

## v1.0.83: the green-suite release (all 16 failing runtime tests fixed)

In plain English: the runtime carried **16 failing tests** and nobody had looked. Some were real product defects — a decision cell showing `3/9` where the shipped design says a plain count, a verdict line that put an HTML tag between `Verdict:` and the label so the printed string was broken, a capability matcher that could never match a slug to its plan step, and a PDF refusal message that named the wrong missing piece. Others were stale expectations or a test fixture that was an incomplete copy of a real DOM.

- **Product fixes (5 files):**
  - `public/chamber/chamber-decision.js` — the decision cell now shows the plain count (`3`, `0`), with the share carried by the bar width and the full wording by the screen-reader text, matching the v1.0.28 design line "a bar and count per option".
  - `src/reports/render.ts` — the summary verdict is plain text, so `Verdict: GO` is contiguous in the print HTML (it was `Verdict:<span…> GO`); the now-unused `.verdict-label` rule is gone.
  - `src/reports/capability-snapshot.ts` — exact-name matching treats a slug separator as equivalent to a space (`weekly-episode` matches "weekly episode"), so installed capabilities can match a plan step; it is still whole-word and adjacency-only, with no stemming or token overlap.
  - `src/reports/pdf-renderer.ts`, `src/reports/registry.ts` — the PDF refusal names the renderer that is actually probed (Playwright/Chromium, a Chrome binary, or cupsfilter) instead of only Chrome/CUPS.
- **Test-side corrections (7 files), none weakening an assertion:** cross-realm arrays imported from `node:vm` are compared after `Array.from`/JSON copy (6 assertions rewritten in place, 0 deleted, 0 skipped); a fake DOM node gains the standard `hasAttribute`; two fixture ids now carry realistic ids; `ctr158`'s fixture plan step actually names the capabilities it claims to match; `landing`'s front-door layer allow-list gains `../reports/`, which the door legitimately imports; `modes-service` pins the current `OLLAMA_PLAN_REQUIRED` recovery text (the old string was superseded when the refusal began recommending OpenRouter).
- **Proof:** `npm test` 1271 tests, **1266 pass, 0 fail** (5 skipped), exit 0. `tsc --noEmit` clean. No test deleted, no `skip`/`todo` added.
- Version carriers read 1.0.83.

## v1.0.82: the OpenRouter standing-default release

In plain English: an OpenRouter route still refused to convene unless the caller named one of the client's own models, because a provider that allows many models and names no default was treated as "ambiguous, never guessed". In practice that was a wall between a client and the provider they wanted. OpenRouter now carries a standing default: **DeepSeek Flash, preferring the pinned `1017` variant, otherwise the newest DeepSeek Flash the provider offers.** It is deterministic from the candidate list, it shows in the route's model label, and an explicit `--model` still wins. Nobody is blocked from OpenRouter, and nobody is silently handed a model they did not ask for.

- Route discovery: `providerPolicyDefault()` resolves OpenRouter's standing default instead of refusing `ROUTE_MODEL_AMBIGUOUS`. Other providers keep the refusal — the council still never guesses.
- Ordering is explicit and testable: the `1017` variant wins when present; otherwise candidates are ranked by parsed numeric version so the newest DeepSeek Flash wins.
- Instructions: step 7 now says `--route openrouter-configured` needs no model name, and that an explicit `--model` overrides the default.
- Tests: four cases cover the pinned variant, the newest-fallback, a non-OpenRouter provider, and an OpenRouter allow-list with no DeepSeek Flash at all. `tests/route-discovery.test.ts` 15/15.
- Version carriers: `version`, `skill-version.txt` and the `SKILL.md` frontmatter read 1.0.82.

## v1.0.81: the "say why, and ask before you answer" release

In plain English: on one client box an explicit "ask the council" never opened a chamber. The front door ran the runtime, the runtime refused, and the refusal arrived on stderr while the door only read stdout, so every real reason became the same empty `CONVENE_REFUSED`. The agent could not tell what was wrong, so it did what a helpful model does: it started answering the question in chat. Two more faults sat underneath — the brief carried the client's question with a stray leading sentence period, and an OpenRouter route could never be named because provider model ids contain a slash the opaque-ID rule forbids.

- Front door: the convene child's refusal is parsed from stderr as well as stdout, so `OLLAMA_PLAN_REQUIRED`, `ROUTE_CHOICE_REQUIRED`, `COUNCIL_PREPARATION_REQUIRED` and the rest reach the agent intact. A regression test pins the stderr case.
- Brief: `trimQuestion()` strips leading sentence punctuation, so `ask the council. What should…` produces the question, not a fragment of it. A regression test pins it.
- Model ids: `requested_model_id` accepts a provider's own namespaced id (`vendor/model`). Every other ID field keeps the strict opaque pattern. Previously an OpenRouter route could not be convened by name at all.
- Asking, not answering: when the route or plan is unknown the instruction is now to ask the client — Ollama $20 or $100 first, then, if there is no Ollama plan, recommend OpenRouter because its advisors run in parallel with no plan cap. `OLLAMA_PLAN_QUESTION`, `OLLAMA_PLAN_ACTION` and the `ROUTE_CHOICE_REQUIRED` recovery all say the same thing.
- Chamber: a sitting that did not open must never be answered in chat. The old "tell the client the Council is running" fallback is gone; the public chamber URL is the deliverable and a failure reports its typed code in one line.
- Version carriers: `version`, `skill-version.txt` and the `SKILL.md` frontmatter read 1.0.81.
- Known pre-existing failure, unchanged by this release: `extensions/council-before-dispatch/test/core.test.mjs` "…" asserts `brief.options` holds the explore option while the code emits none (26 pass / 1 fail before and after these changes).

## v1.0.80: the manifest-carrier release (version moved so the corrected package can land)

In plain English: the manifest regeneration that fixed the recorded runtime digest shipped without moving the skill's own version, so the repository's content-change guard refused it. This release moves the version carriers to 1.0.80 and rebuilds the manifest and archive over the same corrected runtime build. No runtime behavior changed. Source only: no box was written, no provider or Telegram call made, and no paid Council session run.

- Version carriers: `version`, `skill-version.txt` and the `SKILL.md` frontmatter all read 1.0.80, and the regenerated manifest records the same.
- Regenerated package: `manifest.json` and `council-of-wise-elders.skill` are rebuilt from the corrected runtime entry, with the recorded archive SHA-256 matching the archive on disk.

## v1.0.79: the two-roots release (one release at two roots is agreement, not a contradiction)

In plain English: `install-runtime.mjs` records the directory `wire.sh` ran from, while the OpenClaw agent resolver serves `~/.agents/skills/council-of-wise-elders`, so the selected-tree gate compared two paths that can never be equal and withheld the roll sentinel (boxes ended 78/79 wired). The gate now accepts the same release at two roots: the record and the agent evidence agree when both present the same skill version and the same canonical aggregate, never merely because each names a plausible directory, and the selected copy is still verified in full. Source only: no box was written, no provider or Telegram call made, and no paid Council session run.

- Selected-tree gate: agent evidence no longer contradicts the install-record when both roots present the same release identity (skill version + canonical aggregate). A different release, a different version, or an unreadable manifest is still refused.
- Tree identity: the root `.wired-<version>` roll sentinels are excluded, matching `treeAudit()`, so the tree that carries the sentinel is not declared a different release from the byte-identical copy beside it.
- Distribution record: a 999 distribution that vendors the release's own `.skill` archive verbatim is no longer refused for declaring `generated_archive_not_vendored`; a carried archive whose bytes differ from the release is still refused.
- Tests: a regression test covers the duplicates-present same-release case, plus the same-version-different-content refusal and the vendored-archive distribution.
- Version carriers: `version`, `skill-version.txt`, `SKILL.md` frontmatter and the regenerated manifest all read 1.0.79.

## v1.0.78: the directory-regression release (source and test surface reconciled)

In plain English: the batch that shipped 1.0.75-1.0.77 left six directory-test failures behind. This release fixes the causes, not the expectations: the PDF contract check now runs before the renderer, the critical-front-door contract is checked on the code that can actually write config, the readiness fixture ships a real plugin package and gains a genuine missing-plugin negative, and the changelog no longer lags the version carriers. It also makes the critical contract run in the vendored distribution instead of assuming the onboarding repository layout. Source only: no box was written, no provider or Telegram call made, and no paid Council session run.

- CLI contract order: `export --format pdf` without `--out` is a usage error (`COUNCIL_USAGE`, exit 2) before any renderer is invoked, so the refusal no longer depends on whether the host has a working headless browser.
- Critical contract: the installer's `allowFrom` safety is asserted on executable code (no assignment or collection mutation) instead of a bare prose substring, and the policy module resolves in both the onboarding repository and a vendored distribution. Root-only carriers are checked where they are shipped and reported as `SKIP DISTRIBUTION_NOT_SHIPPED` where they are not.
- Binding predicate regression: the empty/missing `allowFrom` refusal asserts its security fields (`ok:false`, `NO_AUTHORIZED_SENDERS`, no sender set) without weakening to a permissive object match.
- Readiness fixture: `verify-council-box.test.sh` now installs the declared plugin package and a valid per-box binding in its fixture, and adds a negative case proving a genuinely missing plugin still reports `NOT_READY PLUGIN_NOT_INSTALLED`.
- Version carriers: `version`, `skill-version.txt`, `SKILL.md` frontmatter and the regenerated manifest all read 1.0.78.

## v1.0.77: the package-newline reseal

- `skill-version.txt` regained its trailing newline and the package manifest and archive were resealed at 1.0.77 with no behavioural change.

## v1.0.76: the shared binding predicate

- `provision.mjs` and the existing-entry validator now share one fail-closed binding predicate (`lib/binding-predicate.mjs`), so they cannot classify an account's senders differently.
- An explicit narrow binding may pass a wildcard account allowlist only when it names exactly one numeric sender id already enumerated in that account's `allowFrom` and equal to the conversation; automatic derivation still refuses a wildcard, and an empty allowlist authorizes nobody.
- The account lookup is normalized the same way OpenClaw normalizes it, so a differently-cased account key cannot create a false negative.

## v1.0.75: the front-door install release (the interceptor ships, registers and provisions; an explicit ask cannot be routed away)

In plain English: the client's explicit "ask the council" reached the model, the model followed the task-routing policy, and a Command Center card was created instead of a Council sitting. The chamber screen therefore never appeared. The deterministic interceptor that handles the ask before the model turn was shipped inside the skill but no install or update path ever deployed, registered or provisioned it. This release makes that one idempotent step and adds a narrow precedence rule to every place the routing policy is stamped or injected. It is a source package only: no box was written, no gateway restarted, no provider or Telegram call made, and no test suite run in this lane.

- Install path: `wire.sh` now copies the whole declared `extensions/council-before-dispatch` package into `$OPENCLAW_ROOT/extensions`, validates the installed OpenClaw version against the package's own `openclaw.compat` floor, runs the package's `provision.mjs` against this box's trusted config, and writes only the derived entry (`plugins.entries`, `plugins.load.paths`, and an existing `plugins.allow`). It never creates an allowlist, never widens `allowFrom`, and never supplies an operator fallback. Config writes are atomic, JSON-validated and checked with `openclaw config validate`; a rejected candidate is restored byte-for-byte.
- Real-box binding shape: OpenClaw 2026.10.8 writes `match.peer` as `{kind:"direct"|"group", id}` and omits `match.accountId` on Telegram bindings. `provision.mjs` now reads both the object and the legacy scalar peer, refuses a group/channel as a Council DM, accepts the sole Telegram account when no binding names one, and narrows several direct bindings by the account's own `allowFrom` before refusing. A fixture matching the observed a client shape (one account, one direct object peer, no `match.accountId`) derives `accountId=default`, `conversationId=<the direct peer>`, `agentId=remote-rescue`, one sender.
- Fail closed: `PLUGIN_API_UNKNOWN`, `PLUGIN_API_INCOMPATIBLE`, `PLUGIN_BINDING_UNRESOLVED`, `PLUGIN_CONFIG_INVALID` and `PLUGIN_INSTALL_FAILED` are typed `COUNCIL_PLUGIN:` lines. A binding refusal disables any existing entry rather than leaving it on a stale identity. Nothing is enabled on a guess.
- Provisioning matches the real gateway shape (plugin 1.2.1): OpenClaw 2026.10.8 writes `match.peer` as `{kind:"direct"|"group", id}` and omits `match.accountId` on Telegram bindings. `provision.mjs` normalizes object and scalar peers, counts only direct bindings, accepts the sole Telegram account when no binding names one, and narrows several direct bindings by the account's own `allowFrom`. Two distinct authorized DMs that cannot be narrowed remain a typed `AMBIGUOUS_CONVERSATION`, never a guess; the documented per-box `council-before-dispatch/binding.json` supplies the client DM. Group and channel peers are never a Council conversation.
- Narrow precedence, in every carrier: an explicit Council ask is not board work and is never routed through `mc-route.sh`. The V4.3 policy, the classifier artifact, the master-orchestrator routing SOP, the `ceo-routing-doctrine` prompt preamble (and its decision-engine-off fallback), the presentation reflex in both stampers, and the skill-intent reflex all carry the same exception. A message that also asks for other work convenes the Council first and routes that work separately.
- Remote Rescue bootstrap: the template now teaches the same boundary so a new operator-support agent does not reinterpret an explicit ask as a department task.
- Pointer and process reconciliation (the second confirmed defect): a NOOP build is not a reconciled box. `active.json`, `service.json`, the generated launcher and the LIVE process can disagree even when the release bytes did not change; observed on the client box, `active.json` named `rel-f39b7a232ccc` while `service.json` and the running launchd process still served `rel-1a68d8052f35`, so the old process had no `/report.pdf` route and a completed session had no PDF download. `wire.sh` now reads the live process command, compares it to the active release, re-points the launcher, rewrites `service.json`, restarts the same managed LaunchAgent/pm2 app, prints `COUNCIL_RECONCILE:`, and refuses READY with `SERVICE_RELEASE_MISMATCH` if a healthy `/status` comes from a process that does not exec the active release. The store, environment, identity and model are preserved. `install-runtime.mjs` NOOP now emits `WARN reconcile:` when `service.json` or the launcher disagree, so a NOOP install log can no longer read as fully installed.
- Readiness: `verify-council-box.sh` checks the plugin package, registry entry, allow/load wiring, per-box binding against `provision.mjs`, and the loaded registry record. Missing states are `NOT_READY` with `PLUGIN_*` codes; an unavailable loaded-registry probe is `DEGRADED PLUGIN_HOOK_UNVERIFIED`, never a false PASS. Public origin remains its own precise code.
- Packaging: `build-bundles.mjs` can reuse an unchanged runtime build (`COUNCIL_PACKAGE_REUSE_RUNTIME=1`) instead of recompiling it; the entry gate still hash- and load-checks the exact executable being packaged. The new named contract `tests/CRITICAL-CONTRACT-council-front-door.test.mjs` is created and deliberately not run in this lane.
- Version carriers: `version`, `skill-version.txt`, `SKILL.md` frontmatter and the regenerated manifest all read 1.0.75.

## v1.0.74: the integrated reader release (one projection for screen and PDF, readiness separate from the verdict, exact capability evidence)

In plain English: this is the single integration of the three correction lanes (screen, PDF, content). The screen and the PDF now read the SAME reader projection built from the saved record, so they cannot tell the reader two different stories. It is source-ready only: it has not been installed on any box, and no test runner, browser, PDF render, HTTP probe, live council, provider or Telegram call was made here.

- One shared reader projection: `buildReaderProjection` in `src/reports/model.ts` builds `summary`, `decision_vs_readiness`, `plan`, `your_tools` and `reader_order`; `buildReportModel` spreads exactly those fields, and `GET /council/<id>` attaches the same projection as `reader_projection` from the same bound owner record. No provider call, no re-scoring, no new inference. A record that cannot be projected omits the field rather than inventing one.
- Readiness is separate from the verdict: the screen and the PDF both print a readiness block. Only GO and GO_WITH_CONDITIONS can be called ready; WAIT, RESHAPE, DONT_DO_IT and INSUFFICIENT_EVIDENCE are always not ready. Failed or unresolved hard constraints on the recommended option and pending/rejected/material-change-unratified ratification are stated explicitly. The ready reason now names the ACTUAL label instead of a hardcoded "Go".
- Information needed and the unknown record: the brief's own unknowns are the canonical list; the council's restated critical unknowns stay as a separate record with an explicit total / collapsed / distinct count. Exact-string dedupe in the print list is documented as exact-string only and is not presented as closing paraphrastic duplicates. `what_would_change_the_answer_count`, `_shown` and the new `_removed` make the collapse explicit.
- Plan and acceptance: one recorded start action (`start_here_step_number`), an honest note when more than one step records no dependency, and no blank "Done when" — the recorded finish line or the model's note that the saved record stated none is printed on both surfaces.
- Exact capability evidence: both the HTML and Markdown renderers now print the per-step `matched_actions` basis and `match_evidence`. The old shared-terms sentence is removed, so a backup or GHL skill is never linked to an unrelated step through generic words. A missing inventory is stated as not recorded, and an exact match is never a promise that the tool can run the step.
- Screen corrections: the SVG namespace stays one complete quoted literal and the URL guard now scans every `scheme://` form and quoted protocol-relative `//` after removing it. The double-evaluation duplicate-room explanation is downgraded to defence-in-depth; the CSS hides only a second stage or seat box, and a duplicate pill is script-removed only. The screenshot duplicate remains UNPROVEN and browser capture is the discriminator.
- PDF corrections: a redacted export prints no portrait bytes and no roster name; a consult prints only the consulted seat; the cover box is a conservative 255 mm inside the 258 mm printable body height (no pixel measurement claimed); all declared type remains at least 14pt with 15pt body; long cards stay splittable and headings stay with their first content; no tiled ornamental page plate is printed.
- Export finish (CTR-158): the Markdown production export now prints the same readiness, information-needed / council-unknown counts, and start-here fields as HTML, and an empty acceptance list uses the model's honest note instead of a blank "Done when" label. Both HTML and Markdown state the recorded/distinct count where the question section de-duplicates unknowns, and the capability list states its total and shown count instead of silently cutting at six. The stale service redacted-cover comment now states the actual no-image cover.
- Tests: the existing regressions remain runnable and UNEXECUTED, and two new regressions (`tests/ctr156-integrated-ux.test.ts` and `tests/ctr158-export-finish.test.ts`) pin the shared projection, consult counters, readiness rules, count semantics, exact capability evidence, redaction, the service/chamber wire, the empty-acceptance Markdown/HTML parity, and the visible capability total/shown count. No test was run in this lane and no pass is claimed.
- Honest limits: no rendered PDF was produced or re-audited; no browser capture was taken; page numbering remains a declared `@page` margin box and is unproven; the duplicate-portrait cause stays open; readiness for an older saved read without the projection is reported as not recorded rather than inferred.
- Version carriers: `version`, `skill-version.txt`, `SKILL.md` frontmatter and `manifest.json` `skill_version` all read 1.0.74. The manifest, its distribution contract and the privacy-stripped archive are generated once from this tree by the supported build/package script.

## v1.0.73: the finishing source release (results-below cue, readable KIE report, installed-capabilities wiring)

In plain English: this release finishes what the reader sees and what the report looks like. It is source-ready only: it has not been installed on the box, and no test, browser, PDF render, HTTP probe, live council or Telegram call was made here. The installed 1.0.72 release is unchanged by this package.

- Results-below cue: `div#ch-results-cue` sits in the normal flow below the chamber grid and points at the real rendered results — `#ch-advisory` when the sitting completed, `#ch-options` while it is active, and `#ch-room` for a blocked, failed or cancelled sitting. The front door serves `chamber-cue.css` and `chamber-cue.js`; the link keeps its 44x44 minimum and motion runs only when the client has not asked for reduced motion.
- Readable KIE-designed report: the saved record renders as a reading page with the KIE cover derivative, the A4 frame as the page plate and the section divider under headings. Body text is 15pt and every declared size is at least 14pt. Conditions no longer repeat Assumptions and Unknowns, and a recorded dependency missing from the plan is stated as missing instead of being dropped.
- Skill-aware action plan: the production report asks this installation what it can do through the existing trusted OpenClaw root (`OPENCLAW_ROOT` / `WISE_ELDERS_OPENCLAW_ROOT`, `/data/.openclaw`, `~/.openclaw`), binds the snapshot to this installation, reads names and descriptions only, and labels observed capabilities with the date they were checked. A missing skills or agents inventory is stated explicitly.
- Corrected contrast: gold labels use the pinned `gold_text` on paper (5.97:1); the decorative gold rule is never used as a text colour; the h1 baseline is recorded as 21pt.
- Honest limits: page numbers remain a declared `@page` margin box and are unproven because Chrome's print path ignores margin boxes. Telegram has no completion subscriber; the report link rides the completed-session read and the chamber, never a pushed message. A cross-day replay after a process restart can refuse with a safe 409 rather than serve stale bytes.
- Version carriers: `version`, `skill-version.txt`, `SKILL.md` frontmatter and `manifest.json` `skill_version` all read 1.0.73. The manifest, its distribution contract and the privacy-stripped archive are generated once from this tree; this correction changes only the version carriers, not the runtime source or packaged assets.

## v1.0.72: the combined source release (council-first layout, truthful blocked state, contract round, PDF report)

In plain English: this package is the single integration of the repair lanes that had been reviewed separately. It is source-ready and has not been installed, tested, rendered or pushed to any box. The PDF report is part of it; the layout, the blocked-state wording and the card contract are part of it too.

- Council-first layout in every state: the compact question header stays above the room, `section#ch-options` holds the option shares below the council for idle, active and blocked sittings, and the completed advisory panel carries the final options. The renderer, ranking model and row builder are unchanged; only the mount point moved. A layout regression test is present but unexecuted.
- Truthful blocked state: a blocked seat is classified from the machine `outcome_code` only (`output_validation_failed` as rejected, transport codes as provider failure, completion-unknown as no result, anything unknown as unclassified). The visible explainer no longer calls a rejected response "not answered"; the raw validator/schema text moves into a native `<details>` disclosure rendered with `textContent`. No retry control was added.
- Card contract: the call's round is stated in the generated contract and restated on the repair turn, and is null for consult. The approved Jakes lens enum, the closed-object rule for `option_scores`, and the one-repair ceiling are unchanged. No schema, validator, budget or spend change.
- PDF report: `GET /council/<id>/report.pdf` renders the saved sitting through the existing print document and the host renderer (Chrome/Chromium, Playwright browser cache, or CUPS filter), serves `application/pdf` with an attachment filename built from IDs, and refuses unfinished, missing, deleted or unauthorized sittings with typed JSON. The chamber link is mounted in `#ch-adv-pdf-slot` below the answer. The completed-session read prints the link. No new dependency.
- Honest limits: no test, build-run, browser, render or HTTP call was made by the integration lane; page numbering is declared by the print stylesheet's `@page` margin box and remains unproven until a host renders it. Telegram still has no completion subscriber: the report link rides the completed-session read, not a pushed message.
- Version carriers move to 1.0.72 because this tree differs from the installed 1.0.71 PDF-only release. The manifest and archive are generated from this tree once.

## v1.0.71: a completed sitting is a downloadable PDF report, from the chamber and from the session read

In plain English: the portable runtime used to refuse PDF export with a typed not-ready error because no PDF renderer was wired in, so a finished council could only be read in the chamber. A completed sitting now offers a real `Download report (PDF)` link under the Council answer, and the same report can be fetched again later at `/council/<session-id>/report.pdf`, in the same owner boundary as the session itself.

- Saved-record rendering only: `runtime/src/reports/report-download.ts` composes the existing CWE-038 export pipeline over the stored session, brief revision, final cards and validated verdict. No provider call, no model inference, no new spend, no re-scoring; a session that is not COMPLETED, has no verdict, or fails CWE-026 publication validation is refused with a typed code instead of a document.
- Real PDF bytes, existing host renderer: `runtime/src/reports/pdf-renderer.ts` reuses the printed document (`renderPrintHtml`) and the renderer probe the shipped artifact renderer already used (headless Chrome/Chromium, the Playwright browser cache, or the CUPS filter), validates the `%PDF-` header and `%%EOF` trailer, and pins volatile metadata (`/CreationDate`, `/ModDate`, `/ID`) length-preservingly so the same record hashes the same. No new package dependency, no browser dependency added. A host with no renderer keeps the honest `EXPORT_FORMAT_NOT_READY` refusal naming the missing piece; HTML is never renamed `.pdf` and the browser print dialog is never the answer.
- Route and boundary: `GET /council/<id>/report.pdf` in `runtime/src/service/front-door.ts`, bound in `composition.ts` over the same read envelope and repositories as `GET /council/<id>`. It answers `application/pdf` with `Content-Disposition: attachment` (filename built from IDs only), `Cache-Control: private, no-store`, and the export and verdict SHA-256 headers; unfinished, missing, deleted and unauthorized sessions get 409/404/410/403 JSON, never bytes. `GET /council/<id>` now carries the service-provided `report_url` for a completed sitting only.
- Chamber and agent read: `chamber-advisory.js` adds a native same-origin download link (labelled for screen readers) beside the existing actions; `scripts/council-entry.mjs` prints `Report (PDF): <url>` and exposes `report_url` in JSON on the completed-session read, passing the same loopback/fixture-host guard as the chamber link, and says plainly at convene time that the link arrives with the completed-session read.
- Binary-safe CLI: `blackceo-council export <id> --format pdf --out FILE` writes the real bytes (base64 only in transit) instead of a UTF-8 write that would corrupt them, and requires `--out` so PDF bytes are never printed as text.
- Records: `CouncilRepositories.appendEvent` gives composed services the canonical journal append (vocabulary, sequence, hash chain unchanged); downloads are journaled as `operation_completed` with payload kind `report_export`, so a report download is auditable exactly like any other export. No schema change, no migration.
- Organized document, not a data dump: `renderPrintHtml` now emits a cover page and numbered top-level sections — 1 Executive summary, 2 The question and permitted context, 3 Recommendation and options weighed, 4 Alternatives and scores, 5 Reasoning and strongest dissent, 6 Conditions, assumptions, and unknowns, 7 Amendments and ratification, 8 Action proposals and authorization boundaries, 9 Next steps, stop conditions, and review criteria, 10 Advisor detail, 11 Sources and provenance, 12 Report record (session, recorded route/model, date, revisions, hashes, pack versions, redaction and sample state). Every section starts on a new page (`h2.sec`), headings avoid orphan breaks, table headers repeat across pages, and the print stylesheet carries a `Page N of M` page-number margin box. The executive summary is assembled only from values the saved record already carries (recommendation, the first recorded reasons, strongest dissent, and counts of prerequisites, stop conditions, critical unknowns and options) — it never re-scores, never infers and never fills a gap. Consult results get the same numbered treatment (summary, question and context, answer, sources, record). A host with no PDF renderer still shows the same document through print HTML; the layout change is in the shared model renderer, so Markdown and record JSON stay byte-identical to their previous form except for the sibling-artifact index described above.

## v1.0.70: one front door that proves the service, always convenes, and carries the chamber link itself

In plain English: on the operator Mac an explicit "ask the council" was answered with a four-day-old verdict instead of a new sitting, the recovery call reported the session did not exist while the service held it, and the chamber link never appeared because it was a second, optional step. Nothing in the package gave the agent one correct sequence to follow, so it improvised. There is now one documented entry command that does the whole front door in a single call.

- Recorded failure, read-only from the box's own agent transcript (session `4af5caf7`, 2026-10-28 20:06-20:52Z): the ask at seq 542 was answered with the COMPLETED verdict `sess-c7921730` (no convene); recovery at seq 317/586/602/614/622 used `blackceo-council status` / `cancel`, which read the CLI's LOCAL store, and returned `COUNCIL_SESSION_NOT_FOUND` for `sess-b8be2cd4`, a session `GET /api/council/sessions` served; the chamber helper (`scripts/chamber-visual.sh`, a separate documented step) was never run.
- New `scripts/council-entry.mjs` (`council-ask`): `ask` proves `/healthz` first (typed `COUNCIL_SERVICE_DOWN`, nothing fabricated), delegates the convene to the existing service client (`blackceo-council convene --json`, no reimplementation), and always emits the `Chamber link:` line and the desktop pop by running the existing `scripts/chamber-visual.sh`. `session`/`sessions` read the SERVICE (`GET /council/<id>`, `GET /api/council/sessions`) and never the CLI's local store. `authority` prints the real origin, health, LaunchAgent name from `service.json`, release and `public_origin`, so an adopted box is read rather than assumed.
- Explicit ask versus verdict read: `ask` always opens a NEW session. A COMPLETED sitting on the same question is reported as context in one line and never satisfies the ask; only an in-progress session is continued. `SKILL.md` adds "ask the council" to the recognized front-door phrases and states the rule; `INSTRUCTIONS.md` step 2 defines "open" the same way.
- Wiring (`wire.sh`): installs `council-ask` beside `blackceo-council` (shim at `$OPENCLAW_ROOT/council-runtime/bin/council-ask`, symlinked into the bin dirs, existing foreign files still kept), exporting `COUNCIL_CLI` so the entry command never guesses which shim to delegate to.
- Link honesty: a chamber link on a documentation/fixture host (`example.com`, `.example`, `.test`, `.invalid`) is flagged exactly like loopback, because it is dead for a client. Observed live: the operator box's `service.json` `public_origin` was rewritten to `https://fixed.example.com` at 14:07:53Z today by something other than this unit, so the guard is not hypothetical.
- Tests: `scripts/tests/council-entry.test.mjs` (14 checks, injected fetch and runner, no network, no paid call): prior COMPLETED sitting does not block the new convene and is never shown as the answer; the chamber line and pop happen inside `ask`; a loopback link and a fixture-host link are never offered as a client link; a down service refuses with `COUNCIL_SERVICE_DOWN` and never convenes; a session read succeeds through the service; a service 404 reports `store=service`; `sessions` refuses an unbound list instead of an empty one; `authority` reports the real service; prior-match is question-based; unknown command is usage exit 2; `--json` is honoured by all four subcommands (one JSON document, never the text the usage header used to promise); and exactly one opener in the integrated flow on both the new and the legacy runtime.
- Durable front door, so the installed command cannot point into a deleted checkout: `wire.sh` no longer bakes the skill checkout it ran from into the `council-ask` shim. It calls the new `scripts/install-front-door.sh`, which copies `council-entry.mjs` and its one helper `chamber-visual.sh` into `$OPENCLAW_ROOT/council-runtime/frontdoor/<release-id>/scripts/`, load-checks the copy with `node --check`, and only then prints the path the shim execs. The copy sits beside the releases, not inside one, because a release is hash-covered by its artifact receipt and `install-runtime` refuses an "unexpected generated file" in it. A failed install stops the wiring as `NOT_READY FRONTDOOR_INSTALL_FAILED` instead of writing a shim to nowhere.
- Exactly one desktop pop. The runtime `convene` (CTR-101) opens the chamber itself on a desktop box, and `chamber-visual.sh` opens it too, so a wired box would show TWO windows. `council-ask` now sets `COUNCIL_CHAMBER_OPEN=0` on the convene child only and lets the helper own the single pop; a legacy runtime ignores the variable and never opens, so the total is one in both generations. Asserted in `council-entry.test.mjs`.
- Gateway contexts pop too, and a headless box still never claims a pop it did not deliver. The old rule required THIS process's `launchctl managername` to be Aqua, so a gateway or LaunchAgent subprocess silently skipped the pop while the docs promised it always fired. `chamber-visual.sh` now walks an explicit ladder: `COUNCIL_CHAMBER_OPEN=0` / `--no-open` disables; `COUNCIL_CHAMBER_GUI=1|0` overrides; Aqua delivers directly; otherwise a user GUI session that exists is used (root bridges with `launchctl asuser <console-uid>`); with no GUI session it reports `pop: skipped (<why>)`. The link line is printed and the exit code is 0 in every branch. `scripts/tests/chamber-visual.test.sh` covers each rung with PATH stubs only, and `scripts/tests/council-front-door.test.mjs` proves the installed front door still runs after the checkout that installed it is deleted.
- The rewire keeps the store the service is actually serving. `wire.sh` used to pass `$OPENCLAW_ROOT/council-data` unconditionally, and on 2026-10-29 `active.json` had already been re-pointed at that empty directory while the running service still held 9 sessions, 1075 events and 426 jobs in `~/Library/Application Support/wise-elders/service`. The data dir is now resolved from the `council.db` the live listener has OPEN (`lsof`); when the service is DOWN, from the store the previous run actually used - the generated launcher's `COUNCIL_SERVICE_DATA_DIR` line, decoded from the exact single-quoted assignment this script emits (`COUNCIL_SERVICE_DATA_DIR='<path>'; export COUNCIL_SERVICE_DATA_DIR`, an apostrophe inside the path written as `'\''`, so spaces and apostrophes round-trip and nothing is ever sourced, eval'd or executed), the LaunchAgent `WorkingDirectory`, and the service's own last `front_door_started` record - preferring the one recorded directory that holds a `council.db`; then the single recorded directory that exists (a fresh install before its first start); then the default. `COUNCIL_DATA_DIR` is the explicit override. Two recorded directories holding a store, or several existing with none, is history that cannot be resolved and stops as `NOT_READY STORE_AUTHORITY_UNKNOWN` instead of a silent guess, and a launcher line in any other shape (unquoted, double-quoted, a different export form, empty or relative) is refused the same way rather than silently dropped - on a VPS with no plist that launcher line is the only witness a stopped service leaves, so an unreadable one must never decay into the default store. A switch away from a live store prints `STORE_SWITCH` naming both paths, a correction of `active.json` prints `STORE_AUTHORITY_RESOLVED` naming the witness, and nothing is ever copied or migrated between stores. `scripts/tests/wire-store-authority.test.sh` covers each branch with a fake `lsof` on PATH.
- The installer no longer drops the store it was asked for. `install-runtime.mjs` returned `NOOP` when the release source and node were unchanged and never wrote the requested `--data-dir`, so `wire.sh` read the OLD value back out of `active.json` and generated a launcher and LaunchAgent for a different store - the service would have been started on the empty default with no line saying so. Both `NOOP` paths now record the requested data dir in `active.json` (a config field, never a release file or receipt) and say so, and `wire.sh` additionally refuses to generate a launcher when `active.json`'s `dataDir` and the store resolved in 5a disagree: `NOT_READY STORE_AUTHORITY_MISMATCH` naming both. No store is created, copied, migrated or deleted by either path.
- The chamber link origin can be stated outright, and an unusable one is refused instead of persisted. `COUNCIL_PUBLIC_ORIGIN` is now the first source (a box can serve two Council hostnames, so the script must not choose between them by guessing), and any origin that is loopback or a reserved documentation host is dropped with `PUBLIC_ORIGIN_REJECTED` before it can be baked into the shim - the apex `example.com`, `example.net`, `example.org`, `example`, `test` and `invalid` as well as their subdomains, because the Access probe does not always see an apex and is skipped outright with `COUNCIL_PUBLIC_ORIGIN_SKIP_PROBE=1`. The operator box's `service.json` held `https://fixed.example.com` on 2026-10-29, which is exactly a dead link in a reply. A surviving origin still has to pass the existing Cloudflare Access probe.

## v1.0.69: the shipped manifest matches the shipped tree again, and a box with several Council copies no longer needs a hand-set variable to pass the tree gate

In plain English: releases v1.0.64 to v1.0.68 changed the skill but never rebuilt its manifest, so every box that took v1.0.68 said "version carriers disagree" (the manifest still read 1.0.63), the Council installer exited 1, the roll withheld the wired mark, and the skill's own check failed on 22 files. The manifest and archive are rebuilt, the build now has a check that fails before it can rewrite itself, and a box that holds Council copies in more than one place asks OpenClaw which one the agent reads instead of stopping to wait for a person.

- Root cause, manifest: the v1.0.64 to v1.0.68 release commits moved `skill-version.txt`, `version` and the `SKILL.md` frontmatter by hand and did not run `scripts/build-bundles.mjs`, which is the only thing that writes `manifest.json` and the `.skill` archive. CI could not see it: `.github/workflows/council-bundle-integrity-after-build.yml` ran `build-bundles.mjs` first and verified its own fresh output, a check that cannot fail. The manifest is rebuilt here (`skill_version` 1.0.69, 804 files, new aggregate and archive SHA-256).
- Guard, so it cannot recur: that workflow now runs `node scripts/doctor.mjs` on the committed tree before it regenerates anything. `scripts/doctor.mjs` also checks the fourth version carrier (manifest `skill_version` against `version`), the exact disagreement `wire.sh` reported, so the doctor and the tree gate now refuse the same things.
- Multi-copy boxes, `wire.sh` + new `scripts/agent-resolver-evidence.mjs`: the tree gate refuses a box with more than one Council copy until it is told which copy the agent reads, and a roll has nobody to export `COUNCIL_AGENT_SKILL_DIR`. When the gate answers "agent selection unproven" and the variable is unset, `wire.sh` now asks the real resolver (`openclaw skills info council-of-wise-elders --agent <default agent> --json`, default agent chosen in the same order as `obs_default_agent`) and runs the same gate again with that answer. The gate is not relaxed: it still verifies the named copy and still rejects evidence that contradicts the live install-record. No resolver answer, or a resolver that names a stale copy, still ends in `NOT_READY TREE_GATE`.
- Gate fix, `scripts/selected-tree-gate.mjs`: its command-line entry compared `process.argv[1]` with `import.meta.url`, which Node reports with symlinks resolved, so started through any symlinked path (a `/tmp` or `/var` path on macOS, a linked skill folder) it matched nothing, printed nothing and exited 0, a gate that passes by not running. It now compares real paths. `wire.sh` was not exposed (it uses `pwd -P`); a QC harness or a person running the gate by hand was.
- House style: the package-prose em dash check in `scripts/qc-council-of-wise-elders.sh` had been failing since v1.0.53 (`SKILL.md`, `wire.sh`, `references/mode-selection.md`, `scripts/council-access-autoprovision.sh`); the dashes are now hyphens, so the skill check passes.
- Tests: `scripts/tests/agent-resolver-evidence.test.mjs` (7 checks, runs the real `wire.sh` gate block against a box with two copies and a fake resolver: current copy passes, stale copy refused, no answer refused, plus the symlinked gate entry). `selected-tree-gate.test.mjs` and `entry-point-gate.test.mjs` unchanged and green.

## v1.0.68: local-tunnel Command Centers get their login pages, and the provisioned address list never omits a client

In plain English: a Command Center behind a locally managed tunnel never got the login page the Council address needs, so those clients' Council addresses could not appear. The same readable `:4000` ingress rule that proves a remotely managed host now proves a locally managed one; with no readable rule the host is still skipped with zero writes. The autoprovision receipt's provisioned list now names every host whose Council address the run proved exists (created now, already provisioned, or login-synced).

- Fix (`fix/mimo-council77`, 135dec57c): `scripts/ensure-cc-access.sh`, `scripts/council-access-autoprovision.sh`, with their tests `scripts/tests/ensure-cc-access.test.sh` and `scripts/tests/council-access-autoprovision.test.sh`.
- Docs (same unit): `INSTALL.md` and `references/install-matrix.md` name the operator-side token file (`council-tunnels/<tunnel-name>.token`) and the delivery rename to `secrets/tunnel-council.token`, merged with the existing in-container and host path wording.
- Release commit carries the version ceremony only (`skill-version.txt`, `version`, `SKILL.md` frontmatter, this entry): skill 77 v1.0.67 -> v1.0.68.

## v1.0.67: version stamp for the consolidated fanout batch

- **Consolidation 20261028-0700 version stamp, skill 77 v1.0.66 -> v1.0.67.** Skill content changed by units merged into batch/consolidate-20261028-0700. Version stamp, SKILL.md frontmatter and `version` and this entry only.

## v1.0.66: the front door serves the landing routes, and the model probe covers the CLI path (batch lane 9 version stamp)

In plain English: the council's front-door service now handles the landing routes it advertises, and the CLI model probe is covered by its own test, so a broken probe fails the suite instead of the door.

- Front door (`w77s/skr003-racefix`, 023bf6448): `runtime/src/service/front-door.ts` carries the route handling, with `runtime/src/service/landing.test.ts` covering it.
- Model probe test (`w77s/skr002-fix`, 676bac441): `runtime/src/cli/model-probe.test.ts` covers the probe path.
- Release commit only carries the version ceremony for those changes (`skill-version.txt`, `version`, `SKILL.md` frontmatter, this entry). No runtime source, contract, prompt, roster or provider-order content changed beyond the units above.

## v1.0.65: the persona-root probes stop false-failing when the checkout path contains a space (HARNESS-FIX-1076)

In plain English: three tests spawned a helper script using the URL's raw `pathname`, which keeps `%20` where a directory name has a space, so a checkout under a folder with a space in its name reported "Cannot find module" and went red for a reason that had nothing to do with the product. The probes now resolve the path with `fileURLToPath`, so the same tree passes under any folder name.

- Test repair (`fix/persona-root-space-paths-1076`, 10490a68d): all three `new URL('../../scripts/inventory-live-personas.mjs', import.meta.url).pathname` call sites in `runtime/tests/persona-root.test.ts` now use `fileURLToPath(new URL(...))`; one `node:url` import added. One file, +4/-3.
- Proof (`reports/harness-fix-1076.json`, verdict PASS): space-free leg 11 tests / 11 pass; the same file copied under `.../harness space 1076/...` 11 / 11 pass; the unpatched file at the same space path fails 8 pass / 3 fail with `Cannot find module '...harness%20space%201076/...'`, so the patch — not the copy layout — is what moves the result.
- Full suite at the fix head (no-spend): `npm test` 869 tests, 864 pass, 0 fail, 5 skipped; `npm run typecheck` rc 0; `npm run build` rc 0.
- Release commit only carries the version ceremony for that test change (`skill-version.txt`, `version`, `SKILL.md` frontmatter, this entry). No runtime source, contract, prompt, roster or provider-order content changed.

## v1.0.64: the live convene path runs the mode selector, and the mode docs match the code (REPAIR-1064, REPAIR-1066)

In plain English: a convene that names no mode now sizes the sitting from the question itself, a named mode is never overruled, and the response and audit line say which happened and why. The mode-selection reference no longer describes a scoring scheme or a wired path the code does not have.

- Driver wiring (`unit/W77S-repair-autoselect-live-1064`, 2eeb9eb33): `runtime/src/service/driver.ts` resolves every sitting through the one selector (`runtime/src/flow/mode-select.ts`). An explicit client mode wins verbatim across all seven `SESSION_MODES`; with none, the question's complexity picks light, medium or heavy; a question with no text keeps the old medium default and says so in its reason instead of inventing a score. The built-in sample keeps its fixture mode.
- The 202 response now carries `mode_selection` — `mode`, `source` (`client` or `auto`) and `reason` — and the audit line records the same `mode`, `mode_source` and `mode_reason`, so a sitting's size can be explained after the fact.
- New live test (`runtime/tests/mode-autoselect-live.test.ts`) proves the wiring through the driver, not the selector alone; `runtime/tests/modes-service.test.ts` covers the response field.
- Docs repaired (`unit/W77S-repair-docs-truth-1064`, 1821eb3ad, 82e672143, 64e244fa8, 88b3fde19): `references/mode-selection.md` now states the shipped stakes/breadth/ambiguity classifier instead of the invented six-signal 0-100 score; stake matching is documented as negation-aware (`no`, `not`, `without`, `zero`, `never` within four words of the same clause) and inflection-tolerant (`+s`/`+es`/`+ed`/`+ing`, plus `e`- and `y`-stems); all seven modes are mapped, including the four legacy names, the `(council size <size>)` reason suffix and the quick seat rule; the worked heavy example is re-measured (score 28, breadth 10, not 26 / breadth 8); and empty input names both truths — `selectMode('')` returns light by score while the shipped driver default is medium. The page no longer calls `convene-flow.ts` the wired path, and trim/lowercase normalization is attributed to `selectMode` alone (`resolveModeSelection` passes an explicit value through verbatim).
- `references/provider-parallelism.md` is corrected to the `MODE_SEATS` wave width of nine with the three-bound `min()` rule from `runtime/src/providers/parallel.ts`.
- Checks at the batch head before this release commit (no-spend): `npm ci` rc 0; `npm test` 869 tests, 864 pass, 0 fail, 5 skipped (clean base-tree run — two earlier runs on the same code each carried one unrelated flaky name, a Chrome-backed render and a transport-timeout test, and both pass in isolation, so the suite is not deterministic under full-suite load); `npm run typecheck` rc 0; `npm run build` rc 0.

## v1.0.63: the selector honours every session mode, and the council docs state the real concurrency rule (REPAIR-1063)

In plain English: naming any of the seven session modes now selects that mode instead of falling through to a guess, the question classifier reads plurals and tenses, and "we have no legal risk" no longer counts as high stakes. The docs now name the real roster rules and say that the lower of the provider ceiling and the mode's wave width is what runs.

- Selector repair (`unit/W77S-repair-selector-1063`, f12e645a2): `runtime/src/flow/mode-select.ts` maps all seven canonical `SESSION_MODES` to a council size — `full` heavy, `selected` medium, `quick` and `consult` light, `light`/`medium`/`heavy` unchanged — typed as a complete `Record<SessionMode, CouncilMode>` so a new mode without a mapping is a compile error, and a runtime test iterates the enum.
- Stake matching survives inflection (`lawsuit`/`lawsuits`, `sue`/`suing`/`sued`, `merger`/`mergers`, `loan`/`loans`) and is negation-aware: a stake term preceded within four words and the same clause by `no`, `not`, `without`, `zero` or `never` is not counted, so "we have no legal risk" stays low-stakes while the same sentence without the negators still selects heavy (the test carries that control).
- The seat test no longer compares a literal to itself. `mode-select.test.ts` asserts every council size seats `SEAT_IDS.length` from `MODE_ROUND_POLICY` and that the roster has no duplicate seat, so a smaller panel or a shrunken roster turns the suite red.
- Docs repair (`unit/W77S-repair-docs-1063`, 55d439eaa): the roster sentence in `INSTRUCTIONS.md` is corrected against the runtime's own rules — light, medium and heavy refuse a shorter `--seat-ids` list, and smaller panels belong to the four older modes (`runtime/src/intake/panel.ts`: selected 2 to 8, quick four, consult one, full nine).
- `INSTRUCTIONS.md`, `references/model-routing.md` and `references/protocol.md` now state one concurrency rule: a provider only sets a ceiling (only Ollama has one — the $20 plan 3 at a time, the $100 plan 10; OpenRouter, Agnes 3.0 Flash and DeepSeek Direct add none) and the mode sets the wave width (light 3, medium and heavy the whole nine). The lower of the two runs, so an uncapped provider never widens a light sitting past 3.
- Checks on this branch (no-spend): `npm test` 863 tests with the same pre-existing failing names as the base capture and zero new ones (persona-root three; the fourth known name, the chrome-backed session-close render, passed this run); the two flow files 19/19; `tsc --noEmit` clean; runtime build clean.
- Packaging: `manifest.json` and `council-of-wise-elders.skill` rebuilt once over both unit heads; `skill-version.txt`, `version` and the `SKILL.md` frontmatter all read 1.0.63.

## v1.0.62: automatic mode selection, queue and supervisor repairs, provider parallelism (AUTO-MODE-1062 + REPAIR-1063)

In plain English: the council now picks light, medium or heavy from the question itself when the client does not name a mode. Every mode still seats all nine elders; the mode only changes the rounds and how many advisors work at once. Three repairs land with it: the queue producer can readmit a job and clears nullable receipt fields, the hybrid supervisor stops misreporting a finished run, and the provider limits read a client's Ollama plan however it is written.

- Auto mode (AUTO-MODE-1062): `selectMode(question, explicitMode)` in `runtime/src/flow/mode-select.ts` is the single selector. An explicit client mode wins verbatim (source `client`); otherwise the question's complexity decides deterministically (source `auto`) from fixed weights, caps and thresholds: score 0-4 light, 5-13 medium, 14+ heavy. No randomness, no clock, no model call.
- The convene flow resolves the mode through that one selector before deliberation; the chosen mode, its source and its reason travel on the session record and the convene result. The import is the real module path `./mode-select.js`; the guessed `contracts/mode-select.js` path never shipped.
- What a mode does is unchanged and is not reinterpreted by the selector: light 2 rounds at most 3 in parallel (waves of 3), cap 50; medium up to 4 rounds, cap 50; heavy up to 10 rounds, cap 100; consensus still 7 of 9 seats.
- Docsweep (FIX-MODES-DOCS follow-up): `INSTRUCTIONS.md`, `references/protocol.md` and `references/model-routing.md` now state one policy — every mode seats nine; light is rounds and concurrency only. The chamber "How it works" caption no longer says a light question uses three advisors. No `light = 3 seats` wording remains in the live docs.
- New references: `references/mode-selection.md` (how auto mode decides) and `references/provider-parallelism.md` (3 / 10 / unlimited caps by route).
- Queue producer repair (REPAIR-1063): readmit works, nullable receipt fields are cleared, and dispatch labels are distinguished. The hybrid supervisor repair stops the misreporting path. Tests cover both.
- Provider parallel limits (PROVIDER-PARALLEL-1063): one slug normalisation (`ollama`, `ollama-*`, `agnes`, `deepseek-direct`, everything else uncapped) and a price-tier plan parse, so `'20'`, `20`, `'$20/mo'` and `'100+'` all resolve. An unknown or between-tier plan still refuses with `OLLAMA_PLAN_REQUIRED` rather than guessing. The mode's wave width bounds the panel on every route.
- Config default corrected: `config/defaults.json` light is 9 seats and 18 planned requests.

## v1.0.61: every mode seats the whole council; the mode only changes the rounds and the parallelism (FIX-MODES-DOCS)

In plain English: light mode was described as "3 seats". That was wrong. Light mode still uses all nine elders — it just runs them in waves of three and gives them two rounds. Every mode seats the entire council. The mode controls how many rounds they run and how many provider calls may be in flight at once, and nothing else. All nine seats appear in a light session.

- All three modes seat the full nine-advisor roster. No mode, and no flag, reduces the roster. A light session shows all nine seats.
- Light: exactly 2 rounds, at most 3 provider calls in parallel (waves of 3), provider-request cap 50.
- Medium: up to 4 rounds, provider-request cap 50.
- Heavy: up to 10 rounds, provider-request cap 100.
- Consensus early stop is unchanged at 7 of 9 seats.
- `SKILL.md` rewritten to match: the sizing line in step 2 now announces all nine advisors with the round and parallelism counts, step 4b no longer selects three seats for a light question, and step 5 states both the cap and the light concurrency limit.
- This supersedes the light-mode wording in the v1.0.56 entry below, which described light as 3 best-fit advisors.
- Runtime (FIX-MODES-RUNTIME) landed in the same batch: every council size now seats the full nine-seat roster from one shared constant (`MODE_SEATS` in `runtime/src/contracts/modes.ts`), so no mode has its own seat list any more.
- Mode now controls two things and nothing else. Light: 2 rounds, at most 3 provider calls in flight (waves of three), 50-request cap. Medium: up to 4 rounds, 50-request cap. Heavy: up to 10 rounds, 100-request cap. The consensus stop rule still needs 7 of the 9 seats to agree.
- Removing the three-seat light panel removed its consequences with it: the schema requirement, the intake panel rule, the "three best-fit seats" selector and the relevance-weight trimming that existed only to keep a three-seat verdict publishable.
- The chamber caption and the CLI help no longer describe light as three advisors.
- Tests: the mode suite now proves light seats all nine over two rounds and dispatches three at a time, medium and heavy seat the same roster, and a light session missing a seat still stops visibly instead of shrinking the council.

## v1.0.60: the hybrid supervisor and the queue operation producer land together (HYBRID-1060)

In plain English: this release adds the two halves of the hybrid council, landed as one batch. The supervisor decides which seats answer and in what order under the version 2 policy; the producer turns that decision into the queued work the runtime actually runs. Nothing about the existing council changes: both pieces are new files, and every earlier behaviour is untouched.

- The hybrid supervisor ships under `scripts/supervisor/hybrid/` with its own `package.json`, `supervisor.mjs`, a test file, and the version 2 supervisor policy document (`wise-elders.hybrid-supervisor-policy/v2`). Its own suite passes 18 of 18.
- The queue operation producer ships as `runtime/src/queue/operation-producer.ts` with its test file, turning a council decision into an operation the queue can run. Its own suite passes 6 of 6.
- Packaging: `manifest.json` and the `.skill` archive are rebuilt once over both unit heads, and the version markers (`skill-version.txt`, `version`, and the `SKILL.md` frontmatter) all read 1.0.60.

## v1.0.59: the packaged copy is proven against the release, never against its own claims (TREEGATE-REPAIR)

In plain English: 1.0.58 started accepting a packaged copy of the council as "the same release" as the copy being updated. The review that followed found the check was asking the packaged copy to vouch for itself: anything it wrote about itself was believed. A copy that shared no files with the release at all could be accepted by filling in its own paperwork. This release makes the release do the vouching.

- The release now declares, at packaging time, exactly what its distributable form looks like: the per-file digests of the content it expects to see (after the private material is removed and the wording scrubbed), and the per-file digests of the executable it built. `scripts/build-bundles.mjs` writes that record into `manifest.json` as `distribution`.
- The gate proves a packaged copy against that record and nothing else. Every file it carries must be a file the release records, byte for byte; every file it adds must be a path the release declared in advance; every vendored executable byte must be a byte the release built; and the executable it presents must be the executable the release recorded.
- A modified `runtime/dist` payload is refused per file. Previously the whole built runtime was excluded from every fingerprint, so 329 of 330 files were unverified; a swapped entry point was accepted as long as its own manifest agreed with it; a symlink could source content from outside the tree; an arbitrary `.skill` archive could ride along unread.
- The `hash_method` a packaged copy records is now honoured: an aggregate is only meaningful under the method it names, and a method this gate cannot recompute is refused instead of being silently re-hashed the repo's way.
- `DISTRIBUTION-RECONCILIATION.json` is parsed and held to the release: its canonical fingerprint, its declared kinds and every file it names must match what was actually observed. A record that lies about the source, names a file it did not change, or omits a file that did change is refused.
- A tree that cannot be reconstructed exactly (a dangling or live symlink, an unreadable file, an unshipped dependency tree) is a clean refusal with a reason, never a stack trace: the gate always prints its `SELECTED-TREE:` summary line.
- Tests: `scripts/tests/selected-tree-gate.test.mjs` keeps all 28 earlier cases, keeps the eight packaged-copy cases, adds one case per review bypass (impostor tree, unrecorded extra executable, modified build, replaced entry point, lying record, unhonoured hash method, symlink smuggling, stray archive) and two crash regressions.

## v1.0.58: a box that carries the reusable package of the same release now updates cleanly (TREEGATE-1058)

In plain English: some boxes keep two copies of the council. One is the copy the update writes; the other is the packaged copy the agents actually read, built from the same release but deliberately different — private material removed, wording scrubbed, the executable prebuilt. Until now the update compared the two file by file and refused, because they do not match. It now checks whether they are the same release, and only says yes when it can prove it.

- The gate accepts two trees whose files differ only when the packaged copy carries its reconciliation record and a manifest naming the canonical release, both trees recompute exactly to the fingerprints their own manifests record, the packaged copy names the same canonical fingerprint as the copy being updated, both copies claim the same version, and the packaged copy's executable checks pass.
- When that holds, the gate prints a plain line naming both folders and the canonical fingerprint, and passes. It no longer refuses a legitimate update.
- Every other mismatch still fails with the same message as before. A packaged copy that does not match its own manifest, that names a different canonical release, that is missing its reconciliation record, or whose counterpart was edited after it was built is refused, and the line now says which check failed and why.
- The manifest hashing used by `build-bundles`, `verify-bundles`, `doctor` and this gate now lives in one shared module, `scripts/manifest-tree.mjs`, so the four can never drift apart.
- Tests: `scripts/tests/selected-tree-gate.test.mjs` gains one passing case for a real packaged copy and seven refused cases covering each kind of mismatch.

## v1.0.57: the limits and readiness the council reports are the ones it enforces (LOWFIX-1057)

In plain English: four independent reviews of 1.0.56 found places where the council said one thing and did another. Every one of them is now either fixed or stated honestly.

- CLI help and doctor output no longer use money wording. They say plainly that a command is offline with no provider calls.
- `status` reports the provider-request cap the session is actually held to (the approved session grant, for example 50 for a light or an older-mode sitting) instead of the service-wide maximum of 100.
- The capacity service is now part of the shipped runtime, not only of tests: a claimed wave widens the pool so a heavy nine-seat wave fits, and every dispatched advisor takes a capacity slot. Two sessions can run full waves at the same time and the private-work share is still reserved.
- Readiness treats a route whose only blocker is which model to use as ready, with a note naming the models and saying that convene needs `--model`. A host with no configured route still reports blocked.
- A blocked light/medium/heavy sitting blames the challenge pass it is short in, not a failure from an earlier pass that was already repaired.
- `references/model-routing.md` now matches the code: the convene output names the fallback route and model it will use, and the doc no longer claims the verdict records which model answered each seat. The Ollama fallback line says it needs `--fallback-model`.
- Docs say plainly that convening with no `--mode` runs medium, by design (`SKILL.md`, `INSTRUCTIONS.md`, `references/model-routing.md`; `references/protocol.md` already said it). The cap statements match the enforced caps: light 50, medium 50, heavy 100, the four older modes 50.
- Regression tests: `runtime/tests/lowfix-1057.test.ts` (reported cap, capacity pool, readiness with a named model, blocked-reason pass window) and a production-capacity case in `runtime/tests/modes-e2e-77s.test.ts`.

## v1.0.56: light, medium and heavy councils; advisors run at the same time (W77S-MODES)

In plain English: the council now sizes the question before it convenes, so a simple question no longer runs a nine-advisor, three-round debate. Advisors in a round answer at the same time instead of one after another, and the council no longer acts as a spending overseer.

- Three sizes (`--mode light|medium|heavy`, default medium): light is 3 best-fit advisors for exactly 2 rounds; medium is all 9 for 1 to 4 rounds; heavy is all 9 for 3 to 10 rounds. Medium and heavy stop early when at least 7 of 9 advisors share the same top option and it leads the runner-up by 1.5 points (heavy only from round 3). Provider-request caps: light 50, medium 50, heavy 100.
- Sizing uses four checks only: can it be undone, are other people affected, does it lock the client in, do values pull against each other. There is no money check. "Quick answer" means light; "full council" means heavy.
- No money overseer: the three sizes carry no money or token ceiling and no cost wording; the request cap is the only limit.
- Advisors in a round run in parallel waves under one session lease. OpenRouter and Agnes 3.0 Flash run every advisor at once; Ollama runs at most 3 at once on the $20 plan and 10 on the $100 plan (`--ollama-plan 20|100`, asked once and remembered). With `--fallback-model ID`, seats that fail on Ollama re-run on OpenRouter under their own approved grant.
- Routes: Ollama providers compose through the OpenAI-compatible Ollama profile; a provider with several allowed models becomes usable when the client names one of them.
- A brief that omits a relevance weight no longer blocks the sitting at the draft: missing panel weights default to 1.
- The four older modes (full, selected, quick, consult) are unchanged; their grant is 50/9/8, the cap they already enforced.

## v1.0.55: route resolution is caller-first (W77S-ROUTE)

In plain English: the council no longer offers the runtime's own provider list as if it were the client's model menu. It reads the calling agent's model first, maps it to a configured route when one matches, and otherwise says plainly that none of the runtime's routes is the caller's model.

- `SKILL.md` step 4 rewritten: read the calling agent's provider/model (`openclaw agents list` in OpenClaw, the harness default on claude-nine/Claude Code), then `blackceo-council routes`; offer the matching route as the default, or refuse with the exact sentence naming the configured routes and the caller's provider. The hardcoded harness menu (claude-nine default / Sonnet / DeepSeek Flash) is gone.
- Source-level test extended: the shipped SKILL.md must carry the caller-first rule and must not reintroduce the hardcoded menu.
- No runtime code change: the bundle stays sha256 b10bb16b.

## v1.0.54: the selected-tree gate closes the false passes two independent reviews found (W77S)

In plain English: three rounds of adversarial review found cases where the gate could still say OK without proving anything. Each is now refused with a specific reason instead of a pass.

- Selection: an install-record or fallback directory is a candidate, not proof. More than one copy needs `--agent-selected PATH` from the agent resolver; evidence that contradicts the live install-record, or that names a tree outside every known agent root, fails. `wire.sh` forwards `COUNCIL_AGENT_SKILL_DIR` (unset on a multi-copy box = `NOT_READY TREE_GATE`, never a pass).
- Version identity: `version`, `skill-version.txt`, SKILL.md frontmatter and manifest `skill_version` must agree, and each carrier must be a regular file of its own tree — a symlinked carrier cannot borrow another tree's identity.
- Artifacts: an empty packaged entry, a directory entry, a non-zip archive, an archive member that is empty, not JavaScript, or not the recorded build (sha256/bytes) are all refused in the shared `scripts/entry-point-gate.mjs` and the archive path.
- Records: a record whose reachable release entry is a directory, empty or absent fails; a record that cannot name its release is not a pass.
- Two trees at the same version must be the same tree: full-tree identity (paths, content hashes, symlink targets) is compared, not only SKILL.md and the entry.
- Symlink targets are pinned once and re-checked at the end, so a retargeted link cannot produce a mixed verdict.
- Tests: `scripts/tests/selected-tree-gate.test.mjs` 27/27 and `scripts/tests/entry-point-gate.test.mjs` 5/5 (new: empty/absent/directory release entries, archive member hash, symlinked carriers, full-tree identity, pinned symlink target). Both reviewers' adversarial harnesses return no false pass; the one `ok:true` remaining is agent evidence naming the record's own tree through a symlink, which the reviewer classed as correct.

## v1.0.53: the selected-tree gate stops accepting substitutes for evidence (W77S)

In plain English: the gate no longer treats "a record exists" as proof of what the agent reads, no longer prefers one version file when the carriers disagree, and no longer accepts an archive or an installed path just because it exists.

- Selection: the gate verifies the copy the intended OpenClaw agent resolves. An install-record or a fallback directory is a candidate, not evidence. When more than one copy exists, `--agent-selected PATH` (from the agent resolver) is required; without it the run reports `agent selection unproven` and fails instead of passing.
- `wire.sh` passes that evidence through `COUNCIL_AGENT_SKILL_DIR` (the path the agent resolves, e.g. `~/.agents/skills/council-of-wise-elders` on OpenClaw). Unset on a multi-copy box means the step refuses with `NOT_READY TREE_GATE` — the honest outcome, never a pass.
- Version identity: `version`, `skill-version.txt`, SKILL.md frontmatter and manifest `skill_version` must agree. A disagreement lists every carrier and fails; the reader never silently prefers the first file it can open.
- Executables: an `archive` is verified as a zip that contains the entry, and an installed release's entry must be a non-empty JavaScript file that passes `node --check` when loading is enabled. Existence alone is not validity.
- Tests: `scripts/tests/selected-tree-gate.test.mjs` 17/17 (new: unproven selection, carrier disagreement incl. manifest, non-zip archive, empty entry, unparseable entry, agent evidence naming a non-skill path).
- Checks on this branch (no-spend): `node scripts/doctor.mjs` PASS with `versions agree: version=1.0.53 skill-version.txt=v1.0.53 frontmatter=1.0.53`; `node scripts/verify-bundles.mjs` VERIFY: PASS (entry hash + load). Runtime bundle unchanged (`b10bb16b…`): this release carries no runtime code change.

## v1.0.52: Council: the packaged executable ships, and no installer ever says ready from source presence alone (W77R)

In plain English: the .skill archive and the 999 distribution now carry the built `runtime/dist/blackceo-council.mjs` (byte-reproducible: sha256 `b10bb16b740c2a20fa66a49f66c75361df35112754c533556b3e89093626186b`, 1,165,675 bytes), and every install/verify path proves the ACTUAL entry point - exists, byte hash matches the manifest's recorded `runtime_entry`, and it loads (`node --check` plus a real no-spend `--help` run) - before anything may report ready. A missing, stale, or broken build fails with the exact rebuild command (`npm ci && npm run build`), never a silent reuse of an old bundle, never "ready" from SKILL.md presence or source match.

- `scripts/build-bundles.mjs` now builds the runtime FIRST (hard visible stop on failure) and ships `runtime/dist` inside the archive and the extracted-distribution manifest; the manifest records `runtime_entry {path, sha256, bytes}` in both manifests. The tree aggregate stays source-only per the recorded hash method (`implementation/skill-77/compatibility/negotiate.mjs` now implements that method, so recorded aggregates reproduce on built trees).
- `scripts/entry-point-gate.mjs` (new, shared): the gate every verifier runs after its integrity checks - missing entry, unrecorded entry, hash mismatch, or unloadable code each fails with the action that fixes it. `scripts/tests/entry-point-gate.test.mjs` covers pass / stale / missing / unrecorded / unloadable (5/5).
- `scripts/install-runtime.mjs`: `verifyRelease` now hash-checks AND load-checks the real entry (new exported `verifyEntryLoad`), threaded through all five call sites - fresh install, idempotent NOOP, pre-activation, rollback, `--verify-release`. Activation happens only after hash+load pass, so a known-broken bundle is never kept or restored as healthy; every failure path preserves the previous release and prints `INSTALL-RUNTIME: DEGRADED install incomplete`.
- `wire.sh`: the usable-release gate additionally requires `dist/blackceo-council.mjs` (the file the shim execs), and a post-build gate verifies that actual entry - receipt sha256 plus `node --check` - exiting `NOT_READY RUNTIME_BUILD_FAILED` with the `.wired` sentinel withheld on missing/mismatched/unloadable entry.
- 999 distribution (`999-setup unit/W77R-A-999`, shipped separately): `scripts/vendor-council-bundle.mjs` requires + hash-verifies the canonical `runtime_entry`, copies `runtime/dist` byte-for-byte and records it in the distribution manifest and vendoring record; `node_modules` is no longer a dirtiness signal. `scripts/realign-council-vendor-record.mjs` treats the built runtime as a recorded build artifact, never as divergence.

- Checks on this branch (no-spend, focused): `node scripts/verify-bundles.mjs` VERIFY: PASS with `entry point verified`; entry-point-gate suite 5/5; `scripts/tests/install-runtime.test.mjs` 15/15; fresh scratch-prefix install PASS through activation; corrupted entry fails verification without activating. Repository markers rolled to 1.0.52. Accepted fixes R1/R2/W73/custom-port untouched by this entry.


## v1.0.51: Council: nine seat emblems and a cover emblem land as assets/seats art, and the branch folds in upstream main (W74-ASSETS)

In plain English: every seat now has its own painted emblem - the council cover gets one too - so the rendered artifact page (W74-B's `render-counsel-artifact.mjs`, which defaults its asset source to `assets/seats/cover.png`) has the art it points at, in-repo.

- New `assets/seats/` with ten PNG files: nine seat emblems (one per elder seat) plus `cover.png`, all generated as painted heraldic medallion emblems (navy and antique gold, ornate filigree border, symbolic objects only - no human faces, no likenesses of real people, no text in any image).
- Branch merges upstream main (the W73 BUILD entry lands as v1.0.45 below this one), the W74-C/B/A/D entries renumber to v1.0.47 through v1.0.50, and this entry is the new top at v1.0.51.
- Repository markers (SKILL.md frontmatter version, skill-version.txt, version file) agree at 1.0.51; manifest and archive regenerated with `scripts/build-bundles.mjs`.

## v1.0.50: Council: one convene flow wires the brief-builder, the deliberation, the close protocol and the artifact - on both doors (W74-D)

In plain English: a council now runs as one flow. The brief the elders read is assembled first from the client's permitted memory files, the council deliberates and reaches its verdict, the sitting closes itself (the soft-close question, or the client's own "that's all"), and the finished counsel page arrives in the reply beside the chamber link. The same flow serves both doors: the client's OpenClaw agent and claude-nine / Claude Code (999) - the client only asks for the council, whichever side they are on.

- One wired flow (`runtime/src/flow/convene-flow.ts`) in the exact order the skill prescribes: brief-builder FIRST (permitted context through the door's adapter), deliberation, verdict, then session-close manages the sitting and finalize calls `renderArtifact(sessionRecord)` and returns the delivery (reply link + chamber).
- The render seam lands (`runtime/src/reports/artifact-renderer.ts`): the entry point the close protocol resolves by name, plus `assembleRenderRecord`, the projection from the stored session and the runtime rows (client name, model, question count, seat takes, verdict) into the renderer's fixed session record. Nothing is invented at the seam; the renderer's own validation still runs.
- Both doors wired and documented: the OpenClaw door uses the OpenClaw adapter (memory.md, agents.md, soul.md, user.md), the claude-nine / Claude Code (999) door its adapter (CLAUDE.md, AGENTS.md, memory/MEMORY.md). Harness markers select the door; the brief shape and the flow are identical either way. SKILL.md, INSTRUCTIONS.md and EXAMPLES.md now say exactly how a client triggers each door and carry the close question and the artifact delivery.
- New assert-style test `runtime/tests/convene-flow.test.ts` (no framework) proving the order on both doors - the deliberation leg receives the assembled brief, finalize really renders through the W74-B renderer, and the delivery carries the artifact link beside the chamber - plus the sitting cases (soft-close at 5m, close phrase finalizes, 10-minute auto-finalize).
- Manifest and archive regenerated with `scripts/build-bundles.mjs`; repository markers not rolled (skill-internal change).

## v1.0.49: Council: a sitting now closes itself - one soft-close question, an explicit close phrase finalizes at once, and ten quiet minutes never leave a session open (W74-A)

In plain English: a council sitting is one session and every sitting gets closed. Five minutes after the client's last interaction the council asks exactly once "Is that all, or are we still working?"; an explicit close phrase ("that's all", "we're done", "finalize", ...) finalizes immediately; no answer within ten minutes of the question finalizes automatically; and nothing hangs open.

- Session-close protocol in the runtime (`runtime/src/protocol/session-close.ts`): a 5-minute idle soft-close sends ONE question per quiet spell, an explicit close phrase finalizes immediately, and 10 minutes of silence after the question auto-finalizes. A client answer is a new interaction that restarts the quiet clock - never an auto-finalize over an answer.
- Finalize marks the session closed in the store, hands the session record to the artifact renderer's `renderArtifact(sessionRecord)` (W74-B contract: returns artifact path + link), and the reply carries the link. Idempotent: a closed sitting renders once and never re-marks.
- Close state derives from the store's own timestamps - the session's last journal event and the durable soft-close/close markers in the projection outbox - never from in-memory timers. A service restart continues the same quiet spell, loses nothing, and never sends a second soft-close question (proven over the real store in the test).
- New assert-style test `runtime/tests/session-close.test.ts` (no framework) proving the four cases: idle fires the soft-close at 5m, an explicit close phrase finalizes immediately, 10 minutes of silence after the question auto-finalizes, and restart-safe derivation.
- Skill instructions: "Closing a session" added to SKILL.md and INSTRUCTIONS.md. "Resolve existing sessions first, never create a duplicate" and one active session per client stay exactly as they were.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers not rolled (skill-internal change).

## v1.0.48: Council: a finished sitting renders as one fixed counsel artifact page (W74-B)

In plain English: after a council sitting, the result now renders as one clean page: the decision and the overall consensus at the top, the nine elders with their seat emblems and their takes below, the action steps numbered, and a footer with the sitting facts. The page is print-ready and can produce a real PDF when the box has headless Chrome or cupsfilter; otherwise the client prints from the browser. The look is identical for every client and every sitting.

- renderArtifact(sessionRecord) is a pure function of the session record (assembled from the council.db cards and verdicts): one fixed deep-green and gold template, no per-client theming, writing council-data/artifacts/<session-id>/index.html plus copied assets referenced by relative paths only, and returning { path, link, pdf }.
- Five sections in fixed order: header (client name, date, the decision, slim cover band), overall consensus in large type, nine elder cards (seat emblem, name, lane, take), numbered action steps from the verdict record, footer (date, model used, question count in the sitting).
- Print-ready CSS always in the template (page-break rules per elder card). PDF is best effort only: headless Chrome or macOS cupsfilter when present, degrading gracefully to print-from-browser, never blocking and never faked.
- Artifacts are per-session folders bounded by the session count; the rotation note lives in the code.
- New runnable check scripts/tests/render-counsel-artifact.test.mjs: renders one synthetic fixture session (clearly labeled synthetic) and asserts the five sections in order, the nine seat images, and no absolute paths in the HTML; nine tests total.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers not rolled (skill-scoped change only).

## v1.0.47: Council: the convene brief is now built by one shared permitted-context builder across both doors, with private detail excluded and a hard size cap (W74-C)

In plain English: before a council starts, the brief the elders read is now assembled by one shared builder that reads only the client's permitted memory files on whichever side the session runs - the OpenClaw door or the claude-nine door - and selects just the facts that bear on THIS decision. Private preferences stay in the private store, unknowns stay marked, pointer documents are followed at most one link deep, and the brief can never run past its word cap.

- One module (`runtime/src/brief/permitted-brief.ts`), two source adapters (OpenClaw: memory.md, agents.md, soul.md, user.md; 999: CLAUDE.md, AGENTS.md, memory/MEMORY.md), identical brief shape regardless of door.
- Permitted context only: the door's root files plus at most one hop of their pointer links; recursion never; a link can never escape the context root or touch a private path.
- Private preferences stay in the private store: private sections and `private:` lines are stripped, `private/` paths and `*.private.md` are never read, and the brief carries only the opaque `private_preference_ref`.
- Unknowns marked explicitly: unstated options or constraints and explicit "not yet known" markers land in `unknowns`, and items dropped by the cap are reported there too.
- Bloat protection: `BRIEF_WORD_CAP` = 2000 words, hard; facts selected decision-relevant first, newest first inside a relevance class.
- New runnable check `runtime/tests/brief-builder.test.ts` over fixture memory files: the decision-relevant fact is in the brief, the irrelevant private detail is out, the size cap holds, and unknowns are marked - proven on both doors.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers not rolled (code fix only).
## v1.0.46: Council: the Chamber link line is the single link source (FIX W76)

In plain English: the client now gets exactly one link - the helper's `Chamber link:` line - and the raw `chamber_url` field is never sent on its own. This restores the fix that batch #2433 dropped when it merged the older #2431 snapshot instead of the later revision.

- SKILL.md: the helper's `Chamber link:` line is the single source of truth for the client's link; the command's `chamber_url` field feeds that line and is never sent to the client on its own.
- Both safety rules kept: never invent, guess, or build a link; never send a 127.0.0.1 link to a client.
- Version markers rolled to v1.0.46 (G3 requires the version marker with a skill content change); manifest and archive regenerated with `scripts/build-bundles.mjs`.

## v1.0.45: Council: the W73 chamber-visual package clears the QC gate and its version markers roll (BUILD W73)

In plain English: the W73 chamber-visual change (the Roast Room visual pops up on desktop and the chamber link rides every reply) is unchanged. This patch rolls the version markers and repackages the archive so the pull request's required G3 check sees the skill content change and the skill-version.txt bump together.

- skill-version.txt and version rolled from v1.0.44 to v1.0.45; SKILL.md frontmatter version rolled to match.
- Package files carry no em dash character (the QC gate that failed on the previous push now passes: doctor, verify-cohort-parity, verify-bundles, qc-council-of-wise-elders.sh all green; chamber-visual.test.sh 17/17).
- Manifest and archive regenerated once with `scripts/bump-version.sh` plus `scripts/build-bundles.mjs`.
## v1.0.44: Council: the Roast Room visual pops up and the chamber link rides every reply (BUILD W73)

In plain English: no matter how the client calls the elders — claude-nine terminal or chat — the chamber visual they see at the link shows up for them too: on a desktop box it opens in the browser on every convene, and the chamber link is always in the reply so phone and chat callers tap straight into the same visual.

- New `scripts/chamber-visual.sh`: prints exactly one `Chamber link: <url>` line — resolved at runtime from env `COUNCIL_PUBLIC_URL`, then `WISE_ELDERS_PUBLIC_ORIGIN`, then `public_origin` in the box's own `service.json`, then the loopback service origin — and opens that URL in the default browser when a desktop session exists. Fire-and-forget: it never blocks the reply, and a headless box (CI, cron, server) gets zero pops with the link still emitted.
- SKILL.md: new "The chamber visual on every call" — the `Chamber link:` line goes into every reply (terminal and chat alike), never rewritten or guessed; a local-only 127.0.0.1 link is never sent to a client.
- New tests `scripts/tests/chamber-visual.test.sh` (17 cases): GUI present invokes `open` exactly once with the right URL, headless invokes nothing and still emits the link, the link is always in the output, URL source order, and a failed pop never breaks a convene.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers not rolled (skill change only).

## v1.0.43: Council: an existing council ingress rule keeps its own port (FIX W68)

In plain English: the provisioner used to force every council rule back to port 8787. Now it never rewrites an existing rule — the box's own port is authoritative — and only creates a missing rule at the default 8787. A box whose Council serves on 8788 (a client webhook owns 8787 there) is left byte-identical from now on.

- An existing council ingress rule (any port) is preserved byte-identical; the run reports it as preserved and names the box's own port.
- Only an absent council rule is created, and it is created on `COUNCIL_SERVICE` (http://127.0.0.1:8787).
- New regression tests: an existing rule at 8788 is never rewritten (zero PUTs, config byte-identical), a missing rule is created at 8787, an existing rule at 8787 stays.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers not rolled (code fix only).

## v1.0.42: Council: an already-wired Council address is adopted instead of conflicting, the client exclude list is honored everywhere, and container-connector instructions only appear with container evidence

In plain English: when the Council address is already wired, the provisioner now adopts it instead of failing on a conflict; the client exclude list is honored everywhere; and container-connector instructions only appear with container evidence.

- The provisioner adopts an already-wired Council address, and the client exclude list is honored everywhere.
- Container-connector instructions only appear with container evidence.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.63).

## v1.0.41: Council: container-host clients with a bridge-origin Command Center can now be provisioned on a dedicated tunnel with an in-container connector

In plain English: when the Command Center lives inside a container reached through a bridge, the Council provisioner now stands up a dedicated tunnel and an in-container connector instead of failing.

- The provisioner detects the container-host shape, creates a dedicated tunnel for it, and wires the in-container connector.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.62).

## v1.0.40: Council: the Council login page now follows the Command Center login page, orphan records are skipped, and a Mac client can use its rescue tunnel for the Council address

In plain English: council: the Council login page now follows the Command Center login page, orphan records are skipped, and a Mac client can use its rescue tunnel for the Council address. The Council login list now matches the Command Center login list and never lets in someone the Command Center excludes; records for tunnels that no longer exist are skipped instead of failing the whole run; and a Mac client's Council address can ride its own rescue tunnel.

- Sync refuses (reports FAILED, writes nothing) when the Command Center allow policies carry exclude or require rules that differ, so a revoked person is never kept.
- The rescue-tunnel ride only picks a tunnel that has the rescue rule for this exact client, and a failed read after an edge-check failure no longer overwrites the rescue tunnel's ingress.
- A live Command Center on a healthy tunnel is never skipped as an orphan.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.61).

## v1.0.39: Council: the new-address check no longer depends on a resolver cache, so a new client's address is not rolled back by a stale DNS miss

In plain English: the new-address check no longer depends on a resolver cache, so a new client's address is not rolled back by a stale DNS miss. After a new client's Council address is created, the check that it opens now asks the zone's own nameservers directly for the address instead of trusting a cached answer, so an earlier "no such name" lookup can no longer make a good setup get rolled back.

- The edge check asks the zone's authoritative nameservers on every try and connects to the answer it gets, then still requires the Cloudflare Access login redirect.
- If the lookup tool or nameservers are unavailable it falls back to the normal lookup; `COUNCIL_EDGE_RESOLVE=system` turns the new behavior off.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.60).

## v1.0.38: Council: login pages always list the operator and every client email found in GoHighLevel, and no Council address is published before its connector is live

In plain English: Council: login pages always list the operator and every client email found in GoHighLevel, and no Council address is published before its connector is live. A client's Council login page now keeps the operator and each client email found in GoHighLevel, and the Council address is only published once its connector is running.

- The provisioner creates the Council address only after a connector shows as active, and says plainly when the connector is still pending or down.
- The login page rule is kept in sync with the operator and GoHighLevel client emails without removing anyone already allowed.
- A GoHighLevel contact is matched to a client only by a safe rule: a first name alone, a full name alone, or a contact with no name never gets added.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.59).

## v1.0.37: Every client's Council address is now provisioned: legacy Command Centers, down tunnels and local tunnels are handled

In plain English: every client's Council address is now provisioned: legacy Command Centers, down tunnels and local tunnels are handled. The operator's access job now covers older Command Centers, tunnels that are down and tunnels managed on the operator's machine, and each client box runs its own Council connector without touching the Command Center tunnel.

- The provisioner finds the Command Center by what the tunnel serves, creates a dedicated Council tunnel when needed, and reports a down tunnel or a waiting connector instead of claiming done.
- The box Council connector runs with its own config and a blank inherited tunnel token, so it can never start the Command Center tunnel by mistake.
- The box check reports a missing or stopped connector plainly.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.58).

## v1.0.36: A brand-new client's Council address now sets itself up with no human step

In plain English: a brand-new client's Council address now sets itself up with no human step. The operator's automatic access job first gives the new client's Command Center its login, then creates the Council address, and tells the operator plainly when it is still waiting for the client's email.

- The access job now runs `ensure-cc-access.sh` before `provision-council-access.sh` and records the result as `cc_access` in its receipt.
- A missing client email or a login that differs from the expected one is reported and retried on the next run; it never fails the run.
- Provisioning skips hosts that are not Command Centers and never reports a down connector as done.
- The installer passes the client's owner email through, and the tunnel request retries instead of failing early.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.57).

## v1.0.35: The client Council link is now fully automatic for every client, new and existing

In plain English: the client Council link is now fully automatic for every client, new and existing. Every client gets a Command Center, so every client gets a link, even before the AI Workforce interview is done. The link is found when the Council is convened, and the operator's automatic access job keeps it working with no manual step.

- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.56).

## v1.0.34: Clients only get a Council link that actually opens

In plain English: clients only get a Council link that actually opens. Before handing one over, setup now checks that the link answers from the public internet and drops it if it does not. If there is no working link, the Council says so plainly and tells the client what to do next instead of sending a dead address.

- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.55).

## v1.0.33: The Council screen is back to the approved look

In plain English: the Council screen goes back to the look that was approved. There is no extra box above the room, Key Points are compact again, and no internal ids show on the page.

- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.54).

## v1.0.32: Councils on claude-nine now finish; a blocked council shows the real reason

In plain English: a council run through claude-nine could stall or lose its settings partway through, and a blocked council said the chair was still working. Now every claude-nine call keeps its safety settings, a stuck call is stopped cleanly and tried once more if it never started, the deadline is decided in one place and written down, and a blocked council names the seats that are missing and why.

- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.51).

## v1.0.31: clients can use the Council on their own box, and Claude Code routes are proven

In plain English: until now the Council worked end to end only on the operator's own machine. After the next fleet roll, every client box builds the Council engine itself, keeps it running, and gives the client a signed-in way to open the Roast Room. Nothing changes about the client's models, keys or settings.

- **Wiring on every box**: `wire.sh` builds the runtime the same way every time, starts the Council service, and restarts it after updates and reboots. Running it twice changes nothing.
- **A private address per client**: `provision-council-access.sh` gives a box its own `<name>-council` address behind the same sign-in and email list as the client's Command Center. A box without a Command Center still gets Council answers from its agent, just no Roast Room link.
- **Claude Code routes**: the Council now convenes through claude-nine and plain Claude Code, as well as a client's own configured provider such as DeepSeek. It uses the route the client already has and never switches it.
- **Repair and clearer reasons**: a stuck session is repaired and a blocked one says why in plain words.
- **Box check**: `verify-council-box.sh` reports whether a box is ready and names the exact missing step if not.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.49).

## v1.0.30: the verdict says why, and Key Points show what the elders actually said

In plain English: two gaps found on the first real live council. The screen said "Verdict: Wait" and showed nine of nine votes for Option B, but never said why the answer was Wait. And the Key Points list held only phase headings. Nothing about how a council runs has changed; the screen now shows more of what the session already recorded, with no new model calls.

- **A short "Why" under the verdict**: what has to happen first (the conditions the elders attached), how strong the evidence is in plain words, how the vote went, and where the elders disagree (the strongest dissent, or the sharpest caution when nobody voted against).
- **Key Points show real content**: each elder's lead argument, the fault lines the chair found, the conditions attached to the resolution, the changes elders asked for and their dissent. Every line names the elder in full. The phase headings stay as small group labels, and long lines show a short version with "Read more".
- **Proof on real data**: the first live session (verdict Wait, Option B, 27 cards) is saved read-only as a test fixture, and new tests replay it.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.47).

## v1.0.29: client polish on the live Council screen

In plain English: five small clean-ups on what a client sees, found while checking the live Council screen. Nothing about how a council runs has changed.

- **Plain wording in the New question window**: under the Convene button it now says "Convening starts the council now on the model you chose." It no longer talks about allowances or approval.
- **Friendly model names**: Google Gemini, Ollama, OpenRouter, Agnes, 9Router and OpenAI now show their own names instead of "the selected model". A model that cannot be used yet says "Not available for the council yet" instead of a raw code.
- **All six steps fit on a phone**: Brief, Openings, Fault lines, Debate, Vote and Verdict wrap onto two rows at phone width, so nothing hides off-screen in a sideways strip.
- **Status page tells the truth**: the service status page (/status) no longer says the Council screen is not packaged. When it is packaged, the page links to it.
- **Operator help cleaned up**: the command list no longer shows the old start/resume grant and authorization commands, and the recovery messages no longer send anyone to approve anything.
- **Changelog wording**: the v1.0.26 note now says that release shipped inside v27.1.45 (it first carried the number v27.1.42 on its branch).
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.46).

## v1.0.28: Roast-Room chamber screen (full reference structure, brand colors, Pixar portraits)

Eight Opus-passed pieces, integrated once on top of v1.0.26 (W29-U001). In plain English: the chamber page is rebuilt as the full Roast-Room screen. A sticky top bar, a decision header with live option bars, a room of nine seated advisors with typing bubbles and a round headline, a key-points rail, and a click-to-open advisor card, all in BlackCEO colors, with 3D Pixar-style portraits.

- **Page shell** (`patch/W29-A-shell`): top bar with the BlackCEO logo, a six-step progress strip (Brief, Openings, Fault lines, Debate, Vote, Verdict), and How it works, Past sessions and New question buttons. New question convenes a real council through the client-chosen model route. The front door now serves every new chamber file and the portrait images.
- **Decision header** (`patch/W29-B-decision`): the question and its options with a bar and count per option that fill in as advisors take positions, and a verdict badge at the end.
- **Room** (`patch/W29-C-room`): nine advisors in a shallow arc behind a table, a typing bubble over each, the active advisor highlighted, round label, timer, headline, "is weighing" line and progress bar. Clicking an advisor opens that advisor's card.
- **Key points** (`patch/W29-D-keypoints`): a running list of milestones on the right (or below on narrow screens).
- **Advisor card** (`patch/W29-E-seatcard`): portrait, role, the question that advisor owns, current position, and the plain "simulated advisor, not the person" note; closes with Escape, the backdrop or the Close button.
- **Advisor data and portraits** (`patch/W29-F-seatdata`): names, roles and weighing lines for all nine advisors plus cut-out Pixar-style portraits.
- **Brand theme** (`patch/W29-G-theme`): one set of BlackCEO color tokens (black, cream, gold) used everywhere; no navy.
- **Live state** (`patch/W29-H-state`): turns the live event stream into what the screen shows, keeps a clearly labelled demo replay, and adds card details to the stream so bars, lines and the advisor card come from real cards.
- **Full names and no model codes** (`W29-fullnames`): each advisor's name pill now shows the full name (Simon Sinek, Russell Brunson, Dennis Kimbro and so on; it wraps to two lines on narrow phones), and the screen shows a friendly model label such as "Sample replay" or "Claude Code" instead of an internal route code. On phones the front row of advisors now sits a little lower so a two-line full name never hides behind the row below.
- **No budget line on the client page**: the New question window no longer shows a "Budget: ..." line under each route (the service stopped sending budgets when the approval step was removed, so it always read "not listed"); the route-budget test now scans the chamber scripts too.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.45).

## v1.0.26: live council (client-chosen model, service driver, Book-to-Persona elders)

Eight Opus-QC-passed patches, integrated once on top of v1.0.25 (W28-U001). In plain English: the client now picks the model for each council run, a convened session is actually deliberated end to end, and the elders speak from the client's own Book-to-Persona material with clearly labelled web research for current facts.

- **Client picks the model per run** (`patch/W28-route-choice`): the model route is resolved per session and passed to the harness as `--model`. With no choice the running harness decides: the claude-nine configured default on claude-nine, Sonnet on Claude Code direct, and the latest DeepSeek Flash on DeepSeek direct (resolved from the provider's model list at run time, today the alias `deepseek-flash`). QC verdict: PASS.
- **Token limits per route**: `config/route-budgets.json` ships the numbers measured so far (DeepSeek Flash); a route without measured numbers uses a conservative built-in default and the route's own window and answer limits, so it still convenes. `measure-route-bytes-per-token.mjs` remains an optional tool that refines the numbers. QC verdict: PASS.
- **Find the client's Book-to-Persona store** (`patch/W28-persona-root-inventory`): resolves the client's own persona store and adds a read-only live inventory (`inventory-live-personas.mjs`) that reports unreadable stores and never prints absolute paths. QC verdict: PASS.
- **Elder knowledge in three layers** (`patch/W28-elder-knowledge`): the live Book-to-Persona persona from the client's own store first; the shipped 2026-10-14 briefs as the per-elder fallback; and web research for current facts, stored apart from the books and shown under its own "From the web today" heading in the briefing and in the report. QC verdict: PASS.
- **A convened session is really deliberated** (`patch/W28-convening-driver`): the service driver takes a session through the rounds, runs the workers, and writes `council_events` for the live SSE stream. Convening is the approval: there is no blocking spend gate, and every run is still audited. QC verdict: PASS.
- **Service wiring** (`patch/W28-service-wiring`): binds the per-session route, the per-route token limits, elder knowledge and the driver into the service. Adds `GET /api/council/routes` and `POST /api/council/convene` behind the same fence as admissions, and removes the service-wide ROUTE_SELECTION_AMBIGUOUS failure (readiness is ready when one route can be composed). It keeps the W27 `GET /api/council/sessions` list route beside the new routes. QC verdict: PASS.
- **CLI and agent instructions** (`patch/W28-cli-convene-and-skill-docs`): `blackceo-council routes` and `blackceo-council convene --brief FILE|--sample` with `--route`, `--model`, `--harness` and `--fresh-facts FILE`, and SKILL.md rewritten so the agent asks which model to use, researches current facts with labelled sources, and tells the client which model is running. QC verdict: PASS.
- **Landing page notices tell the truth** (`patch/W27-landing-notices`): `/status` no longer shows "event stream not bound" and the unbound-route wording when the composition has bound them; the notices follow the real binding. This is the fix the live service already ran uncommitted. QC verdict: PASS.
- **Real-run fix: one paid answer per seat** (`patch/W30-single-executor`): only one live worker may hold a session at a time, so a second claim can no longer cut off a response that was already paid for; a fenced settle is now reported (stderr and a `worker_error` event) and its paid hold stays counted instead of lapsing to free. QC verdict: PASS.
- **Real-run fix: the model is told the card shape** (`patch/W30-response-schema`): every model request on the service path now carries the exact card response schema, so seats stop inventing their own card shape and failing validation. QC verdict: PASS.
- **Real-run fix: the journal shows which knowledge each seat used** (`patch/W30-knowledge-layer`): each seat's briefing records once per session whether it used the client's live Book-to-Persona persona, the shipped brief, or nothing, plus the web fact count. QC verdict: PASS.
- **A new install now convenes immediately; no approval step.** (`unit/W28-U001-live-council`): the first run on a fresh install is accepted on DeepSeek Flash and on any route without measured numbers; nothing is measured or approved first, and the routes list no longer carries an approval state.
- **Real-run acceptance fix round 1: the model is told the last two card rules, and an unfinished round stops the session** (`unit/W28-U001-live-council`): the card instructions now say that evidence reference arrays may hold only evidence manifest IDs (never the brief's fact, assumption, unknown or constraint IDs) and that `lenses_used` belongs to T. D. Jakes alone, so two seats no longer fail Round 1 and block the council. A round that ends with work still queued (the grant refused a repair) or, in full mode, a seat with no card, now stops the session as BLOCKED and resumable instead of planning the next round from a partial record, which had made every Round 3 call refuse as input drift and wasted paid Round 2 calls. The convening repair ceiling now fits all 27 operations (27 repairs, 62 requests). A real DeepSeek Flash council on a private test instance completed: 27 cards, a verdict, 29 model calls, 2 Round 2 repairs.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (first numbered v27.1.42 on its branch; this release shipped to main inside v27.1.45).

## v1.0.25: W27 hardening batch (status cold path, launcher, skill root, live chamber)

Four Opus-QC-passed patches, integrated once (W27-U001):

- **First `/status` is no longer cold** (`patch/W27-status-cold-path`): the front door runs one readiness pass at service start, so the first `GET /status` does not pay lazy-init and cold filesystem cost inside the request under macOS background QoS. Each request still re-observes live state. The focused test moved to `runtime/tests/service-status-cold-path.test.ts` so `npm test` actually collects it. QC verdict: PASS.
- **Upstreamed service launcher** (`patch/W27-launcher-upstream`): `runtime/scripts/service-launch.mjs` starts the front door through `startCouncilService`, so the event, admission and session adapters are bound (a bare front door answers 501 on events). Data dir comes from `COUNCIL_SERVICE_DATA_DIR` or the platform default. INSTALL.md documents the `runtime/node_modules/.bin/tsx` run command from the skill root; guard test `runtime/tests/service-launcher.test.ts`. QC verdict: PASS.
- **Installed binary finds its skill folder** (`patch/W27-skill-root-upstream`): `skillRootForAssets()` in `runtime/src/cli/dispatcher.ts` resolves the skill root from the install record (`skill_dir`), else the nearest ancestor holding SKILL.md, advisors/ and manifest.json; data-dir commands refuse when none is found. `scripts/install-runtime.mjs` now writes `releases/install-record.json` and heals prefixes installed without it. New `runtime/src/cli/skill-root.test.ts` covers both bundle layouts (`test:skill-root` npm script). QC verdict: PASS.
- **Live chamber view over real sessions** (`patch/W27-live-chamber-view`): read-only `GET /api/council/sessions` (501 `SESSION_LIST_NOT_BOUND` when no listing reader is bound), selected-session committed events over the existing SSE route, an honest "No council sessions yet" state, and the fixture kept only as a hidden, labelled sample. The list refreshes in place by `session_id`, keeping keyboard focus and announcing "Loading" only on first load or Refresh. New `chamber-live.js` ships in the `public/chamber` allowlist. QC verdict: PASS.
- Manifest and archive regenerated once with `scripts/build-bundles.mjs`; repository markers rolled once with `scripts/bump-version.sh` (v27.1.41).

## v1.0.24: the runtime test collection states the platform it actually runs on

- `runtime/tests/core.test.ts` asserted the XDG data-directory default unconditionally, so it failed on macOS and Windows where `src/cli/paths.ts` documents and implements a per-platform default. The test now asserts the contract for the running platform: `~/Library/Application Support/BlackCEO/WiseElders` on darwin (and that `XDG_DATA_HOME` does not steer it), `%LOCALAPPDATA%\BlackCEO\WiseElders` on win32, XDG elsewhere.
- `runtime/tests/cli.test.ts` ran a bare `doctor --json` and asserted the not-ready contract, which is false on a machine with configured harness roots. The case now injects `createLocalHost({ ...opts, discoverRoutes: false })`, pinning the not-ready contract instead of per-machine state. Real route composition stays covered by the rp0461 cases in `cli-route-composition.test.ts`.
- `runtime/tests/context-integration.test.ts` and `runtime/tests/export-adapter.test.ts` read the real CWE-011 export package, which is external data that is not in this repository and must never be fabricated. When it is genuinely absent they now SKIP naming the exact missing path (`CWE011_EXPORTS_DIR` can point at a real package) instead of erroring or passing on absent data. No assertion was weakened or deleted: the real-data assertions still run whenever the package is present.
- QC: `npx tsc --noEmit -p tsconfig.json` exit 0; `node scripts/doctor.mjs` PASS; `node scripts/verify-cohort-parity.mjs` PASS; manifest and archive regenerated with `scripts/build-bundles.mjs`.

## v1.0.23: the installable tarball carries the chamber assets (W25-U001 packaging)

- `runtime/package.json` limited npm's `files` allowlist to `["dist"]`, so an install from a built tarball carried no `public/chamber` and the front door answered `GET /chamber/` with 404. The allowlist is now `["dist","public/chamber"]`, the only asset tree `front-door.ts` resolves.
- `runtime/tests/package-contents.test.ts` asserts that allowlist, so dropping `public/chamber` again fails the suite instead of shipping an archive that cannot serve the chamber.
- `runtime/public/chamber/RECEIPT.md` no longer claims `files` is `["dist"]` or that shipping through `npm pack` remains a separate release step; the receipt now states the measured allowlist and the pack/install/probe proof.

## v1.0.22: the real backend is composed (W22-U001) and one composition binds the durable service (W25-U001 Lane E)

### One composition binds the durable service (W25-U001 Lane E)

- The measured gap was between "code exists" and "Start creates a session, workers produce output, SSE streams events": a composition root built the store, journal, outbox and workers, but nothing bound the front door's admission sink, event-stream adapter or session reader, and the CLI wrote canonical session rows into a database the service never read.
- `runtime/src/cli/authorization.ts` now opens the installation's ONE canonical database, `<dataDir>/council.db`, instead of a separate `council-authorization.db`. Evidence before the change: a CLI `create` left `council.db` with 1 local `sessions` row and no `council_*` tables, while `council-authorization.db` held 1 `council_sessions` row and 1 `council_events` row; the service reader over `council.db` answered `NULL` with 0 journal rows. After the change `council.db` holds both the local and canonical rows, the service reader answers `FOUND` with 1 journal row, and no authorization database is created. The two schemas share the file because their table names are disjoint.
- `runtime/src/service/events.ts` is the accepted W21 event/session adapter: `journalEventStreamAdapter` replays committed journal rows and follows new ones, `repositorySessionReader` reads the canonical repositories, and `formatCouncilEventFrame` is the existing Command Center SSE wire format.
- `composeCouncilService()` / `startCouncilService()` now bind, in one call: the durable admission sink over `DurableOperationProducer`, the journal event stream adapter, and the repository session reader over the same store/journal/outbox the workers use. Unknown ids answer `404 SESSION_NOT_FOUND` on both the session and events routes; with nothing bound a bare `CouncilFrontDoor` keeps the historical `200 ui: "not_bundled"`, `501 EVENT_STREAM_ADAPTER_NOT_BOUND` and `503 ADMISSION_SINK_UNBOUND` answers byte-for-byte.
- The admission sink maps `{session_id, operation_id, payload}` onto the canonical `AdmissionCommand`; the payload carries the granted run id, frozen route snapshot hash, input hash and reservation. A missing field is a typed refusal: the service never invents a grant, a hash, a reservation or a session.
- Deliberation host bindings: `resolvePrincipal` (standalone owner) and `loadSeatBriefing` (installed advisor packs) are bound; `resolveTransport` is bound when a real route resolved, using the configured harness or OpenAI-compatible endpoint and resolving the credential only at flight time. `catalog` stays null unless the host supplies an adapted Skill 22 export, and `routeBudget` stays null because route discovery publishes `contextWindowTokens` only and this runtime has no verified token-to-byte conversion — both are named rather than guessed.
- `runtime/tests/service-session-journey.test.ts` 3/3 proves: CLI-created session visible to the reader, unknown id 404 on both routes, an SSE frame that matches its committed `council_events` row, a complete admission persisting one `council_jobs` row plus its outbox intent, an incomplete admission refused with nothing written, restart-equivalent recomposition returning the same state and rows, and the unchanged unbound shape.

### The real backend is composed (W22-U001)

- W20 proved the honest-probe mechanism but left `store`, `route`, `routeCallable` and `worker` unbound on purpose, so the service still reported `usable: no` about a running process. The composition modules were merged and waiting; this entry binds them.
- `runtime/src/service/composition.ts` now opens one canonical SQLite handle at `<dataDir>/council.db`, applies the additive `council-0001` schema (all 18 Section 16.2 tables), records the standalone installation profile, and builds `CouncilRepositories` — which constructs the `EventJournal` and the `ProjectionOutbox` over that same handle.
- The supported route path is reused, not reinvented: the selected route id resolves read-only through `discoverConfiguredRoutes` / `resolveRouteForDispatch`; with no id, exactly one composable route is accepted and two or more is `ROUTE_SELECTION_AMBIGUOUS`. The guarded provider dispatch port is bound by the host launcher; offline readiness checks its presence and makes zero provider calls.
- `composeDeliberationService` composes the durable runner, jobs, budget ledger, grants and admission over the same handle, and one `startCouncilWorkers` supervisor runs over that runner. `stop()` stops the supervisor (awaiting in-flight work) and closes the handle exactly once; the timers are unref'd and no child process is spawned.
- Readiness observations now cite real state: `store` = 18/18 canonical tables present with journal and outbox bound; `route` = the selected route configured and its dispatch port bound; `worker` = supervisor running, poll generation observed and the durable budget ledger readable. `ui`, `discovery`, `executable` and `packs` are unchanged from W20. A bare `CouncilFrontDoor` keeps the byte-identical unbound shape.
- The four deliberation host bindings (material catalog, trusted-principal resolver, transport resolver, verified route budget) stay honestly unbound with their exact file and line recorded in the unit receipt; `DeliberationService.readiness()` therefore reports not-ready and no completed deliberation or live advisor turn is claimed. `GET /api/council/sessions/<id>/events` still answers `EVENT_STREAM_ADAPTER_NOT_BOUND`; the event stream is W21's unit.
- Advisors and book-persona mappings are byte-identical to the base commit; `front-door.ts`, `readiness.ts`, `sessions.ts`, `landing.test.ts` and `service.test.ts` are untouched.

## v1.0.21: a real event-stream adapter injection point, and a falsifiable session route

- The merged service answered `GET /api/council/sessions/<id>/events` with an unconditional `501 EVENT_STREAM_ADAPTER_NOT_BOUND`, and `GET /council/<id>` with `200 ui: "not_bundled"` for ANY id including `does-not-exist-123`, which made an earlier "real session URL" proof unfalsifiable.
- `runtime/src/service/front-door.ts`: `FrontDoorOptions` gains optional `eventsAdapter` and `sessionReader` injection points. With an adapter bound, the events route serves `200 text/event-stream` from committed frames only (replay plus optional follow) in the accepted Command Center SSE wire (`id: <sequence>` / `event: <type>` / `data: <json>`). Unbound, the exact `501 EVENT_STREAM_ADAPTER_NOT_BOUND` response is unchanged.
- With a session reader bound, `GET /council/<id>` answers `404 SESSION_NOT_FOUND` for an id the durable store does not know, and `200` with that session's data for one it does. With no reader injected, the historical `200 ui: "not_bundled"` body is preserved byte-for-byte.
- New `runtime/src/service/events.ts` supplies the injection contracts plus `journalEventStreamAdapter` (canonical `EventJournal.list` under an injected envelope) and `repositorySessionReader` (canonical `CouncilRepositories.getSession`). It opens no database, reads no credential and calls no network; a read failure is retried from the same cursor, never replaced by a synthetic frame.
- Cross-unit dependency recorded, not edited: `composition.ts` lives on `unit/W22-U001-composition-root`. That root must pass `eventsAdapter` and `sessionReader` to `CouncilFrontDoor` before these routes are live in the composed service.
- Base-vs-head loopback probe is byte-identical while unbound: `/` 302 `/chamber/`, `/status` 200, `/chamber/` 200, `/council/s1` 200 with `UI_NOT_BUNDLED`, `/api/council/sessions/s1/events` 501 `EVENT_STREAM_ADAPTER_NOT_BOUND`, `/nope` 404.
- QC: typecheck exit 0; new `front-door-events.test.ts` 6/6; `service.test.ts` + `landing.test.ts` 20/20; full runtime suite 430 tests / 423 pass / 7 fail with the failing names identical to a fresh detached worktree at the base commit.

## v1.0.20: the composition root moves into the repository (W20-U001, F5)

- The only working wiring of the front door lived outside the repository in a hand-written host launcher that called `new CouncilFrontDoor({ identity, host, ports })` and bound no readiness probe. `readiness.ts` honestly reports every unbound layer as `unknown` with `READINESS_PROBE_NOT_BOUND` (and `ui` as `blocked` with `UI_NOT_BUNDLED`), and `usable` is true only when every layer is `ready`, so the status page printed `usable: no` with six unbound layers about a service that was actually running. The real composition modules were merged but never wired into the front door.
- Adds `runtime/src/service/composition.ts`, the canonical composition root inside the repository. `composeCouncilService()` builds the identity, creates the durable data directory, binds the probes and the owning authority's `admissionSink` (when supplied), and returns the door without listening. `startCouncilService()` starts it exactly as the host launcher did, optionally installs SIGTERM/SIGINT shutdown, and returns a stop handle. The module imports no `child_process`, reads no `process.env`, makes no network call at module load and creates nothing until called.
- Binds only what this slice can observe truthfully, and each probe fails honestly instead of asserting ready: `ui` resolves the packaged asset `runtime/public/chamber/index.html` from the module's source or compiled layout; `discovery` makes a loopback-only `GET /api/council/service/identity` against the bound origin and requires a structurally valid, owner-matching document; `executable` observes `process.execPath` on disk plus the resolvable `tsx` CLI (`tsx/package.json` → `dist/cli.mjs`); `packs` resolves all nine advisor pack folders and their ten required files under the installed skill root. `store`, `route`, `routeCallable` and `worker` stay deliberately unbound: they need a real store, composed provider route and supervised worker. With this root a loopback probe reports discovery/executable/packs/ui `ready` and store/route/worker `unknown` with `READINESS_PROBE_NOT_BOUND`; `usable` stays `false` because a truthful unknown is never a ready.
- `runtime/src/service/index.ts` re-exports the root. `front-door.ts`, `readiness.ts`, `sessions.ts`, `service.test.ts` and `landing.test.ts` are byte-identical to the base commit; adding the root required no change to the front-door contract because `FrontDoorOptions.readiness` and `admissionSink` already accepted the composition.
- A deployment that has not adopted the root is unchanged: with no probes bound the readiness output keeps exactly the pre-change shape (six `unknown` layers with `READINESS_PROBE_NOT_BOUND`, `ui` `blocked` with `UI_NOT_BUNDLED`, `usable: false`). Identity and health routes keep identical status codes and bodies, proven against a bare front door on the same identity.
- `runtime/src/service/composition.test.ts` 5/5: the bound probe set, the unbound default shape, byte-identical identity/health routes, admission-sink delivery, and start/stop without signal handlers. Typecheck `npx tsc --noEmit -p tsconfig.json` exits 0. The full runtime suite keeps its control counts (430 tests / 423 pass / 7 known pre-existing failures with the same names as a worktree at the base commit). Events still answer 501 `EVENT_STREAM_ADAPTER_NOT_BOUND`: the event stream adapter and a live session journey are not claimed here.
## v1.0.19: the URL opens the Council chamber, not a status report

- The merged service served `GET /` as the developer status page while the packaged chamber sat unreferenced at `runtime/public/chamber/` — no link on that page reached it, so the URL Trevor opens showed identity hashes, six `READINESS_PROBE_NOT_BOUND` layers and three loopback links that are dead on a phone.
- `runtime/src/service/front-door.ts`: when the packaged chamber entry page resolves (`public/chamber/index.html`), `GET /` answers `302` with the relative `Location: /chamber/` — never an absolute loopback URL. The chamber itself is untouched; `/chamber/` still serves `index.html` with no `UI_NOT_BUNDLED` text.
- The previous diagnostics page moves unchanged to `GET /status`: same identity table, same readiness table, same `UI_NOT_BUNDLED` and `EVENT_STREAM_ADAPTER_NOT_BOUND` notices, same routes list. Nothing is lost; the report is simply no longer the front door.
- Without the packaged assets the root keeps the honest status page, so a build that has not shipped the chamber never breaks: `/` answers 200 diagnostics and `/chamber/` still falls through to the unchanged `SERVICE_ROUTE_NOT_FOUND` 404.
- Every other route is unchanged: `/api/council/service/identity` 200, `/council/<id>` 200 with `ui: "not_bundled"`, `/api/council/sessions/<id>/events` 501 `EVENT_STREAM_ADAPTER_NOT_BOUND`, unknown paths 404. The event stream remains unbound; that is the next unit's job and is not claimed here.
- `runtime/src/service/landing.test.ts` asserts the new contract: the 302 and its relative `Location`, `/chamber/` 200 without the diagnostics banner, `/status` 200 carrying the full diagnostics, the no-assets fallback (asset directory temporarily parked and restored inside the test), the byte-identical existing routes, and the unchanged unknown-path 404.

## v1.0.18: the Council chamber itself — WER-021 full packaging

- The merged service served `GET /` as a status report while the chamber did not exist: `GET /chamber/` returned `404 SERVICE_ROUTE_NOT_FOUND`, so an authenticated phone on the public origin landed on a report page instead of the Council. This entry ships the chamber.
- Adds `runtime/public/chamber/` — 25 self-contained files: `index.html` (nine seats, persistent fictional-sample labelling), `advisors.html` (nine seats, 11 `bibliographic_only` labels), `not-packaged.html`, three stylesheets and 18 advisor portrait SVGs. The three stylesheets are byte-identical to the Command Center council styles (16905 / 7384 / 5963 bytes, 3/3 match) and all 18 portraits byte-identical to the Command Center portraits (18/18 match). Zero `<script>`, zero `fetch(`, zero `url(`, zero `https://` in the directory; the only absolute URLs present are 18 SVG `xmlns="http://www.w3.org/2000/svg"` namespace declarations. No operator home path appears anywhere in them.
- `runtime/src/service/front-door.ts` gains a static-asset route under `/chamber/` (and `/chamber`), keeping the catch-all 404 for everything else. Traversal probes all refused with the unchanged catch-all: `/chamber/../package.json`, `/chamber/%2e%2e/package.json`, `/chamber/portraits/%2e%2e%2fpackage.json`, `/chamber/portraits/../../front-door.ts`.
- Every existing route is proven byte-identical in behaviour by a base-vs-head loopback probe against both worktrees: `GET /` 200 text/html, `/nope` 404 `SERVICE_ROUTE_NOT_FOUND`, `/api/council/service/identity` 200, `/council/s1` 200 with the `UI_NOT_BUNDLED` blocker, `/api/council/sessions/s1/events` 501 `EVENT_STREAM_ADAPTER_NOT_BOUND`.
- Pages that cannot ship without the Command Center database and its tenant gate are named with their exact blocking dependency in `runtime/public/chamber/RECEIPT.md` and are served as `not-packaged.html` rather than faked: `/council` (needs `resolveTenantContext` plus `src/lib/council/store.ts`), `/council/<sessionId>` (needs a persisted session and the durable event journal), the Command Center's own `/council/advisors` route (a static roster copy ships instead), `/council/history`, `/council/new`, `/council/settings`.
- QC: typecheck exit 0; `landing.test.ts` + `service.test.ts` 17/17 exit 0 with both files untouched; full runtime suite 430 tests / 423 pass / 7 fail, with the 7 failure names byte-identical to a fresh detached worktree at the base commit (all ENOENT on a pre-existing fixture), so the control, not the change, explains them.

## v1.0.17: a real landing page at GET / (WER-023 authenticated origin)

- The authenticated public origin returned a JSON 404 at `/` - observed live as `{"code":"SERVICE_ROUTE_NOT_FOUND","detail":"No service route for GET /."}` - because the merged WER-021 slice ships no UI and never had a root route.
- `runtime/src/service/front-door.ts` now serves `GET /` as a self-contained HTML status and session page: service identity and readiness from the data the service already holds, the routes that actually work as links, and an explicit `UI_NOT_BUNDLED` notice naming WER-021 full packaging as the path to the real chamber. The catch-all 404 is unchanged for every other unknown path, and all existing routes keep byte-identical behaviour (identity 200, session 200, events 501).
- The page loads **no external asset**: no `<script>`, no `<link>`, no CDN, no font, no network fetch - it renders offline. Independent QC injected a hostile readiness detail carrying an absolute operator home path and an external `evil.example.com` URL; both were redacted in the served HTML (path to `~`, URL to `[external-url-redacted]`), proving operator paths cannot reach the page.
- New suite `landing.test.ts` 4/4; `service.test.ts` still 13/13; typecheck 0.

## v1.0.16: WER-028 final cohort receipt, and a manifest-drift fix

- Records the WER-028 final integration receipt under `evidence/wer028/`: cohort presence proven by tree/blob comparison rather than ancestry (squash and merge-commit merges make ancestry the wrong test), all four version markers asserted equal, required-check state captured per repository with SKIPPED separated from pass, branch-protection state captured for all three repositories including the 999-setup 404, MALCOM's books/personas/portraits proven byte-identical against the pre-session baseline, Skill 76 proven untouched, cross-repository seam schema hashes compared on both sides, and a deferred list naming every item that remains unproven on this hardware.
- **Fixes a manifest drift this skill introduced on main.** The previous rebuild ran while untracked `evidence/wer028/` scratch files sat in the working tree, so `manifest.json` recorded 16 paths that were never committed: `doctor.mjs` and `verify-cohort-parity.mjs` both FAILED on a clean checkout of main (computed 569 files vs recorded 585). Those 16 paths are now genuinely committed, and every build is re-run only after `git status --porcelain` is empty. The rebuild procedure now carries that guard explicitly.

## v1.0.15: runnable supervisor driver and live crash/restart acceptance (WER-026)

- Adds `scripts/supervisor/runner.mjs`, the missing entry point. The merged supervisor was a pure reducer with no main: `supervisor.mjs` declared `NATIVE_ADAPTER_BINDING = {status: UNKNOWN, bound: false}` and `sweep-executor.mjs` took injected functions, so nothing could actually run - which is exactly why the scheduled-sweep and crash/restart receipts had never existed. The driver wires the existing modules with a durable data directory, an interval loop driving `executePlannedSweep` through an injected execute that only records receipts, a durable restart ledger, singleton/lease refusal for a second instance, atomic graceful drain on SIGTERM, and `--once` for deterministic tests. It imports no `child_process`, no network module and no credential, and reads no `process.env`.
- Fixes a **real defect found by independent QC**: the entry-point guard compared `import.meta.url` to `pathToFileURL(process.argv[1]).href`, which is false whenever the script is reached through a symlink - the process then exited 0 having done nothing, with no tick, no data dir and no output. Because macOS makes `/tmp` a symlink to `/private/tmp`, that was not a rare path. Both sides are now resolved with `realpathSync` (falling back to the lexical path when resolution fails), and a regression test invokes the runner through a symlink and asserts a real sweep happens.
- Records the live host acceptance under `evidence/wer026/host/`, independently reproduced by the reviewer from a fresh clone rather than accepted from the builder's artifacts: two completed sweep ticks; `kill -9` mid-tick (exit 137) followed by a restart that reconciled the pending action **exactly once** with `ledger_generation` 1 to 2 and `fencing_generation` 2 to 3; a second concurrent instance refused with `LEASE_HELD` at exit 3; SIGTERM draining to a valid `STOPPED` state file at exit 0; a temp-root snapshot proving zero writes outside the data directory; and `ps` proving no process left running.

Supervisor suite **113/113** with the pre-existing **99/99** preserved.

**Nothing here claims LaunchAgent registration, launchd firing or reboot persistence** - the launchd step is performed separately by the operator and is not proven by this entry.

## v1.0.14: RP-046-4 card-contract conveyance repair (DEFECT-046-C)

- Closes the D-021 canary Round 1 block where five of nine seats returned parseable JSON whose content still failed the card schema after the one permitted repair. The cause was conveyance, not validation: two format rules (`challenges_answered` entries must be opaque IDs; `conditions[].due_at` must be a UTC ISO 8601 timestamp or null) existed only as zod refinement messages, and the JSON Schema generated from the same definitions **drops refinements**, so in the schema the model actually receives those fields are plain strings — the rules reached the model nowhere. The complete required-field list existed only as the schema's `required` array buried in the input payload, and Round 1 issues no challenge IDs at all, so the model had to guess what `challenges_answered` should hold.
- Adds `runtime/src/cli/card-contract.ts`: the exact contract for *this* call, stated in prose, composed into the request and restated in full in the repair instruction. Required field names are read from the same generated JSON Schema the validator enforces, so the prose list can never drift from the enforced contract. Per-call challenge issuance is stated explicitly, and an advisor call with no issued challenges must return `challenges_answered: []` rather than guess.
- Repair instructions now carry **both** the verbatim validator errors and the original constraints, as Section 15.5 requires; previously only the error strings were forwarded, so every failed seat failed again in the same shape.
- Adds `runtime/tests/rp0464-card-conformance.test.ts` and the accepted-card fixtures under `runtime/tests/fixtures/rp0464/` (`accepted-brene-brown.json`, `accepted-dennis-kimbro.json`, `accepted-michelle-obama.json`, `accepted-russell-brunson.json`).
- Only what the model is *told* changed. The validator, the schemas, the single permitted repair, the ledger and the lease behavior are all unchanged: a non-conforming card still fails validation in exactly the same words as before. `runtime/src/cli/engine.ts` is modified only to compose the contract into the request and the repair.

## v1.0.13: Windows platform observers (WER-027 engineering half)

- Closes the deliberate Windows gap the platform adapter carried: `mounts.ts` previously returned `BLOCKED_PLATFORM` with "no mount table observer" on anything that is not Linux, and `identity.ts` marked Windows `unobservable`.
- Adds `runtime/src/platform/windows.ts`: persistent-versus-ephemeral volume classification using observable `statfs` facts and the drive letter, so a data directory under the Windows Temp root is **refused with a concrete reason naming the path and the rule**; a path resolving *through* a junction is judged by its resolved target, so a temp junction onto a real drive is classified by its destination and a real path reaching temp via a junction is still refused; an uncharacterizable or UNC network volume returns `BLOCKED_PLATFORM` rather than a silent pass; paths containing spaces and non-ASCII characters are handled exactly, with case-insensitive segment boundaries that never prefix-match a sibling (`C:\\Data2` is not inside `C:\\Data`).
- Service identity now records the observable `USERNAME` / `USERDOMAIN` / `COMPUTERNAME` values and keeps the honest `unobservable` marker when none resolve - a name is never invented. Unknown container state returns the explicit `BLOCKED_PLATFORM` path rather than assuming "not a container".
- New suite 14/14; the pre-existing platform suite is unchanged at 16/16 and Linux/macOS behavior is byte-for-byte preserved.

**Nothing here was executed on Windows.** No Windows host and no PowerShell exist on the authoring machine, so every behavior is proven by tests against injected facts, not by running on Windows. Real NTFS geometry, real fixed-versus-removable drive type (no native `GetDriveTypeW` without a shell or native addon), real junction/8.3 resolution, real Windows container detection and an end-to-end `win32` run remain **deferred to a real Windows host** and are not claimed.

## v1.0.12: WER-026 local acceptance receipts (install/update/rollback and 3-round journey)

- Records real acceptance evidence under `evidence/wer026/local/`: the actual installer run into an isolated prefix with staged immutable releases, a repeat install proven byte-identical (prefix diff 0 bytes over 1559 lines), a second build moving the activation pointer while the previous release stayed usable, rollback restoring the prior release, harness invocation from an unrelated working directory returning byte-identical results, no service registered, no launchd loaded and no process left behind, and a model probe reported honestly as `BLOCKED_ENVIRONMENT` (`probe` exits 3 `COUNCIL_FEATURE_NOT_READY` — the dispatcher route is unimplemented and no production code imports `model-probe.ts`).
- Records the create-to-verdict journey under `evidence/wer026/journey/`: three rounds completed with real session ids (`sess-w11u002-round1/2/3`), nine seats x three rounds x nine pack versions in real SQLite state, replay and export delta-0 across all 19 authorization tables, duplicate create refused with `COUNCIL_STATE_CONFLICT`, process restart preserving session ids, cross-round isolation (`COUNCIL_SESSION_NOT_FOUND` across data dirs) and byte-identical round-1 exports across repeats.
- Each receipt was independently re-run by the reviewer in its own scratch prefix rather than accepted from the builder's narrative.

## v1.0.11: platform adapter, remote Access identity, cohort-parity detector

- Adds the OpenClaw VPS/container platform adapter (`runtime/src/platform/`): persistent versus ephemeral mount detection that **refuses** a data directory on a replaceable tree with a concrete reason and an explicit unobserved/`virtiofs` state surfacing as `BLOCKED_PLATFORM` rather than a guess, container-vs-host loopback disambiguation that refuses to treat the current container's `127.0.0.1` as the host, UID/service-identity resolution instead of assuming `localhost`, free-port selection that reuses the WER-021 front door and **never kills** an unrelated listener, and a durable handoff (`wise-elders.platform-handoff/v1`) that restores sessions and reservations across a recreate with zero duplicates. Suite 16/16; the 7 pre-existing runtime failures are unchanged against a detached control worktree at base.
- Adds the WER-023 application-side remote identity adapter (`runtime/src/remote/`): RS256 verification of the Cloudflare Access JWT against an injectable JWKS source with `iss`/`aud`/`exp`/`nbf` enforcement, so **an arbitrary forwarded identity header never establishes identity** — it is read only after a JWT verifies. Exact allowed-origin set membership (never suffix matching), a single-owning-endpoint session URL resolver that can never emit two candidates, customer-disabled operation that keeps local/managed working, reauthentication that resumes the same session with **zero** billable Starts, connection loss that is never reinterpreted as cancellation, and cross-user refusal that leaks neither user nor session existence. Suite 13/13 with zero network calls asserted. Real device acceptance remains deferred to WER-026/027.
- Adds the read-only cohort-parity detector (`scripts/verify-cohort-parity.mjs`): recomputes the manifest tree hash exactly as `build-bundles.mjs` does, asserts all three version markers agree with the newest CHANGELOG entry, and catches the G3 condition (skill content moved without `skill-version.txt`). Exits nonzero naming the offending file and expected value; writes nothing and makes zero provider calls. Suite 9/9, script suite 35/35.

## v1.0.10: standalone Council front-door service

- Adds the standalone persistent service (`runtime/src/service/`): layered readiness with zero provider calls when offline, duplicate-start protection that reuses only a **verified matching** service and refuses an unrelated listener without killing it, true verified session URL return with browser-open failure preserving the URL, and graceful drain on stop.

## v1.0.9: waves 5-6 cohort (route discovery, durable budgets, capability probe, supervisor HYB-03/04)

- Discovers Council routes from the actual OpenClaw host layout (`runtime/src/cli/route-discovery.ts`): non-default config and state roots without any `~/.openclaw` assumption, JSON5 host configuration, named secret **references** that resolve only at flight time with the value asserted absent from errors, logs and receipts, explicit failure for unsupported API families and ambiguous model selection with no silent substitution, and freezing through the WER-006 snapshot contract so downstream transport consumes one shape.
- Adds durable budgets (`runtime/src/budgets/`) and wires them into the CLI host (`runtime/src/cli/local-host.ts`, `budget.ts`, `leases.ts`): the tightest applicable ceiling wins over runtime defaults, per-operation reservations commit before dispatch, lease fencing generation flows from the durable store rather than a process-local counter, unknown outcomes stay reserved while known-rejected ones release, and renewal adds capacity without erasing history. Two concurrent admissions against one bound produce exactly one winner across separate store instances.
- Adds the historically-unready bounded capability probe (`runtime/src/cli/model-probe.ts`): purpose-bound grant, route snapshot verified before any spawn, operation/attempt identity recorded before launch, and three distinct outcomes — attempted, answered, schema-qualified — so a refused, failed, malformed or timed-out probe can never set a callable success state. One token never qualifies a complete Council.
- Extends the engineering supervisor with HYB-03 and HYB-04 (`scripts/supervisor/`): deterministic health collection, staffing comparison with expiring underfill exceptions, an incident/action journal with counters that survive restart, a QC-backlog trigger, launchd plist and validated start/status/stop/restart command arrays as artifacts (nothing registered or loaded), an independent due+30s overdue detector that fires even with a live PID, and restart reconciliation over durable pending actions. Supervisor suite: 99/99 (47 original preserved).

## v1.0.8: wave-3 cohort (subprocess transport, approval front door)

- Adds the platform-safe bounded subprocess transport (`runtime/src/cli/`): a structured executable resolver handling native binaries, Windows `.cmd` shims and supported PowerShell invocation without assuming WSL, bash shebangs or symlinks; per-request model/effort and profile config pinned rather than read from a mutable global; prompt content delivered **only** on stdin and never interpolated into a shell string; bounded output, enforced deadlines, abort propagation and whole child-process-tree cleanup on cancellation. A Windows path containing spaces and non-ASCII characters resolves byte-intact in the simulated-resolver tests.
- Records `operationId` and `attemptId` **before** launching, so a timeout is recorded as potentially-dispatched rather than safe-to-retry. A route snapshot failing `verifyRouteSnapshotHash` is refused before any spawn.
- Adds the approval front door (`runtime/src/authorization/`): fingerprinting over the entire normalised approval command — ceilings, expiry, parent/renewal linkage and route options — so an exact retry returns the original committed receipt while a changed option under the same idempotency key conflicts **before** any write. Preview-to-session association is validated, so submitting one session's preview to another's approval URL performs zero grant, state or event writes even under the same owner. Revoked and expired authority both refuse without mutating. Reuses the existing grant service; Council spending authority stays distinct from development merge permission and from action-plan execution authority.

## 1.0.7 - 2026-10-18

Integrate four supplied Oprah and Les book mappings, partial source qualification and governance discovery. Publish the verified 105-persona index. Preserve the landed 1.0.5 queue/supervisor and 1.0.6 route-snapshot/installed-CLI implementations; regenerate the combined distributable.

## v1.0.6: wave-2 cohort (frozen route snapshot, installed-CLI bridge)

- Freezes the normalized route snapshot contract (`runtime/src/providers/`, schema `wise-elders.route-snapshot/v1`): session owner, route and account reference, host/config selection, API family, requested model or combination alias, permitted members and fallbacks, requested / supported / applied reasoning kept distinct, capability version, policy hash and rate/concurrency limits. Configured identity and transport-reported identity are separate fields, and an unreported provider member stays explicitly `UNKNOWN` rather than being assumed. The snapshot carries a stable hash that WER-007, WER-008 and WER-009 consume instead of inventing their own route shapes.
- Pins the member **set** while excluding per-member transport evidence from the pin body, so recording evidence later can never move the pin on a combination route. `withTransportReportedIdentity` now also recomputes authoritatively rather than re-asserting the stale published stamp.
- Resolves the installed Council CLI through the WER-004 release receipt (`runtime/src/bridges/`), independent of the current working directory or a checkout's `dist` folder, and propagates route-discovery diagnostics and the real route catalog through the bridge wrapper instead of swallowing them. A missing or invalid receipt fails with a concrete recovery action, and a failed browser open preserves the usable URL.
- Replaces a frozen `readdirSync` directory literal in the bridges test with a membership check that still fails on a missing module and on a stray file, so a deliberate addition no longer breaks it.

## v1.0.5: wave-1 repair cohort (supervisor, installer, durable producer)

- Adds the engineering supervisor bootstrap (`scripts/supervisor/`): a deterministic ~60s health observer, a 600s full-sweep planner written as a pure function over injected time, durable leader/fencing-generation state, and the STARTING/HEALTHY/DEGRADED/PAUSED/STOPPING/STOPPED machine with the explicit-stop fence. Policy ships as `wise-elders.hybrid-supervisor-policy/v2` with `binding_status: TEMPLATE_NOT_BOUND`. Native-adapter binding is deliberately left `UNKNOWN` rather than invented.
- Rewrites `scripts/install-runtime.mjs` so the exact-executable Node prerequisite probe (`node:sqlite` in-memory write/read/close plus an isolated persistent reopen) runs before any file is written, installs into a staged immutable external prefix, hashes protected SOURCE only — never `node_modules` or `dist` — and activates atomically while preserving the previous receipt.
- Adds the canonical durable operation producer (`runtime/src/queue/`): admission commits transition, job and event/outbox in one owning-store transaction, a QUEUED row without its job is rejected, `attemptOrdinal` survives restart and `leaseGeneration` is rechecked on every mutable commit. No second scheduler was introduced.

## v1.0.4: Russell retained-source intake

- Registers DotCom Secrets and Expert Secrets via Skill22 and binds ten original paraphrases to retained-source hashes and edition-specific locators.
- Records primary-teaching coverage for both Russell anchors without upgrading other seats, semantic evaluation, full-book certification or installed readiness.
- Preserves private-source exclusions and publishes the approved two-persona incremental index as prebuilt-index-v2.4.3 (101 personas / 1,441 rows), with every prior row unchanged.

## Unreleased: final packaging (CWE-039)

No version change: versions are taken at merge time only. This entry
records the final packaging of the complete package whose runtime and
nine advisor packs landed in their own units after the v1.0.0
scaffold.

- Runtime and packs: the deliberation runtime, the standalone CLI,
  and all nine advisor packs ship in this package. Every pack's
  qualification is bibliographic_only (CWE-042); config/advisors.json
  pack_status now reads built_bibliographic_only for all nine seats.
- Distributable archive: scripts/build-bundles.mjs now generates
  council-of-wise-elders.skill at packaging. The archived Brunson
  pack copy has the private_scope items removed and prose references
  to them scrubbed (CWE-012 acceptance condition 3); the source tree
  retains the private-scope record.
- Install path: scripts/install-runtime.mjs performs the real
  isolated pinned install plus build (INSTALL.md Step 4), and
  INSTALL.md Step 9 states the live-acceptance terms for the built
  package, including the INSTALLED_NOT_LIVE_VERIFIED record when no
  live run is authorized.
- Housekeeping: the Wave 6 roster comment in lib-onboarding-state.sh
  and the structural test banner no longer describe the package as a
  scaffold with an unbuilt runtime.

## v1.0.0: Initial canonical scaffold

- Adds the agentskills.io-conformant SKILL.md with the fixed nine-seat
  roster, the exact Section 7 profile label discipline, and the Section
  20.1 front-door phrases with existing-session control resolution.
- Ships the portable package structure: install guide in the literal
  installer-contract order, instructions, examples, core updates,
  prereqs, configuration defaults, references (protocol, scoring,
  source policy, model routing, report template, install matrix,
  troubleshooting), and QC rubric plus bundled QC scripts.
- Registers the skill with the onboarding installer: glob discovery
  counts the folder, the Wave 6 roster in lib-onboarding-state.sh gains
  an explicit entry, the skill-department-map gains the skill 77 entry,
  and the Council deliberation SOP registers in universal-sops.
- Update-flow safety: no council state is stored inside the skill
  folder, so wholesale folder replacement by the update sync cannot
  destroy sessions, briefs, verdicts, or client knowledge.
- Honest scope: the deliberation runtime (runtime/), the standalone
  CLI, the Skill 22 exporter, and the nine advisor knowledge packs are
  scaffolded and marked not-yet-built. They are owned by their own
  build units and are not simulated here. The front door reports the
  council as not ready until they land.
