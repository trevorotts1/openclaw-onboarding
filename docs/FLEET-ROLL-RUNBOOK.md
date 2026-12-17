# Fleet Roll Runbook (P6-01)

**Status:** REPO-SIDE MACHINERY — HELD. This runbook and its scripts are built,
QC'd, and merged during the earlier phases so the roll is *one command* when the
operator gives the word. **This document does not start a roll. Nothing here
touches a box until the operator says GO** (Section 9, D-1 of the master spec).

**Scope:** the single, batched, reversible, all-phases fleet roll — the FINAL
phase (P6-01). It deploys everything that landed repo-side in the earlier phases
onto boxes that are ALREADY provisioned. It is the sanctioned batch vehicle;
per-fix rolls are not doctrine.

**Fleet-generic by rule.** This repo is a fleet-wide template. This runbook names
ZERO boxes and ZERO people. Which box plays each pre-roll proving role, the wave
membership, and the per-box remediation checklist live in the operator's private
notes, never in this repo. See `scripts/qc-assert-no-client-names.sh` (enforced
on clones where `scripts/install-git-hooks.sh` has been run; the hook is per-clone
local configuration and must be installed once per clone).

---

## Routed hand-off items (scope-boundary decisions landed in this run)

Items below were explicitly ROUTED to this run by another spec's scope-boundary
decision — never silently absorbed, never left unowned. Each row names the
mechanism that already exists in the repo and any deadline context the roll
must respect.

| Item | Mechanism (already built) | Deadline context | Routed by |
|---|---|---|---|
| **push-client-embeddings** — publish the `shared-utils/sop-embed-once/` + `shared-utils/prebuilt-index/` release assets; per-box read-only pull; per-box verify | `shared-utils/sop-embed-once/build-and-publish.sh:1-17` (embed the canonical SOP library ONCE with the operator's key; every client box pulls a versioned asset read-only — the fix for the prior broken state where the only writer of `sop_embeddings` was a per-client backfill burning the CLIENT's own key) | `gemini-embedding-001` hard shutdown 2026-07-14 (code-verified: `scripts/pre-july14-embedding-migration-check.sh`) | Skill 6 blended-persona-kanban v2, decision D21 (X.3) — recommendation: FLEET-ROLL scope, ROUTED not dropped |

**What this run owns:** DISTRIBUTION only — publishing the versioned release
asset(s) and, on each box's payload pass, a per-box read-only pull + verify
(Section 5's payload, Section 7's health gate). **What this run does NOT own:**
the operator-box-only embed-once BUILD step (`build-and-publish.sh` itself) —
that can run any time before the roll and is not part of any box's payload.

---

## 0. What a fleet roll IS (and is NOT)

A fleet roll is an **in-place UPDATE of already-provisioned boxes**. It is **NOT
a fresh install and NOT a re-provision.** Every box already has its own client
state: its memory database, its credential stores, its Command Center board data,
its crontab, its `openclaw.json`. The roll updates *code and content* and runs a
bounded *remediation* pass. **All client state is preserved. If a step would
re-initialise, reset, or overwrite client state, that step is wrong — stop.**

The distinction is load-bearing because the destroyers this runbook bans
(Section 6) all masquerade as ordinary steps while quietly resetting a store.

---

## 1. MODEL POLICY (who does what — no exceptions)

The roll uses exactly two model tiers, and never a third.

- **Opus 4.8 owns all judgment.** Every decision that is not a fixed mechanical
  step is Opus's: pre-roll proof analysis, per-box health verification, per-box
  **credential-integrity** verification, and *every* rollback, retry, skip, park,
  or anything off-script. If a box does something the script did not anticipate,
  an Opus agent decides what happens next. No lower tier may improvise on a box.
- **Sonnet 5 does the mechanical per-box execution** — running the payload steps
  in order — **under Opus verification.** Sonnet executes; Opus judges the result
  of each box before it counts as done.
- **Fable is NEVER used in the roll.** Not in planning, not in execution, not in
  verification. This is a hard constraint, stated so no agent reaches for it.

This section changes no model catalog. It adds, removes, and substitutes nothing.
It only assigns which existing tier owns which part of the roll.

---

## 2. TWO PLATFORM PROOF BOXES (required before any wave)

The Mac path and the VPS/Docker path are **different code paths** (Section 5).
A roll proven only on one platform is unproven on the other. Therefore, before
wave 1, the roll is proven end-to-end on **exactly two proving boxes, one per
platform** — plainly:

1. **One Mac proving box = the operator's OWN Mac.** Zero client risk: it is the
   operator's own machine, so a bad roll harms no client. This is the operator's
   standing "prove it on my own box first, no client box until it passes"
   doctrine.
2. **One VPS proving box = an operator-AUTHORIZED Docker VPS box.** The operator
   owns no VPS of their own, so the VPS path is proven on a box the operator has
   explicitly authorized for this purpose. The authorization and the identity of
   that box live in the operator's private notes, NOT in this repo.

**Both must pass end-to-end BEFORE any wave — and end-to-end INCLUDES A REBOOT.**
"The update applied" and "the container came up" are not the bar. The proof is:
apply the roll → run the full health gate (Section 7) → **reboot the box** (Mac:
restart; VPS: restart the host/container) → run the full health gate AGAIN and
confirm the box still authenticates and the update is still live. An update that
does not survive a reboot is a false completion (N40). Only after **both**
platform proving boxes survive a reboot with a green health gate does wave 1 start.

> Naming note (no coded language): these are "platform proving boxes" — say
> plainly which platform (Mac / VPS) and that the Mac one is the operator's own
> box. Do not refer to them by any obscuring codeword, and never write which
> specific box is which into this repo.

---

## 3. PER-BOX PRE-FLIGHT (run on every box, before its payload)

For **every** box, in this order, before applying any payload:

1. **Run the credential-preflight-guard FIRST**
   (`scripts/fleet-roll/preflight-credential-guard.sh snapshot`). This backs up
   every credential store on the box (all env stores, the live process env, the
   host-side `.env`, the pm2 dump, any secrets files) recording only SET/NOT-SET
   plus a hash — **never a secret value** — to a safe backup path. This snapshot
   is the reference the after-check (Section 6) and any restore compare against.
   If the guard cannot read a store, it fails closed and the box does not proceed.
2. **Confirm durable state is on MOUNTED VOLUMES.** The memory database, the
   credential stores, and the board data must live on a mounted/persistent volume
   — not inside an ephemeral container layer. On a VPS this means the bind-mounts
   / named volumes in the compose file actually map these paths; a box whose
   durable state is inside the image layer is flagged and does not roll until the
   operator resolves it (a re-create would wipe it).
3. **Record the box profile** to the ledger (Section 8): platform (Mac launchd
   vs. VPS Docker), the compose file path (VPS), the host-side `.env` path (VPS),
   the volume mounts carrying durable state, and the process manager (launchd vs.
   pm2). The payload path branches on this profile (Section 5).
4. **Save the before receipt** (row F-02; read-only, prints hashes and booleans,
   never a value):

   ```bash
   scripts/fleet-consolidation-receipt.sh --workspace "$HOME" \
     > "<roll-dir>/receipts/<slug>.before.txt"
   ```

   After the payload and the health gate (Section 7) have both passed, save the
   after receipt to `<slug>.after.txt` and compare:

   ```bash
   scripts/fleet-consolidation-receipt.sh --compare \
     "<roll-dir>/receipts/<slug>.before.txt" \
     "<roll-dir>/receipts/<slug>.after.txt"     # exit 0 = match
   ```

   The departments digest now uses the completion proof's own exclusion lists
   (`DEPT_RUNTIME_DIRS`, `RUNTIME_FILE_NAMES` in
   `23-ai-workforce-blueprint/scripts/workforce_completion.py`), so runtime
   folders and the agents' memory/instruction files cannot report a false
   mismatch on a live box.

   **Wiring note.** `/big-fleet-roll` lives outside this repository
   (`~/.claude/skills/big-fleet-roll` + `~/.claude/tools/bfr-roll.py`), so this
   repo cannot call it. The per-box workflow that the skill runs must add these
   two receipt calls around its payload, after
   `preflight-credential-guard.sh snapshot` and before the payload, and before
   the tool writes its JSON receipt. Until `bfr-roll.py` does that, run the two
   commands above by hand on the box. Never edit a client box to add this.

   **The stop condition (ROW P2).** The receipt above compares a box to itself;
   it does not by itself say the box is consolidated. That verdict is one call:

   ```bash
   scripts/fleet-consolidation-receipt.sh --done <box-root> --slug <name> --roll-id <roll>
   # BOX-DONE <name>: DONE                 exit 0
   # BOX-DONE <name>: NOT DONE (<reasons>) exit 1
   # BOX-DONE <name>: UNREAD (<what>)      exit 2
   ```

   It runs `scripts/box-done.py`, which asks the repository's own converter
   (`core-company-convert.py --status --json`) for the box's word and accepts
   `DONE` only when the box is `consolidated` with marker `core-v1`, phase
   `retired`, a live roster equal to the planner's expected roster, **the
   consolidation proof verdict `CONSOLIDATED`, and updater rc 0** - or when
   its interview never completed. Both inputs are bound to the CURRENT
   roll (`--roll-id <roll>` or `--roll-dir <dir>`): explicit
   `--proof-output` / `--updater-receipt` paths (or
   `FCR_BD_PROOF_OUTPUT` / `FCR_BD_UPDATER_RECEIPT`) for the current roll
   win, else the per-roll box defaults
   (`<box-root>/state-snapshots/consolidation-proof-<roll>.txt` and
   `<box-root>/fleet-refresh/bfr/status-<roll>`). The roll must pass the
   current roll id, save the verify output to the per-roll path, and the
   box job must leave its finished status file for that roll, or `--done`
   is NOT DONE naming the missing/stale proof/updater input - a missing,
   stale, unfinished, preflight-paused, or rc-disagreeing input is never
   DONE (B5 round1). Without a roll id the consolidated path is NOT DONE.
   `work`, `refused`, `retire-pending`, `failed`, proof `NOT CONSOLIDATED`
   or `UNREAD`, updater rc nonzero, a missing `STATUS=` line, a missing
   converter and a not-applicable answer on a box whose interview IS
   complete are all NOT DONE or UNREAD. **A box job that would end
   `updated` or `already-current` ends `needs-fix` instead whenever this
   call is not exit 0.** Today's failure - "the update finished" reported as
   "the box is done" on a 70-agent box - cannot recur while this call is the
   done gate. It writes nothing and prints no setting value.

---

## 4. REVERSIBILITY — per-box snapshot (taken before the payload mutates anything)

Reversibility is proven on the first box before the roll proceeds. Per box, take
a **pre-roll snapshot**:

- `openclaw.json`
- Command Center `.env.local`
- the crontab
- the Command Center git SHA (the pinned version to roll back to)
- (the credential-store snapshot from Section 3.1 is part of this set)

**Revert = restore the snapshot + `git checkout <old-sha>` + atomic re-deploy +
`preflight-credential-guard.sh restore` if a credential store drifted.** The roll
does not start until the snapshot-and-revert path is *proven* on the first
proving box (Section 2) — snapshot, roll, then actually revert and re-roll it.

---

## 5. THE TWO PLATFORM PATHS (spelled out)

The per-box payload branches on the profile recorded in Section 3.

### 5a. MAC path (launchd)

- Update via the fresh-clone updater path (never a stale local copy), piped via
  `bash -s` (never zsh-assumed — the updater is bash, the Mac agent shell is zsh).
- **Write config as the box user, NOT root.** A root-owned config write freezes
  the gateway with `EACCES` on the next start. Run config-writing steps as the
  normal box user (`-u <boxuser>` where a wrapper elevates), never as root.
- Restart via the box's launchd mechanism; confirm the gateway comes back and
  authenticates (Section 7).

### 5b. VPS / DOCKER path

- **Image pull + `docker compose up -d --force-recreate`.** NEVER a bare
  `docker compose restart`. A bare `restart` keeps the OLD image **and** skips
  re-reading `env_file` — so the box looks restarted but runs old code with a
  stale env. Always `up -d --force-recreate` after the pull.
- **The host-side `.env` (e.g. `/docker/<project>/.env`) is read-only to general
  update payloads.** It holds the box's real credentials, so arbitrary rewrites
  remain banned (Section 6). The dedicated Podbean provisioning roll is the one
  narrow exception: it may atomically replace only its five allowlisted Podbean
  and podcast-identity keys, and only after one unique timestamped snapshot of
  the original host file succeeds. Snapshot failure blocks all mutation on that
  box; every non-allowlisted byte must remain unchanged.
- **`pm2 save` after any change** that touches a pm2-managed process. The pm2
  dump re-injects the OLD environment on the next reboot otherwise — so a change
  that looked applied silently reverts on restart (this is exactly why the reboot
  is part of the proof, Section 2).
- **Write config as the `node` user, NOT root** (`-u node`). Root writes freeze
  the gateway with `EACCES`.
- **`chown -R node <workdir>` after any push/clone into the container workdir.**
  A root-owned workdir breaks the node process on the next start.

---

## 6. CREDENTIAL SAFETY (the roll never resets a credential store)

**The roll is CODE-ONLY with respect to credentials.** It never re-initialises,
re-keys, resets, or clears any credential store. It reads them; it does not
author them.

**BANNED — the known destroyers (never invoke these on the roll path):**

- **A bare Google-Workspace `gws` headless call.** In a headless / non-interactive
  context `gws` cannot unlock its keyring and its own failure mode rewrites the
  default credential to `credential_source:"none"` — self-wiping every account's
  OAuth. The roll never invokes `gws`. (Resilience is baked by
  `scripts/harden-gws-credential-resilience.sh`; the roll must not undo it.)
- **The old destructive Skill-23 kill/reset script.** It wiped a box once. It is
  never part of the roll payload.
- **Any script that writes to a `/data`-else-`$HOME` default path** and thereby
  clobbers the live workspace. Scripts that pick a workspace root by a
  `/data`-else-`$HOME` default must be pinned to the box's real workspace before
  they run, or excluded from the roll.

**Before/after credential-integrity check with halt-and-restore on drift:**

- **Before** each box's payload: `preflight-credential-guard.sh snapshot`
  (Section 3.1).
- **After** each box's payload:
  `preflight-credential-guard.sh verify`. If ANY credential store changed,
  disappeared, or flipped SET→NOT-SET relative to the snapshot, the guard exits
  nonzero. On nonzero: **HALT that box, do not mark it done, restore with
  `preflight-credential-guard.sh restore`, and hand the box to an Opus agent**
  for judgment. Credential drift is never "acceptable and continue."

The guard **never prints a secret value** in any mode — it records and compares
only SET/NOT-SET plus a hash.

---

## 7. HEALTH GATE (the bar a box must clear to count as rolled)

"Container up" is NOT the bar. A box passes only if it still **authenticates**
AND the update **survives a reboot.**

**Authentication (all must hold):**

- Gateway process up and answering.
- The GoHighLevel token works (a real authenticated call succeeds, not merely a
  process being alive).
- Google / Telegram credentials work (a real check, per the box's configured
  providers).
- Active language models > 0 (the box is not structurally mute).

**Survives a reboot:** reboot the box, then re-run the authentication checks and
confirm the rolled version is still live and the credential-integrity check
(Section 6) still passes. If any check fails only after reboot, the box has NOT
passed — diagnose, do not mark done.

The per-box post-validation probe writes one JSON verdict per box to the ledger
(Section 8): rolled versions match target, gateway/health reachable, auth checks
green, credential-integrity green, reboot-survival green. A probe that cannot run
is UNKNOWN, never PASS.

---

## 8. WAVES + PERSISTENT PER-BOX LEDGER

- **Staggered waves, ≤20 boxes per wave** (engine ≤16 in practice). Large
  fan-outs stacked past this hit the server rate limit; stagger and use
  `resumeFromRunId` to continue.
- **The roll is resumable.** A persistent per-box ledger at
  `/tmp/fleet-roll-<period>/<box>.json` records each box's state (profile,
  snapshot path, payload result, health verdict, credential-integrity verdict).
  **Commit/flush the ledger after EVERY box, not at wave end** — a session that
  dies mid-wave must resume from the ledger, not restart the wave.
- **Failed boxes auto-retry once, then park with a diagnosis** — never block the
  wave. Parked boxes get individual Opus attention in parallel with the waves.
- **Never run `qc-completeness.sh` standalone** during the roll — it leaks a
  client Telegram alert. MOVE IN SILENCE: no client box receives roll noise.

---

## 9. ROLLBACK (per-box, version-pinned)

Every box carries its own revert story from its Section 4 snapshot:

1. Restore `openclaw.json`, Command Center `.env.local`, and the crontab from the
   snapshot.
2. `git checkout <pinned-old-sha>` for the Command Center + atomic re-deploy
   (VPS: re-create from the old image tag; Mac: restart via launchd).
3. If a credential store drifted, `preflight-credential-guard.sh restore`.
4. Re-run the health gate (Section 7) on the reverted box, including a reboot,
   before the box is considered safely rolled back.

Because every box is independently snapshotted and independently reversible, the
blast radius of any single bad box is that one box, and the revert is mechanical.

---

## 10. PRECONDITIONS (gate — all true before wave 1)

- Every earlier phase is built, QC'd at ≥8.5, and MERGED to its repo; both merge
  trains clean; annotated release tags cut.
- The two platform proving boxes (Section 2) have BOTH passed end-to-end
  including a reboot.
- The snapshot-and-revert path (Section 4) is proven on the first proving box.
- **The operator has said GO** (Section 9, D-1). The roll never self-starts.

## 11. WEEKLY-UPDATE PRE-FLIGHT (before any install step)

`shared-utils/fleet_preflight.py` runs inside the weekly path (`update-skills.sh`, right after the
account standing gate; the roll runner also runs its storage and memory part before taking its
snapshot). Any enforced failure means **no install on that box this run**. The box ends with the
documented status **`paused-preflight`**: `update-skills.sh` prints `FLEET-PREFLIGHT-PAUSED: <reasons>`
and exits **75** (EX_TEMPFAIL; never 0, because nothing was installed; `fleet-refresh.sh` and `weekly-full-update.sh` pass 75 through, the weekly cron command logs it and does not fail, and nobody alerts the client), the roll runner records outcome `SKIPPED` with the
detail `paused-preflight: <reasons>; nothing was changed`, and `<OpenClaw root>/fleet-preflight/status.json`
holds every check's result. Nothing is changed, nothing is left half-done, and the next scheduled run
tries again. A missing helper, missing python3 or any internal error proceeds (fail open).

| Order | Check | Enforced | Rule |
|---|---|---|---|
| a | Account standing (the existing gate) | from `FLEET_PREFLIGHT_ENFORCE_FROM` = 2026-11-05 (UTC); before that, warn and notify only | a `blocked` verdict holds the update, as before |
| b | Provider standing: OpenRouter, Ollama, Agnes AI, kie.ai (the Gemini API key is recorded as informational only and never pauses) | same date as (a) | only an explicit `fail` pauses |
| c | Storage | immediately | free space on the volume holding the OpenClaw root below `STORAGE_MIN_FREE_BYTES` = 4 GiB |
| d | Memory pressure | immediately | heavy pressure skips the install this run; retried on the next scheduled run, at most `MEMORY_MAX_DEFERRALS` = 3 runs in a row, then the run proceeds |

**Storage minimum (4 GiB).** 2 GiB for the snapshot and doctor captures (the 20261029 roll saw 1 to 2 GB
per box, so the worst case is used), plus 1 GiB for the package installs (the OpenClaw npm package, the
private Node runtime, the npm cache; an estimate, not a measurement), plus 1 GiB safety margin. The
skills snapshot keeps its own, separate check in `take_snapshot` (twice the skills tree plus 512 MB).

**Memory pressure.** Heavy when any one holds. Mac: `memory_pressure` system-wide free percentage below
10, or `kern.memorystatus_vm_pressure_level` 4 (critical). Level 2 (warn) does not pause: it sits lit on an
idle Mac Mini (measured on the operator Mac Dec 9 2026: level 2 with 44 to 57 percent free), so pausing on it
switched the update's own safety check off (status row P12). Trevor's only memory rule is red above 90 percent
pressure (free below 10 percent), which the free-percentage check already enforces. Linux and Docker: `/proc/meminfo`
`MemAvailable` below 10 percent of `MemTotal`, or `/proc/pressure/memory` `some avg60` above 25, or `full avg60`
above 5.

**Model-provider OR gate (Ollama, OpenRouter, Agnes AI).** These three are weighed TOGETHER, and the update
proceeds when **at least one of them is in good standing on that box**. It pauses only when every one of them that
the box actually has configured failed. A provider is "configured" when a key resolves for it, or the box's own
`openclaw.json` `models.providers` names it, or a fresh external result exists. A provider the client stopped using
(no key, not in the model config) is `skipped`: never a failure, never a pause. One request per provider, never one
per model:

- OpenRouter: `GET https://openrouter.ai/api/v1/key` with the box's own key. 401/403, or a 200 whose
  `limit_remaining` is 0 or less, is `fail`; a 200 with credit left is `ok`; a network error or timeout is `warn`
  (fail open). The OpenRouter **embeddings** smoke is informational only: a key that answers `/key` but may not
  embed for that organization (a 401 on `POST /api/v1/embeddings`) leaves standing `ok` and records "embeddings not
  available for this key (this box's embedder is <provider>)". It is never a pause reason.
- Ollama: with a cloud key, `GET https://ollama.com/v1/models`. With no cloud key, a local daemon is probed once at
  `/api/tags` only when the box's model config names a loopback base. A key is never judged by `/api/tags`: that
  endpoint is public and answers 200 for any key (measured trap, 2026-09-21).
- Agnes AI: `GET https://apihub.agnes-ai.com/v1/models` with its key.

The gate's verdict is recorded as `model_provider_gate` in `status.json` (`ok` / `warn` / `fail` / `skipped`) beside
the per-provider rows. A single provider's `fail` under a passing gate is recorded and `enforced: false`; the one
pause reason is `model provider standing`, set only when the gate itself is `fail`.

**Gemini and kie.ai.** NOT model providers for the OR gate. Gemini is informational only (Trevor, 2026-12-16): its
result is recorded in `status.json` (`enforced: false`, `informational: true`) and never pauses or queues a client notice. kie.ai has no check in this repo, so it reads its result from the ONE external read point,
`<OpenClaw root>/provider-standing.json` (override: `FLEET_PROVIDER_STANDING_FILE`), shape
`{"<provider>": {"status": "ok" | "fail", "checked_at": "<UTC ISO>", "detail": "..."}}`, ignored when older than
8 days. With no check and no entry it is recorded as `external-check-not-wired`: never blocking, no API is invented.
The same read point is consulted for every provider when no other evidence exists (a stale entry is ignored).

**Notices.** One note per issue per ISO week through the client's own Telegram agent (`openclaw message send`,
to the owner chat in `.workforce-build-state.json`), signed "Steph, BlackCEO Fleet Manager", recorded in
`<OpenClaw root>/fleet-preflight/notices.json` so it is not repeated that week. Silence rules respected: never an
operator chat id, never while `ownerSendsHold` is set, at most 2 pre-flight notes per box per week, and a send that
the gateway did not acknowledge is not recorded (the next run tries again). Convert and Flow is the only product
name used.

**Client skills are never touched.** A numbered folder in the live skills directory that the repo does not ship is
the client's own. No weekly step deletes, moves, wires, verifies or stamps it. They are counted apart as
`skills_client_extra` (in the roll's box result and the updater's output) and do not count against installed versus
expected. Updater-made backup copies (`.bak-roll-*`, `.pre-*`, `.rollback`, `.orig`) and the recovery copies the
updater makes keep their existing handling. The old hand-installed `70-diagnose-explain-fix` removal is now
report-only.

## 12. DOWNTIME AUDIT (20261029 roll; documentation only, no behaviour change)

Which weekly-update steps stop or restart the gateway or the Command Center, or recreate a container, and what
each took in the 20261029 roll (durations read from the roll ledger; "about" marks a figure rounded from ledger
timestamps; each is one measured box, not a fleet average):

| Step | What restarts | Measured in the 20261029 roll |
|---|---|---|
| `update-skills.sh` (skills content, wiring, verification) | nothing restarts | no gateway downtime; the long part is hashing and copying skill folders (budgeted at up to 90 minutes on a Docker box) |
| Command Center pull, build, restart (`atomic-deploy.sh`, pm2 app `blackceo-command-center`) | the Command Center web app only | about 5.75 minutes on one Docker box (11:58 to 12:03:45Z). One Mac needed an extra Command Center restart because its gateway socket had given up reconnecting after the gateway outage |
| OpenClaw package upgrade on a Mac (`oc-atomic-upgrade.sh`, launchd) | the gateway: the LaunchAgent is booted out, the package is replaced, the gateway is started again | gateway out for about 4 minutes on two Macs (09:48:02 to 09:51:55Z and about 10:08:40 to 10:12:30Z); the LaunchAgent unloaded in about 15 s; the `npm install` itself took 11 to 13 s |
| `openclaw doctor --fix` inside that window | the gateway stays down for the duration | about 21 minutes on one Mac with 105 agent databases (the longest measured window) |
| OpenClaw package upgrade in Docker (`docker stop`, `npm install` into the persistent root, doctor, start) | the container is stopped, then started | not timed as one window in the ledger; clients were told to expect 15 to 20 quiet minutes before the final recreate |
| Container recreate (`docker compose up -d --force-recreate`, Hostinger boxes; Contabo uses `docker restart`) | the whole container: gateway, Command Center and everything in it | gateway `/healthz` 200 after about 1.5 minutes (recreate 11:08:40Z, healthz 11:10:18Z) and about 2.6 minutes (11:11:25Z to 11:14:00Z) on two boxes |
| 999-setup refresh, 9Router upgrade | the local 9Router service only | no per-box duration recorded in the ledger (each upgrade row records only the result: guards 20 of 20, health 200) |
| Roll heal step (`restart-gateway`) when a post-update check fails | the gateway (Mac `launchctl kickstart -k`; Hostinger recreate; Contabo `docker restart`) | only on a failed check; not separately timed in the ledger |

Nothing in this batch changes any of the above. Shortening or moving them is a separate decision.

**Version note:** this runbook does not bump the repo version. The version bump
is the merge step's job, per the two-repo version discipline (Section 2.6).
