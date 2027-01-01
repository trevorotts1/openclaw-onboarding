#!/usr/bin/env bash
# oc-atomic-upgrade.sh — v1.11.2
#
# v1.11.2 (2026-12-31 rebind fixes):
#   * --rebind-workspaces also runs the pre-stop doctor rehearsal (with --force on a launchd box) and refuses 78
#     BEFORE the stop when it cannot finish inside the down-time rule; a slow-booting gateway gets the agent-scaled
#     rollback health proof, not the flat 60 s.
#   * the stopped-window workspace-moves read retries a SQLite open error after the gateway stop (up to 15 s).
#   * OC_ATOMIC_FULL_DOCTOR_OUTPUT=1 prints every doctor line (masked) so the migration receipt keeps the full output.
#   * oc-schema-migrate workspace-moves / migrate-departments: saved records that are not the workspace of an agent
#     listed in openclaw.json are reported RETIRED, never blocked or pending.
#
# v1.10.0 (Big Fleet Roll 2026-12-16: three layouts refused or rolled back the pinned upgrader):
#   * CONTAINER BOXES. `--container <name>` (or OC_ATOMIC_CONTAINER) targets exactly one container: it is the only
#     thing stopped, started or exec'd into, and its name need not contain "openclaw" (Contabo: oc-<client>). With no
#     name, more than one candidate REFUSES (exit 78) instead of "the first one" on a shared host. The state root is
#     the folder the container's bind mount provides (the host's own /data/.openclaw is a stub); openclaw and npm run
#     INSIDE the container (a throw-away container of the same image while it is stopped), so the host needs no
#     node/npm and the package stays owned by the gateway's user. One stop, one start: the stopped window can now run
#     every step, so nothing is left for a second restart (a docker VPS on 2026-12-16 had two outages: ROLLBACK FAILED because
#     npm could not run in the window, then a second restart to load the store cap that never ran).
#   * RELEASE-LAUNCHER MACS (LaunchAgent runs <state>/git-install/openclaw-launcher.mjs). Updated the way OpenClaw
#     documents: its own `update --no-restart` prepares the release while the old gateway serves, the store cap is
#     raised in the prepared release, then ONE restart. An install OpenClaw reports as "unmanaged" is retried with the
#     npm prefix it was converted from (NPM_CONFIG_PREFIX, the documented override); it refuses only when no prefix makes
#     OpenClaw own the install.
#   * DOCTOR OVER THE 300 s BUDGET. The FTS5 integrity scan (130 s of the 213 s a 72-database 12 GB box spent before
#     doctor began) now runs read-only BEFORE the stop; the stopped window skips it only when every database was
#     proven clean. Every window phase logs its seconds since the stop. v1.11.0: doctor's own migration steps (the real
#     cost on large boxes) cannot be moved out of the window, so the NEW doctor is REHEARSED on an APFS clone while the old
#     gateway serves; a rehearsal that cannot finish inside the budget refuses BEFORE the stop (no outage). See KNOWN-ISSUES.
#
# THE ONLY SAFE WAY TO MOVE A BOX ONTO A NEW OPENCLAW BUILD.
#
# ═══════════════════════════════════════════════════════════════════════════
# WHY THIS EXISTS: `openclaw doctor --fix` CANNOT DO THIS JOB
# ═══════════════════════════════════════════════════════════════════════════
# Every previous version of this gate called `openclaw doctor --fix` to migrate
# `agents.list` -> `agents.entries`. Measured, on 12 boxes: the config's SHA-256
# was BYTE-IDENTICAL before and after. `openclaw config schema` on 2026.7.1 and
# 2026.7.1-2 reports the `agents` properties as exactly ["defaults","list"] —
# there is no `entries` for it to migrate TO. It also has a measured SIDE
# EFFECT: on one box it silently rewrote `agents.defaults.models` pins. So the
# old gate degraded to a permanent refusal that froze 35 of 38 boxes while
# risking model pins for a migration that never happened.
#
# WHAT DOCTOR *IS* USED FOR HERE (v1.1.0, fleet-roll errors #16 and #18)
# `doctor --fix` still cannot migrate `agents.list` -> `agents.entries` (above), and
# this script never uses it for that. It IS the only migrator of the AGENT/SESSION
# DATABASE: a gateway on OpenClaw >= 2026.10.5 refuses to boot on an agent database
# at schema 24 ("run openclaw doctor --fix to migrate session identities"), so a
# roll that installs the new build and starts it without doctor rolls back every time.
# On a launchd box this script therefore runs the NEW binary's
# `doctor --fix --non-interactive` (stdin /dev/null, bounded) AFTER the install and
# the config rewrite and BEFORE the start, while the gateway is booted out. Doctor
# takes exclusive maintenance and refuses while any other process holds the state
# database, so stale `openclaw` CLI processes holding <root>/state/openclaw.sqlite
# are reaped first (never the launchd job's gateway, a node service, the app, an ancestor,
# or anything started during this run; a gateway left holding the database while the job
# is booted out is an orphan and is stopped separately, see #33 below). Doctor must
# not change the model/provider selection (a doctor that does has the model keys put back
# and fails the run); the OpenClaw app's read-only `openclaw-node-worker` child is the one
# holder tolerated (_benign_app_reader). The known doctor refusals this script repairs are
# the legacy-audit-raw checkpoint (see _repair_audit_checkpoint) and, just before doctor,
# the FTS5 indexes the new Node's SQLite flags (see _repair_fts5).
#
# FOUR MORE ROLL FAILURES THIS SCRIPT NOW PREVENTS (v1.2.0, fleet-roll errors #21 #24 #25 #33)
# #21  launchd KeepAlive respawns a LOADED gateway job while npm is still rewriting the
#      package, so the gateway imports a half-written tree and the stability window never
#      holds. EVERY npm install here (forward and rollback) now runs with the gateway job
#      proven booted out for the whole window, and the job is bootstrapped again only after
#      the package measures complete (_npm_install_held / _package_complete).
# #24  `doctor` loads every enabled plugin's module at startup, BEFORE it fixes anything; one
#      whose import is missing (ERR_MODULE_NOT_FOUND from a plugin-sdk export) makes it spin
#      forever. Doctor now runs under a bound AND a loop detector (the same module-load error
#      printed OC_ATOMIC_DOCTOR_LOOP_LINES times kills it at once, long before the bound). Its
#      own output then names the EXACT plugin; only that plugin's `enabled` is set to false
#      (never the allow list, never its config, never an install/enable call, never a guess),
#      the change is recorded, and doctor runs again, bounded the same way
#      (_quarantine_from_output). The rollback restores the config byte for byte.
# #25  `openclaw config validate` takes the sqlite maintenance lock even when read-only, and
#      against a SERVING gateway that kills it (healthz 000 while the pid lives). With the
#      gateway job loaded the check runs on a private copy of the config in a private state
#      directory, under a known-good and a known-bad control, and an instrument that cannot
#      tell them apart is UNDETERMINED, never "valid" (_config_valid_isolated).
# #33  an orphan gateway (ppid 1, left by an earlier run) that still holds the state
#      database makes the new LaunchAgent exit 78 "Another gateway already owns this state
#      directory", which was read as a bad binary. Before the quiesce proof, before the
#      start and before a rollback restart, a gateway process that holds the state database
#      and is not the launchd job's pid is stopped BY IDENTITY and logged (_reap_orphan_gateways).
#
# TWO MORE (v1.5.0, the operator Mac's 2026.12.1 -> 2026.12.3 roll of 2026-12-06, both exit 78)
# app  The OpenClaw Mac app's `openclaw-node-worker` held the state database READ-WRITE, so the
#      before-doctor holder check refused. The app is now QUIT for the window (before the gateway is
#      booted out) and REOPENED on every exit path, after Sparkle finishes any staged app update, so the
#      Mac app comes back on its own latest build too (_app_stop / _app_restore). The read-only-worker
#      tolerance stays as the fallback for an app that cannot be quit.
# dept The ten-department migration moved department folders to departments/<group>/<name> and left a
#      symlink at each old path. OpenClaw 2026.12.x keeps a workspace's setup records under the path it
#      resolved to when it was set up, so doctor stopped on "Failing check workspace-state (step-threw)"
#      and needs a confirmation --non-interactive cannot give. When workspace-state is the ONLY failing
#      check and the state database proves every finding is a plain folder move (oc-schema-migrate.py
#      workspace-moves), doctor is re-run ONCE with --force, which lets it transfer the records (database
#      rows only). Anything else rolls back with the blocked paths named.
#
# TWO MORE (v1.6.0, same box and day)
# late The 9:41 AM Eastern roll ran doctor for the whole 900s bound, doctor printed "Doctor complete." and
#      was killed seconds later during its own cleanup, and the run rolled back. Doctor takes 12-15 minutes
#      on that box. The default bound is now 3000s, and a doctor killed at the bound AFTER it printed
#      "Doctor complete." (with no failing check) is not a failure: every check after doctor (model/provider
#      names, `config validate`, the moved-workspace re-check, the gateway start and stability proofs) still
#      decides.
# rebind  `--rebind-workspaces`: the same verified moved-workspace rebind on the INSTALLED build, with no
#      install. The ten-department migration (23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py,
#      run by update-skills.sh) calls it after it moves department folders, because on OpenClaw 2026.12.x the
#      moved department agents refuse every message ("This agent's workspace state needs repair") until
#      doctor rebinds their records. It reuses the whole window: lock, app quit, gateway bootout and proof,
#      config backup, `oc-schema-migrate.py workspace-moves` (every finding a plain folder move, before and
#      after the stop), then `openclaw doctor --fix --non-interactive --force` once, then config validate,
#      gateway start, stability, /healthz, and a re-check that 0 workspaces are still repointed.
#
# ONE MORE (v1.7.0, a client's Docker box, same day)
# ctr  `--rebind-workspaces` INSIDE a Docker/VPS container (the roll runs update-skills.sh there) no longer
#      refuses with 79. It stops the gateway the image wrapper spawned (the wrapper never respawns it), asks
#      the HOST relay to pause the host gateway watchdog first (it docker-restarted the container and killed
#      doctor), runs the same checked doctor --fix --force, starts the gateway with the wrapper's own command,
#      environment, working directory and output, and never restarts the container. A gateway that is the
#      container's main process, or an unanswered watchdog question, is a refusal with nothing stopped.
#      See CONTAINER REBIND below.
#
# FOUR MORE (v1.8.0, the 24-minute outage of 2026-12-08: Trevor's orders — measure the down time, install
# before stop, bound the window, never leave the maintenance lock)
# down The gateway's down time (stop -> first /healthz 200) is MEASURED to the second and written to the
#      result file <root>/logs/oc-atomic-upgrade.result.json (field downSeconds, plus downTime=0|1) and
#      printed as a last line `DOWN_SECONDS <n>` so the updater can record it. A run that never stopped the
#      gateway records 0. The clock is OC_ATOMIC_CLOCK_CMD (a test seam; unset = date +%s) so a test can
#      simulate a slow doctor without real wall-clock time.
# inst Stopping is REFUSED unless the target build's package.json under the running gateway's prefix
#      ALREADY shows the target version — install first, stop second (SKILL.md section 7 rule 1). The
#      forward install therefore runs with the gateway LEFT RUNNING, is measured on disk, and only then is
#      the gateway stopped. `OC_ATOMIC_ALLOW_STOP_BEFORE_INSTALL=1` re-permits the old stop-install order
#      deliberately. `--rebind-workspaces` installs nothing, so it does not apply.
# bound The window is BOUNDED BY THE DOWN TIME, not only by the doctor timeout: if the gateway has been down
#      `OC_ATOMIC_DOWN_BUDGET_SECONDS` (default 300, the 5-minute rule) and doctor has NOT yet exited 0,
#      doctor is killed, the config copy is restored, the previous build is started, /healthz 200 is proven,
#      and the run exits 78 (the rollback code). After doctor has exited 0 the existing keep-new-binary path
#      stands: the previous build cannot read migrated state. `OC_ATOMIC_DOCTOR_TIMEOUT` still bounds one
#      doctor attempt; the down budget bounds the whole outage.
# lock The maintenance lock is removed together with the gateway restart on EVERY exit path — success,
#      rollback, keep-new-binary, refusal after the lock, SIGTERM/SIGINT/SIGHUP, and the container path —
#      and its removal is VERIFIED (a lock still on disk is reported loudly, never silently left).
#
# TWO MORE (v1.9.0, canary C11: Docker boxes, Dec 10 2026)
# Cold, a client's Contabo container took about 4.5 minutes to cold-boot, so a 5-minute
#      down budget cannot hold on that box however fast the steps run. Docker upgrades now
#      record coldBootSeconds=270 (env OC_ATOMIC_DOCKER_COLD_BOOT_SECONDS overrides) in the
#      result file and the gateway-down step, and print it in the summary. The budget rule
#      itself is unchanged: a box whose cold boot alone exceeds it is reported over the rule,
#      never silently passed.
# plug On a docker-supervisor upgrade the stopped window now runs `openclaw plugins update`
#      (step 7e, bounded, gateway proven down) before the start, so a core upgrade no longer
#      leaves the official plugins on the previous build ("Plugin version drift",
#      problems #19). The CLI refuses that command while the gateway runs, so it can only ever
#      run here, in the window. A failed or timed-out plugins update rolls back like any other
#      step failure before doctor. OC_ATOMIC_SKIP_PLUGINS_UPDATE=1 opts out deliberately.
#      NOTE the other Docker upgrade path: the roll's host step (agent-pull-run.py
#      host-openclaw) installs the core binary itself and never calls this script, so this
#      step does not cover that path; it needs the same step in that tool (L1 scope).
#
# ═══════════════════════════════════════════════════════════════════════════
# THE FOUR FACTS THAT DICTATE THE ORDER OF OPERATIONS
# ═══════════════════════════════════════════════════════════════════════════
# 1. `additionalProperties: false` is set on `agents` in BOTH schema versions.
#    `entries` is invalid on the old build; `list` is invalid on the new one.
#    THERE IS NO CONFIG THAT IS VALID ON BOTH. So the migration can never be
#    done "early and safely" — it is only ever correct in the same window as
#    the binary change.
#
# 2. The deployed runtime has NO `entries` READER. agent-scope-config-BxAUeF6t.js
#    (identical on 2026.7.1 and 2026.7.1-2) contains only
#        listAgentEntries(cfg) { const list = cfg.agents?.list; ... }
#    A scan of all 4,597 bundle files found ZERO real reads of `agents.entries`
#    against a control of 105 files referencing `agents.list`. Migrating a box
#    BEFORE its binary changes enumerates ZERO agents: a silent, total outage,
#    strictly worse than the loud crash-loop. (The beta bundle
#    agent-scope-config-BxKPUdGc.js DOES read both — but only after install.)
#
# 3. A LIVE PROCESS REWRITES openclaw.json ROUGHLY ONCE PER MINUTE, byte-
#    identically — observed while only `stat`/`sha256sum` were running.
#    Inference, labelled as such: it serializes the gateway's in-memory model,
#    which only knows `agents.list`. A hand-written `entries` is therefore
#    normalized straight back out within about a minute. ANY MIGRATION
#    PERFORMED WHILE THE GATEWAY IS UP WILL BE SILENTLY REVERTED.
#
# 4. launchd's KeepAlive + ThrottleInterval=10 respawns a still-LOADED job every
#    ~11s. `launchctl kickstart -k` restarts the PROCESS but does NOT unload the
#    JOB — it is not a stop. A real stop is `bootout`; a real start is
#    `bootstrap`. And the 5-minute self-heal agent
#    (com.openclaw.service-remediate) re-bootstraps anything that was booted
#    out, so it must be quiesced too — or, when it runs from cron where we
#    cannot boot it out, held off by the maintenance lock this script writes.
#
# THEREFORE the only correct order is, and this script performs exactly it:
#
#     quiesce (and PROVE it)  ->  install the new binary  ->  ASK THE NEW BINARY
#     WHAT SCHEMA IT SPEAKS   ->  rewrite the config to match  ->  verify the
#     rewrite is lossless     ->  start  ->  prove it STAYED up
#
# At no point does a running gateway meet a config it rejects. The config is
# rewritten only while nothing is running, and only after the binary that will
# read it is already on disk and has told us which key it wants.
#
# ═══════════════════════════════════════════════════════════════════════════
# ROLLBACK
# ═══════════════════════════════════════════════════════════════════════════
# Any failure after the quiesce restores BOTH the old binary AND the old config
# and starts the gateway again. A failed upgrade must never leave a dark box.
# "Starts the gateway again" is PROVEN, never assumed: the job is re-loaded if it
# was loaded when this began (even when the quiesce itself is what failed), and
# the rollback only reports success once launchd shows it loaded with a pid AND
# GET /healthz returns 200. The restored binary is re-measured the same way.
# If the rollback itself fails, this exits 70 (EX_SOFTWARE) with a banner naming
# exactly what is left broken and the literal commands to repair it — that case
# is the only one where a human is strictly required.
#
# ONCE `doctor --fix` HAS EXITED 0 THERE IS NO GOING BACK (v1.4.0). From that point the config is
# stamped by the new build and the agent/session SQLite databases are migrated forward; the previous
# build cannot read that pair ("binary older than config"), so reinstalling it and restarting the
# gateway on the migrated state is how a box ends in a crash loop. Every failure after that moment
# therefore goes to _keep_new_binary instead of the rollback above: the NEW binary and the migrated
# config stay; the config backup is kept for takeover; if the gateway already answers /healthz 200 the
# failing proof is logged and the script exits 71 (STUCK: serving the target, needs takeover); if it
# does not, the new gateway gets ONE clean restart, and if it is still dark the script exits 70 with
# "new binary unhealthy after migration; rollback unsafe". The previous build is never reinstalled.
# A failure BEFORE doctor (including doctor itself exiting non-zero) is rolled back exactly as above.
#
# ═══════════════════════════════════════════════════════════════════════════
# WHAT THIS DELIBERATELY REFUSES TO DO
# ═══════════════════════════════════════════════════════════════════════════
# * A DOCKER-HOSTED GATEWAY. The binary lives in the container IMAGE, and this
#   repo does not control the image build or pull. Doing half the procedure
#   (migrating the bind-mounted config while the image stays old) is exactly
#   failure mode 2 — a silent zero-agent box. So a docker supervisor is a
#   REFUSAL with the manual sequence printed, never a partial attempt.
# * MIGRATING WITHOUT A BINARY CHANGE THAT ASKS FOR IT. The schema probe is the
#   authority. If the installed binary still accepts `list`, the config is left
#   exactly as it is.
# * ANYTHING ON AN UNANSWERED PROBE. An unreadable config, an unparseable
#   schema, an unmeasurable version — all refuse. An absence that cannot be
#   proven is not an absence.
#
# ═══════════════════════════════════════════════════════════════════════════
# USAGE
# ═══════════════════════════════════════════════════════════════════════════
#   oc-atomic-upgrade.sh --detect
#       Read-only. Reports this box's schema shape, its MEASURED openclaw
#       version (never a recorded one), and its supervisor.
#       exit 0 = clean/new-shape, 10 = legacy `agents.list`, 3 = undetermined.
#
#   oc-atomic-upgrade.sh --upgrade [--target-version X.Y.Z] [--dry-run]
#       The atomic procedure. --dry-run prints the plan and touches nothing.
#
#   oc-atomic-upgrade.sh --rebind-workspaces [--dry-run]
#       v1.6.0. No install: rebinds OpenClaw's saved workspace records for
#       department folders that were moved with a symlink left at the old path,
#       on the installed build, gateway stopped (launchd boxes only). Read-only
#       first: nothing repointed = exit 0 with nothing stopped; any move that is
#       not a plain folder move = exit 78 with the paths named, nothing stopped.
#       Prints "WORKSPACE_REBIND repointed=N ..." as its last summary line.
#       Same exit codes as --upgrade (78 also for a host supervisor other
#       than launchd). v1.7.0: INSIDE a Docker/VPS container it runs the
#       container rebind instead of refusing 79 (see CONTAINER REBIND):
#       78 = refused (nothing stopped) or rolled back, 70 = gateway left
#       down, 71 = doctor ran and a later proof failed (gateway serving).
#       exit 0 = upgraded (or already correct), 78 = REFUSED / rolled back
#       (box left exactly as found), 70 = ROLLBACK FAILED (needs a human now),
#       or the new binary is unhealthy after the migration and rollback is unsafe,
#       71 = STUCK: doctor --fix migrated the box, a later proof failed, and the NEW
#       build is serving (NOT rolled back; needs takeover),
#       3 = undetermined, 2 = usage,
#       79 = REFUSED (this box is a container).
#
# Environment:
#   OC_ATOMIC_QUIESCE_PROOF_SECONDS  window used to prove the once-a-minute
#                                    writer really stopped (default 75; the
#                                    writer's observed period is ~60s)
#   OC_ATOMIC_STABILITY_SECONDS      how long the gateway must stay up with an
#                                    unchanging pid before we call it started
#                                    (default 25; the crash-loop period is ~11s,
#                                    so this spans at least two respawns)
#   OC_ATOMIC_NPM                    npm binary (default: npm)
#   OPENCLAW_APPROVED_NPM_VERSION    approved openclaw package version (X.Y.Z).
#                                    Falls back to the `approved_npm_version` key
#                                    in the release-pin.json the git pin reads
#                                    (<root>/fleet-refresh/release-pin.json, or
#                                    OPENCLAW_RELEASE_PIN_FILE).
#   OPENCLAW_RELEASE_PIN_MODE        enforce | advisory | off. Unset means the
#                                    fallback rule: approved_npm_version IS set
#                                    => enforce; nothing set => off (today's
#                                    pre-pin behaviour, no refusal). `off`
#                                    reproduces the pre-pin behaviour exactly.
#                                    In enforce, no valid version => exit 78
#                                    (NPM_PIN_UNCONFIGURED / NPM_PIN_INVALID /
#                                    NPM_PIN_MODE_INVALID / NPM_PIN_TARGET_CONFLICT).
#   OC_ATOMIC_BOOTOUT_TIMEOUT        seconds to wait for a booted-out job to
#                                    actually leave launchd (default 60). bootout
#                                    is ASYNCHRONOUS: it returns before the
#                                    job is gone (the process gets SIGTERM and
#                                    up to ExitTimeOut, 20s by default, to exit).
#   OC_ATOMIC_HEALTH_TIMEOUT         seconds a ROLLBACK waits to PROVE the gateway
#                                    is back: job loaded, pid present, and
#                                    GET /healthz == 200 (default 60). The FORWARD start's proof scales with
#                                    the agent count unless this is set (30 s + 4 s per agent, cap 600).
#   OC_ATOMIC_SETTLE_SECONDS         after a ROLLBACK first sees the gateway healthy
#                                    it keeps watching this long and re-checks
#                                    (same pid, still loaded, /healthz 200) before
#                                    claiming success. A bootout that outlived
#                                    OC_ATOMIC_BOOTOUT_TIMEOUT can still remove the
#                                    job later; the default (25) outlasts launchd's
#                                    20s ExitTimeOut. 0 disables (and says so).
#   OC_ATOMIC_DOCTOR_TIMEOUT         seconds `doctor --fix --non-interactive` may run
#                                    before it is killed (default 3000; v1.6.0, was 900:
#                                    it backs up and migrates databases, and takes 12-15
#                                    minutes on the operator Mac mini). Killed BEFORE it
#                                    printed "Doctor complete." = roll back; killed after
#                                    it, with no failing check = the later checks decide
#   OC_ATOMIC_FTS_TIMEOUT            seconds the FTS5 index repair that runs just before doctor may
#                                    take before it is killed and the upgrade rolls back (default 1500)
#   OC_ATOMIC_DOCTOR_LOOP_LINES      how many times doctor may print the SAME module-load error
#                                    (digits ignored) before it is judged to be spinning on it and
#                                    killed early (default 5; 0 = rely on the bound alone)
#   OC_ATOMIC_APP_TIMEOUT            seconds to wait for a running Sparkle installer of the OpenClaw Mac
#                                    app to finish before the app is reopened (default 180; v1.5.0)
#   OC_ATOMIC_WATCHDOG_ACK_SECONDS   v1.7.0, container rebind: seconds to wait for the host relay to answer
#                                    the host-watchdog pause request (default 90)
#   OC_ATOMIC_CONTAINER_HEALTH_TIMEOUT  v1.7.0, container rebind: seconds the relaunched gateway gets to
#                                    answer /healthz 200 (default 300); the container rebind's doctor bound
#                                    defaults to 5400 unless OC_ATOMIC_DOCTOR_TIMEOUT is set
#   OC_ATOMIC_HOST_WATCHDOG          v1.7.0: "operator-paused" = the operator paused every host watchdog
#                                    for this container on the host; the relay is not asked
#   OC_ATOMIC_RESULT_FILE            v1.8.0: where the run's result file is written (default
#                                    <root>/logs/oc-atomic-upgrade.result.json). It holds the MEASURED
#                                    gateway down time (downSeconds) and the same number is printed as
#                                    `DOWN_SECONDS <n>`, which the updater records as a `gateway-down`
#                                    warning.
#   OC_ATOMIC_ALLOW_STOP_BEFORE_INSTALL  v1.8.0: "1" re-permits stopping the gateway before the target
#                                    build is installed (the pre-1.8.0 order) for a `--target-version`
#                                    upgrade. Unset = the gateway is only stopped once the target build is
#                                    proven installed under the running gateway's prefix.
#   OC_ATOMIC_CLOCK_CMD              v1.8.0: a command that prints epoch seconds, used for the down-time
#                                    measurement. A test seam; unset = `date +%s`.
#   OC_ATOMIC_DOWN_BUDGET_SECONDS    v1.8.0: the most seconds the gateway may be down. On reaching it before
#                                    doctor exits 0, doctor is killed and the previous build is restored and
#                                    started (rollback, exit 78). Default 300 (the 5-minute rule). It is NEVER
#                                    scaled by agent count: only the gateway STOP wait scales. A value of
#                                    0 disables the bound and records that it was disabled.
#                                    OC_ATOMIC_DOCTOR_TIMEOUT still OVERRIDES for an operator who chooses a
#                                    longer window: an explicit value above 300 raises this bound to it.
#   OC_ATOMIC_DOCKER_COLD_BOOT_SECONDS  v1.9.0: stated cold-boot estimate for a Docker box,
#                                    recorded in the result file (default 270, about 4.5 min:
#                                    a client's container, Dec 10 2026). Docker only.
#   OC_ATOMIC_PLUGINS_UPDATE_TIMEOUT    v1.9.0: seconds `openclaw plugins update` may run in
#                                    the stopped Docker window before it is killed and the
#                                    run rolls back (default 900). Docker only.
#   OC_ATOMIC_SKIP_PLUGINS_UPDATE       v1.9.0: "1" deliberately skips the stopped-window
#                                    `openclaw plugins update` on a Docker upgrade.
#   Non-numeric values of the numbers above fall back to their defaults.
#
# ═══════════════════════════════════════════════════════════════════════════
# WHICH OPENCLAW? THE ONE THE SUPERVISOR LAUNCHES (CAN015), NEVER THE ONE ON PATH
# ═══════════════════════════════════════════════════════════════════════════
# `openclaw` on PATH can be a different copy (nvm, brew, a stale shim) than the
# tree launchd/systemd runs (`node <prefix>/lib/node_modules/openclaw/dist/index.js`).
# Measuring or installing through PATH once logged "binary already at 2026.10.5 -
# no install needed" and exited 0 while the gateway kept running 2026.10.4.
# oc-supervisor-install.py reads the plist ProgramArguments / systemd ExecStart;
# this script then measures package.json of THAT tree, installs with THAT node's
# npm into THAT prefix (`npm install -g --prefix`), puts that prefix/node first on
# PATH for every `openclaw` call, and only claims success when the package the
# gateway launched is at the target AND the live gateway process was started from
# it and answers /healthz. A disagreeing PATH copy is logged and ignored. A
# supervisor definition that names no openclaw package REFUSES (never guesses).
#
# THE BACKUP DOES NOT OUTLIVE THE INSTALL (v1.3.0; Trevor's order of 2026-10-29: a backup made of
# somebody's OpenClaw is deleted as soon as the install is completed).
# Step 4 writes <root>/openclaw.json.bak-pre-atomic-upgrade-<ts> so a rollback can restore the config.
# Once the upgrade is PROVEN complete (the doctor model/provider check and `config validate` passed,
# the gateway held its stability window, answered /healthz 200 and runs the target build) this run
# deletes that file and logs its path (_drop_config_backup). Every failure before that point returns
# through _rollback, which leaves the file where it is: a rollback that cannot finish needs it.
# Only the copy THIS run wrote is ever removed; copies from earlier runs are not touched here.
#
# ⚠️ INTERPRETER: written for stock /bin/bash 3.2.57, which is what the fleet's
# Macs run. No associative arrays, no `mapfile`, no `${x^^}`, and never a
# heredoc nested inside `$( )` — that last one aborts at PARSE time on 3.2 and
# has already shipped a dead gate to this fleet once.

set -uo pipefail

VERSION="1.10.0"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MIGRATOR="$SCRIPT_DIR/oc-schema-migrate.py"
SUP_HELPER="$SCRIPT_DIR/oc-supervisor-install.py"
ORIG_PATH="$PATH"

MODE=""
TARGET_VERSION=""
DRY_RUN=0
# v1.10.0: the ONE docker container this run may touch (--container <name> / OC_ATOMIC_CONTAINER). A shared host
# runs many clients' containers; without a name the only auto-detected target is a single *openclaw* container.
DOCKER_CTR="${OC_ATOMIC_CONTAINER:-}"; [ -z "$DOCKER_CTR" ] || export OC_ATOMIC_CONTAINER
SUP_LAYOUT=""     # npm | docker | release-launcher (oc-supervisor-install.py `layout`)
SUP_RESOLVE_RC="" # v1.10.0: the helper's exit code (3 = named container absent, 4 = several candidates)
SHIM_DIR=""       # v1.10.0: private dir of openclaw/npm shims that run INSIDE the target container
FTS_PRESCAN_CLEAN=0   # v1.10.0: 1 once every database was proven FTS5-clean while the gateway still served

# A non-integer timeout would make `[ "$i" -ge "$t" ]` error forever; fall back.
_uint() { case "$1" in ''|*[!0-9]*) printf '%s' "$2" ;; *) printf '%s' "$1" ;; esac; }

QUIESCE_PROOF_SECONDS="${OC_ATOMIC_QUIESCE_PROOF_SECONDS:-75}"
STABILITY_SECONDS="${OC_ATOMIC_STABILITY_SECONDS:-25}"
NPM_BIN="${OC_ATOMIC_NPM:-npm}"
BOOTOUT_TIMEOUT="$(_uint "${OC_ATOMIC_BOOTOUT_TIMEOUT:-}" 60)"
BOOTOUT_EXPLICIT=""; [ -z "${OC_ATOMIC_BOOTOUT_TIMEOUT:-}" ] || BOOTOUT_EXPLICIT=1
HEALTH_TIMEOUT="$(_uint "${OC_ATOMIC_HEALTH_TIMEOUT:-}" 60)"
HEALTH_EXPLICIT=""; [ -z "${OC_ATOMIC_HEALTH_TIMEOUT:-}" ] || HEALTH_EXPLICIT=1
SETTLE_SECONDS="$(_uint "${OC_ATOMIC_SETTLE_SECONDS:-}" 25)"
DOCTOR_TIMEOUT="$(_uint "${OC_ATOMIC_DOCTOR_TIMEOUT:-}" 3000)"
DOCTOR_LOOP_LINES="$(_uint "${OC_ATOMIC_DOCTOR_LOOP_LINES:-}" 5)"
FTS_TIMEOUT="$(_uint "${OC_ATOMIC_FTS_TIMEOUT:-}" 1500)"
APP_TIMEOUT="$(_uint "${OC_ATOMIC_APP_TIMEOUT:-}" 180)"
RUN_START_EPOCH="$(date +%s)"   # a state-database holder started before this is stale (_reap_state_holders)

GATEWAY_LABEL="ai.openclaw.gateway"
SELFHEAL_LABEL="com.openclaw.service-remediate"
APP_BUNDLE_ID="ai.openclaw.mac"   # the OpenClaw Mac app (v1.5.0: quit for the window, reopened after)

# ─── Rollback state. Every one of these is set BEFORE the thing it undoes. ───
STATE_QUIESCED=0
STATE_BINARY_CHANGED=0
STATE_CONFIG_CHANGED=0
STATE_SELFHEAL_BOOTED_OUT=0
STATE_APP_STOPPED=0         # 1 once this run quit the OpenClaw Mac app; every exit path reopens it (_app_restore)
APP_BUNDLE=""               # the .app bundle this run quit (its Info.plist gives the version)
APP_VERSION_BEFORE=""
APP_REPORT=""               # one line for the closing summary
WORKSPACE_REPORT=""         # one line for the closing summary
GATEWAY_LOADED_AT_START=0   # the job/container the rollback must put back
OLD_VERSION=""
CONFIG_BACKUP=""
CONFIG_BACKUP_GONE=""   # the path _drop_config_backup deleted (for the closing summary)
OC_CONFIG=""
OC_ROOT_DIR=""
LOCK_FILE=""
# 1 only after THIS run wrote the maintenance lock; a refused second updater never owns it.
LOCK_OWNED=0
SUPERVISOR=""
UIDN=""
SUP_PKG_ROOT=""   # the openclaw package the supervisor launches ("" = none found: PATH is all there is)
SUP_PREFIX=""
SUP_ENTRY=""
SUP_SOURCE=""     # launchd | systemd ("" = no supervisor definition)
SUP_UNIT=""       # definition handle: the plist/unit path, or container:<name> for docker
DOCTOR_WHY=""     # why _migrate_state_with_doctor failed (the rollback reason)
DOCTOR_LATE=0     # v1.6.0: 1 when doctor was killed at its bound AFTER printing "Doctor complete." (not a failure by itself)
DOCTOR_RAN=0      # 1 once `doctor --fix` exited 0: config and databases are migrated, the old build never goes back (_keep_new_binary)
PLUGIN_QUARANTINED=""   # plugin ids whose entry this run set enabled=false (#24); the rollback undoes them with the config
PLUGIN_RECORD=""        # <root>/oc-atomic-plugin-quarantine.jsonl, the durable record of that

# ─── v1.8.0 down-time measurement and lock discipline. Set BEFORE the thing they describe. ───
REHEARSAL_DIR=""         # the private doctor-rehearsal clone while it exists (removed by every exit path)
REHEARSAL_PID=""         # the rehearsal command running now, stopped before the clone is removed
DOWN_STARTED=""         # epoch seconds when the gateway was STOPPED ("" = this run never stopped it)
DOWN_SECONDS=""         # measured stop -> first /healthz 200, in seconds; written by _down_record
MODE_WORD="detect"      # detect | upgrade | rebind | rebind-container, for the result file
CLOCK_CMD="${OC_ATOMIC_CLOCK_CMD:-date +%s}"   # a test seam; unset (or empty) = wall clock
ALLOW_STOP_BEFORE_INSTALL="${OC_ATOMIC_ALLOW_STOP_BEFORE_INSTALL:-0}"
# The 5-minute rule in seconds. OC_ATOMIC_DOWN_BUDGET_SECONDS sets it outright (0 = off).
# OC_ATOMIC_DOCTOR_TIMEOUT still overrides FOR AN OPERATOR WHO CHOOSES A LONGER WINDOW: an explicit
# value above 300 raises the window to it (that is the documented escape hatch, unchanged in meaning);
# a value at or below 300 leaves the rule in force. A shorter doctor bound never shrinks the window.
DOWN_BUDGET=300
DOWN_BUDGET_SOURCE="rule"
if [ -n "${OC_ATOMIC_DOWN_BUDGET_SECONDS:-}" ]; then
  DOWN_BUDGET="$(_uint "$OC_ATOMIC_DOWN_BUDGET_SECONDS" 300)"
  DOWN_BUDGET_SOURCE="OC_ATOMIC_DOWN_BUDGET_SECONDS"
elif [ -n "${OC_ATOMIC_DOCTOR_TIMEOUT:-}" ]; then
  _down_dt="$(_uint "$OC_ATOMIC_DOCTOR_TIMEOUT" 3000)"
  if [ "$_down_dt" -gt "$DOWN_BUDGET" ]; then
    DOWN_BUDGET="$_down_dt"
    DOWN_BUDGET_SOURCE="OC_ATOMIC_DOCTOR_TIMEOUT"
  fi
  unset _down_dt
fi
DOCTOR_BOUNDED_BY_DOWN=0   # 1 once the down budget (not the doctor timeout) killed doctor
NEW_GATEWAY_RAN=0         # 1 once a DIFFERENT gateway pid replaced the old one during the install-first step: the respawned NEW build may already have migrated agent databases, so the old build can never go back (_keep_new_binary). The 300 s rule still applies: it kills doctor and the new build is kept
DOCKER_COLD_BOOT_SECONDS="$(_uint "${OC_ATOMIC_DOCKER_COLD_BOOT_SECONDS:-}" 270)"  # v1.9.0 stated Docker cold boot (a client: ~4.5 min)
PLUGINS_UPDATE_TIMEOUT="$(_uint "${OC_ATOMIC_PLUGINS_UPDATE_TIMEOUT:-}" 900)"      # v1.9.0 stopped-window plugins update bound
SKIP_PLUGINS_UPDATE="${OC_ATOMIC_SKIP_PLUGINS_UPDATE:-0}"                          # v1.9.0: "1" deliberately skips step 7e
PLUGINS_UPDATE_RC=""   # v1.9.0: rc of the step 7e plugins update ("" = not run on this path)
PLUGINS_UPDATE_WHY=""  # v1.9.0: why step 7e failed (the rollback reason)
STORE_COUNT=""         # Z21: protected stores counted by the precondition
STORE_NEEDED=""        # Z21: peak need = 2*stores+32

_say()  { printf '[oc-atomic-upgrade] %s\n' "$*"; }
_ok()   { printf '[oc-atomic-upgrade] OK    %s\n' "$*"; }
_warn() { printf '[oc-atomic-upgrade] WARN  %s\n' "$*" >&2; }
_err()  { printf '[oc-atomic-upgrade] ERROR %s\n' "$*" >&2; }

# ── v1.8.0 THE DOWN-TIME CLOCK. One process spawn per call; a test overrides OC_ATOMIC_CLOCK_CMD with a
# ── file it can move forward, so a "doctor that slept 900s" costs a test no wall-clock time.
_now() { $CLOCK_CMD 2>/dev/null || date +%s; }

# ── APPROVED NPM VERSION PIN ─────────────────────────────────────────────────
# The git-ref pin (update-skills.sh) governs repo CONTENT; it cannot govern the
# `openclaw` npm package this procedure installs at :392/:394. Without a pin the
# target is `npm view openclaw version` — whatever npm publishes that minute.
# ONE pin surface: the SAME release-pin.json the git pin reads. This block adds
# the key `approved_npm_version`; it does not create a competing file.
#   version : OPENCLAW_APPROVED_NPM_VERSION, then approved_npm_version
#   mode    : OPENCLAW_RELEASE_PIN_MODE, then the file's mode, then a fallback
#             rule: an approved_npm_version that IS configured => enforce;
#             nothing configured => off (today's behaviour, no refusal).
#   file    : OPENCLAW_RELEASE_PIN_FILE, then <root>/fleet-refresh/release-pin.json
# Modes, same discipline as the git pin:
#   enforce  -> no valid version => REFUSE (exit 78) with a named reason code
#   advisory -> no valid version => follow npm-latest with a loud warning
#   off      -> today's behaviour exactly: the pin is ignored entirely
# A pin must be a released semver (X.Y.Z, optional -prerelease/+build). Ranges,
# tags (latest), URLs and branch-like values are refused: a range is still a
# moving target and is not an approved release.
NPM_PIN_VERSION=""
OC_NPM_PIN_REASON=""
_npm_pin_root() {
  if [ -n "${OPENCLAW_ROOT:-}" ]; then printf '%s' "$OPENCLAW_ROOT"
  elif [ -d /data/.openclaw ]; then printf '%s' /data/.openclaw
  else printf '%s/.openclaw' "$HOME"; fi
}
_npm_pin_file() {
  printf '%s' "${OPENCLAW_RELEASE_PIN_FILE:-$(_npm_pin_root)/fleet-refresh/release-pin.json}"
}
_npm_pin_read() {
  local f; f="$(_npm_pin_file)"
  [ -f "$f" ] || return 1
  command -v python3 >/dev/null 2>&1 || return 1
  python3 -I -c 'import json,sys
try:
    d=json.load(open(sys.argv[1]))
except Exception:
    sys.exit(1)
v=d.get(sys.argv[2])
if v is None:
    sys.exit(1)
print(v)' "$f" "$1" 2>/dev/null
}
_npm_pin_mode() {
  local m="${OPENCLAW_RELEASE_PIN_MODE:-}"
  [ -n "$m" ] || m="$(_npm_pin_read mode 2>/dev/null || true)"
  if [ -z "$m" ]; then
    # No mode configured anywhere. Preserve today's behaviour unless an
    # approved npm version IS configured: unconfigured => off (no pin, no
    # refusal, npm-latest exactly as before); configured => enforce the pin
    # that was deliberately set. An explicit mode still wins verbatim.
    if [ -n "$(_npm_pin_configured)" ]; then m="enforce"; else m="off"; fi
  fi
  printf '%s' "$m"
}
_npm_pin_configured() {
  local v="${OPENCLAW_APPROVED_NPM_VERSION:-}"
  [ -n "$v" ] || v="$(_npm_pin_read approved_npm_version 2>/dev/null || true)"
  printf '%s' "$v"
}
_npm_pin_valid() {
  [ -n "${1:-}" ] || return 1
  command -v python3 >/dev/null 2>&1 || return 1
  python3 -I -c 'import re,sys
sys.exit(0 if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.]+)?", sys.argv[1]) else 1)' "$1" 2>/dev/null
}
# Sets NPM_PIN_VERSION ("" = no pin applies). rc 78 = refuse.
_npm_pin_require() {
  local m r
  m="$(_npm_pin_mode)"; r="$(_npm_pin_configured)"
  NPM_PIN_VERSION=""; OC_NPM_PIN_REASON=""
  case "$m" in
    enforce|advisory|off) ;;
    *) OC_NPM_PIN_REASON="NPM_PIN_MODE_INVALID"; return 78 ;;
  esac
  [ "$m" = "off" ] && return 0
  if [ -z "$r" ]; then
    OC_NPM_PIN_REASON="NPM_PIN_UNCONFIGURED"
    [ "$m" = "enforce" ] && return 78
    printf '[npm-pin] %s (advisory: target will be whatever npm says right now)\n' "$OC_NPM_PIN_REASON" >&2
    return 0
  fi
  if ! _npm_pin_valid "$r"; then
    OC_NPM_PIN_REASON="NPM_PIN_INVALID"
    [ "$m" = "enforce" ] && return 78
    printf '[npm-pin] %s: %s (advisory: target will be whatever npm says right now)\n' "$OC_NPM_PIN_REASON" "$r" >&2
    return 0
  fi
  NPM_PIN_VERSION="$r"
  return 0
}
# Applies the pin to TARGET_VERSION. rc 78 = refuse (missing pin or conflict).
_npm_pin_apply() {
  local m
  _npm_pin_require || return 78
  [ -n "$NPM_PIN_VERSION" ] || return 0
  m="$(_npm_pin_mode)"
  if [ -n "${TARGET_VERSION:-}" ] && [ "$TARGET_VERSION" != "$NPM_PIN_VERSION" ]; then
    if [ "$m" = "enforce" ]; then
      OC_NPM_PIN_REASON="NPM_PIN_TARGET_CONFLICT"
      return 78
    fi
    _warn "[npm-pin] --target-version $TARGET_VERSION disagrees with the approved pin $NPM_PIN_VERSION; the approved pin wins"
  fi
  TARGET_VERSION="$NPM_PIN_VERSION"
  return 0
}

# ── Resolve the box's OpenClaw root the same way every other script here does ─
#
# ⚠️ UIDN IS SET HERE, IN THE PARENT SHELL, ON PURPOSE. It used to be assigned
# inside _detect_supervisor(), which is invoked as `SUPERVISOR="$(...)"` -- a
# COMMAND SUBSTITUTION, i.e. a subshell. The assignment was therefore discarded
# the moment that subshell exited, leaving UIDN empty and every launchd domain
# target malformed as `gui//ai.openclaw.gateway`.
#
# That is not a cosmetic bug. `launchctl bootout gui//<label>` FAILS, so the
# gateway is never actually stopped; `launchctl print gui//<label>` also fails,
# so _gateway_pid() returns empty and the quiesce proof reads "no pid running"
# and PASSES. The procedure would then migrate the config underneath a LIVE
# gateway -- which is precisely fact 3, the once-a-minute writer that silently
# reverts the migration, and exactly the outcome this script exists to prevent.
#
# It survived the first round of tests because the launchctl stub resolved its
# label with `basename`, and basename normalises the double slash. A stub that
# is more forgiving than the real tool hides the defect it was written to catch;
# tests/unit/oc-atomic-upgrade.test.sh now asserts the domain target matches
# gui/<digits>/<label> on every call.
_resolve_root() {
  OC_ROOT_DIR="$HOME/.openclaw"
  [ -d "/data/.openclaw" ] && OC_ROOT_DIR="/data/.openclaw"
  OC_CONFIG="$OC_ROOT_DIR/openclaw.json"
  LOCK_FILE="$OC_ROOT_DIR/.openclaw-maintenance-lock"
  UIDN="$(id -u 2>/dev/null || echo 0)"
}

# ── Are we INSIDE a container? The docker branch of _detect_supervisor only
# ── proves a container literally named `openclaw` exists on a LOCAL daemon.
# ── Inside a container there is no docker binary and no socket, so that check
# ── reads "none" and the procedure would proceed where it must never run.
# ── These markers are authoritative and are checked FIRST. /proc does not
# ── exist on macOS, where the reads simply fail.
# agent-pull-fix: R9
# v1.7.0: OC_ATOMIC_CONTAINER_ROOT / OC_ATOMIC_PROC_ROOT are test seams (unset = / and /proc, unchanged).
_running_in_container() {
  local r="${OC_ATOMIC_CONTAINER_ROOT:-}" p="${OC_ATOMIC_PROC_ROOT:-/proc}"
  [ -f "$r/.dockerenv" ] && return 0
  [ -f "$r/.containerenv" ] && return 0
  [ -f "$r/run/.containerenv" ] && return 0
  if [ -r "$p/1/cgroup" ] \
     && grep -Eq 'docker|kubepods|containerd|libpod' "$p/1/cgroup" 2>/dev/null; then
    return 0
  fi
  return 1
}

# ── MEASURED version. Never a recorded one: the fleet record for the box that
# ── went dark was two minor versions stale, and every conclusion drawn from it
# ── was wrong.
_path_version() {
  PATH="$ORIG_PATH" command -v openclaw >/dev/null 2>&1 || { printf ''; return 0; }
  PATH="$ORIG_PATH" openclaw --version 2>/dev/null | head -1 \
    | grep -oE '[0-9]+\.[0-9]+\.[0-9]+([-.][A-Za-z0-9.]+)?' | head -1
}
# CAN015: the version is the one the supervisor's package.json says, not whatever
# `openclaw` PATH happens to resolve to.
_measured_version() {
  if [ -n "$SUP_PKG_ROOT" ]; then
    python3 "$SUP_HELPER" version 2>/dev/null
    return 0
  fi
  _path_version
}

# CAN015: find the install the supervisor launches. Sets globals, so it must run
# in the parent shell (never inside $( )). rc 0 = resolved, or no supervisor
# definition at all (PATH is then the only install and nothing can disagree);
# rc 1 = a supervisor definition exists but names no installed openclaw.
_resolve_supervisor_install() {
  local out rc node_dir pv
  out="$(python3 "$SUP_HELPER" show 2>/dev/null)"; rc=$?
  SUP_RESOLVE_RC="$rc"
  [ "$rc" -eq 1 ] && return 0
  # rc 3/4 (v1.10.0): the named container is not on this host / several could be the box and none was named
  SUP_LAYOUT="$(printf '%s\n' "$out" | sed -n 's/^layout=//p' | head -1)"
  [ "$rc" -eq 0 ] || return 1
  SUP_PKG_ROOT="$(printf '%s\n' "$out" | sed -n 's/^pkg_root=//p' | head -1)"
  SUP_PREFIX="$(printf '%s\n' "$out" | sed -n 's/^prefix=//p' | head -1)"
  SUP_ENTRY="$(printf '%s\n' "$out" | sed -n 's/^entry=//p' | head -1)"
  SUP_SOURCE="$(printf '%s\n' "$out" | sed -n 's/^source=//p' | head -1)"
  SUP_UNIT="$(printf '%s\n' "$out" | sed -n 's/^unit=//p' | head -1)"
  node_dir="$(printf '%s\n' "$out" | sed -n 's/^node=//p' | head -1)"
  [ -n "$node_dir" ] && node_dir="$(dirname "$node_dir")"
  if [ "$SUP_LAYOUT" = "release-launcher" ]; then
    [ -n "$SUP_PKG_ROOT" ] || return 1
    _say "supervisor install: OpenClaw release launcher, release $SUP_PKG_ROOT (measured $(_measured_version))"
    return 0
  fi
  [ -n "$SUP_PKG_ROOT" ] && [ -n "$SUP_PREFIX" ] || return 1
  if [ "$SUP_SOURCE" = "docker" ]; then
    # v1.10.0: the host's node/npm are never used; openclaw and npm run inside the target container (_docker_shims)
    _docker_shims "$out" || return 1
    _say "supervisor install: $SUP_PKG_ROOT  (container $(printf '%s\n' "$out" | sed -n 's/^container=//p' | head -1), prefix $SUP_PREFIX, npm and openclaw run inside it, measured $(_measured_version))"
    return 0
  fi
  # ORDER MATTERS (v1.2.3): the supervisor's node dir must END UP FIRST. npm is a
  # `#!/usr/bin/env node` script, so it runs under the first `node` on PATH, and so do
  # the package's own lifecycle scripts (openclaw's preinstall refuses a node below its
  # engines floor). On a Homebrew Mac $SUP_PREFIX/bin is /opt/homebrew/bin, whose `node`
  # is the stale one the node-floor step just replaced; prepended AFTER the private node
  # it won, npm ran on Node 26.8.1, the preinstall guard exited 1 and every box rolled
  # back with exit 78 (Big Fleet Roll 20261029).
  [ -d "$SUP_PREFIX/bin" ] && PATH="$SUP_PREFIX/bin:$PATH"
  [ -n "$node_dir" ] && [ -d "$node_dir" ] && PATH="$node_dir:$PATH"
  export PATH
  # THAT node's npm, unless the operator pinned one.
  [ -z "${OC_ATOMIC_NPM:-}" ] && [ -n "$node_dir" ] && [ -x "$node_dir/npm" ] && NPM_BIN="$node_dir/npm"
  # Docker-on-host boxes: the persistent prefix's bin/node shim has no npm of
  # its own; the HOST npm (any version - --prefix makes the ABI irrelevant)
  # performs the install into the bind-mounted prefix.
  [ -z "${OC_ATOMIC_NPM:-}" ] && [ -z "$NPM_BIN" ] && [ -x "$(command -v npm 2>/dev/null || true)" ] && NPM_BIN="$(command -v npm)"
  _say "supervisor install: $SUP_PKG_ROOT  (prefix $SUP_PREFIX, npm $NPM_BIN, measured $(_measured_version))"
  pv="$(_path_version)"
  if [ -n "$pv" ] && [ "$pv" != "$(_measured_version)" ]; then
    _warn "PATH openclaw ($(PATH="$ORIG_PATH" command -v openclaw)) is $pv but the gateway launches $(_measured_version) - these DISAGREE; upgrading the supervisor's install and ignoring the PATH copy"
  fi
  return 0
}

# Install into the supervisor's prefix; with no supervisor definition, as before.
_npm_install() {
  if [ -n "$SUP_PREFIX" ]; then
    "$NPM_BIN" install -g --prefix "$SUP_PREFIX" "openclaw@$1"
  else
    "$NPM_BIN" install -g "openclaw@$1"
  fi
}

# ── v1.10.0 THE DOCKER TARGET. Prints the ONE container this run may stop, start and exec into.
# ── rc 2 = several candidates and none was named (a shared host: never "the first"), rc 1 = none.
_docker_ctr() {
  local all n
  if [ -n "$DOCKER_CTR" ]; then printf '%s' "$DOCKER_CTR"; return 0; fi
  all="$(docker ps -a --format '{{.Names}}' 2>/dev/null)"
  if printf '%s\n' "$all" | grep -qx 'openclaw'; then printf 'openclaw'; return 0; fi
  all="$(printf '%s\n' "$all" | grep 'openclaw')"
  n="$(printf '%s\n' "$all" | grep -c .)"
  [ "$n" -gt 1 ] && return 2
  [ "$n" -eq 1 ] && { printf '%s' "$all"; return 0; }
  return 1
}

# The box's real state root. On a docker host /data/.openclaw is a stub (or absent): the root is the folder the
# container's bind mount puts there, which oc-supervisor-install.py reads from `docker inspect`.
_resolve_docker_root() {
  local r
  r="$(python3 "$SUP_HELPER" root 2>/dev/null)"
  if [ -n "$r" ] && [ -f "$r/openclaw.json" ]; then
    OC_ROOT_DIR="$r"; OC_CONFIG="$r/openclaw.json"; LOCK_FILE="$r/.openclaw-maintenance-lock"
    return 0
  fi
  return 1
}

# Shims so every `openclaw` and `npm` this script runs executes INSIDE the target container (its own node, its own
# user, so the package it writes is owned by the gateway's user) while the container runs, and in a throw-away
# container of the SAME image with the SAME mounts, user and environment while it is stopped. The host needs no
# node or npm. Host paths in arguments are translated to the container's. A docker VPS on 2026-12-16: the stopped window
# had no way to run npm, so the run ended in ROLLBACK FAILED and the box needed a second restart.
_docker_shims() {
  local info="$1" c user mounts
  c="$(printf '%s\n' "$info" | sed -n 's/^container=//p' | head -1)"
  [ -n "$c" ] || return 1
  mounts="$(printf '%s\n' "$info" | sed -n 's/^mounts=//p' | head -1)"
  user="$(printf '%s\n' "$info" | sed -n 's/^user=//p' | head -1)"
  [ -n "$SHIM_DIR" ] && [ -d "$SHIM_DIR" ] || SHIM_DIR="$(mktemp -d "${TMPDIR:-/tmp}/oc-atomic-shim.XXXXXX")" || return 1
  cat > "$SHIM_DIR/ctr-run" <<'CTR_RUN'
#!/bin/bash
tool="$(basename "$0")"
c="$OC_CTR_NAME"
IFS=';' read -ra M <<< "$OC_CTR_MOUNTS"
args=()
for a in "$@"; do
  for m in "${M[@]}"; do
    s="${m%%>*}"; d="${m#*>}"
    case "$a" in "$s"|"$s"/*) a="$d${a#"$s"}"; break ;; esac
  done
  args+=("$a")
done
if [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" = "true" ]; then
  exec docker exec -i "$c" "$tool" ${args[@]+"${args[@]}"}
fi
v=()
for m in "${M[@]}"; do v+=(-v "${m%%>*}:${m#*>}"); done
img="$(docker inspect -f '{{.Config.Image}}' "$c")"
wd="$(docker inspect -f '{{.Config.WorkingDir}}' "$c")"
exec docker run --rm -i --entrypoint "" ${OC_CTR_USER:+-u "$OC_CTR_USER"} ${wd:+-w "$wd"} \
  --env-file <(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$c") \
  ${v[@]+"${v[@]}"} "$img" "$tool" ${args[@]+"${args[@]}"}
CTR_RUN
  chmod +x "$SHIM_DIR/ctr-run"
  ln -sf ctr-run "$SHIM_DIR/openclaw"; ln -sf ctr-run "$SHIM_DIR/npm"
  export OC_CTR_NAME="$c" OC_CTR_MOUNTS="$mounts" OC_CTR_USER="$user"
  PATH="$SHIM_DIR:$PATH"; export PATH
  [ -z "${OC_ATOMIC_NPM:-}" ] && NPM_BIN="$SHIM_DIR/npm"
  return 0
}
_shim_cleanup() { [ -n "$SHIM_DIR" ] && rm -rf "$SHIM_DIR" 2>/dev/null; SHIM_DIR=""; return 0; }

# ── Supervisor detection. Reports what would RESPAWN the gateway, because that
# ── is the thing a quiesce has to defeat — not merely what is running now.
# NOTE: this runs inside `$( )`. Anything it assigns is discarded when that
# subshell exits, so it must READ state (UIDN, set by _resolve_root) and never
# be the only place that sets it. See the warning on _resolve_root above.
_detect_supervisor() {
  if command -v launchctl >/dev/null 2>&1 \
     && launchctl print "gui/$UIDN/$GATEWAY_LABEL" >/dev/null 2>&1; then
    printf 'launchd'
    return 0
  fi
  if [ -n "$DOCKER_CTR" ] && command -v docker >/dev/null 2>&1; then
    # an explicit target is the only docker answer: it exists or the supervisor is "none"
    if docker ps -a --format '{{.Names}}' 2>/dev/null | grep -qx "$DOCKER_CTR"; then printf 'docker'; else printf 'none'; fi
    return 0
  fi
  if command -v docker >/dev/null 2>&1 \
     && docker ps -a --format '{{.Names}}' 2>/dev/null | grep -qx 'openclaw'; then
    printf 'docker'
    return 0
  fi
  # CAN016: docker-on-host fleet layout — the gateway container is named
  # <something>-openclaw-1 (compose project prefix). A container literally
  # named `openclaw` matches the branch above; these need an explicit check.
  if command -v docker >/dev/null 2>&1 \
     && docker ps -a --format '{{.Names}}' 2>/dev/null | grep -q 'openclaw'; then
    printf 'docker'
    return 0
  fi
  if command -v launchctl >/dev/null 2>&1 \
     && [ -f "$HOME/Library/LaunchAgents/$GATEWAY_LABEL.plist" ]; then
    # plist on disk but not loaded: launchd is still the supervisor, the job is
    # just currently down. Treating this as "no supervisor" would skip the
    # bootstrap at the end and leave the box dark on purpose.
    printf 'launchd'
    return 0
  fi
  printf 'none'
}

# ── Live gateway PID. Never prints a command line: `ps eww` on this process
# ── dumps every secret in its environment, so it is never used here.
_gateway_pid() {
  case "$SUPERVISOR" in
    launchd)
      launchctl print "gui/$UIDN/$GATEWAY_LABEL" 2>/dev/null \
        | awk -F'=' '/^[[:space:]]*pid =/{gsub(/[^0-9]/,"",$2); print $2; exit}'
      ;;
    docker)
      local c
      c="$(_docker_ctr)" || return 0
      if docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null | grep -q true; then
        docker inspect -f '{{.State.Pid}}' "$c" 2>/dev/null | grep -E '^[1-9][0-9]*$'
      fi
      ;;
    *) printf '' ;;
  esac
}

# ── Bounded poll: run "$@" once a second until it succeeds or $1 seconds pass.
# ── launchctl bootout/bootstrap return BEFORE launchd has finished, so a single
# ── check right after one is a race, not a measurement.
_poll() {
  local t="$1" i=0
  shift
  while :; do
    "$@" && return 0
    [ "$i" -ge "$t" ] && return 1
    sleep 1; i=$((i+1))
  done
}

_job_loaded()  { launchctl print "gui/$UIDN/$1" >/dev/null 2>&1; }
_job_unloaded() { ! _job_loaded "$1"; }
_gateway_unloaded() { _job_unloaded "$GATEWAY_LABEL"; }

# Is the gateway job/container present right now? (Not whether it is healthy.)
_gateway_loaded() {
  case "$SUPERVISOR" in
    launchd) _job_loaded "$GATEWAY_LABEL" ;;
    docker)
      local c; c="$(_docker_ctr)" || return 1
      [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" = "true" ]
      ;;
    *)       return 1 ;;
  esac
}

# gateway.port from the config, default 18789 (same rule as ghl-mcp-autostart.sh).
_gateway_port() {
  OC_CFG="$OC_CONFIG" python3 -c 'import json,os
try:
    print(int((json.load(open(os.environ["OC_CFG"])).get("gateway") or {}).get("port") or 18789))
except Exception:
    print(18789)' 2>/dev/null || echo 18789
}

# 1 when gateway.tls.enabled is true in the config, else 0 (also on an unreadable
# config). A TLS gateway answers https ONLY: an http:// probe gets an empty reply,
# so a healthy gateway would read as down and the upgrade would roll back.
_gateway_tls() {
  OC_CFG="$OC_CONFIG" python3 -c 'import json,os
try:
    t=((json.load(open(os.environ["OC_CFG"])).get("gateway") or {}).get("tls") or {}).get("enabled")
    print(1 if str(t).lower()=="true" else 0)
except Exception:
    print(0)' 2>/dev/null || echo 0
}

# rc 0 ONLY when GET /healthz answers 200. No curl = cannot prove = rc 1.
# TLS gateway: https with -k (loopback only, self-signed cert).
# $1 (v1.7.0, optional): the port to probe; unset = the configured gateway port. The container rebind
# passes the port its image wrapper launches the gateway on, so there is ONE TLS branch for every probe.
_healthz_ok() {
  command -v curl >/dev/null 2>&1 || return 1
  local s=http k="" port="${1:-}"
  [ -n "$port" ] || port="$(_gateway_port)"
  if [ "$(_gateway_tls)" = "1" ]; then s=https; k="-k"; fi
  # shellcheck disable=SC2086  # k is empty or the single word -k
  [ "$(curl -s $k -o /dev/null -w '%{http_code}' --max-time 3 \
        "$s://127.0.0.1:$port/healthz" 2>/dev/null)" = "200" ] && return 0
  # v1.10.0: a docker gateway that publishes no host port answers only inside its container
  [ "$SUPERVISOR" = "docker" ] && _healthz_in_container "$s" "$port"
}
# The same probe from inside the target container (node's fetch: the image has node, not always curl).
_healthz_in_container() {
  local c
  c="$(_docker_ctr)" || return 1
  [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" = "true" ] || return 1
  docker exec -i -e NODE_TLS_REJECT_UNAUTHORIZED=0 "$c" node -e \
    "fetch('$1://127.0.0.1:$2/healthz',{signal:AbortSignal.timeout(3000)}).then(r=>process.exit(r.status===200?0:1),()=>process.exit(1))" \
    </dev/null >/dev/null 2>&1
}

_config_sha() {
  [ -f "$OC_CONFIG" ] || { printf ''; return 0; }
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$OC_CONFIG" 2>/dev/null | awk '{print $1}'
  elif command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$OC_CONFIG" 2>/dev/null | awk '{print $1}'
  else
    printf ''
  fi
}

# ── Does the INSTALLED binary accept the config on disk? `openclaw config validate`
# ── is the build's own verdict (rc 1 = rejected). Prints ONLY each issue's path and
# ── message (never the offending value) so a misplaced secret cannot reach a log.
# ── 2026.10.4 -> 2026.10.5 shipped a box whose config held skills.workshop.autonomous
# ── .mode "propose": every CLI command died, and this script had still printed
# ── "ATOMIC UPGRADE COMPLETE" because nothing here ever asked the new binary.
#
# ── #25: on 2026.10.5 `config validate` takes the sqlite maintenance lock EVEN WHEN
# ── READ-ONLY, so run against the live state directory while a gateway is SERVING it
# ── stops that gateway answering (healthz 000 while its pid lives). Whenever the gateway
# ── job is loaded the verdict therefore comes from _config_valid_isolated, which never
# ── touches the live state directory. With the job booted out (the upgrade window) no
# ── gateway exists to contend with, and the plain call is correct.
_print_validate_issues() {
  printf '%s' "$1" | python3 -c 'import json,sys
try:
    for i in json.load(sys.stdin).get("issues") or []:
        print("%s: %s" % (i.get("path"), i.get("message")))
except Exception:
    print("(no parseable issue list - the build rejected the config)")' 2>/dev/null | sed 's/^/    | /' >&2
}
_config_valid_for_installed_binary() {
  local out
  if _gateway_loaded; then _config_valid_isolated; return $?; fi
  out="$(openclaw config validate --json 2>/dev/null)" && return 0
  _print_validate_issues "$out"
  return 1
}

# One validate run that cannot see the live state directory: its own state dir ($1), its
# own config file ($2), config writes refused. rc and stdout are the build's own verdict.
_validate_in_isolation() {
  OPENCLAW_STATE_DIR="$1" OPENCLAW_CONFIG_PATH="$2" OPENCLAW_CONFIG_READONLY=1 \
    openclaw config validate --json 2>/dev/null
}

# rc 0 = the build accepts the config; rc 1 = it rejects it (issues printed) OR the check
# could not be trusted. The private state dir holds a COPY of the config and symlinks to the
# live plugin directories (so third-party plugin entries still resolve) but none of the live
# state. The instrument is proven on this very transport first: a known-bad config must be
# rejected and a known-good one accepted, else the answer is UNDETERMINED and treated as "not
# proven valid" (the caller then runs the full procedure inside the quiesce, where a live
# validate is safe) - never as "valid".
_config_valid_isolated() {
  local iso out rc d
  # v1.10.0: through `docker exec` the private state dir (an env var naming a HOST path) never reaches the build, so the
  # "isolated" run would validate against the LIVE state of a serving gateway (the BFR #25 lock collision). Not proven.
  if [ "$SUPERVISOR" = "docker" ]; then
    _warn "isolated config validation is not possible through the container (the private state dir cannot reach it) - UNDETERMINED; the stopped window validates"
    return 1
  fi
  iso="$(mktemp -d "${TMPDIR:-/tmp}/oc-validate.XXXXXX")" || {
    _warn "isolated config validation UNDETERMINED: could not create a private state directory"; return 1; }
  for d in extensions npm plugins; do
    [ -d "$OC_ROOT_DIR/$d" ] && ln -s "$OC_ROOT_DIR/$d" "$iso/$d"
  done
  printf '{}\n' > "$iso/control-good.json"
  printf '{"agents":{"__oc_atomic_probe__":true}}\n' > "$iso/control-bad.json"
  if ! cp "$OC_CONFIG" "$iso/openclaw.json" 2>/dev/null; then
    _rm_isolated "$iso"; _warn "isolated config validation UNDETERMINED: could not copy the config"; return 1
  fi
  if ! _validate_in_isolation "$iso" "$iso/control-good.json" >/dev/null; then
    _rm_isolated "$iso"; _warn "isolated config validation UNDETERMINED: the known-good control was rejected, so this check cannot be trusted"; return 1
  fi
  if _validate_in_isolation "$iso" "$iso/control-bad.json" >/dev/null; then
    _rm_isolated "$iso"; _warn "isolated config validation UNDETERMINED: the known-bad control was ACCEPTED, so this check cannot tell valid from invalid"; return 1
  fi
  out="$(_validate_in_isolation "$iso" "$iso/openclaw.json")"; rc=$?
  _rm_isolated "$iso"
  [ "$rc" -eq 0 ] && return 0
  _print_validate_issues "$out"
  return 1
}
_rm_isolated() { rm -f "$1/extensions" "$1/npm" "$1/plugins" 2>/dev/null; rm -rf "$1" 2>/dev/null; }

# ── SHARED INSTALLATION LEASE (mac.MAC-1 / consistency.C1) ───────────────────
# oc-atomic is the writer that actually moves a box onto a new OpenClaw build,
# so it MUST hold the same lease as update-skills.sh, self-update.sh and the
# weekly cron — otherwise two writers migrate the same config concurrently.
# Liveness is decided by the RECORD (pid + process start identity + run id),
# never by the file's existence and never by its age (mac.MAC-13).
#
# NESTED writers inherit: self-update → (this script) and weekly-full-update →
# fleet-refresh → (this script) are DESCENDANTS of the lease holder, so they
# proceed without rewriting or releasing it. Refusing them is the defect that
# closed PR #2612 — the box's own update chain refused its own children.
OC_LEASE_PATH="${OPENCLAW_UPDATE_LEASE:-/tmp/openclaw-update.lock}"
OC_LEASE_STATE=""      # "" | owned | inherited
OC_LEASE_IMPL=""

_lease_start() { ps -o lstart= -p "$1" 2>/dev/null | tr -s ' ' | sed 's/^ *//;s/ *$//' || true; }
_lease_ppid()  { ps -o ppid= -p "$1" 2>/dev/null | tr -d ' ' || true; }
_lease_rpid() {
  if [ -d "$OC_LEASE_PATH" ]; then head -1 "$OC_LEASE_PATH/pid" 2>/dev/null || true
  else sed -n 's/^pid=\([0-9][0-9]*\).*/\1/p' "$OC_LEASE_PATH" 2>/dev/null | head -1 || true
  fi
  return 0
}
_lease_rstart() { sed -n 's/^start=//p' "$OC_LEASE_PATH" 2>/dev/null | head -1 || true; return 0; }

_lease_owner_live() {
  local _p _s
  if [ -d "$OC_LEASE_PATH" ]; then
    _p="$(_lease_rpid)"; [ -n "$_p" ] || return 1
    kill -0 "$_p" 2>/dev/null || return 1
    return 0                      # legacy mkdir lease: pid only, never age
  fi
  [ -f "$OC_LEASE_PATH" ] || return 1
  _p="$(_lease_rpid)"; [ -n "$_p" ] || return 1
  kill -0 "$_p" 2>/dev/null || return 1
  _s="$(_lease_rstart)"
  if [ -n "$_s" ]; then [ "$(_lease_start "$_p")" = "$_s" ] || return 1; fi
  return 0
}

# 0 = this process is the holder or one of its descendants. A legacy mkdir lease
# carries no start identity, so it can never prove a process tree.
_lease_in_owner_tree() {
  [ -d "$OC_LEASE_PATH" ] && return 1
  _lease_owner_live || return 1
  local _p _cur _n
  _p="$(_lease_rpid)"; _cur="$$"; _n=0
  while [ -n "$_cur" ] && [ "$_cur" -gt 1 ] 2>/dev/null && [ "$_n" -lt 64 ]; do
    [ "$_cur" = "$_p" ] && return 0
    _cur="$(_lease_ppid "$_cur")"
    _n=$((_n + 1))
  done
  return 1
}

_lease_write_own() {
  printf 'pid=%s\nstart=%s\nrun_id=%s\nrole=%s\ninstall_path=%s\nutc=%s\n' \
    "$$" "$(_lease_start "$$")" "${1:-}" "oc-atomic-upgrade" "${OC_ROOT_DIR:-}" \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$OC_LEASE_PATH" 2>/dev/null
}

_lease_load_helper() {
  local _h _d
  _d="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd)"
  for _h in "$_d/box-update-lock.sh" \
            "${OC_ROOT_DIR:-$HOME/.openclaw}/scripts/box-update-lock.sh" \
            "${OC_ROOT_DIR:-$HOME/.openclaw}/fleet-refresh/onboarding/scripts/box-update-lock.sh"; do
    if [ -f "$_h" ]; then
      # shellcheck source=/dev/null
      . "$_h" || continue
      declare -F box_update_lock_acquire >/dev/null 2>&1 && return 0
    fi
  done
  return 1
}

# 0 held · 3 a live foreign writer owns it · 1 unrecoverable.
_lease_acquire() {
  OC_LEASE_IMPL="inline"
  if _lease_load_helper; then OC_LEASE_IMPL="helper"; fi

  if _lease_in_owner_tree; then
    OC_LEASE_STATE="inherited"
    # Also export the helper's identity keys so a DESCENDANT that takes the
    # helper path can prove inheritance from the same run.
    BFX_LOCK_RUN_ID="$(sed -n 's/^run_id=//p' "$OC_LEASE_PATH" 2>/dev/null | head -1 || true)"
    BFX_LOCK_OWNER_PID="$(_lease_rpid)"
    export BFX_LOCK_RUN_ID BFX_LOCK_OWNER_PID
    _say "lease     : inherited $OC_LEASE_PATH from pid $(_lease_rpid) (nested writer)"
    return 0
  fi

  if [ -e "$OC_LEASE_PATH" ] && [ ! -f "$OC_LEASE_PATH" ]; then
    _lease_owner_live && return 3
    rm -rf "$OC_LEASE_PATH" 2>/dev/null || return 1
  fi

  if [ "$OC_LEASE_IMPL" = "helper" ]; then
    box_update_lock_acquire "$OC_LEASE_PATH" "${RUN_ID:-oc-atomic-$$}" \
      "oc-atomic-upgrade" "${OC_ROOT_DIR:-}"
    case "$?" in
      0) OC_LEASE_STATE="owned"
         _say "lease     : acquired $OC_LEASE_PATH (shared lease)"
         return 0 ;;
      3) return 3 ;;
      *) return 1 ;;
    esac
  fi

  if command -v flock >/dev/null 2>&1; then
    # `exec` with ONLY redirections applies every one of them to the whole script, so a bare `exec 9<>f 2>/dev/null`
    # sends stderr to /dev/null for the rest of the run and every later _err line (each rollback reason) vanishes.
    # Group the exec so the 2>/dev/null covers only its own failure message; fd 9 still stays open.
    { exec 9<>"$OC_LEASE_PATH"; } 2>/dev/null || return 1
    if ! flock -n 9 2>/dev/null; then
      { exec 9>&-; } 2>/dev/null || true
      return 3
    fi
    if _lease_owner_live; then
      flock -u 9 2>/dev/null || true
      { exec 9>&-; } 2>/dev/null || true
      return 3
    fi
    _lease_write_own "${RUN_ID:-oc-atomic-$$}" || return 1
    OC_LEASE_STATE="owned"
    _say "lease     : acquired $OC_LEASE_PATH (flock + record, pid $$)"
    return 0
  fi

  if _lease_owner_live; then return 3; fi
  if [ -e "$OC_LEASE_PATH" ]; then rm -f "$OC_LEASE_PATH" 2>/dev/null || return 1; fi
  ( set -o noclobber; : > "$OC_LEASE_PATH" ) 2>/dev/null || return 3
  _lease_write_own "${RUN_ID:-oc-atomic-$$}" || return 1
  OC_LEASE_STATE="owned"
  _say "lease     : acquired $OC_LEASE_PATH (exclusive create, pid $$)"
  return 0
}

_lease_release() {
  if [ "$OC_LEASE_STATE" = "owned" ]; then
    if [ "$OC_LEASE_IMPL" = "helper" ]; then
      command -v box_update_lock_release >/dev/null 2>&1 && box_update_lock_release
    elif _lease_owner_live && [ "$(_lease_rpid)" = "$$" ]; then
      rm -rf "$OC_LEASE_PATH" 2>/dev/null || true
    fi
  fi
  OC_LEASE_STATE=""
  return 0
}

# mac.MAC-2 — an UNPINNED upgrade (the Saturday 23:59 cron: no
# --target-version, so the target is whatever npm says at that minute) must
# never run while another writer owns this box. It reports WHY through
# _UPW_WHY. A PINNED upgrade does not need this probe: the lease acquire below
# already refuses a live foreign writer, and a holder in our own process tree
# is the roll that spawned us.
_UPW_WHY=""
_unpinned_foreign_writer() {
  _UPW_WHY=""
  local _root _ap
  _root="${OC_ROOT_DIR:-$HOME/.openclaw}"
  _ap="$_root/fleet-refresh/agent-pull.lock/pid"
  if [ -f "$_ap" ]; then
    local _pp
    _pp="$(head -1 "$_ap" 2>/dev/null || true)"
    if [ -n "$_pp" ] && kill -0 "$_pp" 2>/dev/null; then
      _UPW_WHY="a self-update / agent-pull run holds agent-pull.lock (pid $_pp)"
      return 0
    fi
  fi
  if _lease_owner_live && ! _lease_in_owner_tree; then
    _UPW_WHY="the installation lease $OC_LEASE_PATH is held by pid $(_lease_rpid) ($(sed -n 's/^role=//p' "$OC_LEASE_PATH" 2>/dev/null | head -1))"
    return 0
  fi
  return 1
}

# ── The maintenance lock. remediate.sh / gateway-health-watchdog.sh honour it.
# ── It exists because the 5-minute self-heal ALSO runs from cron on some boxes,
# ── where there is no LaunchAgent to boot out — a bootout alone would leave a
# ── cron-driven remediator free to bootstrap the gateway back mid-procedure and
# ── silently revert the migration (fact 3).
_lock_acquire() {
  mkdir -p "$OC_ROOT_DIR" 2>/dev/null
  # `start=` is the process START IDENTITY (mac.MAC-13): remediate.sh decides a
  # maintenance lock is stale from pid + this identity, NEVER from its age, so a
  # slow upgrade is never healed out from under itself and a recycled pid is not
  # mistaken for a live one. `started=` is the human timestamp.
  printf 'pid=%s\nstart=%s\nstarted=%s\nreason=oc-atomic-upgrade v%s\n' \
    "$$" "$(_lease_start "$$")" "$(date '+%Y-%m-%dT%H:%M:%S')" "$VERSION" > "$LOCK_FILE" 2>/dev/null
  if [ ! -f "$LOCK_FILE" ]; then
    _err "could not write the maintenance lock at $LOCK_FILE"
    return 1
  fi
  LOCK_OWNED=1
  _ok "maintenance lock held: $LOCK_FILE (self-heal will stand down)"
  return 0
}
# v1.8.0: release and PROVE it is gone. A lock left on disk stands the self-heal
# agent down for good (the box is found dark hours later), so a release that did
# not take is an ERROR line, never silence. Safe to call more than once.
_lock_release() {
  [ -n "$LOCK_FILE" ] || return 0
  # Only the run that took the lock may remove it: a refused second updater must never delete the
  # live first updater's lock.
  [ "$LOCK_OWNED" = "1" ] || return 0
  [ -f "$LOCK_FILE" ] || { LOCK_OWNED=0; return 0; }
  rm -f "$LOCK_FILE" 2>/dev/null
  if [ -f "$LOCK_FILE" ]; then
    _err "the maintenance lock was NOT removed: $LOCK_FILE is still on disk — remove it by hand or the 5-minute self-heal stays stood down"
    return 1
  fi
  LOCK_OWNED=0
  _ok "maintenance lock released and PROVEN gone: $LOCK_FILE"
  return 0
}

# ─────────────────────────────────────────────────────────────────────────────
# v1.8.0 DOWNTIME — MEASURED, RECORDED, AND PRINTED WHERE THE UPDATER READS IT
# ─────────────────────────────────────────────────────────────────────────────
# The rule is "the assistant is offline at most 5 minutes". Prose cannot enforce it,
# so the tool measures its own outages and writes them down. The number a box is
# judged on is STOP -> FIRST /healthz 200: it is started at the stop (or at the
# moment the gateway was found dead), and it is closed by the same probe that
# proves the gateway is serving again. A run that never stopped anything writes 0.
_result_file() { printf '%s' "${OC_ATOMIC_RESULT_FILE:-$(_root_or_guess)/logs/oc-atomic-upgrade.result.json}"; }
# v1.8.0: the EXIT trap can fire before _resolve_root has set OC_ROOT_DIR (an argument error, or a
# signal during the preflight). Writing to "/logs" would be a permission error at best and a stray
# directory at worst, so an unresolved root falls back to the documented per-platform default.
_root_or_guess() {
  if [ -n "$OC_ROOT_DIR" ]; then printf '%s' "$OC_ROOT_DIR"
  elif [ -d /data/.openclaw ]; then printf '%s' /data/.openclaw
  else printf '%s/.openclaw' "$HOME"; fi
}
# v1.8.0: the ONE-LINE file the updater reads as its `gateway-down` step, next to the JSON above. The
# record's step names are `departments | core-company | sop-files | personas | embeddings | core-files |
# gateway-down` (spec 3.0); this is the `gateway-down` step, written with the word being the seconds and
# one line of detail, in the same shape oc_run_warn's file uses. Written by the same call that writes
# the JSON, so the two can never disagree.
_step_file() { printf '%s' "$(_root_or_guess)/logs/.gateway-down.step"; }

# $1 = why the clock starts now (logged). Idempotent: the FIRST stop wins.
_down_mark_stopped() {
  [ -n "$DOWN_STARTED" ] && return 0
  DOWN_STARTED="$(_now)"
  _say "down-time : clock started at $DOWN_STARTED ($1)"
  return 0
}

# Close the clock the moment /healthz answers 200 again. Only the first close counts.
_down_mark_serving() {
  [ -n "$DOWN_STARTED" ] || return 0
  [ -n "$DOWN_SECONDS" ] && return 0
  DOWN_SECONDS=$(( $(_now) - DOWN_STARTED ))
  [ "$DOWN_SECONDS" -lt 0 ] && DOWN_SECONDS=0
  _say "down-time : the gateway answers /healthz 200 again — MEASURED down time ${DOWN_SECONDS}s"
  return 0
}

# The 5-minute rule, as a question the doctor loop asks before every attempt: has this run
# already had the gateway down for the whole budget? rc 0 = over budget (kill doctor, roll
# back); rc 1 = still inside it, or the budget is deliberately disabled (0). The elapsed
# seconds are recomputed from the clock, never from the last recorded value, so a killed
# attempt that spent the budget is caught on the next pass.
_down_over_budget() {
  local elapsed
  [ -n "$DOWN_STARTED" ] || return 1
  [ "$DOWN_BUDGET" -gt 0 ] || return 1
  # NEW_GATEWAY_RAN does not switch the rule off: _rollback keeps the new build in that case (_keep_new_binary),
  # so a doctor killed at the budget ends with the new build kept and the gateway restarted, just sooner.
  elapsed=$(( $(_now) - DOWN_STARTED ))
  # Dec 19 2026 (a client box: doctor killed AT 300s, the restart after it made the outage 332s): the window
  # closes a tenth of the budget early, so the restart that follows a kill still lands inside the budget.
  [ "$elapsed" -ge "$(( DOWN_BUDGET - DOWN_BUDGET / 10 ))" ] || return 1
  return 0
}

# Write the result file and print the last line the updater parses. rc 1 when the
# file could not be written (the number is still printed; the caller reports it).
_down_record() {
  local f tmp s sf _cold="" _prc_json="null"
  f="$(_result_file)"
  [ -n "$DOWN_SECONDS" ] || DOWN_SECONDS=0
  mkdir -p "$(dirname "$f")" 2>/dev/null
  # The updater's `gateway-down` step: `step=gateway-down word=<seconds> detail=<one line>`. Written
  # first and best-effort — a box whose logs folder is read-only still prints the number on stdout.
  sf="$(_step_file)"
  # v1.9.0: a Docker run states its cold-boot estimate beside the measured down time
  # (coldBootSeconds in the JSON; coldBoot=<n>s in the step detail). The 300s rule text is
  # unchanged: on a box whose cold boot alone is ~270s the measured number is judged as-is.
  # pluginsUpdateRc in JSON: a value all digits stays a number; anything else (skipped,
  # refused-live, notemp, none) is written as a JSON string so the file always parses.
  local _prc_json="null"
  case "${PLUGINS_UPDATE_RC:-}" in
    ''|*[!0-9]*) [ -n "${PLUGINS_UPDATE_RC:-}" ] && _prc_json="\"$PLUGINS_UPDATE_RC\"" ;;
    *) _prc_json="$PLUGINS_UPDATE_RC" ;;
  esac
  [ "$SUPERVISOR" = "docker" ] && _cold="$DOCKER_COLD_BOOT_SECONDS"
  printf 'step=gateway-down word=%s detail=mode=%s version=%s downMeasured=%s rule=at-most-300s ruleSeconds=%s ruleSource=%s coldBoot=%ss pluginsUpdateRc=%s\n' \
    "$DOWN_SECONDS" "$MODE_WORD" "$VERSION" "$([ -n "$DOWN_STARTED" ] && echo yes || echo no)" \
    "$DOWN_BUDGET" "$DOWN_BUDGET_SOURCE" "${_cold:-none}" "${PLUGINS_UPDATE_RC:-none}" \
    > "$sf" 2>/dev/null || true
  tmp="$f.tmp.$$"
  # Plain printf, no heredoc nested in $( ) (bash 3.2 parse hazard on 3.2.57).
  if printf '{"mode":"%s","version":"%s","downSeconds":%s,"downMeasured":%s,"downTime":%s,"oldVersion":"%s","targetVersion":"%s","finishedEpoch":%s,"step":"gateway-down","stepFile":"%s","coldBootSeconds":%s,"pluginsUpdateRc":%s}\n' \
       "$MODE_WORD" "$VERSION" "$DOWN_SECONDS" "$([ -n "$DOWN_STARTED" ] && echo true || echo false)" \
       "$([ "$DOWN_SECONDS" -gt 0 ] && echo 1 || echo 0)" \
       "${OLD_VERSION:-}" "${TARGET_VERSION:-}" "$(_now)" "$sf" "${_cold:-null}" "$_prc_json" > "$tmp" 2>/dev/null \
     && mv -f "$tmp" "$f" 2>/dev/null; then
    _ok "down-time : recorded in the result file $f (downSeconds=$DOWN_SECONDS)"
    printf 'DOWN_SECONDS %s\n' "$DOWN_SECONDS"
    return 0
  fi
  rm -f "$tmp" 2>/dev/null
  _err "the result file $f could NOT be written — recording the measured down time ${DOWN_SECONDS}s only on standard output"
  printf 'DOWN_SECONDS %s\n' "$DOWN_SECONDS"
  return 1
}

# ─────────────────────────────────────────────────────────────────────────────
# v1.8.0 EVERY EXIT PATH: restart the gateway if this run stopped it, release the
# lock in the SAME step (Trevor's rule 4), and record the down time. This is the
# EXIT/TERM/INT/HUP trap handler, so a kill -TERM mid-run leaves neither a dark
# box nor a lock behind, and it is idempotent with the normal returns.
# ─────────────────────────────────────────────────────────────────────────────
_trap_exit() {
  local rc=$?
  trap - EXIT
  # The clone holds sign-ins, so it goes first and a second signal must not cut that short. (Nothing is stopped yet while it exists.)
  trap '' TERM INT HUP
  [ -z "$REHEARSAL_PID" ] || { kill -TERM "$REHEARSAL_PID" 2>/dev/null; wait "$REHEARSAL_PID" 2>/dev/null; }
  [ -z "$REHEARSAL_DIR" ] || rm -rf "$REHEARSAL_DIR"
  trap - TERM INT HUP
  # Belt and braces, and ONLY when this run is the one that took the box down: a
  # gateway that was loaded at the start, a window this run opened (STATE_QUIESCED),
  # a job that is not loaded now, and a package that is complete to start on. A box
  # that was already dark when this began is left exactly as it was found.
  if [ "$STATE_QUIESCED" = "1" ] && [ "$GATEWAY_LOADED_AT_START" = "1" ] && [ "$SUPERVISOR" = "launchd" ]; then
    if ! _gateway_loaded || [ -z "$(_gateway_pid)" ]; then
      if _package_complete; then
        _warn "exit path: the gateway is NOT loaded and this run held the window — restarting it now"
        _restore_gateway >/dev/null 2>&1 && _down_mark_serving || _err "exit path: the gateway could NOT be restarted — repair with the commands in the banner"
      else
        _err "exit path: the package is incomplete, so the gateway is NOT restarted onto it — repair the package, then start the gateway"
      fi
    else
      _down_mark_serving
    fi
  fi
  _lock_release
  _down_record >/dev/null 2>&1 || true
  _shim_cleanup
  # v1.8.0: the lease this run took (do_upgrade's own trap used to do only this, and it replaced the
  # lock release; now ONE handler does both, so no exit path can drop either).
  _lease_release 2>/dev/null || true
  exit "$rc"
}

# ─────────────────────────────────────────────────────────────────────────────
# QUIESCE
# ─────────────────────────────────────────────────────────────────────────────
# Stop the gateway job/container and PROVE it is gone. bootout, NOT kickstart -k: kickstart
# restarts the process and leaves the job loaded, so KeepAlive respawns it every ~11s; only
# bootout is a stop, and it is ASYNCHRONOUS (it returns before the job has left launchd), so
# the proof is a bounded poll, never a one-shot check. Shared by the quiesce and by the npm
# window (_gateway_stop_for_npm). rc 1 = it is still there; the caller refuses to go on.
# Seconds to wait for the gateway to leave after a stop. A new gateway that is still migrating
# per-agent databases finishes each one before it honours SIGTERM (~3s each; a 59-agent box,
# 2026-12-15: it outlived the flat 60s, the run refused to stop, refused to roll back, and the box
# sat down ~7.5 min). So the default scales with the agent count; an explicit
# OC_ATOMIC_BOOTOUT_TIMEOUT always wins. Capped at 600.
# $1 = flat default, $2 = 1 when the operator set it explicitly (then it wins unchanged).
_agent_scaled_seconds() {
  local n t="$1"
  [ -z "$2" ] || { printf '%s' "$t"; return 0; }
  n="$(_oc_store_count 2>/dev/null)"; case "$n" in ''|*[!0-9]*) n=0 ;; esac
  [ $((30 + 4 * n)) -le "$t" ] || t=$((30 + 4 * n))
  [ "$t" -le 600 ] || t=600
  printf '%s' "$t"
}
_bootout_wait_seconds() { _agent_scaled_seconds "$BOOTOUT_TIMEOUT" "$BOOTOUT_EXPLICIT"; }
# The forward start's /healthz proof: a new gateway migrating per-agent databases does not answer
# until it is done, so the same scaling applies (the rollback proofs stay flat: the old build migrates nothing).
_health_forward_seconds() { _agent_scaled_seconds "$HEALTH_TIMEOUT" "$HEALTH_EXPLICIT"; }
_stop_gateway_job() {
  local bt gp
  bt="$(_bootout_wait_seconds)"
  case "$SUPERVISOR" in
    launchd)
      launchctl bootout "gui/$UIDN/$GATEWAY_LABEL" >/dev/null 2>&1
      if ! _poll "$bt" _gateway_unloaded; then
        # Past the bounded wait the gateway is not going to stop politely. Kill it (launchd would at
        # ExitTimeOut anyway) so the run keeps control instead of refusing and abandoning the box.
        gp="$(_gateway_pid)"
        _warn "gateway job $GATEWAY_LABEL is STILL LOADED ${bt}s after bootout (pid ${gp:-none}) - SIGKILL"
        # launchctl kill, not kill(1): it names the job, never a bare pid that could be someone else's
        launchctl kill KILL "gui/$UIDN/$GATEWAY_LABEL" >/dev/null 2>&1
        if ! _poll 30 _gateway_unloaded; then
          _err "gateway job $GATEWAY_LABEL is STILL LOADED ${bt}s + 30s after bootout and SIGKILL — refusing to continue"
          return 1
        fi
      fi
      _ok "gateway job booted out of gui/$UIDN (not merely restarted)"
      ;;
    docker)
      # Exactly the one target container (v1.10.0): an explicit stop is not revived by restart policy.
      local c
      c="$(_docker_ctr)" || { _err "no single docker target (several containers could be this box: pass --container <name>)"; return 1; }
      docker stop "$c" >/dev/null 2>&1 || return 1
      _ok "container $c stopped (restart:unless-stopped does not revive an explicit stop)"
      ;;
  esac
  return 0
}

_quiesce() {
  # Rollback state is set BEFORE the stop it undoes (see the state block at the
  # top). It used to be set after, so a quiesce that failed returned early with
  # STATE_QUIESCED=0 and the rollback never restarted the gateway it had just
  # booted out -- then printed "exactly as it was found".
  STATE_QUIESCED=1
  # v1.8.0: the down-time clock starts at the STOP, whichever way the gateway is stopped
  # (and before the app is quit, which is the first user-visible loss of the assistant).
  _down_mark_stopped "the gateway is being stopped"
  case "$SUPERVISOR" in
    launchd)
      # The self-heal agent first: booting the gateway out while its watchdog is
      # still armed just races it back up within 5 minutes.
      if _job_loaded "$SELFHEAL_LABEL"; then
        STATE_SELFHEAL_BOOTED_OUT=1
        launchctl bootout "gui/$UIDN/$SELFHEAL_LABEL" >/dev/null 2>&1
        _ok "self-heal agent $SELFHEAL_LABEL booted out"
      fi
      # v1.5.0: the app BEFORE the gateway (it can start a gateway it sees down); a failure is a warning only.
      _app_stop "before the gateway stop" || true
      _stop_gateway_job || return 1
      ;;
    docker) _stop_gateway_job || return 1 ;;
    none)
      _ok "no supervisor found — nothing to quiesce"
      ;;
  esac
  return 0
}

# ── #21: THE NPM WINDOW. A gateway job that is LOADED while npm rewrites the package gets
# ── respawned by KeepAlive every ~11s against a half-written tree ("Cannot find module
# ── .../dist/index.js"), so the stability window never holds and a rollback that reinstalls
# ── the old build the same way leaves the box dark. Every npm install here therefore runs
# ── with the job proven booted out for the WHOLE window, and nothing may bootstrap it again
# ── until the package measures complete.
# A package is complete when it measures a version AND the file the supervisor launches
# exists (the very file the half-written tree was missing).
_package_complete() {
  [ -n "$(_measured_version)" ] || return 1
  [ -z "$SUP_ENTRY" ] || [ -f "$SUP_ENTRY" ] || return 1
  [ -z "$SUP_PKG_ROOT" ] || [ -f "$SUP_PKG_ROOT/package.json" ]
}
# Make sure the gateway is not loaded right now. No-op when it already is not (the normal
# case: the quiesce booted it out); after a failed START it IS loaded and must be booted out
# again before the rollback reinstalls anything.
_gateway_stop_for_npm() {
  _gateway_loaded || return 0
  _warn "the gateway is LOADED at the start of an npm window (KeepAlive would respawn it against a half-written package) - stopping it first"
  _stop_gateway_job
}
# One npm run with its output kept (v1.8.0: split out of _npm_install_held so the
# FORWARD install — which v1.8.0 takes with the gateway still running — shows the
# same masked failure detail). The exit code is a claim; the callers measure.
_npm_run_capture() {
  local rc out
  out="$(mktemp "${TMPDIR:-/tmp}/oc-atomic-npm.XXXXXX" 2>/dev/null)" || out=/dev/null
  _npm_install "$1" >"$out" 2>&1; rc=$?
  [ "$rc" -eq 2 ] && rc=1      # 2 is _npm_install_held's own "never ran" code
  # v1.2.3: a failed install used to say only "FAILED" (its output went to /dev/null), so four
  # boxes rolled back with no reason in the job log. Show npm's last 40 lines (secret-looking
  # lines dropped: a registry auth error can echo a token) and the node npm ran under.
  if [ "$rc" -ne 0 ]; then
    _err "npm exited $rc (ran under $(command -v node 2>/dev/null || echo 'no node on PATH') $(node -v 2>/dev/null)); its last 40 lines follow"
    tail -n 40 "$out" 2>/dev/null | grep -viE 'token|secret|apikey|password|bearer|_auth' | sed 's/^/[oc-atomic-upgrade]   npm| /' >&2
  fi
  [ "$out" = /dev/null ] || rm -f "$out"
  return "$rc"
}
# npm install of $1 with the gateway held stopped on BOTH sides of it. rc 2 = the gateway
# could not be held stopped, so npm never ran; otherwise npm's own rc.
# v1.8.0: this is now used for the ROLLBACK reinstall and any deliberate
# OC_ATOMIC_ALLOW_STOP_BEFORE_INSTALL=1 run. The normal FORWARD install is taken by
# _forward_install_running, BEFORE the gateway is stopped (install first, stop second).
_npm_install_held() {
  _gateway_stop_for_npm || return 2
  _npm_run_capture "$1"
  local rc=$?
  # Something (a remediator that ignored the lock, a stray bootstrap) loaded the job DURING
  # the window: it may have imported a half-written tree. Stop it again so the start that
  # follows the install is a fresh process on the complete package.
  if _gateway_loaded; then
    _warn "the gateway job was loaded again DURING the npm window - booting it out so it restarts on the finished package"
    _gateway_stop_for_npm || return 2
  fi
  return "$rc"
}

# ── Z21 STORE-CAP PRECONDITION ─────────────────────────────────────────────
# Protected stores = entries union list union DB folders under OC_ROOT_DIR.
# Peak need = 2*stores+32. Affected iff need > stock 64. Proof = patcher
# --check --json rc=0 with cap>=need on the EXACT supervisor prefix, or
# --no-restart rc=0 followed by --check rc=0. Missing helper, empty output,
# non-JSON, rc!=0, or unknown install all fail closed. Never stops gateway.
_oc_store_count() {
  python3 -I - "$OC_ROOT_DIR" <<'PYEOF'
import json, os, sys
root = sys.argv[1]
ids = set()
try:
    with open(os.path.join(root, "openclaw.json"), encoding="utf-8") as fh:
        cfg = json.load(fh)
except Exception:
    raise SystemExit(2)
ag = cfg.get("agents") or {}
ent = ag.get("entries")
if isinstance(ent, dict):
    ids.update(str(k) for k in ent)
lst = ag.get("list")
if isinstance(lst, list):
    ids.update(str(r.get("id")) for r in lst if isinstance(r, dict) and r.get("id"))
try:
    names = os.listdir(os.path.join(root, "agents"))
except OSError:
    names = []
for name in names:
    if name.startswith("."):
        continue
    if os.path.isfile(os.path.join(root, "agents", name, "agent", "openclaw-agent.sqlite")):
        ids.add(name)
print(len(ids))
PYEOF
}

# _oc_store_cap_proven <needed>: rc=0 iff --check --json parses, cap>=needed,
# prefix matches SUP_PREFIX (or dist under SUP_PKG_ROOT), no need_over_200 lie.
_oc_store_cap_proven() {
  local _need="$1" _out _rc=0 _cap _pfx
  [ -f "$SCRIPT_DIR/oc-sqlite-store-cap.py" ] && command -v python3 >/dev/null 2>&1 || return 1
  _out="$(python3 "$SCRIPT_DIR/oc-sqlite-store-cap.py" --check --json --agents "$_need" --root "$OC_ROOT_DIR" ${SUP_PREFIX:+--prefix "$SUP_PREFIX"} 2>/dev/null)" || _rc=$?
  [ "$_rc" -eq 0 ] && [ -n "$_out" ] || return 1
  _cap="$(printf '%s' "$_out" | sed -n 's/.*"cap":[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -1)"
  _pfx="$(printf '%s' "$_out" | sed -n 's/.*"prefix":[[:space:]]*"\([^"]*\)".*/\1/p' | head -1)"
  [ -n "${_cap:-}" ] && [ "$_cap" -ge "$_need" ] 2>/dev/null || return 1
  if [ -n "${SUP_PREFIX:-}" ] && [ -n "${_pfx:-}" ]; then
    [ "$_pfx" = "$SUP_PREFIX" ] || case "$_pfx" in "$SUP_PKG_ROOT"*) ;; *) return 1 ;; esac
  fi
  return 0
}

# _oc_store_precondition: before install-first. Sets STORE_NEEDED/STORE_COUNT.
# Returns 0 proven; 1 affected-and-unproven (refuse, gateway untouched).
_oc_store_precondition() {
  local _stores _need _rc=0
  STORE_COUNT=""; STORE_NEEDED=""
  [ -f "$SCRIPT_DIR/oc-sqlite-store-cap.py" ] && command -v python3 >/dev/null 2>&1 || return 1
  _stores="$(_oc_store_count)" || return 1
  case "${_stores:-}" in ''|*[!0-9]*) return 1 ;; esac
  STORE_COUNT="$_stores"
  STORE_NEEDED="$(( 2 * _stores + 32 ))"
  _need="$STORE_NEEDED"
  if [ "$_need" -le 64 ]; then
    _ok "store-cap precondition: peak need $_need fits stock 64 ($_stores protected stores) -- not affected"
    return 0
  fi
  if _oc_store_cap_proven "$_need"; then
    _ok "store-cap precondition proven: cap covers peak need $_need ($_stores protected stores)"
    return 0
  fi
  _say "store cap not proven at peak need $_need -- applying patcher on the supervisor install"
  python3 "$SCRIPT_DIR/oc-sqlite-store-cap.py" --no-restart --root "$OC_ROOT_DIR" ${SUP_PREFIX:+--prefix "$SUP_PREFIX"} >/dev/null 2>&1 || _rc=$?
  if [ "$_rc" -eq 0 ] && _oc_store_cap_proven "$_need"; then
    _ok "store-cap precondition proven after apply: cap covers $_need ($_stores protected stores)"
    return 0
  fi
  _err "store-cap precondition FAILED: peak need $_need ($_stores protected stores) not covered on the supervisor install (apply rc=$_rc)"
  return 1
}

# ── v1.8.0 INSTALL FIRST, STOP SECOND (SKILL.md section 7 rule 1) ────────────
# The forward install runs with the gateway LEFT RUNNING. The gateway process has its
# code loaded in memory; npm rewrites files under it. The two things that made the old
# stop-first order look necessary are handled explicitly:
#   * the gateway is proven to ANSWER /healthz before the install, so a half-written
#     tree cannot be blamed on a gateway that was already unhealthy;
#   * afterwards the package must MEASURE the target version and be COMPLETE. If it does
#     not, nothing has been stopped yet and the run refuses (78): zero downtime, no risk.
#   * if the gateway DIED while the files were being rewritten, the down time starts at
#     that moment (not later) and the window below restarts it on the complete package.
# #21's hazard (KeepAlive respawning a LOADED job onto a half-written tree) is answered by
# the restart-on-complete-package below and by _npm_install_held, which still holds the job
# out for every reinstall taken while the box is already in its maintenance window.
_forward_install_running() {
  local before_pid rc v was_up=""
  before_pid="$(_gateway_pid)"
  _healthz_ok && was_up=1
  # No /healthz precondition: a gateway that is ALREADY down is precisely the case this procedure exists
  # to repair, and refusing to install for it would leave the box one build stale forever. The proofs that
  # matter are on disk AFTER the install (measured version + complete package), and the start that follows
  # the window is what proves the build boots.
  _say "install   : openclaw@$TARGET_VERSION into the gateway's own prefix, with the gateway LEFT RUNNING (install first, stop second)"
  STATE_BINARY_CHANGED=1
  _npm_run_capture "$TARGET_VERSION"; rc=$?
  if [ "$rc" -ne 0 ]; then
    _err "npm exited $rc — because the gateway was never stopped, this box lost NO uptime from it"
    # v1.8.0: a FAILED npm can still have written a half-written tree (npm_half_new: package.json at the
    # target, the entry file gone). Leaving that on disk is how the next restart crash-loops, so it is
    # repaired through the normal rollback exactly as an incomplete SUCCESS is (rc 3 below).
    if [ "$(_measured_version)" = "$TARGET_VERSION" ] && ! _package_complete; then
      _err "npm exited $rc AND left the prefix measuring $TARGET_VERSION with an INCOMPLETE package (${SUP_ENTRY:-package.json} missing) — the half-written tree must be repaired, not left on disk"
      return 3
    fi
    return 1
  fi
  v="$(_measured_version)"
  if [ "$v" != "$TARGET_VERSION" ]; then
    _err "npm reported success but the prefix MEASURES '${v:-nothing}', not $TARGET_VERSION — an exit code is a claim, not a result; nothing was stopped"
    return 1
  fi
  if ! _package_complete; then
    # The half-written tree IS on disk now. Returning 1 would refuse without repairing it (npm_half_new:
    # package.json at the target, the entry file gone). The rollback knows how to repair exactly this
    # (#21) because STATE_BINARY_CHANGED is already 1, so the caller routes it there with rc 3.
    _err "the prefix measures $v but the package is INCOMPLETE (${SUP_ENTRY:-package.json} missing) — the half-written tree must be repaired, not left on disk"
    return 3
  fi
  _ok "install-first proof met: the running gateway's prefix measures openclaw@$v and the package is complete"
  # A gateway that died while the files were rewritten: the down time starts NOW, and the
  # window below is what brings it back — this is the only way this order can cost uptime.
  # One missed 3 s probe is a gateway that is slow under npm load, not a dead one: probe again briefly first.
  local _try=1 _after
  while [ -n "$before_pid" ] && ! _healthz_ok && [ "$_try" -lt "${OC_ATOMIC_NEWGW_PROBES:-3}" ]; do _try=$((_try+1)); sleep 1; done
  if [ -n "$before_pid" ] && ! _healthz_ok; then
    _warn "the gateway stopped answering during the install — the down time starts now and the window below restarts it on the complete package"
    DOWN_STARTED="$(_now)"
    # Only when it WAS answering before the install AND a different process now runs it: a gateway already dark,
    # or the same old process that is merely slow, did not run the new build and the old build may still go back.
    _after="$(_gateway_pid)"
    if [ -n "$was_up" ] && [ -n "$_after" ] && [ "$_after" != "$before_pid" ]; then NEW_GATEWAY_RAN=1
    else _warn "the gateway pid did not change ($before_pid -> ${_after:-none}): not treating it as a new-build run"; fi
  fi
  return 0
}

# ── v1.8.0 THE STOP GUARD. Refuse to stop the gateway unless the target build's
# ── package.json under the running gateway's prefix ALREADY shows the target version
# ── (SKILL.md section 7 rule 1). For --rebind-workspaces (no install) it does not apply.
_require_target_installed_before_stop() {
  local v mode="${1:-}"
  if [ "$mode" = "rebind" ]; then
    _say "stop guard: --rebind-workspaces installs nothing — the install-first rule does not apply"
    return 0
  fi
  if [ "$ALLOW_STOP_BEFORE_INSTALL" = "1" ]; then
    _warn "OC_ATOMIC_ALLOW_STOP_BEFORE_INSTALL=1: proceeding to stop the gateway before openclaw@$TARGET_VERSION is installed — the down time starts at the stop, not at the install"
    return 0
  fi
  v="$(_measured_version)"
  if [ "$v" = "$TARGET_VERSION" ] && _package_complete; then
    _ok "stop guard: the gateway's prefix already carries openclaw@$TARGET_VERSION (measured, package complete) — the gateway may be stopped"
    return 0
  fi
  _err "REFUSING TO STOP THE GATEWAY: the running gateway's prefix measures '${v:-nothing}', not $TARGET_VERSION (SKILL.md section 7 rule 1: install first, stop second). The gateway keeps serving."
  return 1
}

# ── PROVE the quiesce. An absent process is a claim; a config that stops
# ── changing is the measurement, because the once-a-minute writer is the actual
# ── thing that would revert the migration.
_prove_quiesced() {
  local pid sha_a sha_b
  pid="$(_gateway_pid)"
  if [ -n "$pid" ]; then
    _err "a gateway process is STILL RUNNING (pid present) after the stop — refusing to rewrite a live config"
    return 1
  fi
  if [ "$QUIESCE_PROOF_SECONDS" -le 0 ]; then
    _warn "quiesce proof window disabled (OC_ATOMIC_QUIESCE_PROOF_SECONDS=$QUIESCE_PROOF_SECONDS) — the once-a-minute writer was NOT proven stopped"
    return 0
  fi
  sha_a="$(_config_sha)"
  _say "proving the once-a-minute config writer has stopped (${QUIESCE_PROOF_SECONDS}s window)..."
  sleep "$QUIESCE_PROOF_SECONDS"
  sha_b="$(_config_sha)"
  if [ -z "$sha_a" ] || [ -z "$sha_b" ]; then
    _err "could not hash the config to prove quiescence — no shasum/sha256sum available. UNDETERMINED, not clear."
    return 1
  fi
  if [ "$sha_a" != "$sha_b" ]; then
    _err "the config CHANGED during the quiesce window — something is still writing it. Refusing."
    return 1
  fi
  _ok "config unchanged across ${QUIESCE_PROOF_SECONDS}s — the writer is stopped"
  return 0
}

_start_gateway() {
  case "$SUPERVISOR" in
    launchd)
      local plist="$HOME/Library/LaunchAgents/$GATEWAY_LABEL.plist"
      if [ ! -f "$plist" ]; then
        _err "no LaunchAgent plist at $plist — cannot bootstrap the gateway back"
        return 1
      fi
      # The exit code is a claim, not the result: bootstrap can exit non-zero
      # (e.g. 5) while the job really did load. _prove_started measures it.
      launchctl bootstrap "gui/$UIDN" "$plist" >/dev/null 2>&1
      ;;
    docker) local c; c="$(_docker_ctr)" && docker start "$c" >/dev/null 2>&1 || return 1 ;;
    none)   return 0 ;;
  esac
  return 0
}

# One tick of the rollback's "put the gateway back" loop. rc 0 ONLY when the job
# is loaded, has a pid, and /healthz answers 200 -- each earlier miss does the
# one corrective action for that miss and returns 1 so _poll re-checks.
_restore_gateway_step() {
  case "$SUPERVISOR" in
    launchd)
      if ! _job_loaded "$GATEWAY_LABEL"; then
        launchctl bootstrap "gui/$UIDN" "$HOME/Library/LaunchAgents/$GATEWAY_LABEL.plist" >/dev/null 2>&1
        return 1
      fi
      if [ -z "$(_gateway_pid)" ]; then
        launchctl kickstart "gui/$UIDN/$GATEWAY_LABEL" >/dev/null 2>&1
        return 1
      fi
      ;;
    docker)
      if ! _gateway_loaded; then
        local c
        c="$(_docker_ctr)" && docker start "$c" >/dev/null 2>&1
        return 1
      fi
      ;;
  esac
  _healthz_ok
}

# Put back the gateway the rollback stopped, and PROVE it. A bootstrap exit code
# is a claim; loaded + pid + /healthz 200 is the result -- and it must still hold
# after SETTLE_SECONDS. One good moment is not proof: a bootout that outlived
# BOOTOUT_TIMEOUT is still tearing down, answers healthy until it lands, and then
# removes the job (the box goes dark after we claimed success). If the job did not
# hold, loop: the step re-bootstraps it. Bounded at 3 attempts.
_restore_gateway() {
  local attempt=0 pid_a pid_b l h p
  if [ "$SUPERVISOR" = "launchd" ] && [ ! -f "$HOME/Library/LaunchAgents/$GATEWAY_LABEL.plist" ]; then
    _err "no LaunchAgent plist at $HOME/Library/LaunchAgents/$GATEWAY_LABEL.plist — cannot bootstrap the gateway back"
    return 1
  fi
  local hwait="$HEALTH_TIMEOUT"
  # the NEW build may still be migrating agent databases: wait as long as a forward start would, not the flat rollback wait.
  # --rebind-workspaces: the same installed gateway is restarted on a slow-booting box (2026-12-31: 23 agents, 60s proved
  # nothing while /healthz answered 200 minutes later), so it gets the scaled wait too.
  if [ "$NEW_GATEWAY_RAN" = "1" ] || [ "$MODE" = "rebind" ]; then hwait="$(_health_forward_seconds)"; fi
  while [ "$attempt" -lt 3 ]; do
    attempt=$((attempt+1))
    if _poll "$hwait" _restore_gateway_step; then
      _down_mark_serving   # the step just proved /healthz 200: the outage ends HERE, not after the settle hold below
      pid_a="$(_gateway_pid)"
      if [ "$SETTLE_SECONDS" -gt 0 ]; then
        _say "gateway answered (pid ${pid_a:-none}); holding ${SETTLE_SECONDS}s to prove an earlier, slower bootout cannot still remove it..."
        sleep "$SETTLE_SECONDS"
      else
        _warn "rollback settle window disabled (OC_ATOMIC_SETTLE_SECONDS=0) — 'still up' was NOT proven"
      fi
      pid_b="$(_gateway_pid)"
      if _gateway_loaded && [ -n "$pid_b" ] && [ "$pid_a" = "$pid_b" ] && _healthz_ok; then
        _ok "gateway PROVEN back and HELD ${SETTLE_SECONDS}s: $SUPERVISOR state loaded, pid $pid_b, /healthz 200"
        return 0
      fi
      _warn "gateway did not hold through the settle window (pid ${pid_a:-none} -> ${pid_b:-none}) — re-loading (attempt $attempt of 3)"
    else
      break
    fi
  done
  l=no; h=no
  _gateway_loaded && l=yes
  _healthz_ok && h=yes
  p="$(_gateway_pid)"
  _err "gateway NOT proven back (job loaded: $l; pid: ${p:-none}; /healthz 200: $h; attempts: $attempt; per-attempt wait ${hwait}s)"
  return 1
}

_restore_selfheal() {
  [ "$STATE_SELFHEAL_BOOTED_OUT" = "1" ] || return 0
  local plist="$HOME/Library/LaunchAgents/$SELFHEAL_LABEL.plist"
  if [ -f "$plist" ]; then
    # bootstrap while the earlier bootout is still tearing down fails, so retry
    # until launchd actually reports the job loaded -- not until bootstrap exits 0.
    if _poll "$HEALTH_TIMEOUT" _selfheal_rearm_step; then
      STATE_SELFHEAL_BOOTED_OUT=0
      _ok "self-heal agent $SELFHEAL_LABEL back and loaded"
      return 0
    fi
    _warn "self-heal agent $SELFHEAL_LABEL is NOT loaded after bootstrap. Re-run platform/mac/service-selfheal/install-service-remediate.sh"
  else
    _warn "self-heal plist $plist is gone — could not re-arm $SELFHEAL_LABEL. Re-run platform/mac/service-selfheal/install-service-remediate.sh"
  fi
  return 1
}
_selfheal_rearm_step() {
  _job_loaded "$SELFHEAL_LABEL" && return 0
  launchctl bootstrap "gui/$UIDN" "$HOME/Library/LaunchAgents/$SELFHEAL_LABEL.plist" >/dev/null 2>&1
  _job_loaded "$SELFHEAL_LABEL"
}

# ─────────────────────────────────────────────────────────────────────────────
# THE OPENCLAW MAC APP (v1.5.0)
# ─────────────────────────────────────────────────────────────────────────────
# /Applications/OpenClaw.app runs a child, `openclaw-node-worker`, that opens <root>/state/openclaw.sqlite.
# Doctor needs that database to itself, and the worker sometimes holds it READ-WRITE (lsof mode u): the
# 2026-12-06 roll of the operator Mac exited 78 on exactly that ("holder pid ... is not a bare openclaw CLI").
# Tolerating a read-only worker (_benign_app_reader) is not enough, so on a launchd box the app is QUIT for
# the window, BEFORE the gateway is booted out (the app can start the gateway again if it sees it down), and
# REOPENED at the end on every path: success, rollback and keep-new-binary. The app is found by its own
# executable (<bundle>/Contents/MacOS/OpenClaw, this user's uid), never by a name pattern. Quit = a bounded
# AppleScript `quit` (the app's own clean shutdown, which is also when Sparkle installs a staged app update);
# if it is still there after 20s, SIGTERM to that exact pid with its start time re-checked first. Its workers
# that outlive it get the same treatment. Before the app is reopened, a running Sparkle `Autoupdate` for this
# app is given up to OC_ATOMIC_APP_TIMEOUT seconds to finish, so the app comes back on its new version.
# A failure to quit is a WARNING: the state-database holder check before doctor still decides. A failure to
# reopen is a WARNING with the command to run: the gateway, not the app, decides whether the box is up.

# One line per process of this user: pid<TAB>ppid<TAB>args. Only the argument vector is read.
_app_ps() {
  ps -axo pid=,ppid=,uid=,args= 2>/dev/null | awk -v u="$UIDN" '
    $1 ~ /^[0-9]+$/ && $3 == u { p=$1; q=$2; $1=""; $2=""; $3=""; sub(/^ +/, ""); print p "\t" q "\t" $0 }'
}
# "<pid><TAB><bundle path>" of the running OpenClaw app main process, or nothing.
_app_main() {
  _app_ps | awk -F'\t' '{ i=index($3, "/OpenClaw.app/Contents/MacOS/OpenClaw"); r=substr($3, i+37)
    if (i > 0 && (r == "" || substr(r,1,1) == " ")) { print $1 "\t" substr($3, 1, i+12); exit } }'
}
_app_running() { [ -n "$(_app_main)" ]; }
# pids of the app's openclaw-node-worker children (parent $1).
_app_workers() {
  _app_ps | awk -F'\t' -v pp="$1" '$2 == pp { split($3, a, " "); n=a[1]; sub(/.*\//, "", n); if (n == "openclaw-node-worker") print $1 }'
}
# pids of a running Sparkle installer for this app.
_app_sparkle() {
  _app_ps | awk -F'\t' -v id="$APP_BUNDLE_ID" 'index($3, "/Sparkle.framework/") && index($3, "/Autoupdate " id) { print $1 }'
}
_app_sparkle_gone() { [ -z "$(_app_sparkle)" ]; }
# CFBundleShortVersionString of bundle $1, or nothing.
_app_version() {
  [ -n "$1" ] && [ -f "$1/Contents/Info.plist" ] || return 0
  python3 -I -c 'import plistlib,sys
try:
    print(plistlib.load(open(sys.argv[1], "rb")).get("CFBundleShortVersionString") or "")
except Exception:
    pass' "$1/Contents/Info.plist" 2>/dev/null || true
}
# SIGTERM pid $1 only while its start time is still $2 (a recycled pid is never signalled); SIGKILL if it survives.
_term_by_identity() {
  local pid="$1" start="$2"
  [ -n "$start" ] && [ "$(_lease_start "$pid")" = "$start" ] || return 0
  kill -TERM "$pid" 2>/dev/null
  _poll 10 _pid_gone "$pid" && return 0
  [ "$(_lease_start "$pid")" = "$start" ] && kill -KILL "$pid" 2>/dev/null
  _poll 3 _pid_gone "$pid"
}

# Dec 19 2026 (a client roll): the app Sparkle-updated itself to 2026.12.15 mid-roll while the gateway was
# 2026.12.8 and then refused to connect. On every launch the app copies ITS OWN key autoUpdateEnabled (missing =
# on) into SUEnableAutomaticChecks / SUAutomaticallyUpdate, so setting only the two Sparkle keys never sticks:
# all three are set to false, and only while the app is QUIT (a running app rewrites its preferences on exit).
APP_AUTOUPDATE_KEYS="autoUpdateEnabled SUEnableAutomaticChecks SUAutomaticallyUpdate"
_app_autoupdate_off() {   # the app must not be running
  local k bad=0
  command -v defaults >/dev/null 2>&1 || { _warn "the OpenClaw app's auto-update was NOT turned off: \`defaults\` is not available"; return 0; }
  for k in $APP_AUTOUPDATE_KEYS; do defaults write "$APP_BUNDLE_ID" "$k" -bool false >/dev/null 2>&1 || bad=1; done
  if [ "$bad" = "1" ]; then _warn "the OpenClaw app's auto-update keys could not all be written (defaults write $APP_BUNDLE_ID: $APP_AUTOUPDATE_KEYS)"; else _ok "OpenClaw app auto-update turned off while the app is quit ($APP_AUTOUPDATE_KEYS = false in $APP_BUNDLE_ID)"; fi
}
# rc 0 when all three keys read back as false.
_app_autoupdate_is_off() {
  local k v
  for k in $APP_AUTOUPDATE_KEYS; do
    v="$(defaults read "$APP_BUNDLE_ID" "$k" 2>/dev/null)"
    [ "$v" = "0" ] || return 1
  done
}
_app_autoupdate_verify() {   # <where>
  if _app_autoupdate_is_off; then _ok "OpenClaw app auto-update verified OFF $1 (all three keys read false)"
  else _warn "the OpenClaw app's auto-update is NOT off $1 (the app turned a key back on): quit the app, then run: for k in $APP_AUTOUPDATE_KEYS; do defaults write $APP_BUNDLE_ID \$k -bool false; done"; fi
}

# Quit the app if it runs. rc 0 = not running (now); rc 1 = it could not be stopped (warned).
_app_stop() {
  local where="$1" line pid bundle start w ws="" tmp
  [ "$SUPERVISOR" = "launchd" ] || return 0
  line="$(_app_main)"
  if [ -z "$line" ]; then
    [ "$STATE_APP_STOPPED" = "1" ] || _say "OpenClaw app: not running ($where) - nothing to quit, nothing to reopen"
    _app_autoupdate_off && _app_autoupdate_verify "(app not running)"
    return 0
  fi
  pid="${line%%	*}"; bundle="${line#*	}"
  start="$(_lease_start "$pid")"
  for w in $(_app_workers "$pid"); do ws="$ws $w:$(_lease_start "$w" | tr ' ' '_')"; done
  if [ "$STATE_APP_STOPPED" != "1" ]; then
    APP_BUNDLE="$bundle"; APP_VERSION_BEFORE="$(_app_version "$bundle")"
  else
    _warn "the OpenClaw app is running AGAIN ($where; pid $pid) - quitting it again"
  fi
  STATE_APP_STOPPED=1          # set BEFORE the quit it undoes: every exit path from here reopens the app
  _say "quitting the OpenClaw app for the upgrade window ($where): pid $pid, ${bundle}, version ${APP_VERSION_BEFORE:-unknown}; its openclaw-node-worker opens the state database doctor needs to itself"
  tmp="$(mktemp "${TMPDIR:-/tmp}/oc-app-quit.XXXXXX" 2>/dev/null)" || tmp=/dev/null
  _run_bounded 20 "$tmp" osascript -e "tell application id \"$APP_BUNDLE_ID\" to quit" >/dev/null 2>&1 || true
  [ "$tmp" = /dev/null ] || rm -f "$tmp"
  if ! _poll 20 _pid_gone "$pid"; then
    _warn "the OpenClaw app (pid $pid) did not quit on request within 20s - sending SIGTERM to that exact process"
    _term_by_identity "$pid" "$start"
  fi
  if ! _pid_gone "$pid"; then
    _warn "the OpenClaw app (pid $pid) is STILL running - the state-database holder check before doctor decides"
    return 1
  fi
  for w in $ws; do
    _pid_gone "${w%%:*}" && continue
    _warn "the app's openclaw-node-worker pid ${w%%:*} outlived the app - stopping that exact process"
    _term_by_identity "${w%%:*}" "$(printf '%s' "${w#*:}" | tr '_' ' ')"
  done
  _ok "OpenClaw app quit (pid $pid${ws:+, worker(s)$(for w in $ws; do printf ' %s' "${w%%:*}"; done) gone}); it is reopened when this run ends"
  _app_autoupdate_off
  return 0
}

# Reopen the app this run quit, after Sparkle has finished any staged update. Never fails the run.
_app_restore() {
  local sp line v
  [ "$STATE_APP_STOPPED" = "1" ] || return 0
  STATE_APP_STOPPED=0
  sp="$(_app_sparkle | tr '\n' ' ')"
  if [ -n "$sp" ]; then
    _say "Sparkle is installing the staged OpenClaw app update (pid ${sp% }) - waiting up to ${APP_TIMEOUT}s before reopening the app"
    _poll "$APP_TIMEOUT" _app_sparkle_gone || _warn "Sparkle (pid ${sp% }) is still running after ${APP_TIMEOUT}s - reopening the app anyway"
  fi
  if ! _app_running; then
    open -b "$APP_BUNDLE_ID" >/dev/null 2>&1 || { [ -n "$APP_BUNDLE" ] && open "$APP_BUNDLE" >/dev/null 2>&1; }
    _poll 30 _app_running
  fi
  line="$(_app_main)"
  if [ -z "$line" ]; then
    APP_REPORT="NOT reopened (was ${APP_VERSION_BEFORE:-unknown}) - open it by hand: open -b $APP_BUNDLE_ID"
    _warn "the OpenClaw app did NOT come back - open it by hand: open -b $APP_BUNDLE_ID"
    return 1
  fi
  v="$(_app_version "${line#*	}")"
  APP_REPORT="reopened (pid ${line%%	*}): ${APP_VERSION_BEFORE:-unknown} -> ${v:-unknown}"
  _ok "OpenClaw app $APP_REPORT"
  sleep "${OC_ATOMIC_APP_SETTLE_SECONDS:-3}"   # the app copies its own key into the Sparkle keys at launch: read AFTER it ran
  _app_autoupdate_verify "after the relaunch"
  return 0
}

# ORDER P3 (Dec 8, audit P10#28): after the gateway was restarted by this upgrade, LOOK at the app, not
# just the exit code. The app broke twice on Dec 8 and sat on openclaw.ai's "Log in" page while every
# server signal was green. Prints one [MAC-APP] line; never changes the upgrade's result.
_mac_app_check() {
  [ "$SUPERVISOR" = "launchd" ] || return 0
  [ "${OPENCLAW_MAC_APP_CHECK:-1}" = "0" ] && return 0
  local chk="${OC_ROOT_DIR:-$HOME/.openclaw}/scripts/service-selfheal/mac-app-check.sh" v
  [ -f "$chk" ] || chk="$SCRIPT_DIR/../platform/mac/service-selfheal/mac-app-check.sh"
  [ -f "$chk" ] || { _warn "the Mac app was NOT checked after the gateway restart (mac-app-check.sh not found); look at the app window yourself"; return 0; }
  v="$(sh "$chk" 2>/dev/null | head -1)"
  case "$v" in
    "APP STUCK") _err "MAC APP STUCK: the OpenClaw app's dashboard window was refused (code=4008) and is showing the public login page - click \"Log in\" on it (no password needed). Check: sh $chk" ;;
    "APP OK")    _ok "Mac app OK after the gateway restart (no refused dashboard connection since it)" ;;
    *)           _warn "the Mac app could NOT be checked from the log after the gateway restart - look at the app window yourself (sh $chk)" ;;
  esac
  return 0
}

# ── Prove the gateway STAYED up. A pid at t0 proves it launched; the same pid
# ── still there at t0+N proves it did not exit 78 and get respawned. The
# ── crash-loop period is ~11s, so the default window spans at least two.
_prove_started() {
  local pid_a pid_b
  [ "$SUPERVISOR" = "none" ] && { _ok "no supervisor — nothing to prove started"; return 0; }
  sleep 3
  pid_a="$(_gateway_pid)"
  if [ -z "$pid_a" ]; then
    _err "the gateway did NOT come up (no pid after start)"
    return 1
  fi
  # v1.8.0 THE DOWN-TIME CLOCK ENDS HERE, not after the stability window. The rule is stop -> FIRST
  # /healthz 200; the stability hold below (STABILITY_SECONDS, 25s by default) runs AFTER the gateway is
  # already answering, so closing the clock at the end of it would report ~30s more outage than the box
  # had. This probe only closes the clock: a miss here changes nothing (the proof below still decides).
  local hw; hw="$(_health_forward_seconds)"
  _poll "$hw" _healthz_ok && _down_mark_serving
  if [ "$STABILITY_SECONDS" -le 0 ]; then
    _warn "stability window disabled (OC_ATOMIC_STABILITY_SECONDS=$STABILITY_SECONDS) — 'stayed up' was NOT proven"
  else
    _say "proving the gateway STAYS up (${STABILITY_SECONDS}s, pid=$pid_a)..."
    sleep "$STABILITY_SECONDS"
    pid_b="$(_gateway_pid)"
    if [ -z "$pid_b" ]; then
      _err "the gateway DIED during the stability window — it came up and then exited"
      return 1
    fi
    if [ "$pid_a" != "$pid_b" ]; then
      _err "the gateway pid CHANGED during the stability window ($pid_a -> $pid_b) — that is the crash-loop signature (exit 78 + KeepAlive respawn), not a healthy start"
      return 1
    fi
  fi
  # A stable pid is a process, not a service: require it to ANSWER, same as the rollback.
  if ! _poll "$hw" _healthz_ok; then
    _err "the gateway is up (pid $(_gateway_pid)) but GET /healthz never answered 200 within ${hw}s"
    return 1
  fi
  # v1.8.0: idempotent — the clock was already closed by the first-200 probe just above; this keeps
  # the old call site working if that probe is ever removed.
  _down_mark_serving
  _ok "gateway up, stable and answering /healthz 200 (pid $(_gateway_pid))"
  return 0
}

# ── Epoch seconds a process started (ps etime is [[dd-]hh:]mm:ss on macOS and Linux), and
# ── the epoch a file's inode last changed (GNU stat -c %Z, then BSD stat -f %c). "" on any failure.
_proc_start_epoch() {
  local e d=0 a b c secs
  e="$(ps -o etime= -p "$1" 2>/dev/null | tr -d '[:space:]')"
  case "$e" in ''|*[!0-9:-]*) return 1 ;; esac
  case "$e" in *-*) d="${e%%-*}"; e="${e#*-}" ;; esac
  IFS=: read -r a b c <<<"$e"
  if [ -n "$c" ]; then secs=$((10#$a*3600 + 10#$b*60 + 10#$c)); else secs=$((10#$a*60 + 10#$b)); fi
  printf '%s' "$(( $(date +%s) - 10#$d*86400 - secs ))"
}
_file_ctime() { stat -c %Z "$1" 2>/dev/null || stat -f %c "$1" 2>/dev/null; }  # GNU first: on GNU, `stat -f %c` succeeds with filesystem info

# ── CAN015: success means the GATEWAY PROCESS runs the target, not that some
# ── openclaw on PATH reports it. The package the supervisor launches must measure
# ── the target now, and (launchd) the live pid's command line must be that very
# ── launch path. (ps -o args= shows arguments only; the environment is never read.)
_prove_gateway_on_target() {
  local v pid args
  v="$(_measured_version)"
  if [ "$v" != "$TARGET_VERSION" ]; then
    _err "the package the gateway launches measures '${v:-nothing}', not $TARGET_VERSION"
    return 1
  fi
  pid="$(_gateway_pid)"
  # No pid, no proof: never claim "gateway pid  runs ..." for a process nobody identified.
  if [ -z "$pid" ]; then _err "no gateway process is identified (supervisor: $SUPERVISOR) - cannot prove it runs the target"; return 1; fi
  if ! _healthz_ok; then _err "/healthz did not answer 200"; return 1; fi
  if [ "$SUPERVISOR" = "launchd" ] && [ -n "$SUP_ENTRY" ]; then
    args="$(ps -o args= -p "$pid" 2>/dev/null)"
    if [ -z "$args" ]; then
      _warn "could not read the gateway process arguments (pid ${pid:-none}); package version and /healthz are the evidence"
    else
      case "$args" in
        *"$SUP_ENTRY"*) ;;
        *) _err "the live gateway (pid $pid) was not launched from $SUP_ENTRY"; return 1 ;;
      esac
    fi
  fi
  # A gateway started BEFORE the package on disk was (re)installed still runs the old code even
  # though its args, the package.json version and /healthz all look right (in-place `npm i -g`
  # with no restart). So the pid must have started no earlier than the package's last change.
  if [ -n "$SUP_PKG_ROOT" ]; then
    local started changed
    started="$(_proc_start_epoch "$pid")"; changed="$(_file_ctime "$SUP_PKG_ROOT/package.json")"
    if [ -z "$started" ] || [ -z "$changed" ]; then
      _err "cannot compare the gateway start time (pid $pid: '${started:-?}') with the package change time ('${changed:-?}'); not proven"
      return 1
    fi
    # 2s slack: etime is whole seconds, so the derived start can be a second early.
    if [ $((started + 2)) -lt "$changed" ]; then
      _err "the live gateway (pid $pid) started before $SUP_PKG_ROOT/package.json last changed - it predates the installed build"
      return 1
    fi
  fi
  _ok "gateway pid $(_gateway_pid) runs $SUP_PKG_ROOT at $v (target $TARGET_VERSION), /healthz 200"
  return 0
}

# ─────────────────────────────────────────────────────────────────────────────
# STATE-DATABASE HOLDERS (fleet-roll error #18) AND DOCTOR (error #16)
# ─────────────────────────────────────────────────────────────────────────────
# #18: a stale `openclaw` CLI from an earlier run (a hung status / config validate /
# memory command) still holds <root>/state/openclaw.sqlite open. The new gateway
# then refuses to start ("undergoing offline maintenance") and doctor refuses to
# take maintenance ("An agent database is in use"). Only a bare CLI that started
# BEFORE this run is ever stopped; see _reap_state_holders for what is never touched.
# #16: the new gateway refuses an agent database at schema 24, and only
# `doctor --fix` migrates it (see the header). Doctor needs the gateway stopped and
# no other holder, which is exactly the window this script already owns.
# Both apply to the launchd supervisor only; a docker install keeps its state inside
# the container, where nothing here can see it, and is left exactly as before.

_pid_gone() { ! kill -0 "$1" 2>/dev/null; }

# Prints the subcommand word (e.g. "doctor") and returns 0 ONLY when $1 is a bare
# openclaw CLI invocation: `openclaw <word> ...`, or `node <...>/openclaw[.mjs|/dist/*.js]
# <word> ...`. Anything else returns 1 and prints nothing: a gateway or node-host service
# or other long-running / interactive subcommand, the OpenClaw app (*.app), an unparseable
# command line, or any process that is not openclaw. Only ps's argument vector is read
# (never the environment), and only the subcommand word is ever printed.
_cli_holder_subcommand() (
  local args tok seen=0 sub=""
  args="$(ps -o args= -p "$1" 2>/dev/null)"
  [ -n "$args" ] || exit 1
  case "$args" in *.app/*|*.app\ *) exit 1 ;; esac
  set -f
  for tok in $args; do
    if [ "$seen" = "0" ]; then
      case "$tok" in
        -*) ;;                                        # a runtime flag, e.g. node --max-old-space-size=4096
        node|*/node|nodejs|*/nodejs) ;;               # the runtime hosting the CLI
        openclaw|*/openclaw|*/openclaw.mjs|*/openclaw/dist/*.js|*/openclaw/dist/*.mjs) seen=1 ;;
        *) exit 1 ;;
      esac
      continue
    fi
    case "$tok" in -*) continue ;; esac
    sub="$tok"
    break
  done
  case "$sub" in
    ''|*[!a-z0-9-]*) exit 1 ;;
    gateway|node|daemon|acp|mcp|tui|chat|terminal|attach|connect|dashboard|proxy|worker|onboard|configure|browser|voicecall|webhooks|resume) exit 1 ;;
  esac
  printf '%s' "$sub"
)

# Pids holding the shared state database (or its -wal/-shm) open, one per line.
# rc 0 = measured (the list may be empty); rc 2 = could not measure (no lsof). An
# unmeasurable state is NOT "nobody holds it".
_state_holders() {
  local f
  command -v lsof >/dev/null 2>&1 || return 2
  for f in "$OC_ROOT_DIR/state/openclaw.sqlite" "$OC_ROOT_DIR/state/openclaw.sqlite-wal" "$OC_ROOT_DIR/state/openclaw.sqlite-shm"; do
    [ -e "$f" ] && lsof -t "$f" 2>/dev/null
  done | sort -u | grep -E '^[0-9]+$'
  return 0
}

# v1.4.0: a Mac that runs the OpenClaw desktop app has one more holder that can never be cleared: the
# app's own child `openclaw-node-worker` opens state/openclaw.sqlite READ-ONLY and the app respawns it
# about 10 s after it is stopped, so the "before doctor" gate refused and rolled the whole upgrade back
# on every such Mac. rc 0 ONLY for exactly that process: it is named openclaw-node-worker, an
# OpenClaw.app main process is among its ancestors, and lsof shows access mode r on the main database
# file (the -wal/-shm files are opened read-write even by a reader, so they are not the test). It is
# tolerated and logged by the callers, never signalled; anything else keeps the existing rules.
_benign_app_reader() {
  local pid="$1" p="$1" n=0 mode
  case "$(ps -o comm= -p "$pid" 2>/dev/null | sed 's/^ *//;s/ *$//')" in
    openclaw-node-worker|*/openclaw-node-worker) ;;
    *) return 1 ;;
  esac
  mode="$(lsof -F fan -p "$pid" 2>/dev/null \
    | awk -v want="$OC_ROOT_DIR/state/openclaw.sqlite" '/^a/{a=substr($0,2)} /^n/{ if (substr($0,2)==want) print a }' \
    | sort -u | tr -d '\n')"
  [ "$mode" = "r" ] || return 1
  while [ "$n" -lt 16 ]; do
    p="$(_lease_ppid "$p")"
    case "$p" in ''|*[!0-9]*) return 1 ;; esac
    [ "$p" -gt 1 ] || return 1
    case "$(ps -o args= -p "$p" 2>/dev/null)" in */OpenClaw.app/Contents/MacOS/OpenClaw*) return 0 ;; esac
    n=$((n+1))
  done
  return 1
}

# Stop the STALE bare `openclaw` CLI processes that hold the state database, and log
# each one. A holder is left alone unless ALL of these hold: it is a bare openclaw CLI
# (_cli_holder_subcommand), it is not this process or one of its parents, it is not the
# gateway pid, and it started clearly BEFORE this run (2s slack: etime is whole seconds).
# SIGTERM first, SIGKILL only if it survives. rc 0 = nobody we can see holds the database
# afterwards (or lsof is missing: said so, not assumed clear), except the app's read-only worker
# (_benign_app_reader); rc 1 = someone else still does.
_reap_state_holders() {
  local where="$1" pids pid sub started gw anc p n rc left
  [ "$SUPERVISOR" = "launchd" ] || return 0
  pids="$(_state_holders)"; rc=$?
  if [ "$rc" -eq 2 ]; then
    _warn "lsof is not available - who holds $OC_ROOT_DIR/state/openclaw.sqlite ($where) is UNDETERMINED, not 'nobody'"
    return 0
  fi
  [ -n "$pids" ] || { _ok "no process holds the state database ($where)"; return 0; }
  anc=" $$ "; p="$$"; n=0
  while [ "$n" -lt 64 ]; do
    p="$(_lease_ppid "$p")"
    case "$p" in ''|*[!0-9]*) break ;; esac
    [ "$p" -gt 1 ] || break
    anc="$anc$p "; n=$((n+1))
  done
  gw="$(_gateway_pid)"
  for pid in $pids; do
    case "$anc" in *" $pid "*) _say "state-database holder pid $pid is this run or one of its parents - left alone"; continue ;; esac
    if [ -n "$gw" ] && [ "$pid" = "$gw" ]; then _say "state-database holder pid $pid is the gateway - left alone"; continue; fi
    if _benign_app_reader "$pid"; then
      _say "state-database holder pid $pid is the OpenClaw app's own openclaw-node-worker, holding the database READ-ONLY - tolerated, NOT stopped (the app respawns it) ($where)"
      continue
    fi
    sub="$(_cli_holder_subcommand "$pid")" || sub=""
    if [ -z "$sub" ]; then
      _say "state-database holder pid $pid is not a bare openclaw CLI (a service, the app, or another program) - left alone"
      continue
    fi
    started="$(_proc_start_epoch "$pid")"
    if [ -z "$started" ]; then
      _say "state-database holder pid $pid (openclaw $sub): start time unreadable - left alone"
      continue
    fi
    if [ $((started + 2)) -ge "$RUN_START_EPOCH" ]; then
      _say "state-database holder pid $pid (openclaw $sub) started during this run - left alone"
      continue
    fi
    kill -TERM "$pid" 2>/dev/null
    _poll 5 _pid_gone "$pid" || { kill -KILL "$pid" 2>/dev/null; _poll 3 _pid_gone "$pid"; }
    if _pid_gone "$pid"; then
      _ok "reaped stale openclaw CLI holder pid $pid (openclaw $sub, started $((RUN_START_EPOCH - started))s before this run; $where)"
    else
      _warn "stale openclaw CLI holder pid $pid (openclaw $sub) did not stop"
    fi
  done
  left=""
  for pid in $(_state_holders); do _benign_app_reader "$pid" || left="$left $pid"; done
  left="${left# }"
  if [ -n "$left" ]; then
    _warn "the state database is still held by pid(s): $left ($where)"
    return 1
  fi
  _ok "no process holds the state database ($where)"
  return 0
}

# Run a command with stdin from /dev/null, stdout+stderr into $2, and the whole process
# group killed after $1 seconds. rc 124 = timed out; 127 = could not start; otherwise the
# command's own exit code (a signal death is 128+signal).
# #24: with OC_BOUNDED_LOOP_RE and OC_BOUNDED_LOOP_N set, the command is also killed EARLY (rc 125)
# once one output line matching that regex has been printed N times (digits ignored, so a timestamp
# or a pid does not hide the repeat). That is a command spinning on the same error, and waiting out
# the whole bound for it would leave the box dark for nothing; a command that merely mentions an
# error once or twice is left to finish.
_run_bounded() {
  local t="$1" out="$2"
  shift 2
  # OC_BOUNDED_SCRATCH: a private folder that must not outlive the caller (see _rehearsal_step). `exec`, so the caller's $! is this runner.
  ${OC_BOUNDED_SCRATCH:+exec} python3 -I - "$t" "$out" "$@" <<'PY'
import os, re, shutil, signal, subprocess, sys, time
t, out, cmd = int(sys.argv[1]), sys.argv[2], sys.argv[3:]
scratch, caller, p = os.environ.pop("OC_BOUNDED_SCRATCH", ""), os.getppid(), None
lre, ln = os.environ.get("OC_BOUNDED_LOOP_RE", ""), int(os.environ.get("OC_BOUNDED_LOOP_N") or 0)
rx = re.compile(lre) if lre and ln > 0 else None

def reap():
    # A child in uninterruptible kernel sleep ignores SIGKILL: abandon it after 5 s so the bound still holds.
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass

def drop(*_):
    # Told to stop, or the caller was killed: the command goes first so it cannot write the folder again.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # the trap in the caller TERMs this runner again: never half-way
    if p is not None:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        reap()
    shutil.rmtree(scratch, ignore_errors=True)
    os._exit(143)

if scratch:
    signal.signal(signal.SIGTERM, lambda *_: drop())

def looping():
    seen = {}
    with open(out, "r", errors="replace") as fh:
        for line in fh:
            if rx.search(line):
                k = re.sub(r"[0-9]+", "#", line.strip())[:300]
                seen[k] = seen.get(k, 0) + 1
                if seen[k] >= ln:
                    return True
    return False

with open(out, "wb") as fh:
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as e:
        fh.write(("cannot start %s: %s\n" % (cmd[0], e.strerror)).encode())
        sys.exit(127)
    end = time.monotonic() + t
    while True:
        left = end - time.monotonic()
        try:
            rc = p.wait(timeout=max(0.0, min(1.0, left)))
            break
        except subprocess.TimeoutExpired:
            pass
        if scratch and os.getppid() != caller:
            drop()
        if rx is not None and looping():
            os.killpg(p.pid, signal.SIGKILL)
            reap()
            sys.exit(125)
        if left <= 0:
            os.killpg(p.pid, signal.SIGKILL)
            reap()
            sys.exit(124)
sys.exit(rc if rc >= 0 else 128 - rc)
PY
}

# Doctor output is advisory text, but mask anything shaped like a credential before it is logged.
_mask_secrets() {
  sed -E \
    -e 's/(sk|rk|pk|ghp|gho|ghs|xox[abprs]|AIza|ya29)[-_.A-Za-z0-9]{16,}/<masked>/g' \
    -e 's/([Tt]oken|[Kk]ey|[Ss]ecret|[Pp]assw(or)?d|[Aa]uthorization|[Bb]earer)([^[:space:]]{0,30})([=:][[:space:]]*|[[:space:]]+)[^[:space:]]+/\1\3\4<masked>/g'
}

# One line of JSON naming ONLY the model selection: agents.defaults.model (primary, fallbacks),
# the NAMES pinned in agents.defaults.models, and each agent's own model. NOCONFIG when there is
# no config, UNREADABLE when it cannot be parsed. Values are model names, never credentials.
_model_snapshot() {
  [ -f "$OC_CONFIG" ] || { printf 'NOCONFIG'; return 0; }
  OC_CFG="$OC_CONFIG" python3 -I -c 'import json,os
def nm(m):
    if isinstance(m, str):
        return {"primary": m, "fallbacks": []}
    if isinstance(m, dict):
        return {"primary": m.get("primary"), "fallbacks": m.get("fallbacks") or []}
    return None
try:
    c = json.load(open(os.environ["OC_CFG"]))
    a = c.get("agents") or {}
    d = a.get("defaults") or {}
    pins = d.get("models")
    ents = a.get("entries")
    if not isinstance(ents, dict):
        ents = dict((str(e.get("id", i)), e) for i, e in enumerate(a.get("list") or []) if isinstance(e, dict))
    print(json.dumps({"defaults": nm(d.get("model")),
                      "pins": sorted(pins) if isinstance(pins, dict) else None,
                      "agents": dict((k, nm(v.get("model"))) for k, v in ents.items() if isinstance(v, dict) and "model" in v)},
                     sort_keys=True))
except Exception:
    print("UNREADABLE")' 2>/dev/null || printf 'UNREADABLE'
}

# The full VALUES behind _model_snapshot (agents.defaults.model, agents.defaults.models, each agent's
# own model), saved before doctor so a doctor that changes them can be undone KEY BY KEY. The whole
# config cannot go back once doctor has run (_keep_new_binary): it carries doctor's own migration.
_model_values() {
  OC_CFG="$OC_CONFIG" python3 -I -c 'import json,os
try:
    a = json.load(open(os.environ["OC_CFG"])).get("agents") or {}
    d = a.get("defaults") or {}
    ents = a.get("entries")
    if not isinstance(ents, dict):
        ents = dict((str(e.get("id", i)), e) for i, e in enumerate(a.get("list") or []) if isinstance(e, dict))
    print(json.dumps({"model": d.get("model"), "models": d.get("models"),
                      "agents": dict((k, v["model"]) for k, v in ents.items() if isinstance(v, dict) and "model" in v)}))
except Exception:
    print("UNREADABLE")' 2>/dev/null || printf 'UNREADABLE'
}
# Write those values ($1 = _model_values output) back into the config, nothing else changed. rc 0 = written.
_model_put_back() {
  local staged="${OC_CONFIG}.atomic-staged.$$"
  [ "$1" != "UNREADABLE" ] || return 1
  OC_CFG="$OC_CONFIG" OC_SAVED="$1" python3 -I -c 'import json,os
s = json.loads(os.environ["OC_SAVED"])
c = json.load(open(os.environ["OC_CFG"]))
a = c.setdefault("agents", {})
d = a.setdefault("defaults", {})
def put(o, k, v):
    if v is None: o.pop(k, None)
    else: o[k] = v
put(d, "model", s["model"]); put(d, "models", s["models"])
ents = a.get("entries")
ents = list(ents.items()) if isinstance(ents, dict) else [(str(e.get("id", i)), e) for i, e in enumerate(a.get("list") or []) if isinstance(e, dict)]
for k, e in ents:
    if isinstance(e, dict): put(e, "model", s["agents"].get(k))
print(json.dumps(c, indent=2, ensure_ascii=False))' > "$staged" 2>/dev/null && [ -s "$staged" ] || { rm -f "$staged"; return 1; }
  # QC-ALLOW-NO-CHOWN: redirect through the existing inode — owner/group/mode preserved by construction.
  cat "$staged" > "$OC_CONFIG" 2>/dev/null; local rc=$?
  rm -f "$staged"
  return "$rc"
}

# Doctor refuses the audit-logs migration when the sanitized archive no longer matches its
# checkpoint, and there is no supported flag for it (vendor docs: "do not delete or rewrite
# archives"). The unsupported narrow repair is to drop ONLY the raw-archive checkpoint rows
# (exactly scope 'migration.legacy-audit-raw' in diagnostic_events of the shared state
# database) so doctor re-parses the raw archive and de-duplicates it by key. NEVER a LIKE:
# 'migration.legacy-audit' is the live coordination lease. The rows are saved first, the
# before/after counts are logged, and nothing is deleted while any process holds the database.
_repair_audit_checkpoint() {
  local db="$OC_ROOT_DIR/state/openclaw.sqlite" rows rc
  if [ ! -f "$db" ]; then
    _err "no state database at $db - there is no audit checkpoint to repair"
    return 1
  fi
  if ! _reap_state_holders "before the audit-checkpoint repair"; then
    _err "a process still holds the state database - refusing to edit it"
    return 1
  fi
  rows="$OC_ROOT_DIR/audit-checkpoint-rows-$(date +%Y%m%d-%H%M%S).json"
  OC_STATE_DB="$db" OC_ROWS_OUT="$rows" python3 -I - <<'PY'
import json, os, sqlite3, sys
SCOPE = "migration.legacy-audit-raw"
db, out = os.environ["OC_STATE_DB"], os.environ["OC_ROWS_OUT"]
try:
    con = sqlite3.connect(db, timeout=15)
    cur = con.execute("SELECT * FROM diagnostic_events WHERE scope = ?", (SCOPE,))
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, [v if v is None or isinstance(v, (int, float, str)) else repr(v) for v in r])) for r in cur.fetchall()]
    if not rows:
        print("    | no rows with scope %s - nothing to delete" % SCOPE)
        sys.exit(3)
    with os.fdopen(os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as fh:
        json.dump(rows, fh)
    deleted = con.execute("DELETE FROM diagnostic_events WHERE scope = ?", (SCOPE,)).rowcount
    con.commit()
    left = con.execute("SELECT COUNT(*) FROM diagnostic_events WHERE scope = ?", (SCOPE,)).fetchone()[0]
    print("    | scope %s: rows before=%d deleted=%d after=%d (saved to %s)" % (SCOPE, len(rows), deleted, left, out))
    sys.exit(0 if left == 0 else 1)
except Exception as e:
    print("    | audit checkpoint repair failed: %s: %s" % (type(e).__name__, e))
    sys.exit(1)
PY
  rc=$?
  [ "$rc" -eq 0 ]
}

# ─────────────────────────────────────────────────────────────────────────────
# FTS5 REPAIR BEFORE DOCTOR (v1.4.0; measured 2026-10-29 on several Macs)
# ─────────────────────────────────────────────────────────────────────────────
# Node 26.13 ships SQLite 3.54, whose PRAGMA integrity_check flags FTS5 inverted indexes
# (memory_index_chunks_fts, session_transcript_fts) in agents/<id>/agent/openclaw-agent.sqlite.
# `doctor --fix` then refuses at media-persistence and the whole upgrade rolled back. FTS5's own
# 'rebuild' command regenerates ONLY the index, from the table's own content. Runs under the SAME
# node `openclaw doctor` will use (the supervisor's node is first on PATH, see _resolve_supervisor_install).
# Every openclaw-agent.sqlite under <root>/agents and openclaw.sqlite under <root>/state gets
# PRAGMA integrity_check:
#   - clean: untouched;
#   - every finding is an FTS5 finding: those tables (and only those) are rebuilt inside one
#     transaction, integrity_check runs again INSIDE it (not ok -> rollback), and once more after the
#     commit;
#   - ANY other finding: nothing is touched, it is reported, and doctor decides;
#   - a database that cannot be opened/checked: reported UNCHECKED (doctor decides), never "clean".
# No database is copied or deleted. Output is paths, table names and counts only.
IFS= read -r -d '' JS_FTS_REPAIR <<'JS_FTS5'
const {DatabaseSync} = require('node:sqlite');
const fs = require('fs'), path = require('path');
const root = process.argv[process.argv.length - 1];
// v1.10.0 OC_FTS_CHECK_ONLY=1: the pre-stop scan. Read-only connections, nothing rebuilt, every non-ok database is DIRTY.
const CHECK_ONLY = process.env.OC_FTS_CHECK_ONLY === '1';
const names = new Set(['openclaw-agent.sqlite', 'openclaw.sqlite']);
const FTS = [/^malformed inverted index for FTS5 table (?:main\.)?([A-Za-z0-9_]+)$/,
             /^fts5: corruption .* table "([A-Za-z0-9_]+)"$/];
const files = [];
function walk(d) {
  let es; try { es = fs.readdirSync(d, {withFileTypes: true}); } catch (e) { return; }
  for (const e of es) {
    const p = path.join(d, e.name);
    if (e.isSymbolicLink()) continue;
    if (e.isDirectory()) { if (e.name !== 'node_modules' && !e.name.includes('update-captures')) walk(p); }
    else if (names.has(e.name)) files.push(p);
  }
}
for (const sub of ['agents', 'state']) walk(path.join(root, sub));
const rows = (d) => d.prepare('PRAGMA integrity_check').all().map((r) => String(Object.values(r)[0]));
const isOk = (v) => v.length === 1 && v[0] === 'ok';
const why = (e) => String(e && (e.errstr || e.message) || e).slice(0, 120);
const n = {clean: 0, fixed: 0, skipped: 0, unchecked: 0, fail: 0};
const mem = new DatabaseSync(':memory:');
console.log('FTS_REPAIR_RUNTIME node=' + process.version + ' sqlite=' + mem.prepare('select sqlite_version() v').get().v);
mem.close();
for (const f of files) {
  let d, stage = 'check';
  try {
    d = new DatabaseSync(f, CHECK_ONLY ? {readOnly: true} : {});
    d.exec('PRAGMA busy_timeout=5000');
    const found = rows(d);
    if (isOk(found)) { n.clean++; console.log('CLEAN ' + f); continue; }
    if (CHECK_ONLY) { n.skipped++; console.log('DIRTY ' + f + ' findings=' + found.length + ' (repair runs in the stopped window)'); continue; }
    const tabs = new Set(); let other = 0;
    for (const msg of found) { const x = FTS.map((re) => re.exec(msg)).find(Boolean); if (x) tabs.add(x[1]); else other++; }
    if (other || !tabs.size) {
      n.skipped++;
      console.log('SKIPPED ' + f + ' non-fts-findings=' + other + ' fts-tables=' + [...tabs].join(',') + ' (nothing changed, doctor decides)');
      continue;
    }
    stage = 'rebuild';
    d.exec('BEGIN IMMEDIATE');
    for (const t of tabs) d.exec('INSERT INTO "' + t + '"("' + t + '") VALUES(\'rebuild\')');
    if (!isOk(rows(d))) {
      d.exec('ROLLBACK'); n.fail++;
      console.log('FAIL ' + f + ' tables=' + [...tabs].join(',') + ' integrity_check not ok after rebuild (rolled back)');
      continue;
    }
    d.exec('COMMIT');
    stage = 'recheck';
    if (!isOk(rows(d))) { n.fail++; console.log('FAIL ' + f + ' tables=' + [...tabs].join(',') + ' integrity_check not ok after commit'); continue; }
    n.fixed++; console.log('FIXED ' + f + ' tables=' + [...tabs].join(','));
  } catch (e) {
    if (stage === 'check') { n.unchecked++; console.log('UNCHECKED ' + f + ' ' + why(e) + ' (doctor decides)'); }
    else { n.fail++; try { d.exec('ROLLBACK'); } catch (_) {} console.log('FAIL ' + f + ' ' + stage + ' error: ' + why(e)); }
  } finally { try { d && d.close(); } catch (_) {} }
}
console.log('FTS_REPAIR_SUMMARY total=' + files.length + ' clean=' + n.clean + ' fixed=' + n.fixed +
            ' skipped=' + n.skipped + ' unchecked=' + n.unchecked + ' fail=' + n.fail);
process.exitCode = n.fail ? 1 : 0;
JS_FTS5

# rc 0 = the repair ran to its summary with fail=0 (a clean, fixed, skipped or unchecked database is
# doctor's to judge); rc 1 = the reason is in DOCTOR_WHY and the caller rolls back. A summary line is
# required: `node -e ""` exits 0 and prints nothing, and a hit bound is UNDETERMINED, never clean.
# v1.10.0 PRE-STOP SCAN. The scan above read every agent database inside the stopped window: 130 s of the 213 s
# a 72-database, 12 GB box (2026-12-16) had spent before doctor even started, so doctor was killed
# at the 300 s rule with 87 s left. The same read-only check now runs BEFORE the stop, while the old gateway
# still serves. Only a scan that proves EVERY database clean lets the stopped window skip it; anything else
# (a dirty, unchecked or failed database, no summary, a timeout) leaves the in-window repair exactly as it was.
_fts_prescan() {
  local out rc total clean line
  FTS_PRESCAN_CLEAN=0
  [ "${OC_ATOMIC_FTS_PRESCAN:-1}" = "1" ] || return 0
  out="$(mktemp "${TMPDIR:-/tmp}/oc-fts5pre.XXXXXX")" || return 0
  _say "FTS5 pre-scan (read-only, gateway still serving, bound ${FTS_TIMEOUT}s): so the stopped window does not pay for it"
  OC_FTS_CHECK_ONLY=1 _run_bounded "$FTS_TIMEOUT" "$out" node -e "$JS_FTS_REPAIR" "$OC_ROOT_DIR"; rc=$?
  line="$(grep '^FTS_REPAIR_SUMMARY ' "$out" | tail -1)"
  grep -E '^(DIRTY|UNCHECKED|FAIL) ' "$out" | cut -c1-240 | _mask_secrets | sed 's/^/    | /'
  rm -f "$out"
  if [ "$rc" -eq 0 ] && [ -n "$line" ]; then
    total="$(printf '%s' "$line" | sed -n 's/.* total=\([0-9]*\) .*/\1/p')"
    clean="$(printf '%s' "$line" | sed -n 's/.* clean=\([0-9]*\) .*/\1/p')"
    if [ -n "$total" ] && [ "$total" -gt 0 ] && [ "$total" = "$clean" ]; then
      FTS_PRESCAN_CLEAN=1
      _ok "FTS5 pre-scan: all $total databases clean while the gateway served - the stopped window will not repeat the scan"
      return 0
    fi
  fi
  _say "FTS5 pre-scan did not prove every database clean ($line) - the repair stays inside the stopped window"
  return 0
}

# v1.11.0 DOCTOR REHEARSAL (U3). `doctor --fix` runs ONCE, on real state, inside the stopped window, and on a large box it
# alone outran the 300 s rule (measured 2026-12-16 on three boxes: still in its migration steps - Gateway config, Database
# engines, Provider catalog projection, Runtime tool schemas, Codex session routes, Telegram topic conversations, Chat
# history headers/labels, Config audit - after 200 s; a fourth was killed in "Preserve original state"). OpenClaw has no
# flag that moves that work out of the window, but it DOES define a rehearsal posture (HOME/state/config/workspace all inside
# one private root, channels/providers/cron skipped, update-in-progress, no service repair), which is how its own updater
# rehearses on private copies while the old gateway serves. This runs the NEW build's doctor in exactly that posture on an APFS
# clone of the state while the OLD gateway serves, bounded by what the window can afford (budget - quiesce proof, the allowance
# the in-window doctor gets). Fits: the window is proven to be affordable and the real doctor runs unchanged. Killed at the bound: the real
# window would be killed at the rule too, so the run is REFUSED before the stop (exit 78; no outage, the old build is put
# back with the gateway still running). Any other outcome (no clone, doctor refuses on the copy) is UNDETERMINED: the
# in-window doctor decides, exactly as before.
# rc 0 = proceed; rc 1 = does not fit (DOCTOR_WHY set); the caller refuses.
# The clone holds the box's sign-ins and has to: doctor's own steps read and convert them (auth-profiles.json, auth.json, the OAuth
# files under credentials/, the agent databases), so leaving them out would time a smaller migration than the real one. It is the
# owner's alone from the first moment (mktemp -d) and goes with this run, however the run ends.
# Bash holds a signal back until a foreground command returns (here: doctor, for minutes), so each step runs beside it and is waited for.
_rehearsal_step() {
  local rc
  "$@" & REHEARSAL_PID=$!
  wait "$REHEARSAL_PID"; rc=$?
  REHEARSAL_PID=""
  return "$rc"
}
_doctor_rehearsal() {
  local rh out rc t0 el bound name ent snap
  [ "${OC_ATOMIC_DOCTOR_REHEARSAL:-1}" = "1" ] || return 0
  # --rebind-workspaces runs doctor --fix --force in the real window (the read-only proof above passed);
  # rehearse with the same flag so the clone exercises the same migration, not an instant workspace-state refusal.
  REHEARSAL_FORCE=""
  [ "$MODE" = "rebind" ] && REHEARSAL_FORCE="--force"
  # The same allowance the in-window doctor gets (the rule minus the quiesce proof): a doctor that needs more than this
  # would be killed at the rule inside the window anyway, so nothing that used to fit is refused here.
  bound=$(( DOWN_BUDGET - QUIESCE_PROOF_SECONDS )); [ "$bound" -lt 30 ] && bound=30
  bound="$(_uint "${OC_ATOMIC_DOCTOR_REHEARSAL_SECONDS:-}" "$bound")"; [ "$bound" -ge 1 ] || bound=1
  # A killed earlier run left its clone behind: the maintenance lock is ours, so any such directory is stale. Only names this script
  # gives: .rehearsal.oc-atomic.<random>, and v1.11.0's bare six random characters (a plain word there is a person's own folder).
  for ent in "$OC_ROOT_DIR".rehearsal.*; do
    { [ -d "$ent" ] && [ ! -L "$ent" ] && [ -O "$ent" ]; } || continue
    name="${ent#"$OC_ROOT_DIR".rehearsal.}"
    case "$name" in
      oc-atomic.??????) case "${name#oc-atomic.}" in *[!A-Za-z0-9]*) continue ;; *[ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789]*) ;; *) continue ;; esac ;;
      ??????) case "$name" in *[ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789]*) ;; *) continue ;; esac
        [ -f "$ent/openclaw.json" ] || continue ;;  # a bare name from v1.11.0 only when it is a clone (a config inside)
      *) continue ;;
    esac
    rm -rf "$ent" 2>/dev/null
  done
  rh="$(mktemp -d "${OC_ROOT_DIR}.rehearsal.oc-atomic.XXXXXX" 2>/dev/null)" || { _warn "doctor rehearsal UNDETERMINED: no private directory beside $OC_ROOT_DIR"; return 0; }
  REHEARSAL_DIR="$rh"
  _say "doctor rehearsal (gateway still serving, private clone of the state, bound ${bound}s = the ${DOWN_BUDGET}s rule minus the ${QUIESCE_PROOF_SECONDS}s quiesce proof) ..."
  for ent in "$OC_ROOT_DIR"/* "$OC_ROOT_DIR"/.[!.]*; do
    [ -e "$ent" ] || continue; name="${ent##*/}"
    case "$name" in git-install|logs|scratch-upg|backups|media|workspace*|*.rehearsal.*|*.update-captures|.git*) continue ;; esac
    if ! OC_BOUNDED_SCRATCH="$rh" _rehearsal_step _run_bounded "$bound" /dev/null cp -cR "$ent" "$rh/" >/dev/null 2>&1; then
      rm -rf "$rh"; REHEARSAL_DIR=""; _warn "doctor rehearsal UNDETERMINED: could not clone $name (APFS clone only, never a full copy that could fill the disk) - the in-window doctor decides"; return 0
    fi
  done
  # Two things a plain file clone gets wrong, fixed on the clone only (the live files are only ever read):
  #  1. SQLite files are cloned one file at a time while the gateway writes them (database, -wal, -shm out of step), so each
  #     is replaced by an online-backup snapshot, a consistent copy that sqlite itself guarantees;
  #  2. openclaw.json carries ABSOLUTE agent paths (workspace, cwd, agentDir) that HOME/OPENCLAW_STATE_DIR do not redirect,
  #     so the new doctor would walk the LIVE directories. Every path under the state dir or HOME moves into the clone;
  #     any other absolute workspace/cwd/agentDir moves to a private empty directory. (OpenClaw's own candidate rehearsal
  #     rewrites the same three keys for every agent.)
  snap="$rh/.oc-rehearsal-snap"   # inside the clone, so what removes the clone removes this too
  if ! OC_BOUNDED_SCRATCH="$rh" _rehearsal_step _run_bounded 120 "$snap" python3 -I -c "$REHEARSAL_PREP_PY" "$OC_ROOT_DIR" "$rh" "$HOME"; then
    tail -n 5 "$snap" | _mask_secrets | sed 's/^/    snapshot| /'
    rm -rf "$rh"; REHEARSAL_DIR=""
    _warn "doctor rehearsal UNDETERMINED: the private clone could not be made consistent (SQLite snapshot or config path rewrite failed) - the in-window doctor decides"
    return 0
  fi
  out="$rh/.oc-rehearsal-out"
  t0="$(_now)"
  # The posture OpenClaw's own rehearsal recognises (buildUpdateRehearsalPathEnv + the three refusals of live access).
  OPENCLAW_HOME="$rh" HOME="$rh" TMPDIR="$rh" USERPROFILE="$rh" OPENCLAW_STATE_DIR="$rh" OPENCLAW_CONFIG_PATH="$rh/openclaw.json" \
    OPENCLAW_WORKSPACE_DIR="$rh/workspace" XDG_CONFIG_HOME="$rh/config" XDG_CACHE_HOME="$rh/cache" XDG_DATA_HOME="$rh/data" XDG_STATE_HOME="$rh/state" \
    OPENCLAW_SKIP_CHANNELS=1 OPENCLAW_SKIP_PROVIDERS=1 OPENCLAW_SKIP_CRON=1 OPENCLAW_SKIP_GMAIL_WATCHER=1 OPENCLAW_SKIP_CANVAS_HOST=1 \
    OPENCLAW_SKIP_BROWSER_CONTROL_SERVER=1 OPENCLAW_SKIP_STARTUP_MODEL_PREWARM=1 OPENCLAW_NO_AUTO_UPDATE=1 NODE_DISABLE_COMPILE_CACHE=1 \
    OPENCLAW_UPDATE_IN_PROGRESS=1 OPENCLAW_SERVICE_REPAIR_POLICY=external OPENCLAW_UPDATE_PARENT_ALLOWS_GATEWAY_SERVICE_REPAIR=0 \
    OPENCLAW_UPDATE_PARENT_ALLOWS_GATEWAY_ACTIVATION=0 OC_BOUNDED_SCRATCH="$rh" \
    _rehearsal_step _run_bounded "$bound" "$out" openclaw doctor --fix --non-interactive ${REHEARSAL_FORCE:-}; rc=$?
  el=$(( $(_now) - t0 ))
  tail -n 12 "$out" | _mask_secrets | sed 's/^/    rehearsal| /'
  rm -rf "$rh"; REHEARSAL_DIR=""
  if [ "$rc" -eq 124 ]; then
    DOCTOR_WHY="the doctor rehearsal on a private clone was still migrating after ${el}s (bound ${bound}s = the ${DOWN_BUDGET}s rule minus the quiesce proof); the real window would be killed at the rule too, so the gateway was NOT stopped (last rehearsal lines above name the step it was in)"
    return 1
  fi
  if [ "$rc" -eq 0 ]; then _ok "doctor rehearsal: finished in ${el}s (bound ${bound}s) - the stopped window can afford the migration"
  else _warn "doctor rehearsal UNDETERMINED: it exited $rc after ${el}s on the private clone (output above) - the in-window doctor decides"; fi
  return 0
}
# argv: <live state dir> <clone dir> <HOME>. Runs on the clone only; the live files are opened read-only.
REHEARSAL_PREP_PY='import hashlib, json, os, pathlib, sqlite3, sys
root, rh, home = (os.path.realpath(a) for a in sys.argv[1:4])
magic = b"SQLite format 3\x00"
for dp, dn, fn in os.walk(rh):
    for f in fn:
        if not f.endswith((".sqlite", ".sqlite3", ".db")):
            continue
        dst = os.path.join(dp, f)
        src = os.path.join(root, os.path.relpath(dst, rh))
        try:
            with open(src, "rb") as fh:
                if fh.read(16) != magic:
                    continue
        except OSError:
            continue
        tmp = dst + ".snap"
        s = sqlite3.connect(pathlib.Path(src).as_uri() + "?mode=ro", uri=True, timeout=30)
        d = sqlite3.connect(tmp)
        try:
            s.backup(d)
        except sqlite3.OperationalError:
            # a cleanly closed WAL database has no -shm for a read-only reader to attach to (nothing is writing it)
            s.close(); s = sqlite3.connect(src, timeout=30); s.backup(d)
        d.close(); s.close()
        for x in (dst, dst + "-wal", dst + "-shm"):
            if os.path.lexists(x):
                os.remove(x)
        os.rename(tmp, dst)
def mv(v, key):
    if not isinstance(v, str) or not v.startswith("/"):
        return v
    for base in (root, home):
        if v == base or v.startswith(base + "/"):
            return rh + v[len(base):]
    if key in ("workspace", "cwd", "agentDir"):
        return os.path.join(rh, "external", hashlib.sha1(v.encode()).hexdigest()[:10])
    return v
def walk(o, key=None):
    if isinstance(o, dict):
        return {k: walk(v, k) for k, v in o.items()}
    if isinstance(o, list):
        return [walk(v, key) for v in o]
    return mv(o, key)
cfg = os.path.join(rh, "openclaw.json")
if os.path.isfile(cfg):
    with open(cfg) as fh:
        c = json.load(fh)
    os.remove(cfg)
    with open(cfg, "w") as fh:
        json.dump(walk(c), fh, indent=2)
'

# One line per stopped-window phase: seconds since the stop, so the next over-budget run says where the time went.
_down_phase() {
  [ -n "$DOWN_STARTED" ] || return 0
  _say "window     : $1 (+$(( $(_now) - DOWN_STARTED ))s since the stop; rule ${DOWN_BUDGET}s)"
}

_repair_fts5() {
  local out rc _fts_bound="$FTS_TIMEOUT" _fts_left
  if [ "$FTS_PRESCAN_CLEAN" = "1" ]; then
    _ok "FTS5 repair: not repeated in the stopped window - every database was proven clean before the stop"
    return 0
  fi
  out="$(mktemp "${TMPDIR:-/tmp}/oc-fts5.XXXXXX")" || {
    DOCTOR_WHY="could not create a temp file for the FTS5 repair output"; return 1; }
  # v1.8.0: the repair runs with the gateway ALREADY DOWN, so it is inside the down-time window and is
  # bounded by whatever is left of it — a repair that would run past the 5-minute rule is killed at the
  # rule, not 1500s later. The down budget never lengthens FTS_TIMEOUT.
  if [ -n "$DOWN_STARTED" ] && [ "$DOWN_BUDGET" -gt 0 ]; then
    if _down_over_budget; then
      DOCTOR_BOUNDED_BY_DOWN=1
      DOCTOR_WHY="the gateway had been down $(( $(_now) - DOWN_STARTED ))s (the ${DOWN_BUDGET}s rule) and doctor --fix had not exited 0 — the window was closed before the FTS5 repair began"
      rm -f "$out"
      _err "$DOCTOR_WHY"
      return 1
    fi
    _fts_left=$(( DOWN_BUDGET - DOWN_BUDGET / 10 - ( $(_now) - DOWN_STARTED ) ))   # the restart's tenth kept back (_down_over_budget)
    [ "$_fts_left" -lt "$_fts_bound" ] && _fts_bound="$_fts_left"
    [ "$_fts_bound" -lt 1 ] && _fts_bound=1
  fi
  _say "FTS5 repair before doctor, under $(command -v node 2>/dev/null || echo 'no node on PATH') $(node -v 2>/dev/null): integrity_check on every agent and state database; only the FTS5 indexes it names are rebuilt, only when every finding is an FTS5 finding; nothing is copied or deleted (bound ${_fts_bound}s) ..."
  _run_bounded "$_fts_bound" "$out" node -e "$JS_FTS_REPAIR" "$OC_ROOT_DIR"; rc=$?
  cut -c1-240 "$out" | _mask_secrets | sed 's/^/    | /'
  if [ "$rc" -eq 124 ]; then
    if [ "$_fts_bound" != "$FTS_TIMEOUT" ] && _down_over_budget; then
      DOCTOR_BOUNDED_BY_DOWN=1
      DOCTOR_WHY="the FTS5 repair was killed at the ${_fts_bound}s left in the ${DOWN_BUDGET}s down-time rule before doctor exited 0 — the window was closed to bring the box back"
    else
      DOCTOR_WHY="the FTS5 repair did not finish within ${_fts_bound}s and was killed - UNDETERMINED, never reported clean"
    fi
  elif [ "$rc" -ne 0 ] || ! grep -Eq '^FTS_REPAIR_SUMMARY .* fail=0$' "$out"; then
    DOCTOR_WHY="the FTS5 repair FAILED (exit $rc, output above) - doctor was not run on a database whose index could not be proven rebuilt"
  fi
  rm -f "$out"
  [ -z "$DOCTOR_WHY" ]
}

# workspace-moves is read-only, but right after the gateway stops SQLite can still be
# releasing ownership for a few seconds (2026-12-31: UNDETERMINED "unable to open
# database file"). Retry only that read error, up to 15s; any other answer stands.
_workspace_moves_retry() {  # <outfile> [<doctor-output>]
  local wsf="$1" i=0 wrc
  while :; do
    if [ -n "${2:-}" ]; then
      python3 "$MIGRATOR" workspace-moves "$OC_ROOT_DIR/state/openclaw.sqlite" "$2" > "$wsf" 2>&1; wrc=$?
    else
      python3 "$MIGRATOR" workspace-moves "$OC_ROOT_DIR/state/openclaw.sqlite" > "$wsf" 2>&1; wrc=$?
    fi
    if [ "$wrc" -eq 3 ] && [ "$i" -lt 15 ] \
       && grep -q '^UNDETERMINED: .*\(unable to open\|database is locked\|cannot read workspace records\)' "$wsf" 2>/dev/null; then
      i=$((i+1)); sleep 1; continue
    fi
    break
  done
  return "$wrc"
}

# Run the NEW binary's `doctor --fix --non-interactive` so the agent/session database is
# migrated before the gateway starts. rc 0 = doctor exited 0 with no refused step and the
# model/provider names are unchanged; rc 1 = failed, the reason is in DOCTOR_WHY and the
# caller rolls back. Called only after the quiesce is PROVEN and the new binary is on disk.
_migrate_state_with_doctor() {
  local out rc attempt=0 refused before after qrc values force="" wsf wrc _doctor_bound _doctor_left
  DOCTOR_WHY=""
  # relaunched since the quiesce (Sparkle, a login item). The Mac app exists on a launchd box only (v1.7.0: never
  # looked for from the container rebind).
  [ "$SUPERVISOR" = "launchd" ] && _app_running && { _app_stop "before doctor" || true; }
  if ! _reap_state_holders "before doctor"; then
    DOCTOR_WHY="another process still holds $OC_ROOT_DIR/state/openclaw.sqlite and is not a stale bare openclaw CLI this script may stop, so \`openclaw doctor --fix\` would refuse (it needs exclusive maintenance)"
    return 1
  fi
  before="$(_model_snapshot)"
  if [ "$before" = "UNREADABLE" ]; then
    DOCTOR_WHY="the model/provider selection in $OC_CONFIG could not be read, so \"doctor did not change it\" cannot be proven - refusing to run doctor"
    return 1
  fi
  values="$(_model_values)"
  _repair_fts5 || return 1
  out="$(mktemp "${TMPDIR:-/tmp}/oc-doctor.XXXXXX")" || {
    DOCTOR_WHY="could not create a temp file for the doctor output"; return 1; }
  # THE WORKSPACE-MOVE PROOF, BEFORE DOCTOR (v1.9.1, a client roll Dec 19 2026). The gateway is stopped
  # now, so the state database can be read (read-only) and every moved department folder proven a plain
  # move from the database's own workspace records (old path is a link left by the move, records belong to it, it
  # resolves to a directory that owns none, no two share a destination). When EVERY finding is plain
  # (blocked=0) doctor runs ONCE, with --force, from the start. The old order ran doctor unforced first,
  # waited for its workspace-state refusal (about 85s of doctor on that Mac, by its gateway log), then needed a second full run: the
  # second one had 31s left of the 300s down-time rule, was killed, and the gateway was down 332s.
  # --rebind-workspaces: the same proof is mandatory (any block or undetermined stops the run). Any other
  # mode: a block or an undetermined proof changes nothing - doctor runs unforced and its own refusal is
  # judged below exactly as before (a real doctor failure still stops and rolls back).
  wsf="$(mktemp "${TMPDIR:-/tmp}/oc-wsmoves.XXXXXX" 2>/dev/null)" || wsf=/dev/null
  _workspace_moves_retry "$wsf"; wrc=$?
  if [ "$MODE" = "rebind" ] || { [ "$wrc" -eq 0 ] && grep -q '^WORKSPACE_MOVES repointed=[1-9]' "$wsf" 2>/dev/null; }; then
    sed 's/^/    ws| /' "$wsf"
    WORKSPACE_REPORT="$(sed -n 's/^WORKSPACE_MOVES //p' "$wsf" | tail -1)"
  fi
  if [ "$MODE" = "rebind" ] && [ "$wrc" -ne 0 ]; then
    DOCTOR_WHY="the moved-workspace check no longer passes with the gateway stopped ($(grep '^BLOCKED \|^UNDETERMINED' "$wsf" | head -5 | tr '\n' ';' | sed 's/;$//')) - doctor was NOT run, nothing was forced"
    rm -f "$out"; [ "$wsf" = /dev/null ] || rm -f "$wsf"
    return 1
  fi
  [ "$wsf" = /dev/null ] || rm -f "$wsf"
  if [ "$wrc" -eq 0 ] && printf '%s' "$WORKSPACE_REPORT" | grep -q '^repointed=[1-9]'; then
    force="--force"
    _say "every repointed workspace is a plain folder move ($WORKSPACE_REPORT) - doctor runs ONCE with --force so it rebinds them (database rows only)"
  elif [ "$MODE" = "rebind" ]; then
    _say "nothing is repointed any more ($WORKSPACE_REPORT) - doctor runs without --force"
  fi
  # Doctor rewrites retired config keys: record that BEFORE it runs so the rollback restores the config.
  [ -f "$OC_CONFIG" ] && STATE_CONFIG_CHANGED=1
  while :; do
    attempt=$((attempt+1))
    # v1.8.0 THE 5-MINUTE RULE (bound before the migration starts). The gateway's down time is
    # measured from the stop; the moment it reaches OC_ATOMIC_DOWN_BUDGET_SECONDS (default 300) and
    # doctor has NOT exited 0, the window is over: doctor is not started (or is killed by the shorter
    # bound below), the config copy is restored and the previous build is started by the caller's
    # _rollback -> _keep_new_binary decision, which is the documented split at doctor.
    if _down_over_budget; then
      DOCTOR_BOUNDED_BY_DOWN=1
      DOCTOR_WHY="the gateway had been down $(( $(_now) - DOWN_STARTED ))s (the ${DOWN_BUDGET}s rule) and doctor --fix had not exited 0 — the window was closed to bring the box back"
      rm -f "$out"
      _err "$DOCTOR_WHY"
      return 1
    fi
    # Each attempt's own bound is the SMALLER of the doctor timeout and whatever is left of the down
    # budget, so a doctor that would run past the rule is killed AT the rule and named exactly.
    _doctor_bound="$DOCTOR_TIMEOUT"
    if [ -n "$DOWN_STARTED" ] && [ "$DOWN_BUDGET" -gt 0 ]; then
      _doctor_left=$(( DOWN_BUDGET - DOWN_BUDGET / 10 - ( $(_now) - DOWN_STARTED ) ))   # the restart's tenth kept back (_down_over_budget)
      [ "$_doctor_left" -lt "$_doctor_bound" ] && _doctor_bound="$_doctor_left"
      [ "$_doctor_bound" -lt 1 ] && _doctor_bound=1
    fi
    _say "running the NEW binary: openclaw doctor --fix --non-interactive${force:+ $force} (attempt $attempt of 2, bound ${_doctor_bound}s, stdin /dev/null) ..."
    # shellcheck disable=SC2086  # force is empty or the single word --force (the department-move rebind below)
    OC_BOUNDED_LOOP_RE='ERR_MODULE_NOT_FOUND|ERR_PACKAGE_PATH_NOT_EXPORTED|Cannot find (module|package) ' OC_BOUNDED_LOOP_N="$DOCTOR_LOOP_LINES" \
      _run_bounded "$_doctor_bound" "$out" openclaw doctor --fix --non-interactive $force; rc=$?
    if [ "${OC_ATOMIC_FULL_DOCTOR_OUTPUT:-0}" = "1" ]; then
      _mask_secrets < "$out" | sed 's/^/    | /'
    else
      tail -n 40 "$out" | _mask_secrets | sed 's/^/    | /'
    fi
    # v1.6.0: killed at the bound AFTER doctor printed "Doctor complete." and with no failing check = doctor
    # had finished its work and was in its own cleanup (the 2026-12-06 9:41 AM roll: "Doctor complete." then
    # "Command interrupted by SIGTERM. Waiting for cleanup", killed at 900s, rolled back for nothing). That is
    # not a failure by itself: it is treated as an exit 0, so everything after doctor still has to pass (the
    # model/provider names, the moved-workspace re-check, `config validate`, the gateway start, stability,
    # /healthz and the target build). Killed BEFORE "Doctor complete." stays a failure.
    # v1.8.0: this only stands when the DR DOWN BUDGET did not kill it. A kill caused by the 5-minute
    # rule is a kill for the box's uptime, not doctor's cleanup, and is named as such below.
    if [ "$rc" -eq 124 ] && [ "$_doctor_bound" = "$DOCTOR_TIMEOUT" ] && grep -q 'Doctor complete\.' "$out" 2>/dev/null \
       && ! grep -q 'Failing check ' "$out" 2>/dev/null; then
      DOCTOR_LATE=1; rc=0
      _warn "doctor printed \"Doctor complete.\" and was then killed at the ${DOCTOR_TIMEOUT}s bound during its own cleanup - not counted as a failure; every check after doctor still decides"
    fi
    if [ "$rc" -eq 124 ] && [ "$_doctor_bound" != "$DOCTOR_TIMEOUT" ] && _down_over_budget; then
      DOCTOR_BOUNDED_BY_DOWN=1
      DOCTOR_WHY="doctor --fix was killed at the ${_doctor_bound}s left in the ${DOWN_BUDGET}s down-time rule before it exited 0 — the window was closed to bring the box back"
      rm -f "$out"
      _err "$DOCTOR_WHY"
      return 1
    fi
    refused=0
    if grep -qF 'sanitized archive is missing or truncated' "$out" 2>/dev/null \
       || grep -qF 'sanitized archive changed after checkpoint' "$out" 2>/dev/null; then
      refused=1
    fi
    # From here the config is stamped by the new build and the databases are migrated: no failure below
    # may put the previous build back (_rollback -> _keep_new_binary).
    if [ "$rc" -eq 0 ] && [ "$refused" -eq 0 ]; then DOCTOR_RAN=1; break; fi
    # v1.5.0: the ten-department migration moved department folders and left a symlink at each old path.
    # OpenClaw keeps a workspace's setup records under the path it RESOLVED to when it was set up, so every
    # such workspace now "resolves somewhere else" and doctor stops: "Failing check workspace-state
    # (step-threw)", every later step "blocked-by-prior-refusal". Doctor transfers the records itself
    # (rebindRepointedWorkspaceAlias: database rows only, no workspace file, no config), but only after a
    # confirmation that --non-interactive can never give; `--force` is that confirmation. Before it is given,
    # oc-schema-migrate.py workspace-moves proves from the state database (read-only) that EVERY finding is a
    # plain folder move (old path is a symlink, the records belong to it, it resolves to an existing directory
    # that owns no records, no two moves share a destination) and that workspace-state is the ONLY failing
    # check. Then doctor runs ONCE more with --force, under the same bound. With --fix --non-interactive,
    # --force changes only doctor's "aggressive" confirmations: this rebind, and a Control UI rebuild the npm
    # package cannot do (no ui/ sources); the gateway-service overwrite still needs an interactive answer.
    if [ "$rc" -ne 0 ] && [ -z "$force" ] && grep -q 'Failing check workspace-state' "$out" 2>/dev/null; then
      wsf="$(mktemp "${TMPDIR:-/tmp}/oc-wsmoves.XXXXXX" 2>/dev/null)" || wsf=/dev/null
      python3 "$MIGRATOR" workspace-moves "$OC_ROOT_DIR/state/openclaw.sqlite" "$out" > "$wsf" 2>&1; wrc=$?
      sed 's/^/    ws| /' "$wsf"
      if [ "$wrc" -eq 0 ] && grep -q '^WORKSPACE_MOVES repointed=[1-9]' "$wsf" 2>/dev/null; then
        WORKSPACE_REPORT="$(sed -n 's/^WORKSPACE_MOVES //p' "$wsf" | tail -1)"
        [ "$wsf" = /dev/null ] || rm -f "$wsf"
        _warn "doctor refused ONLY because moved workspace folders ($WORKSPACE_REPORT, listed above) still carry their records under the old path; every one is a plain folder move - re-running doctor ONCE with --force so it rebinds them (database rows only; no workspace file, no config, no model is touched)"
        force="--force"; attempt=$((attempt-1))
        continue
      fi
      if [ "$wrc" -eq 1 ]; then
        rm -f "$out"
        DOCTOR_WHY="doctor --fix refused on moved workspace folders and at least one move is NOT a plain folder move ($(grep '^BLOCKED ' "$wsf" | head -5 | tr '\n' ';' | sed 's/;$//')) - nothing was forced; fix those paths (restore the original folder or link) and re-run"
        [ "$wsf" = /dev/null ] || rm -f "$wsf"
        return 1
      fi
      _warn "doctor refused on the workspace-state check, but $(tail -1 "$wsf" 2>/dev/null) - --force is NOT used"
      [ "$wsf" = /dev/null ] || rm -f "$wsf"
    fi
    if [ "$refused" -eq 1 ] && [ "$attempt" -eq 1 ]; then
      _warn "doctor refused on the legacy-audit-raw checkpoint - dropping only that scope's rows, then re-running doctor once"
      if ! _repair_audit_checkpoint; then
        rm -f "$out"
        DOCTOR_WHY="doctor --fix refused on the legacy-audit-raw checkpoint and the narrow checkpoint repair did not complete"
        return 1
      fi
      continue
    fi
    # #24: doctor loads every enabled plugin's module at startup, BEFORE it fixes anything, and spins on one
    # whose import is gone. It was killed at the first sign of the loop (rc 125) or at its bound (rc 124), or
    # it died; if its own output names ONE plugin entry, disable that entry (only its `enabled` flag, recorded)
    # and run it again, bounded the same way. Not counted as one of the two doctor attempts.
    if [ "$rc" -ne 0 ] && [ "$PLUGIN_QUARANTINE_COUNT" -lt "$PLUGIN_QUARANTINE_MAX" ]; then
      _quarantine_from_output "$out"; qrc=$?
      if [ "$qrc" -eq 0 ]; then attempt=$((attempt-1)); continue; fi
      if [ "$qrc" -eq 2 ]; then rm -f "$out"; DOCTOR_WHY="$PLUGIN_WHY"; return 1; fi
    fi
    rm -f "$out"
    if [ "$rc" -eq 125 ]; then
      DOCTOR_WHY="doctor --fix was spinning on the same module-load error (ERR_MODULE_NOT_FOUND) that names no single enabled plugin entry, and was killed"
    elif [ "$rc" -eq 124 ]; then
      DOCTOR_WHY="doctor --fix did not finish within ${DOCTOR_TIMEOUT}s and was killed"
    elif [ "$refused" -eq 1 ]; then
      DOCTOR_WHY="doctor --fix STILL refuses on the audit checkpoint after the checkpoint repair and one re-run"
    elif [ -n "$force" ]; then
      DOCTOR_WHY="doctor --fix --force FAILED (exit $rc, output above) after the moved-workspace check passed - the rebind did not complete (doctor's own move checks are in its output)"
    else
      DOCTOR_WHY="doctor --fix FAILED (exit $rc, output above) - the agent/session database was not proven migrated"
    fi
    return 1
  done
  rm -f "$out"
  after="$(_model_snapshot)"
  if [ "$before" != "NOCONFIG" ] && [ "$after" != "$before" ]; then
    _err "doctor changed the model/provider selection:"
    _err "  before: $before"
    _err "  after : $after"
    # The old build cannot go back over what doctor migrated, so the config cannot be restored whole:
    # put the model keys back from the values saved before doctor, and prove it by the same snapshot.
    if _model_put_back "$values" && [ "$(_model_snapshot)" = "$before" ]; then
      DOCTOR_WHY="doctor --fix changed the model/provider selection (names above) - model config must never be touched; the model keys were put back from the pre-doctor values"
    else
      DOCTOR_WHY="doctor --fix changed the model/provider selection (names above) and the model keys could NOT be proven back - model config must never be touched; fix agents.defaults.model/models by hand"
    fi
    return 1
  fi
  _ok "doctor --fix${force:+ $force} exited 0 with no refused step; model/provider names identical before and after"
  if [ -n "$force" ]; then
    wsf="$(python3 "$MIGRATOR" workspace-moves "$OC_ROOT_DIR/state/openclaw.sqlite" 2>&1 | tail -1)"
    WORKSPACE_REPORT="moved workspace folders rebound by doctor --fix --force (before: $WORKSPACE_REPORT; after: ${wsf#WORKSPACE_MOVES })"
    _ok "$WORKSPACE_REPORT"
  fi
  # v1.6.0 --rebind-workspaces: the rebind is the whole point of the run, so "doctor exited 0" is not the
  # proof; the state database is. Anything still repointed (or unreadable) fails the run, named.
  if [ "$MODE" = "rebind" ]; then
    local wsf2
    wsf2="$(mktemp "${TMPDIR:-/tmp}/oc-wsmoves.XXXXXX" 2>/dev/null)" || wsf2=/dev/null
    _workspace_moves_retry "$wsf2"
    wsf="$(cat "$wsf2" 2>/dev/null)"
    [ "$wsf2" = /dev/null ] || rm -f "$wsf2"
    if ! printf '%s\n' "$wsf" | grep -q '^WORKSPACE_MOVES repointed=0 '; then
      DOCTOR_WHY="doctor --fix${force:+ $force} exited 0 but the state database still shows repointed workspaces ($(printf '%s\n' "$wsf" | grep '^MOVE \|^BLOCKED \|^UNDETERMINED\|^WORKSPACE_MOVES ' | head -6 | tr '\n' ';' | sed 's/;$//'))"
      return 1
    fi
  fi
  return 0
}

# ─────────────────────────────────────────────────────────────────────────────
# ORPHAN GATEWAY (fleet-roll error #33)
# ─────────────────────────────────────────────────────────────────────────────
# A gateway left by an earlier run (ppid 1: launchd re-parented it) still owns the state
# database while this run boots out the JOB. The job's pid is empty, so the quiesce proof
# reads "nothing running", and the new LaunchAgent then exits 78 "Another gateway (pid N)
# already owns this state directory" - which used to be read as a bad binary and cost the
# box its whole first cycle. _reap_state_holders deliberately never touches a gateway; this
# is the one place that does, and only a process that passes EVERY test below:
#   * it holds the state database open (lsof, the same evidence _reap_state_holders uses),
#   * its command line is `[node ...] <openclaw entry> gateway` (or the `openclaw-gateway`
#     process title) - only the argument vector is read, never the environment, and only
#     the entry path is ever logged (a gateway can be started with a token on its line),
#   * it is not the launchd job's own pid, nor a child of it, nor this process,
#   * its start time is unchanged between the first look and each signal (identity, so a
#     recycled pid is never signalled).
# SIGTERM first, SIGKILL only if it survives. Launchd boxes only.

# rc 0 and prints the entry token iff pid $1 runs `[node flags] <openclaw entry> [flags] gateway`
# or is titled `openclaw-gateway`; anything else (the app, a CLI, another program) is rc 1.
_gateway_cmdline_entry() (
  local args tok seen=0 first=""
  args="$(ps -o args= -p "$1" 2>/dev/null)"
  [ -n "$args" ] || exit 1
  case "$args" in *.app/*|*.app\ *) exit 1 ;; esac
  set -f
  for tok in $args; do
    if [ -z "$first" ]; then
      first="$tok"
      case "$tok" in openclaw-gateway|*/openclaw-gateway) printf '%s' "$tok"; exit 0 ;; esac
    fi
    if [ "$seen" = "0" ]; then
      case "$tok" in
        -*) ;;
        node|*/node|nodejs|*/nodejs) ;;
        openclaw|*/openclaw|*/openclaw.mjs|*/openclaw/dist/*.js|*/openclaw/dist/*.mjs) seen=1; first="$tok" ;;
        *) exit 1 ;;
      esac
      continue
    fi
    case "$tok" in -*) continue ;; esac
    if [ "$tok" = "gateway" ]; then printf '%s' "$first"; exit 0; fi
    exit 1
  done
  exit 1
)

# rc 0 = no orphan gateway holds the state database afterwards (or lsof is missing: said so,
# not assumed clear); rc 1 = one still does. $1 = where in the run this is, for the log.
_reap_orphan_gateways() {
  local where="$1" pids pid gw rc ent started ppid left=""
  [ "$SUPERVISOR" = "launchd" ] || return 0
  pids="$(_state_holders)"; rc=$?
  if [ "$rc" -eq 2 ]; then
    _warn "lsof is not available - whether an orphan gateway owns $OC_ROOT_DIR/state ($where) is UNDETERMINED, not 'no'"
    return 0
  fi
  gw="$(_gateway_pid)"
  for pid in $pids; do
    [ "$pid" = "$$" ] && continue
    if [ -n "$gw" ] && [ "$pid" = "$gw" ]; then
      _say "state-database holder pid $pid is the launchd job's gateway - left alone ($where)"; continue
    fi
    ent="$(_gateway_cmdline_entry "$pid")" || continue      # a CLI or another program: _reap_state_holders' business
    ppid="$(_lease_ppid "$pid")"
    if [ -n "$gw" ] && [ "$ppid" = "$gw" ]; then
      _say "state-database holder pid $pid is a child of the launchd job's gateway (pid $gw) - left alone ($where)"; continue
    fi
    started="$(_lease_start "$pid")"
    if [ -z "$started" ]; then
      _warn "orphan gateway candidate pid $pid: start time unreadable, identity cannot be pinned - left alone ($where)"
      left="$left $pid"; continue
    fi
    _say "ORPHAN GATEWAY pid $pid (ppid ${ppid:-?}, started $started, $(basename "$ent")) holds the state database and is not the launchd job's pid (${gw:-job not running}) - stopping it ($where)"
    kill -TERM "$pid" 2>/dev/null
    _poll 10 _pid_gone "$pid" || {
      if [ "$(_lease_start "$pid")" = "$started" ] && _gateway_cmdline_entry "$pid" >/dev/null; then kill -KILL "$pid" 2>/dev/null; fi
      _poll 3 _pid_gone "$pid"
    }
    if _pid_gone "$pid"; then
      _ok "orphan gateway pid $pid stopped ($where)"
    else
      _err "orphan gateway pid $pid did NOT stop ($where)"
      left="$left $pid"
    fi
  done
  if [ -n "$left" ]; then
    _err "an orphan gateway still owns the state directory (pid(s):$left) - a start now would exit 78 and be misread as a bad binary"
    return 1
  fi
  return 0
}

# ─────────────────────────────────────────────────────────────────────────────
# UNLOADABLE PLUGIN (fleet-roll error #24)
# ─────────────────────────────────────────────────────────────────────────────
# `doctor` imports every enabled plugin's module at startup. When one plugin's import is
# gone (ERR_MODULE_NOT_FOUND from an `openclaw/plugin-sdk/...` export) it SPINS instead of
# failing: a client's `doctor --fix` hung until it was killed by hand. The load happens at
# startup, before doctor changes anything, so killing it there costs nothing. When the bounded
# doctor (_migrate_state_with_doctor) is killed - early by the loop detector in _run_bounded, or at
# its bound - or dies, and its own output names one enabled plugin entry, that entry - and only its
# `enabled` flag - is set to false, recorded, and doctor is run again. It never guesses (no single
# named plugin = nothing is touched), never edits the allow list or the entry's `config`, never
# creates an entry, and never calls
# `openclaw plugins install|enable|update` (codex is never installed or enabled here). The
# change lives in the config this run already backed up, so any rollback restores it byte
# for byte; the record below is how a human finds and reverses it after a SUCCESSFUL run.
PLUGIN_QUARANTINE_MAX=3

# <event> <plugin> <import> <was-enabled> -> one JSON line in <root>/oc-atomic-plugin-quarantine.jsonl
_plugin_record() {
  PLUGIN_RECORD="$OC_ROOT_DIR/oc-atomic-plugin-quarantine.jsonl"
  OC_REC="$PLUGIN_RECORD" OC_CFG="$OC_CONFIG" OC_BAK="${CONFIG_BACKUP:-}" OC_VER="$VERSION" python3 -I - "$@" <<'PY' 2>/dev/null
import json, os, sys, time
ev, plugin, imp, was = (sys.argv[1:5] + ["", "", "", ""])[:4]
rec = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "event": ev, "plugin": plugin,
       "failing_import": imp, "was_enabled": was, "config": os.environ["OC_CFG"],
       "config_backup": os.environ["OC_BAK"], "oc_atomic_upgrade": os.environ["OC_VER"],
       "restore": "set plugins.entries.%s.enabled back to %s in %s; then re-run openclaw doctor (config_backup names the pre-upgrade copy, which a successful upgrade deletes)" % (plugin, was, os.environ["OC_CFG"])}
fd = os.open(os.environ["OC_REC"], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
with os.fdopen(fd, "a") as fh:
    fh.write(json.dumps(rec, sort_keys=True) + "\n")
PY
}

# Disable exactly plugins.entries.<$1>.enabled. rc 0 = done and recorded.
_plugin_disable_entry() {
  local id="$1" imp="$2" staged was
  staged="${OC_CONFIG}.atomic-staged.$$"
  was="$(python3 "$MIGRATOR" plugin-disable "$OC_CONFIG" "$id" "$staged" 2>/dev/null)" || { rm -f "$staged"; return 1; }
  was="${was#was=}"
  [ -s "$staged" ] || { rm -f "$staged"; return 1; }
  # Rollback state BEFORE the write it undoes.
  STATE_CONFIG_CHANGED=1
  # QC-ALLOW-NO-CHOWN: redirect through the existing inode — owner/group/mode preserved by construction.
  if ! cat "$staged" > "$OC_CONFIG" 2>/dev/null; then rm -f "$staged"; return 1; fi
  rm -f "$staged"
  PLUGIN_QUARANTINED="$PLUGIN_QUARANTINED $id"
  _plugin_record quarantined "$id" "$imp" "$was"
  return 0
}

# Name the plugin a doctor output file ($1) blames and disable that entry. Counts against
# PLUGIN_QUARANTINE_MAX; the caller checks PLUGIN_QUARANTINE_COUNT first. rc 0 = one entry disabled
# (run doctor again); rc 1 = nothing attributable, nothing touched; rc 2 = a plugin was named
# but its entry could not be disabled (PLUGIN_WHY).
PLUGIN_QUARANTINE_COUNT=0
PLUGIN_WHY=""
_quarantine_from_output() {
  local hit id imp
  hit="$(python3 "$MIGRATOR" plugin-attribute "$1" "$OC_CONFIG" 2>/dev/null)" || return 1
  id="${hit%%	*}"; imp="${hit#*	}"
  case "$id" in codex) _say "the failing plugin is codex: disabling its entry only - codex is never installed, enabled or accepted here" ;; esac
  if ! _plugin_disable_entry "$id" "$imp"; then
    PLUGIN_WHY="plugin '$id' fails to load ($imp) and doctor spins on it, but its entry in $OC_CONFIG could not be disabled"
    return 2
  fi
  PLUGIN_QUARANTINE_COUNT=$((PLUGIN_QUARANTINE_COUNT+1))
  _ok "QUARANTINED plugin '$id' (module fails to load: $imp): plugins.entries.$id.enabled set to false, nothing else changed; recorded in $PLUGIN_RECORD"
  return 0
}

# Delete the config copy THIS run wrote (step 4). Called only after the upgrade is proven complete.
# A failed delete is a warning, never a failed upgrade: the box is already on the target.
_drop_config_backup() {
  [ -n "$CONFIG_BACKUP" ] && [ -f "$CONFIG_BACKUP" ] || return 0
  if rm -f "$CONFIG_BACKUP" 2>/dev/null && [ ! -e "$CONFIG_BACKUP" ]; then
    _ok "config backup deleted: $CONFIG_BACKUP"
    CONFIG_BACKUP_GONE="$CONFIG_BACKUP"; CONFIG_BACKUP=""
  else
    _warn "config backup could NOT be deleted: $CONFIG_BACKUP"
  fi
  return 0
}

# ─────────────────────────────────────────────────────────────────────────────
# KEEP THE NEW BINARY — what _rollback does once doctor --fix has exited 0 (DOCTOR_RAN=1)
# ─────────────────────────────────────────────────────────────────────────────
# Doctor stamped the config with the new build and migrated the agent/session SQLite databases forward.
# The previous build refuses that pair ("binary older than config") and this script takes no copy of
# the databases to restore, so reinstalling it and starting it on the migrated state only trades one
# failed proof for a crash loop. So from here the box stays on the target:
#   - nothing is reinstalled and the config is NOT restored (the pre-migration backup is KEPT, named below);
#   - the gateway already answers (job loaded, a pid, GET /healthz 200): nothing is touched, the failing
#     proof is logged, exit 71 (STUCK: serving the target, needs takeover);
#   - it does not: ONE clean restart of the new build (stale holders and orphans cleared first, then
#     _restore_gateway proves loaded + pid + /healthz 200 and holds it); if it answers, the same 71;
#     if it is still dark, exit 70: "new binary unhealthy after migration; rollback unsafe".
# A gateway that was not loaded when this began and is not now is left as it was found.
_keep_new_binary() {
  local why="$1" dark=0 failed=0 served=""
  echo "" >&2
  _err "NOT ROLLING BACK: doctor --fix already migrated the config and the agent/session databases with openclaw@${TARGET_VERSION:-the target}, so the previous build is NOT reinstalled (it cannot read migrated state). Failed after: $why"
  [ -z "$CONFIG_BACKUP" ] || _say "the pre-migration config backup is KEPT for takeover: $CONFIG_BACKUP"
  [ -z "$PLUGIN_QUARANTINED" ] || _say "plugins: entry DISABLED because its module fails to load:$PLUGIN_QUARANTINED  (restore steps in $PLUGIN_RECORD)"
  if _gateway_loaded || [ "$GATEWAY_LOADED_AT_START" = "1" ]; then
    if _gateway_loaded && [ -n "$(_gateway_pid)" ] && _healthz_ok; then
      served=1; _down_mark_serving   # answering now: the outage ends here, not after the self-heal, lock and app steps below
      _ok "the gateway answers /healthz 200 (pid $(_gateway_pid)) on the new build - nothing is restarted"
    else
      _say "the new gateway is not answering - ONE clean restart of the NEW build, nothing else"
      _reap_orphan_gateways "before the clean restart" || true
      _reap_state_holders "before the clean restart" || true
      if ! _package_complete; then
        _err "the package is incomplete (${SUP_ENTRY:-package.json} missing) - the gateway cannot be restarted on it"
      else
        _gateway_loaded && launchctl kickstart -k "gui/$UIDN/$GATEWAY_LABEL" >/dev/null 2>&1
        _restore_gateway && served=1
      fi
      [ -n "$served" ] || dark=1
    fi
  else
    _say "no loaded gateway when this began and none now - left as it was found"
  fi
  STATE_QUIESCED=0
  _restore_selfheal || failed=1
  # v1.8.0: same step as the restart, and PROVEN gone.
  _lock_release || failed=1
  _app_restore || true
  _mac_app_check || true
  # The gateway answered above (served) or was restarted: close the down-time clock now.
  [ -n "$served" ] && _down_mark_serving
  _down_record >/dev/null 2>&1 || true
  if [ "$dark" = "1" ]; then
    echo "" >&2
    echo "  ################################################################" >&2
    echo "  ##  new binary unhealthy after migration; rollback unsafe      ##" >&2
    echo "  ################################################################" >&2
    echo "  ##  openclaw@${TARGET_VERSION:-the target} is installed and doctor --fix migrated the config and" >&2
    echo "  ##  the databases. The previous build (${OLD_VERSION:-<unknown>}) is NOT reinstalled: it cannot" >&2
    echo "  ##  read migrated state. The gateway did not come back after ONE clean restart." >&2
    echo "  ##  Pre-migration config backup (kept): ${CONFIG_BACKUP:-<none written>}" >&2
    echo "  ##  Look at:" >&2
    echo "  ##    launchctl print gui/\$(id -u)/$GATEWAY_LABEL" >&2
    echo "  ##    the gateway log under \$HOME/Library/Logs/openclaw/" >&2
    echo "  ##    openclaw config validate     # under the new build's node" >&2
    echo "  ##  Then re-arm the self-heal agent:" >&2
    echo "  ##    bash platform/mac/service-selfheal/install-service-remediate.sh" >&2
    echo "  ################################################################" >&2
    return 70
  fi
  [ "$failed" = "0" ] || _warn "the self-heal agent was not re-armed: bash platform/mac/service-selfheal/install-service-remediate.sh"
  _err "STUCK: openclaw@${TARGET_VERSION:-the target} is installed on migrated state${served:+ and the gateway is serving}, but this proof failed: $why - needs takeover; NOT rolled back"
  return 71
}

# ─────────────────────────────────────────────────────────────────────────────
# ROLLBACK — undoes, in reverse, exactly what was recorded as done.
# ─────────────────────────────────────────────────────────────────────────────
_rollback() {
  local why="$1" failed=0 proved="" rc p
  # doctor --fix exited 0 in this window: the previous build never goes back (see _keep_new_binary).
  # v1.8.0: a doctor killed BY THE DOWN-TIME BUDGET never exited 0, so DOCTOR_RAN stays 0 and the
  # full restore below runs — the config copy goes back and the previous build is started. The
  # flag is asserted here so a future change to DOCTOR_RAN cannot silently turn the 5-minute rule
  # into a keep-new-binary run.
  if [ "$DOCTOR_RAN" = "1" ] && [ "$DOCTOR_BOUNDED_BY_DOWN" != "1" ]; then _keep_new_binary "$why"; return $?; fi
  # The gateway died while the new build was installing under it: that new gateway may have migrated agent
  # databases (59 of them, ~3 s each), which the previous build cannot read. Same rule as DOCTOR_RAN.
  if [ "$NEW_GATEWAY_RAN" = "1" ]; then _keep_new_binary "$why"; return $?; fi
  if [ "$DOCTOR_BOUNDED_BY_DOWN" = "1" ] && [ "$DOCTOR_RAN" = "1" ]; then
    _warn "doctor was recorded as having exited 0 AND as killed by the ${DOWN_BUDGET}s down-time rule; the down-time rule wins: restoring the config copy and starting the previous build"
  fi
  echo "" >&2
  _err "ROLLING BACK: $why"

  if [ "$STATE_CONFIG_CHANGED" = "1" ] && [ -n "$CONFIG_BACKUP" ] && [ -f "$CONFIG_BACKUP" ]; then
    # `cat >` writes THROUGH the existing inode, so the file's owner, group and
    # mode are unchanged by construction — there is no ownership to restore. A
    # cp/mv is what would need a chown; that is exactly why this is a redirect.
    # On a root-run cron a cp would leave the config root-owned, the gateway (a
    # non-root uid) would get EACCES on reload, and every config-touching
    # feature would go dark while it still reported healthy.
    # QC-ALLOW-NO-CHOWN: redirect through the existing inode — owner/group/mode preserved by construction.
    if cat "$CONFIG_BACKUP" > "$OC_CONFIG" 2>/dev/null; then
      _ok "config restored from $CONFIG_BACKUP (inode/owner/mode preserved)"
      proved="$proved config"
      STATE_CONFIG_CHANGED=0
      for p in $PLUGIN_QUARANTINED; do _plugin_record reverted-by-rollback "$p" "" "restored"; done
      PLUGIN_QUARANTINED=""
    else
      _err "CONFIG RESTORE FAILED — the backup is intact at $CONFIG_BACKUP"
      failed=1
    fi
  fi

  if [ "$STATE_BINARY_CHANGED" = "1" ] && [ -n "$OLD_VERSION" ]; then
    if [ "$(_measured_version)" = "$OLD_VERSION" ] && _package_complete; then
      _ok "binary is already openclaw@$OLD_VERSION and the package is complete (measured) - nothing to reinstall"
      proved="$proved binary=$OLD_VERSION"
      STATE_BINARY_CHANGED=0
    else
      _say "reinstalling the previous binary: openclaw@$OLD_VERSION"
      # #21: the gateway job is booted out for the WHOLE npm window (it is loaded here when the
      # failure came after the start, and KeepAlive would respawn it against a half-written tree).
      # The install's exit code is a claim; the MEASURED version and a complete package are the result.
      _npm_install_held "$OLD_VERSION"; rc=$?
      if [ "$rc" -eq 2 ]; then
        _err "BINARY RESTORE NOT ATTEMPTED — the gateway could not be held stopped, and npm into a package a respawning gateway is importing is how a box goes dark"
        failed=1
      elif [ "$(_measured_version)" = "$OLD_VERSION" ] && _package_complete; then
        _ok "binary restored to openclaw@$OLD_VERSION (measured, package complete)"
        proved="$proved binary=$OLD_VERSION"
        STATE_BINARY_CHANGED=0
      else
        _err "BINARY RESTORE FAILED — this box may be left on a build its config does not match"
        failed=1
      fi
    fi
  fi

  if [ "$STATE_QUIESCED" = "1" ]; then
    if [ "$GATEWAY_LOADED_AT_START" = "1" ]; then
      # An orphan gateway or a stale CLI holding the state database would keep the restored gateway
      # from starting (#33).
      _reap_orphan_gateways "before the rollback restart" || true
      _reap_state_holders "before the rollback restart" || true
      # Re-load what we booted out, then PROVE it (loaded + pid + /healthz 200).
      # Never claim a restart from an exit code. #21: never onto a package that is not complete.
      if ! _package_complete; then
        # Always bring the gateway back: one more held reinstall of the previous build to complete the tree. A start is
        # still never attempted onto an INCOMPLETE package (it only crash-loops, #21); a repaired one is started below.
        _warn "the package is incomplete (${SUP_ENTRY:-package.json} missing) - one more held reinstall of openclaw@$OLD_VERSION before giving up on the gateway"
        _npm_install_held "$OLD_VERSION" || true
      fi
      if ! _package_complete; then
        _err "GATEWAY NOT RE-LOADED — the package is incomplete (${SUP_ENTRY:-package.json} missing); bootstrapping onto it would only crash-loop. Repair the package first (steps below)"
        failed=1
      elif _restore_gateway; then
        proved="$proved gateway(loaded+pid+healthz200)"
        STATE_QUIESCED=0
      else
        # Always bring the gateway back: one more bounded attempt (after reaping whatever holds the
        # state database) before this counts as a failed rollback that needs a human.
        _warn "gateway restore not proven - last-ditch restart before giving up"
        _reap_orphan_gateways "last-ditch restart" || true
        _reap_state_holders "last-ditch restart" || true
        if _restore_gateway; then
          proved="$proved gateway(loaded+pid+healthz200, last-ditch)"
          STATE_QUIESCED=0
        else
          _err "GATEWAY RESTORE NOT PROVEN — the box is DOWN or unhealthy"
          failed=1
        fi
      fi
    else
      _say "no loaded gateway ($SUPERVISOR) when this began — nothing was booted out, nothing to put back"
      STATE_QUIESCED=0
    fi
  fi

  _restore_selfheal || failed=1
  # v1.8.0: the lock goes in the same step as the gateway restart above — and is PROVEN
  # gone. (A lock left behind stands the self-heal agent down for good.)
  _lock_release || failed=1
  # v1.5.0: the app this run quit comes back on every path; it never decides whether the rollback held.
  if [ "$STATE_APP_STOPPED" = "1" ]; then
    _app_restore && proved="$proved app" || true
  fi
  _mac_app_check || true

  if [ "$failed" = "1" ]; then
    _down_record >/dev/null 2>&1 || true
    echo "" >&2
    echo "  ################################################################" >&2
    echo "  ##  ROLLBACK FAILED — THIS BOX NEEDS A HUMAN NOW              ##" >&2
    echo "  ################################################################" >&2
    echo "  ##  Config backup : ${CONFIG_BACKUP:-<none written>}" >&2
    echo "  ##  Previous build: ${OLD_VERSION:-<unknown>}" >&2
    echo "  ##  Repair by hand:" >&2
    echo "  ##    cat '${CONFIG_BACKUP:-BACKUP}' > '$OC_CONFIG'" >&2
    echo "  ##    npm install -g ${SUP_PREFIX:+--prefix $SUP_PREFIX }openclaw@${OLD_VERSION:-<version>}" >&2
    echo "  ##    launchctl bootstrap gui/\$(id -u) \\" >&2
    echo "  ##      \$HOME/Library/LaunchAgents/$GATEWAY_LABEL.plist" >&2
    echo "  ##    launchctl kickstart gui/\$(id -u)/$GATEWAY_LABEL" >&2
    echo "  ##    curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:<port>/healthz   # must print 200 (https and curl -k when gateway.tls.enabled)" >&2
    echo "  ##  Then re-arm the self-heal agent:" >&2
    echo "  ##    bash platform/mac/service-selfheal/install-service-remediate.sh" >&2
    echo "  ################################################################" >&2
    return 70
  fi
  _ok "rollback complete and VERIFIED:${proved:- nothing needed undoing}"
  _down_record || true
  return 78
}

_refuse_banner() {
  local reason="$1" state="$2"
  echo "" >&2
  echo "  ################################################################" >&2
  echo "  ##  UPGRADE REFUSED — ATOMIC SCHEMA-MIGRATION GATE             ##" >&2
  echo "  ################################################################" >&2
  echo "  ##  Box    : $(hostname 2>/dev/null || uname -n 2>/dev/null || echo unknown)" >&2
  echo "  ##  Config : $OC_CONFIG" >&2
  echo "  ##" >&2
  echo "  ##  $reason" >&2
  echo "  ##  $state" >&2
  echo "  ##" >&2
  echo "  ##  A box left one build stale is recoverable. A dark box is not." >&2
  echo "  ##  Inspect with:  bash $0 --detect" >&2
  echo "  ################################################################" >&2
  echo "" >&2
}

# ─────────────────────────────────────────────────────────────────────────────
# v1.7.0 CONTAINER REBIND (Docker/VPS: Hostinger-style <project>-openclaw-1 and Contabo oc-<client>)
# ─────────────────────────────────────────────────────────────────────────────
# The roll runs update-skills.sh INSIDE the container (bfr-roll.py: ssh <host> docker exec), so the
# ten-department migration calls --rebind-workspaces in here. Until v1.6.0 that refused (exit 79) and every
# moved department agent kept refusing messages. What a client's repair on 2026-12-06 proved:
#
# wrapper  On the Hostinger image the gateway is spawned ONCE by the image wrapper (`node server.mjs`, cwd
#          /hostinger): `spawn("openclaw", ["gateway","run","--port",<port>,"--bind","loopback"])`, stdio
#          inherited, and on exit it only logs - it NEVER respawns it and has no restart API. So the gateway can
#          be stopped without stopping the container, and the only way back that is not a container restart is
#          the wrapper's own command, with the wrapper's own environment, working directory and stdout/stderr
#          (the container log). That is what this does; the new gateway's parent is the container's init (the
#          wrapper cannot adopt it) until the next container start puts it back under the wrapper. Said so.
# main     A gateway that IS the container's main process (Contabo render-base `exec node openclaw.mjs gateway`,
#          or under docker-init/tini) cannot be stopped without stopping the container, and this script never
#          restarts a container: REFUSED (78), nothing stopped, named.
# watchdog The host cron watchdog (/usr/local/bin/openclaw-gw-watchdog.sh, one cron line per container, state
#          dir WD_STATE_DIR, pause file <state dir>/paused) saw the stopped gateway and ran `docker restart`,
#          killing doctor. It lives on the HOST, which nothing in here can see. So before anything stops, this
#          asks the host through a request/ack file pair in <root>/fleet-refresh/host-watchdog/ (the roll's host
#          relay, bfr-roll.py, answers: it pauses every watchdog that covers this container by its documented
#          pause file and removes exactly the pause files it created on release, on its own deadline, or when
#          the box job ends). No answer, or "undetermined", is a REFUSAL with nothing stopped - an absence that
#          cannot be proven from in here is not an absence. OC_ATOMIC_HOST_WATCHDOG=operator-paused is the
#          operator's statement that they paused it on the host themselves. The release is sent on EVERY exit
#          path (trap), success or failure.
# doctor   OpenClaw 2026.11.3 has no exclude for doctor's pre-repair capture (dist/doctor-original-capture-*.mjs:
#          a fixed 600 s bound, then "Original state capture was unavailable ... Doctor will continue"), and no
#          scoped fix (--only/--skip need --lint). So nothing is excluded; doctor's own 600 s cap bounds the
#          capture. A client's doctor ran ~63 minutes, so the container default bound is 5400 s.
#
# rc 0 rebound (or nothing to do) and the state database shows 0 repointed, gateway answering /healthz;
# 78 refused or rolled back (gateway answering again); 70 the gateway could not be brought back; 71 doctor
# ran, a later proof failed, the gateway is serving; 3 undetermined. Never success without repointed=0.

PROC_ROOT="${OC_ATOMIC_PROC_ROOT:-/proc}"            # test seam: a fake /proc tree
WATCHDOG_ACK_SECONDS="$(_uint "${OC_ATOMIC_WATCHDOG_ACK_SECONDS:-}" 90)"
CTR_HEALTH_TIMEOUT="$(_uint "${OC_ATOMIC_CONTAINER_HEALTH_TIMEOUT:-}" 300)"
CTR_GW_PID=""; CTR_GW_START=""; CTR_GW_KIND=""; CTR_WRAPPER_PID=""; CTR_PORT=""; CTR_NEW_PID=""
CTR_STOPPED=0; CTR_REPORT=""; CTR_LOCKED=0
HWD_DIR=""; HWD_NONCE=""; HWD_STATE="not-asked"; HWD_DETAIL=""

# The in-container process reader and launcher. Reads ONLY argument vectors, parent ids, start times,
# working directories and (for the launch) the wrapper's environment, which is passed to the new gateway
# and never printed. scan <proc> <self-pid>: key=value lines. launch <proc> <wrapper-pid> <port> <fallback-log>.
IFS= read -r -d '' PY_CTR <<'PY_CTR'
import os, re, shutil, subprocess, sys

def args_of(proc, pid):
    try:
        with open(os.path.join(proc, str(pid), "cmdline"), "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    return [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a != b""]

def stat_of(proc, pid):
    try:
        with open(os.path.join(proc, str(pid), "stat")) as fh:
            s = fh.read()
    except OSError:
        return None
    f = s[s.rfind(")") + 2:].split()
    return {"state": f[0], "ppid": f[1], "start": f[19] if len(f) > 19 else ""} if len(f) > 1 else None

def is_gateway(a):
    if not a:
        return False
    if a[0].strip().startswith("openclaw-gateway"):
        return True
    seen = False
    for t in a:
        b = os.path.basename(t)
        if not seen:
            if t.startswith("-") or b in ("node", "nodejs"):
                continue
            if b in ("openclaw", "openclaw.mjs", "openclaw.real") or t.endswith("/openclaw/dist/index.js"):
                seen = True
                continue
            return False
        if t.startswith("-"):
            continue
        return t == "gateway"
    return False

def wrapper_script(a):
    if not a or os.path.basename(a[0]) not in ("node", "nodejs"):
        return None
    for t in a[1:]:
        if t.startswith("-"):
            continue
        return t if os.path.basename(t) == "server.mjs" else None
    return None

def scan(proc, self_pid):
    gws, wrappers = [], []
    for d in os.listdir(proc):
        if not d.isdigit() or d == self_pid:
            continue
        a = args_of(proc, d)
        st = stat_of(proc, d)
        if a is None or st is None or st["state"] == "Z":
            continue
        try:
            os.kill(int(d), 0)
        except ProcessLookupError:
            continue                                # gone: a stale entry is never counted
        except PermissionError:
            pass
        if is_gateway(a):
            gws.append((d, st))
        elif wrapper_script(a):
            wrappers.append(d)
    print("gw_count=%d" % len(gws))
    print("wrapper_count=%d" % len(wrappers))
    p1 = args_of(proc, 1) or []
    print("pid1=%s" % (os.path.basename(p1[0]) if p1 else ""))
    if len(gws) != 1:
        return
    pid, st = gws[0]
    print("gw_pid=%s" % pid)
    print("gw_ppid=%s" % st["ppid"])
    print("gw_start=%s" % st["start"])
    pa = args_of(proc, st["ppid"]) or []
    print("parent=%s" % (os.path.basename(pa[0]) if pa else ""))
    if pid == "1":
        print("kind=main"); return
    if wrapper_script(pa):
        kind, w = "wrapper", st["ppid"]
    elif st["ppid"] == "1" and len(wrappers) == 1:
        kind, w = "detached", wrappers[0]       # an earlier relaunch outside the wrapper; the wrapper still runs
    elif st["ppid"] == "1":
        print("kind=main"); return              # the container's command runs the gateway under an init
    else:
        print("kind=unknown"); return
    print("kind=%s" % kind)
    print("wrapper_pid=%s" % w)
    wa = args_of(proc, w) or []
    try:
        cwd = os.readlink(os.path.join(proc, w, "cwd"))
    except OSError:
        cwd = ""
    s = wrapper_script(wa) or ""
    path = s if os.path.isabs(s) else os.path.join(cwd, s)
    print("wrapper_file=%s" % path)
    try:
        text = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        print("launch=undetermined"); print("launch_why=the wrapper file %s cannot be read" % path); return
    m = re.search(r'\(\s*"openclaw"\s*,\s*\[\s*"gateway"\s*,\s*"run"\s*,\s*"--port"\s*,\s*([A-Za-z_$][\w$]*)\.toString\(\)\s*,\s*"--bind"\s*,\s*"loopback"\s*\]', text)
    if not m:
        print("launch=undetermined"); print("launch_why=the wrapper does not spawn openclaw gateway run --port <n> --bind loopback"); return
    v = re.search(r'(?:\bvar\s+|\blet\s+|\bconst\s+|,\s*)' + re.escape(m.group(1)) + r'\s*=\s*(\d+)\b', text)
    if not v:
        print("launch=undetermined"); print("launch_why=the wrapper's port variable %s has no literal value" % m.group(1)); return
    print("launch=ok")
    print("port=%s" % v.group(1))

def environ_of(proc, pid):
    with open(os.path.join(proc, str(pid), "environ"), "rb") as fh:
        raw = fh.read()
    env = {}
    for item in raw.split(b"\0"):
        if b"=" in item:
            k, v = item.split(b"=", 1)
            env[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
    return env

def sink(proc, pid, fd, fallback):
    try:
        return open(os.path.join(proc, str(pid), "fd", str(fd)), "ab", buffering=0), "the wrapper's fd %d (container log)" % fd
    except OSError:
        return open(fallback, "ab", buffering=0), fallback

def launch(proc, w, port, fallback):
    env = environ_of(proc, w)
    cwd = os.readlink(os.path.join(proc, w, "cwd"))
    exe = shutil.which("openclaw", path=env.get("PATH", ""))
    if not exe:
        print("launch_error=openclaw is not on the wrapper's PATH"); sys.exit(1)
    out, where = sink(proc, w, 1, fallback)
    err, _ = sink(proc, w, 2, fallback)
    p = subprocess.Popen([exe, "gateway", "run", "--port", str(port), "--bind", "loopback"], env=env, cwd=cwd,
                         stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True, close_fds=True)
    print("new_pid=%d" % p.pid)
    print("output=%s" % where)

def path_of(proc, w):
    print(environ_of(proc, w).get("PATH", ""))

cmd = sys.argv[1]
if cmd == "scan":
    scan(sys.argv[2], sys.argv[3])
elif cmd == "launch":
    launch(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
elif cmd == "path":
    path_of(sys.argv[2], sys.argv[3])
PY_CTR

_ctr_py() { python3 -I -c "$PY_CTR" "$@"; }
# The version of the openclaw the wrapper runs (PATH already puts the wrapper's PATH first).
_ctr_version() { openclaw --version 2>/dev/null | head -1 | grep -oE '[0-9]+\.[0-9]+\.[0-9]+([-.][A-Za-z0-9.]+)?' | head -1; }

# Fills CTR_* from one scan. rc 0 = exactly one gateway and a launch spec this script can reproduce.
_ctr_identify() {
  local out
  out="$(_ctr_py scan "$PROC_ROOT" "$$" 2>&1)" || { CTR_REPORT="the process scan failed: $(printf '%s' "$out" | tail -1)"; return 1; }
  CTR_GW_PID="$(printf '%s\n' "$out" | sed -n 's/^gw_pid=//p')"
  CTR_GW_START="$(printf '%s\n' "$out" | sed -n 's/^gw_start=//p')"
  CTR_GW_KIND="$(printf '%s\n' "$out" | sed -n 's/^kind=//p')"
  CTR_WRAPPER_PID="$(printf '%s\n' "$out" | sed -n 's/^wrapper_pid=//p')"
  CTR_PORT="$(printf '%s\n' "$out" | sed -n 's/^port=//p')"
  local n parent pid1 launch why wfile
  n="$(printf '%s\n' "$out" | sed -n 's/^gw_count=//p')"
  parent="$(printf '%s\n' "$out" | sed -n 's/^parent=//p')"
  pid1="$(printf '%s\n' "$out" | sed -n 's/^pid1=//p')"
  launch="$(printf '%s\n' "$out" | sed -n 's/^launch=//p')"
  why="$(printf '%s\n' "$out" | sed -n 's/^launch_why=//p')"
  wfile="$(printf '%s\n' "$out" | sed -n 's/^wrapper_file=//p')"
  _say "container : gateway processes=$n pid=${CTR_GW_PID:--} parent=${parent:--} kind=${CTR_GW_KIND:--} pid1=${pid1:--} wrapper=${CTR_WRAPPER_PID:--} ${wfile:+($wfile)}"
  if [ "$n" != "1" ]; then
    CTR_REPORT="expected exactly one gateway process in this container and found ${n:-none} - which one the wrapper owns is undetermined"
    return 1
  fi
  case "$CTR_GW_KIND" in
    wrapper|detached) ;;
    main) CTR_REPORT="the gateway (pid $CTR_GW_PID, parent ${parent:-?}) is this container's main process: stopping it stops the container, and this script never restarts a container"; return 1 ;;
    *) CTR_REPORT="the gateway's parent '${parent:-?}' is not the image wrapper (node server.mjs) this script knows how to stand in for"; return 1 ;;
  esac
  if [ "$launch" != "ok" ] || [ -z "$CTR_PORT" ]; then
    CTR_REPORT="the wrapper's own gateway command cannot be reproduced exactly: ${why:-unknown}"
    return 1
  fi
  return 0
}

_ctr_stat_field() {  # <pid> <n>: field n (after the comm) of /proc/<pid>/stat: 1 state, 20 starttime
  [ -r "$PROC_ROOT/$1/stat" ] || return 0
  sed 's/.*) //' "$PROC_ROOT/$1/stat" 2>/dev/null | awk -v n="$2" '{print $n}'
}
# Gone = not signalable, or a zombie (a zombie still answers kill -0).
_ctr_pid_gone() {
  kill -0 "$1" 2>/dev/null || return 0
  [ "$(_ctr_stat_field "$1" 1)" = "Z" ] && return 0
  return 1
}
_ctr_ws_now() { python3 "$MIGRATOR" workspace-moves "$OC_ROOT_DIR/state/openclaw.sqlite" 2>&1 | sed -n 's/^WORKSPACE_MOVES //p' | tail -1; }
_ctr_port_ok() { _healthz_ok "$CTR_PORT"; }   # the wrapper's port, the same TLS rule as every other probe
_ctr_port_quiet() { ! _ctr_port_ok; }

# ── Host watchdog handshake. request: "op=<pause|release> nonce=<n> epoch=<s> ttl=<s>"; the host relay writes
# ── ack: "nonce=<n> state=<paused|none|undetermined|released> detail=<text>". Only a matching nonce counts.
_hwd_ack_field() { sed -n "s/.* $1=\\([^ ]*\\).*/\\1/p" "$HWD_DIR/ack" 2>/dev/null | head -1; }
_hwd_ack_is() {  # <state>
  [ -f "$HWD_DIR/ack" ] || return 1
  grep -Eq "^nonce=$HWD_NONCE state=$1( |\$)" "$HWD_DIR/ack" 2>/dev/null
}
_hwd_ack_any() { [ -f "$HWD_DIR/ack" ] && grep -q "^nonce=$HWD_NONCE state=" "$HWD_DIR/ack" 2>/dev/null; }
_hwd_pause() {
  local ttl
  HWD_DIR="$OC_ROOT_DIR/fleet-refresh/host-watchdog"
  if [ "${OC_ATOMIC_HOST_WATCHDOG:-}" = "operator-paused" ]; then
    HWD_STATE="operator-paused"
    _warn "host watchdog: OC_ATOMIC_HOST_WATCHDOG=operator-paused - the operator states every host watchdog for this container is paused; no host relay is asked"
    return 0
  fi
  mkdir -p "$HWD_DIR" 2>/dev/null || { HWD_STATE="undetermined"; HWD_DETAIL="cannot create $HWD_DIR"; return 1; }
  HWD_NONCE="$$-$(date +%s)"
  ttl=$((DOCTOR_TIMEOUT + FTS_TIMEOUT + CTR_HEALTH_TIMEOUT + 1800))
  rm -f "$HWD_DIR/ack" 2>/dev/null
  printf 'op=pause nonce=%s epoch=%s ttl=%s\n' "$HWD_NONCE" "$(date +%s)" "$ttl" > "$HWD_DIR/request.tmp" \
    && mv -f "$HWD_DIR/request.tmp" "$HWD_DIR/request" || { HWD_STATE="undetermined"; HWD_DETAIL="cannot write $HWD_DIR/request"; return 1; }
  HWD_STATE="asked"
  _say "host watchdog: asking the host relay to pause every host watchdog that covers this container (request $HWD_DIR/request, waiting up to ${WATCHDOG_ACK_SECONDS}s, pause lifetime ${ttl}s)"
  if ! _poll "$WATCHDOG_ACK_SECONDS" _hwd_ack_any; then
    HWD_STATE="no-answer"
    HWD_DETAIL="no host relay answered within ${WATCHDOG_ACK_SECONDS}s (the Big Fleet Roll starts one on the Docker host for each box job; a run without it cannot see the host's watchdogs)"
    return 1
  fi
  HWD_DETAIL="$(sed -n 's/.* detail=//p' "$HWD_DIR/ack" | head -1)"
  if _hwd_ack_is paused; then HWD_STATE="paused"; _ok "host watchdog: paused by the host relay ($HWD_DETAIL)"; return 0; fi
  if _hwd_ack_is none; then HWD_STATE="none"; _ok "host watchdog: the host relay found none that covers this container ($HWD_DETAIL)"; return 0; fi
  HWD_STATE="$(_hwd_ack_field state)"
  [ -n "$HWD_STATE" ] || HWD_STATE="undetermined"
  return 1
}
_hwd_release() {
  [ "$HWD_STATE" = "paused" ] || [ "$HWD_STATE" = "none" ] || [ "$HWD_STATE" = "asked" ] || [ "$HWD_STATE" = "no-answer" ] || return 0
  printf 'op=release nonce=%s epoch=%s ttl=0\n' "$HWD_NONCE" "$(date +%s)" > "$HWD_DIR/request.tmp" 2>/dev/null \
    && mv -f "$HWD_DIR/request.tmp" "$HWD_DIR/request" 2>/dev/null
  if [ "$HWD_STATE" = "paused" ]; then
    if _poll 30 _hwd_ack_is released; then
      _ok "host watchdog: un-paused by the host relay ($(sed -n 's/.* detail=//p' "$HWD_DIR/ack" | head -1))"
    else
      _warn "host watchdog: the release was sent but the host relay did not confirm it within 30s; the relay removes its own pause files at its deadline and when the box job ends"
    fi
  fi
  HWD_STATE="released"
}

# Start the gateway the way the wrapper does (its command, environment, working directory, stdout/stderr).
_ctr_start_gateway() {
  local out
  CTR_NEW_PID=""
  if [ -z "$CTR_WRAPPER_PID" ] || ! kill -0 "$CTR_WRAPPER_PID" 2>/dev/null; then
    _err "the wrapper (pid ${CTR_WRAPPER_PID:-?}) is gone - its gateway command cannot be reproduced"
    return 1
  fi
  mkdir -p "$OC_ROOT_DIR/logs" 2>/dev/null
  out="$(_ctr_py launch "$PROC_ROOT" "$CTR_WRAPPER_PID" "$CTR_PORT" "$OC_ROOT_DIR/logs/gateway-rebind-relaunch.log" 2>&1)"
  CTR_NEW_PID="$(printf '%s\n' "$out" | sed -n 's/^new_pid=//p')"
  if [ -z "$CTR_NEW_PID" ]; then
    _err "the gateway could not be launched: $(printf '%s' "$out" | tail -1)"
    return 1
  fi
  _say "gateway launched the way the wrapper launches it: openclaw gateway run --port $CTR_PORT --bind loopback (pid $CTR_NEW_PID, the wrapper's environment and working directory, output to $(printf '%s\n' "$out" | sed -n 's/^output=//p'))"
  return 0
}
# Stable pid for STABILITY_SECONDS, then /healthz 200 within CTR_HEALTH_TIMEOUT.
_ctr_prove_started() {
  local i=0
  _poll "$CTR_HEALTH_TIMEOUT" _ctr_port_ok || { _err "GET /healthz on port $CTR_PORT never answered 200 within ${CTR_HEALTH_TIMEOUT}s"; return 1; }
  while [ "$i" -lt "$STABILITY_SECONDS" ]; do
    _ctr_pid_gone "$CTR_NEW_PID" && { _err "the gateway (pid $CTR_NEW_PID) exited during the ${STABILITY_SECONDS}s stability window"; return 1; }
    sleep 1; i=$((i+1))
  done
  _ctr_pid_gone "$CTR_NEW_PID" && { _err "the gateway (pid $CTR_NEW_PID) exited during the stability window"; return 1; }
  _ctr_port_ok || { _err "the gateway stopped answering /healthz during the stability window"; return 1; }
  _ok "gateway up, stable for ${STABILITY_SECONDS}s and answering /healthz 200 (pid $CTR_NEW_PID)"
  return 0
}
# Stop the identified gateway BY IDENTITY and prove it is gone: pid gone, port quiet, no other gateway.
_ctr_stop_gateway() {
  local pid="$CTR_GW_PID" n
  if [ "$(_ctr_stat_field "$pid" 20)" != "$CTR_GW_START" ]; then
    _err "gateway pid $pid no longer has the start time it was identified with - not signalled"
    return 1
  fi
  local bt; bt="$(_bootout_wait_seconds)"
  _say "stopping the gateway (pid $pid, SIGTERM; up to ${bt}s) - the wrapper does not respawn it"
  kill -TERM "$pid" 2>/dev/null
  CTR_STOPPED=1
  _down_mark_stopped "container rebind: the gateway is being stopped"
  if ! _poll "$bt" _ctr_pid_gone "$pid"; then
    _warn "gateway pid $pid survived SIGTERM for ${bt}s - SIGKILL"
    kill -KILL "$pid" 2>/dev/null
    _poll 10 _ctr_pid_gone "$pid" || { _err "gateway pid $pid did not stop"; return 1; }
  fi
  _poll 30 _ctr_port_quiet || { _err "something still answers on port $CTR_PORT after the gateway stopped"; return 1; }
  n="$(_ctr_py scan "$PROC_ROOT" "$$" 2>/dev/null | sed -n 's/^gw_count=//p')"
  [ "$n" = "0" ] || { _err "a gateway process is running again (count ${n:-?}) - something respawned it"; return 1; }
  _ok "gateway stopped and proven gone (pid gone, port $CTR_PORT quiet, no gateway process)"
  return 0
}

# Every exit path: start the gateway again if this run stopped it and nothing answers, release the host
# watchdog, the maintenance lock and the lease. Prints nothing when there is nothing to do.
_ctr_cleanup() {
  if [ "$CTR_STOPPED" = "1" ] && ! _ctr_port_ok; then
    _warn "exit with the gateway stopped - starting it again before anything is released"
    _ctr_start_gateway && _ctr_prove_started || _err "the gateway could NOT be brought back - see the banner"
  fi
  [ "$CTR_STOPPED" = "1" ] && _ctr_port_ok && _down_mark_serving
  _hwd_release
  # v1.8.0: lock in the same step as the restart, PROVEN gone, down time recorded.
  [ "$CTR_LOCKED" = "1" ] && { _lock_release; CTR_LOCKED=0; }
  _down_record >/dev/null 2>&1 || true
  _lease_release
}

_ctr_restore_config() {
  [ -n "$CONFIG_BACKUP" ] && [ -f "$CONFIG_BACKUP" ] || return 0
  # QC-ALLOW-NO-CHOWN: redirect through the existing inode - owner/group/mode preserved by construction.
  if cat "$CONFIG_BACKUP" > "$OC_CONFIG" 2>/dev/null; then _ok "config restored from $CONFIG_BACKUP"; else _err "config could NOT be restored from $CONFIG_BACKUP"; fi
}

# The end of a failed run after the gateway was stopped. $1 = reason.
_ctr_fail() {
  local why="$1"
  WORKSPACE_REPORT="$(_ctr_ws_now)"
  _err "CONTAINER REBIND FAILED: $why"
  if [ "$DOCTOR_RAN" = "0" ]; then _ctr_restore_config; fi
  if ! _ctr_port_ok; then
    if ! { _ctr_start_gateway && _ctr_prove_started; } && ! { _warn "gateway start not proven - last-ditch start"; _ctr_start_gateway && _ctr_prove_started; }; then
      _refuse_banner "ROLLBACK FAILED - the gateway is DOWN in this container: $why" \
        "Start it the way the wrapper does: cd <wrapper dir> && openclaw gateway run --port $CTR_PORT --bind loopback (as the container user), or restart the container from the host."
      CTR_STOPPED=0
      echo "WORKSPACE_REBIND ${WORKSPACE_REPORT:-undetermined} result=gateway-down"
      return 70
    fi
  fi
  CTR_STOPPED=0
  if [ "$DOCTOR_RAN" = "1" ]; then
    _warn "doctor --fix ran (the state may be migrated), a later proof failed, the gateway is serving - needs takeover (config backup kept: ${CONFIG_BACKUP:-none})"
    echo "WORKSPACE_REBIND ${WORKSPACE_REPORT:-undetermined} result=stuck"
    return 71
  fi
  echo "WORKSPACE_REBIND ${WORKSPACE_REPORT:-undetermined} result=rolled-back"
  return 78
}

do_rebind_container() {
  local wsout wsrc ts wpath
  SUPERVISOR="container"
  MODE_WORD="rebind-container"
  [ -n "${OC_ATOMIC_DOCTOR_TIMEOUT:-}" ] || DOCTOR_TIMEOUT=5400
  _say "container : --rebind-workspaces INSIDE a container (v$VERSION): the gateway is stopped and started the way its image wrapper starts it; the container is never restarted"
  _lease_acquire
  case "$?" in
    0) trap '_ctr_cleanup' EXIT ;;
    3) _refuse_banner "The SHARED INSTALLATION LEASE is held by another live updater (pid $(_lease_rpid))." "Nothing was changed. Wait for the holder to finish, then re-run."
       echo "WORKSPACE_REBIND undetermined result=refused"; return 78 ;;
    *) _refuse_banner "The shared installation lease at $OC_LEASE_PATH could not be taken or written." "Nothing was changed."
       echo "WORKSPACE_REBIND undetermined result=refused"; return 78 ;;
  esac
  if ! command -v python3 >/dev/null 2>&1 || [ ! -f "$MIGRATOR" ]; then
    _refuse_banner "python3 or the checker $MIGRATOR is missing." "Nothing was changed."
    echo "WORKSPACE_REBIND undetermined result=refused"; return 78
  fi
  # READ-ONLY FIRST, exactly as on a launchd box.
  wsout="$(python3 "$MIGRATOR" workspace-moves "$OC_ROOT_DIR/state/openclaw.sqlite" 2>&1)"; wsrc=$?
  printf '%s\n' "$wsout" | sed 's/^/    ws| /'
  WORKSPACE_REPORT="$(printf '%s\n' "$wsout" | sed -n 's/^WORKSPACE_MOVES //p' | tail -1)"
  case "$wsrc" in
    0) ;;
    1) _refuse_banner "At least one repointed workspace is NOT a plain folder move (BLOCKED lines above: $(printf '%s\n' "$wsout" | grep '^BLOCKED ' | head -5 | tr '\n' ';' | sed 's/;$//'))." \
         "Nothing was changed. Fix those paths (restore the original folder or link), then re-run --rebind-workspaces."
       echo "WORKSPACE_REBIND ${WORKSPACE_REPORT:-undetermined} result=blocked"; return 78 ;;
    *) _err "the moved-workspace check is UNDETERMINED: $(printf '%s\n' "$wsout" | tail -1) - nothing was changed"
       echo "WORKSPACE_REBIND undetermined result=undetermined"; return 3 ;;
  esac
  if ! printf '%s' "$WORKSPACE_REPORT" | grep -q '^repointed=[1-9]'; then
    _ok "no workspace is repointed ($WORKSPACE_REPORT) - nothing to rebind, nothing was stopped"
    echo "WORKSPACE_REBIND ${WORKSPACE_REPORT:-repointed=0} result=nothing-to-do"; return 0
  fi
  if ! _ctr_identify; then
    _refuse_banner "REFUSED in this container: $CTR_REPORT." "Nothing was changed; the gateway was not touched. The moved department agents stay unrebound (workspaceRebindPending)."
    echo "WORKSPACE_REBIND $WORKSPACE_REPORT result=refused reason=gateway-supervisor"; return 78
  fi
  wpath="$(_ctr_py path "$PROC_ROOT" "$CTR_WRAPPER_PID" 2>/dev/null)"
  if [ -n "$wpath" ]; then PATH="$wpath:$PATH"; export PATH; fi   # doctor runs the openclaw the wrapper runs
  if ! command -v openclaw >/dev/null 2>&1; then
    _refuse_banner "openclaw is not on the wrapper's PATH or this PATH." "Nothing was changed."
    echo "WORKSPACE_REBIND $WORKSPACE_REPORT result=refused"; return 78
  fi
  _say "rebind    : $WORKSPACE_REPORT on the installed build $(_ctr_version) (no install); doctor bound ${DOCTOR_TIMEOUT}s"
  if [ "$DRY_RUN" = "1" ]; then
    _say "DRY RUN - the container rebind plan, touching nothing:"
    echo "    1. ask the host relay to pause every host watchdog covering this container ($OC_ROOT_DIR/fleet-refresh/host-watchdog/); no answer or 'undetermined' = refuse, nothing stopped"
    echo "    2. maintenance lock; config backup"
    echo "    3. SIGTERM the gateway pid $CTR_GW_PID (identity: start time), prove it gone, port $CTR_PORT quiet, no gateway respawned"
    echo "    4. the moved-workspace check again; FTS5 repair; openclaw doctor --fix --non-interactive --force (bounded ${DOCTOR_TIMEOUT}s); model/provider names identical; repointed=0"
    echo "    5. openclaw config validate; start the gateway with the wrapper's command, environment, working directory and output; stable ${STABILITY_SECONDS}s and /healthz 200"
    echo "    6. delete the config backup; release the lock and the host watchdog pause (on every exit path)"
    echo "WORKSPACE_REBIND $WORKSPACE_REPORT result=dry-run"
    return 0
  fi
  if ! _hwd_pause; then
    _refuse_banner "REFUSED: the host watchdog could not be proven paused (${HWD_STATE}: ${HWD_DETAIL:-no detail}). A host watchdog that sees the gateway stopped runs \`docker restart\` on this container and kills doctor (2026-12-06)." \
      "Nothing was changed; the gateway was not touched. Run the rebind from the Big Fleet Roll (it starts the host relay), or pause the watchdog on the host and set OC_ATOMIC_HOST_WATCHDOG=operator-paused."
    echo "WORKSPACE_REBIND $WORKSPACE_REPORT result=refused reason=host-watchdog-$HWD_STATE"; return 78
  fi
  _lock_acquire || { _refuse_banner "Could not acquire the maintenance lock." "Nothing was changed."; echo "WORKSPACE_REBIND $WORKSPACE_REPORT result=refused"; return 78; }
  CTR_LOCKED=1
  if [ -f "$OC_CONFIG" ]; then
    ts="$(date +%Y%m%d-%H%M%S)"
    CONFIG_BACKUP="${OC_CONFIG}.bak-pre-atomic-rebind-${ts}"
    cp -p "$OC_CONFIG" "$CONFIG_BACKUP" 2>/dev/null || { CONFIG_BACKUP=""; _refuse_banner "the config could not be backed up" "Nothing was changed."; echo "WORKSPACE_REBIND $WORKSPACE_REPORT result=refused"; return 78; }
    _ok "config backed up: $CONFIG_BACKUP"
  fi
  if ! _ctr_stop_gateway; then _ctr_fail "the gateway could not be stopped and proven gone"; return $?; fi
  if ! _migrate_state_with_doctor; then _ctr_fail "$DOCTOR_WHY"; return $?; fi
  # ── RE-APPLY THE QWEN SKILL-COLLISION FIX AFTER DOCTOR (VPS FIX 5) ─────────
  # Doctor just ran with the gateway down; if it re-cloned the three upstream
  # qwen-mm plugins, all three skills are back in folders named "skill" and
  # two are silently dropped at the next start. Re-apply the canonical rename
  # (skill-video-edit / skill-video-memory; core keeps "skill") here, after
  # doctor and before the gateway restart below - the same position step 7d
  # holds on the --upgrade path. Idempotent; advisory (never fails the
  # rebind). A standalone `openclaw update repair` is the external OpenClaw
  # binary - no repo hook exists on it (see step 7d); the next roll covers it.
  # >>> QWENFIX-AFTER-DOCTOR-BEGIN (extracted verbatim by tests/unit/fix-qwen-skill-collision.test.sh)
  if [ -f "$SCRIPT_DIR/fix-qwen-skill-collision.sh" ]; then
    OPENCLAW_ROOT="$OC_ROOT_DIR" QWEN_FIX_SKIP_CONSENT=1 bash "$SCRIPT_DIR/fix-qwen-skill-collision.sh" "$OC_ROOT_DIR/extensions" 2>&1 \
      | sed 's/^/[oc-atomic-upgrade] /' || true
  else
    _warn "fix-qwen-skill-collision.sh is not beside this script ($SCRIPT_DIR) - the qwen skill rename was NOT re-applied after doctor in this container; run scripts/fix-qwen-skill-collision.sh manually (the next update-skills.sh roll also re-applies it)"
  fi
  # <<< QWENFIX-AFTER-DOCTOR-END
  if [ -f "$OC_CONFIG" ] && ! _config_valid_for_installed_binary; then
    _ctr_fail "the installed build REJECTS the config after doctor (issues above)"; return $?
  fi
  if ! _ctr_start_gateway; then _ctr_fail "the gateway could not be started"; return $?; fi
  if ! _ctr_prove_started; then _ctr_fail "the gateway did not stay up"; return $?; fi
  CTR_STOPPED=0
  # The state database decides, once more, with the gateway serving.
  wsout="$(python3 "$MIGRATOR" workspace-moves "$OC_ROOT_DIR/state/openclaw.sqlite" 2>&1 | tail -1)"
  if [ "$wsout" != "WORKSPACE_MOVES repointed=0 ready=0 blocked=0" ]; then
    _ctr_fail "after the gateway start the state database reads: $wsout"; return $?
  fi
  _drop_config_backup
  _hwd_release
  # v1.8.0: lock in the same step as the proven restart, PROVEN gone, and the down time recorded.
  _lock_release; CTR_LOCKED=0
  _down_mark_serving
  _down_record || true
  echo ""
  _ok "WORKSPACE REBIND COMPLETE in this container (no install, no container restart; openclaw $(_ctr_version) measured)"
  _say "  workspaces: $WORKSPACE_REPORT"
  _say "  gateway   : pid $CTR_NEW_PID, started with the wrapper's command; its parent is the container init until the next container start puts it back under the wrapper"
  _say "  watchdog  : $HWD_STATE${HWD_DETAIL:+ ($HWD_DETAIL)}"
  [ "$DOCTOR_LATE" = "0" ] || _say "  doctor    : killed at the ${DOCTOR_TIMEOUT}s bound after \"Doctor complete.\"; every later check passed"
  _say "  config    : ${CONFIG_BACKUP:+backup retained at $CONFIG_BACKUP (could not be deleted)}${CONFIG_BACKUP_GONE:+backup deleted: $CONFIG_BACKUP_GONE}"
  echo "WORKSPACE_REBIND repointed=0 result=rebound"
  return 0
}

# ─────────────────────────────────────────────────────────────────────────────
# v1.10.0 RELEASE-LAUNCHER LAYOUT (a Mac whose LaunchAgent runs ~/.openclaw/git-install/openclaw-launcher.mjs)
# ─────────────────────────────────────────────────────────────────────────────
# There is no npm package to replace: OpenClaw builds each version as a release folder beside the serving one,
# switches the <state>/git-install/openclaw link at the next gateway start, and its launcher puts the previous
# release back after two failed starts (docs: install/updating, "Git checkouts that run from releases"). The
# documented update is the release's own `openclaw update`, run by the release itself. So this run:
#   1. asks OpenClaw's own updater, with --dry-run, whether it owns this install (refuses with the documented
#      conversion command when it does not; nothing changed);
#   2. prepares the target with `openclaw update --yes --no-restart --tag <target>` while the old gateway SERVES
#      (build, candidate checks and plugin sync: no outage);
#   3. raises the SQLite store cap in the PREPARED release (the old gateway keeps serving);
#   4. restarts the gateway ONCE (the only outage, measured stop -> first /healthz 200) and proves the new
#      release is the one answering. OpenClaw's launcher is the rollback.
RELEASE_PREPARE_TIMEOUT="$(_uint "${OC_ATOMIC_RELEASE_PREPARE_TIMEOUT:-}" 1800)"
# The dry-run verdict from the REAL OpenClaw shape (previewUpdateCommand): {runId, run, dryRun:true, installKind, mode,
# actions, notes, [failures]} with NO top-level `status` (the run's own status is the nested {status:skipped,reason:dry-run}).
# Prints "ok" or the reason it is not accepted. A legacy top-level status is still honoured (skipped/failed/error reject).
_release_dry_verdict() {
  python3 -I -c 'import json,sys
t = sys.stdin.read()
try:
    d = json.loads(t[t.index("{"):])
except Exception:
    print("no JSON from the dry run"); sys.exit(0)
st = d.get("status")
if st in ("skipped", "failed", "error"): print("status " + str(st) + ", reason " + str(d.get("reason") or "none"))
elif d.get("failures"): print("preflight failures: " + "; ".join(str((f or {}).get("reason") or f) for f in d["failures"])[:300])
elif d.get("installKind") in (None, "", "unknown") and st is None: print("install kind " + str(d.get("installKind") or "unreported"))
elif d.get("dryRun") is not True and st is None: print("not a dry-run report")
else: print("ok")'
}
# The release folder `update --no-restart` just prepared: a releases/<id>/openclaw at the target that is not the selected one.
_release_pending_dir() {
  python3 -I -c 'import glob, json, os, sys
gi, target = sys.argv[1], sys.argv[2]
cur = os.path.realpath(os.path.join(gi, "openclaw"))
for d in sorted(glob.glob(os.path.join(gi, "releases", "*", "openclaw"))):
    try:
        if os.path.realpath(d) != cur and json.load(open(os.path.join(d, "package.json"))).get("version") == target:
            print(d); sys.exit(0)
    except Exception:
        pass
sys.exit(1)' "$1" "$TARGET_VERSION"
}
# npm prefixes that could own this release install, most trustworthy first: none (OpenClaw recognises it by itself), the
# package this layout was converted from (the launcher's own .trial record), npm's configured global prefix, ~/.npm-global.
# Only a prefix that really holds an openclaw package is offered. OpenClaw documents the override: a custom npm prefix that
# is not discoverable is supplied with NPM_CONFIG_PREFIX (docs: cli/update, "Custom npm prefixes").
_release_npm_prefixes() {
  python3 -I -c 'import json, os, subprocess, sys
gi = sys.argv[1]
out = [""]
try:
    prev = json.load(open(os.path.join(gi, "releases", ".trial"))).get("previous") or ""
    out.append(os.path.dirname(os.path.dirname(os.path.dirname(prev))))
except Exception:
    pass
try:
    out.append(subprocess.run(["npm", "prefix", "-g"], capture_output=True, text=True, timeout=30).stdout.strip())
except Exception:
    pass
out.append(os.path.expanduser("~/.npm-global"))
seen = set()
for p in out:
    if p in seen:
        continue
    seen.add(p)
    if p == "" or os.path.isfile(os.path.join(p, "lib", "node_modules", "openclaw", "package.json")):
        print(p)' "$1" 2>/dev/null
}
_release_launcher_upgrade() {
  local gi node cli out tag chosen="" rc st pending hw pfx chosen_pfx="" envs=()
  gi="$(dirname "$SUP_ENTRY")"; cli="$gi/openclaw/openclaw.mjs"
  node="$(python3 "$SUP_HELPER" node 2>/dev/null)"; [ -n "$node" ] || node="$(command -v node 2>/dev/null)"
  if [ "$SUPERVISOR" != "launchd" ] || [ ! -f "$cli" ] || [ -z "$node" ]; then
    _refuse_banner "This gateway runs OpenClaw's release launcher ($SUP_ENTRY) but its release CLI ($cli) or node is missing, or the supervisor is not launchd." "Nothing was changed."
    return 78
  fi
  if [ "$OLD_VERSION" = "$TARGET_VERSION" ] && _prove_gateway_on_target; then
    _ok "already on $TARGET_VERSION, gateway running it - nothing to do."
    return 0
  fi
  out="$(mktemp "${TMPDIR:-/tmp}/oc-release.XXXXXX")" || return 78
  while IFS= read -r pfx; do
    envs=(); [ -z "$pfx" ] || envs=("NPM_CONFIG_PREFIX=$pfx")
    for tag in "v$TARGET_VERSION" "$TARGET_VERSION"; do
      _run_bounded 300 "$out" env ${envs[@]+"${envs[@]}"} "$node" "$cli" update --dry-run --json --yes --tag "$tag"; rc=$?
      st="$(_release_dry_verdict < "$out")"
      if [ "$rc" -eq 0 ] && [ "$st" = "ok" ]; then chosen="$tag"; chosen_pfx="$pfx"; break 2; fi
    done
  done < <(_release_npm_prefixes "$gi")
  rm -f "$out"
  envs=(); [ -z "$chosen_pfx" ] || envs=("NPM_CONFIG_PREFIX=$chosen_pfx")
  if [ -z "$chosen" ]; then
    _refuse_banner "OpenClaw's own updater will not update this release install to $TARGET_VERSION (dry run: ${st:-no answer}). A release folder it cannot trace to a package manager or a checkout is 'unmanaged'; no npm prefix tried (none, the launcher's recorded previous package, npm's global prefix, ~/.npm-global) made it an owned install." \
      "Nothing was changed. Reinstall using the original method (OpenClaw's documented next action for an unmanaged install); this script does not switch install types unasked."
    return 78
  fi
  _say "release   : OpenClaw's own updater accepts --tag $chosen for $gi (dry run: $st${chosen_pfx:+; owner found through NPM_CONFIG_PREFIX=$chosen_pfx})"
  if [ "$DRY_RUN" = "1" ]; then
    echo ""
    _say "DRY RUN - the release-launcher plan, touching nothing:"
    echo "    1. take the maintenance lock; prove the store cap on the serving release"
    echo "    2. ${chosen_pfx:+NPM_CONFIG_PREFIX=$chosen_pfx }$node $cli update --yes --no-restart --tag $chosen   (gateway keeps serving; bounded ${RELEASE_PREPARE_TIMEOUT}s)"
    echo "    3. raise the SQLite store cap in the PREPARED release (still no outage)"
    echo "    4. ONE restart: launchctl kickstart -k gui/$UIDN/$GATEWAY_LABEL; prove the new release answers /healthz 200 and holds"
    echo "    5. release the lock; record the measured down time. OpenClaw's launcher restores the previous release after two failed starts."
    return 0
  fi
  _lock_acquire || { _refuse_banner "Could not acquire the maintenance lock." "Nothing was changed."; return 78; }
  if ! _oc_store_precondition; then
    _lock_release
    _refuse_banner "REFUSING: store-cap precondition unproven (protected stores=${STORE_COUNT:-unknown}, peak need=${STORE_NEEDED:-unknown})." "Nothing was changed to the running service."
    return 78
  fi
  out="$(mktemp "${TMPDIR:-/tmp}/oc-release.XXXXXX")" || { _lock_release; return 78; }
  _say "prepare   : openclaw update --yes --no-restart --tag $chosen, with the gateway SERVING (bound ${RELEASE_PREPARE_TIMEOUT}s)"
  _run_bounded "$RELEASE_PREPARE_TIMEOUT" "$out" env ${envs[@]+"${envs[@]}"} "$node" "$cli" update --yes --no-restart --tag "$chosen"; rc=$?
  tail -n 30 "$out" | _mask_secrets | sed 's/^/    | /'
  rm -f "$out"
  if [ "$rc" -ne 0 ]; then
    _lock_release
    _refuse_banner "OpenClaw's own update to $TARGET_VERSION failed or timed out before activation (exit $rc). Its candidate checks run while the old gateway serves, so the box lost no uptime." \
      "Nothing was restarted; the old release is still selected. See the output above."
    return 78
  fi
  if ! pending="$(_release_pending_dir "$gi")"; then
    _lock_release
    _refuse_banner "The update exited 0 but no prepared release at $TARGET_VERSION was found under $gi/releases." "Nothing was restarted."
    return 78
  fi
  python3 "$SCRIPT_DIR/oc-sqlite-store-cap.py" --no-restart --root "$OC_ROOT_DIR" --git-install "$pending" 2>&1 | sed 's/^/[oc-atomic-upgrade] /'
  if ! python3 "$SCRIPT_DIR/oc-sqlite-store-cap.py" --check --json --agents "${STORE_NEEDED:-200}" --root "$OC_ROOT_DIR" --git-install "$pending" >/dev/null 2>&1 && [ "${STORE_NEEDED:-0}" -gt 64 ]; then
    _lock_release
    _err "STUCK: the prepared release $pending is NOT at the store cap and the next gateway start will select it. The gateway was not restarted."
    return 71
  fi
  # ── the one outage ──
  STATE_QUIESCED=1
  _down_mark_stopped "the gateway is being restarted onto the prepared release"
  launchctl kickstart -k "gui/$UIDN/$GATEWAY_LABEL" >/dev/null 2>&1
  if ! _prove_started; then
    _err "the gateway did not come back healthy on the prepared release; OpenClaw's launcher switches back to the previous release after two failed starts - check \`openclaw update status\` and /healthz"
    _lock_release; _down_record >/dev/null 2>&1 || true
    return 70
  fi
  _resolve_supervisor_install >/dev/null 2>&1 || true
  if [ "$(_measured_version)" != "$TARGET_VERSION" ]; then
    _err "the gateway answers but the selected release measures '$(_measured_version)', not $TARGET_VERSION (the launcher may have switched back)"
    STATE_QUIESCED=0; _lock_release; _down_record >/dev/null 2>&1 || true
    return 71
  fi
  STATE_QUIESCED=0
  _lock_release || _warn "the maintenance lock is still on disk - fix before the next roll"
  _down_mark_serving; _down_record || true
  _ok "RELEASE UPGRADE COMPLETE: $OLD_VERSION -> $(_measured_version) (measured); down ${DOWN_SECONDS:-0}s (rule: at most ${DOWN_BUDGET}s)"
  return 0
}

# ─────────────────────────────────────────────────────────────────────────────
# DETECT
# ─────────────────────────────────────────────────────────────────────────────
do_detect() {
  local verdict json rc mv
  _resolve_root
  SUPERVISOR="$(_detect_supervisor)"
  [ "$SUPERVISOR" = "docker" ] && command -v python3 >/dev/null 2>&1 && _resolve_docker_root
  if command -v python3 >/dev/null 2>&1 && [ -f "$SUP_HELPER" ] && ! _resolve_supervisor_install; then
    echo "install    : UNRESOLVABLE (the supervisor definition names no installed openclaw package)"
    SUP_PKG_ROOT=""
  fi
  _shim_cleanup
  mv="$(_measured_version)"

  echo "config     : $OC_CONFIG"
  echo "supervisor : $SUPERVISOR${SUP_LAYOUT:+ ($SUP_LAYOUT)}${DOCKER_CTR:+ container=$DOCKER_CTR}"
  if [ -n "$SUP_PKG_ROOT" ]; then
    echo "install    : $SUP_PKG_ROOT (the package the supervisor launches; PATH copy: $(_path_version | grep . || echo none))"
    echo "version    : ${mv:-UNMEASURABLE} (MEASURED from that package.json, never a recorded value)"
  else
    echo "version    : ${mv:-UNMEASURABLE} (MEASURED via \`openclaw --version\`, never a recorded value)"
  fi

  if ! command -v python3 >/dev/null 2>&1; then
    echo "shape      : UNDETERMINED (python3 is not available, so the config was never parsed)"
    return 3
  fi
  if [ ! -f "$MIGRATOR" ]; then
    echo "shape      : UNDETERMINED (the transform engine is missing at $MIGRATOR)"
    return 3
  fi
  if [ ! -f "$OC_CONFIG" ]; then
    echo "shape      : NO_CONFIG (fresh box — nothing to migrate)"
    return 0
  fi

  json="$(python3 "$MIGRATOR" detect "$OC_CONFIG" 2>&1)"; rc=$?
  verdict="$(printf '%s' "$json" | python3 -c 'import json,sys
try:
    d = json.load(sys.stdin)
except Exception:
    print("UNDETERMINED"); raise SystemExit(0)
print("%s|%s|%s" % (d.get("verdict","UNDETERMINED"), d.get("agent_count",0), d.get("detail","")))' 2>/dev/null)"

  echo "shape      : ${verdict%%|*}"
  echo "agents     : $(printf '%s' "$verdict" | cut -d'|' -f2)"
  echo "detail     : $(printf '%s' "$verdict" | cut -d'|' -f3-)"
  return $rc
}

# ─────────────────────────────────────────────────────────────────────────────
# v1.9.0 STEP 7e (DOCKER ONLY): UPDATE THE OFFICIAL PLUGINS WHILE THE GATEWAY IS DOWN
# ─────────────────────────────────────────────────────────────────────────────
# A core upgrade leaves plugins installed for the previous build ("Plugin version
# drift", canary problem #19). `openclaw plugins update` refuses while the gateway
# runs, so the only window it can run in is this stopped window, after the new core
# binary is proven on disk and before the start. This step runs ONLY on the docker
# supervisor path (launchd boxes keep today's behaviour: no plugins call). It is
# bounded by _run_bounded like doctor; any failure sets PLUGINS_UPDATE_WHY and the
# caller rolls back, exactly as a step 6/7 failure does. The gateway is re-proven
# gone first: a plugins update issued against a live gateway is the defect this
# step exists to avoid, so a live pid refuses.
_docker_plugins_update() {
  local out rc
  if [ "$SKIP_PLUGINS_UPDATE" = "1" ]; then
    _warn "plugins update: skipped deliberately (OC_ATOMIC_SKIP_PLUGINS_UPDATE=1) — official plugins stay on the previous build and drift will be reported"
    PLUGINS_UPDATE_RC="skipped"
    return 0
  fi
  if [ -n "$(_gateway_pid)" ] || _healthz_ok; then
    PLUGINS_UPDATE_WHY="the gateway still answers in the stopped window — \`openclaw plugins update\` must never run against a live gateway"
    PLUGINS_UPDATE_RC="refused-live"
    _err "plugins update: $PLUGINS_UPDATE_WHY"
    return 1
  fi
  _say "plugins update: openclaw plugins update with the gateway down (bound ${PLUGINS_UPDATE_TIMEOUT}s)"
  out="$(mktemp "${TMPDIR:-/tmp}/oc-atomic-plugins.XXXXXX" 2>/dev/null)"
  if [ -z "$out" ]; then
    PLUGINS_UPDATE_WHY="plugins update: could not create a temp file for its output"
    PLUGINS_UPDATE_RC="notemp"
    _err "plugins update: $PLUGINS_UPDATE_WHY"
    return 1
  fi
  _run_bounded "$PLUGINS_UPDATE_TIMEOUT" "$out" openclaw plugins update </dev/null; rc=$?
  PLUGINS_UPDATE_RC="$rc"
  # Same scrubbing as the npm capture: last 40 lines, credential-shaped lines dropped.
  tail -n 40 "$out" 2>/dev/null | grep -viE 'token|secret|apikey|password|bearer|_auth' | sed 's/^/[oc-atomic-upgrade]   plugins| /' >&2
  rm -f "$out"
  if [ "$rc" -ne 0 ]; then
    PLUGINS_UPDATE_WHY="\`openclaw plugins update\` exited $rc in the stopped window (bound ${PLUGINS_UPDATE_TIMEOUT}s) — rolling back rather than starting the gateway on a half-updated plugin set"
    _err "plugins update: $PLUGINS_UPDATE_WHY"
    return 1
  fi
  _ok "plugins update: official plugins updated to the target build (gateway stayed down)"
  return 0
}

# ─────────────────────────────────────────────────────────────────────────────
# UPGRADE — the atomic procedure
# ─────────────────────────────────────────────────────────────────────────────
do_upgrade() {
  local rc fwd_rc detect_rc shape schema_file schema_keys wants_entries wants_list
  local staged new_version ts

  _resolve_root
  # ── APPROVED NPM VERSION PIN. Checked BEFORE the container probe, the lease,
  # ── any measurement and any npm/curl call, so a refusal costs the box and the
  # ── network nothing. In enforce mode an unset/invalid pin returns 78 here and
  # ── the `npm view openclaw version` fallback is never reached.
  # ── v1.6.0 --rebind-workspaces installs nothing, so no npm pin applies to it.
  if [ "$MODE" != "rebind" ] && ! _npm_pin_apply; then
    case "$OC_NPM_PIN_REASON" in
      NPM_PIN_TARGET_CONFLICT)
        _refuse_banner \
          "REFUSED — NPM_PIN_TARGET_CONFLICT: --target-version $TARGET_VERSION disagrees with the approved npm pin $NPM_PIN_VERSION. An approved release is not negotiable at the call site." \
          "Nothing was changed. Pass --target-version $NPM_PIN_VERSION, or change approved_npm_version deliberately." ;;
      *)
        _refuse_banner \
          "REFUSED — ${OC_NPM_PIN_REASON}: no approved OpenClaw npm version is configured, so the target would be whatever npm publishes right now." \
          "Nothing was changed. Set approved_npm_version in $(_npm_pin_file) (or OPENCLAW_APPROVED_NPM_VERSION), or set the pin mode to advisory/off deliberately." ;;
    esac
    return 78
  fi
  if [ -n "$NPM_PIN_VERSION" ]; then
    _say "npm-pin   : approved openclaw@$NPM_PIN_VERSION (pin file: $(_npm_pin_file))"
  fi
  # agent-pull-fix: R9
  # v1.7.0: --rebind-workspaces installs nothing, so the image argument does not apply to it; inside a
  # container it runs the container rebind (do_rebind_container). An upgrade still refuses (79).
  if [ "$MODE" = "rebind" ] && _running_in_container; then
    do_rebind_container
    return $?
  fi
  if _running_in_container; then
    _refuse_banner \
      "This script is running INSIDE A CONTAINER. Its OpenClaw binary lives in the image, which this repo does not build or pull, so the binary change and the config change cannot be made atomic. The host's docker daemon is not reachable from in here either." \
      "Nothing was changed. Run this on the HOST, not inside the container: on the host, name the box's container with --container <name> (a shared host runs many clients' containers; only that one is stopped and started)."
    return 79
  fi
  SUPERVISOR="$(_detect_supervisor)"
  if [ -n "$DOCKER_CTR" ] && [ "$SUPERVISOR" != "docker" ]; then
    _refuse_banner "--container $DOCKER_CTR names no container on this host (docker ps -a lists none with that exact name, or docker is unreachable)." \
      "Nothing was changed. Name the box's container exactly (docker ps -a --format '{{.Names}}')."
    return 78
  fi
  if [ "$SUPERVISOR" = "docker" ]; then
    local _ctr_rc=0
    _docker_ctr >/dev/null || _ctr_rc=$?
    if [ "$_ctr_rc" -ne 0 ]; then
      _refuse_banner "More than one container on this host could be this box ($(docker ps -a --format '{{.Names}}' 2>/dev/null | grep openclaw | tr '\n' ' ')) and none was named. Guessing on a shared host could stop another client's gateway." \
        "Nothing was changed. Re-run with --container <exact container name>."
      return 78
    fi
    # An explicit container, or a host root with no config of its own, must resolve through the mounts; an auto-detected
    # box whose host-side root already holds the config (the pre-1.10.0 layout) keeps it.
    # Pin the target for the whole run: a box that is stopped in the window must still be THE box.
    DOCKER_CTR="$(_docker_ctr)"; export OC_ATOMIC_CONTAINER="$DOCKER_CTR"
    if command -v python3 >/dev/null 2>&1 && ! _resolve_docker_root && { [ -n "$DOCKER_CTR" ] || [ ! -f "$OC_CONFIG" ]; }; then
      _refuse_banner "The container's state root could not be read from its bind mounts (no mount puts an openclaw.json at <mount>/.openclaw for /data, or at a mount destined for a .openclaw folder). The host's own /data/.openclaw is NOT this box's state." \
        "Nothing was changed."
      return 78
    fi
  fi
  # What the rollback must put back, recorded BEFORE anything is stopped.
  _gateway_loaded && GATEWAY_LOADED_AT_START=1

  # ── INSTALLATION LEASE + UNPINNED-CRON GUARD ──────────────────────────────
  # Order matters: BOTH probes look at the lease BEFORE we take it, so an
  # unpinned Saturday cron can see the roll that owns the box and stand down
  # instead of racing it (mac.MAC-2). A pinned upgrade (self-update passes
  # --target-version) skips the unpinned probe: the acquire below is enough.
  if [ "$MODE" != "rebind" ] && [ -z "${TARGET_VERSION:-}" ] && _unpinned_foreign_writer; then
    _refuse_banner \
      "This upgrade is UNPINNED (no --target-version, so the target would be whatever npm says right now) and ANOTHER UPDATER ALREADY OWNS THIS BOX: $_UPW_WHY. Two writers must never migrate the same installation." \
      "Nothing was changed. Stand down and let the running update finish."
    return 78
  fi
  _lease_acquire
  case "$?" in
    # v1.8.0: this used to REPLACE the lock-releasing EXIT trap with a lease-only one, so a SIGTERM
    # between here and the end left .openclaw-maintenance-lock on disk and the self-heal agent stood
    # down for good. The trap now runs _trap_exit, which releases the lock, restarts a gateway this
    # run took down, records the down time, AND releases the lease (its last act).
    0) trap '_trap_exit' EXIT ;;
    3) _refuse_banner \
         "The SHARED INSTALLATION LEASE is held by another live updater (pid $(_lease_rpid)). One box has exactly one update owner; a second writer here would migrate this config underneath the first." \
         "Nothing was changed. Wait for the holder to finish, then re-run."
       return 78 ;;
    *) _refuse_banner "The shared installation lease at $OC_LEASE_PATH could not be taken or written." \
         "Nothing was changed. Check permissions on $OC_LEASE_PATH."
       return 78 ;;
  esac

  # ── PREFLIGHT. Everything that could refuse is checked BEFORE anything stops,
  # ── so a refusal costs the box nothing at all.
  if ! command -v python3 >/dev/null 2>&1; then
    _refuse_banner "python3 is NOT AVAILABLE, so the config can never be parsed or migrated." \
      "Nothing was changed."
    return 78
  fi
  if [ ! -f "$MIGRATOR" ]; then
    _refuse_banner "The transform engine is MISSING at $MIGRATOR." \
      "Nothing was changed. Re-run update-skills.sh to deliver scripts/ to this box."
    return 78
  fi
  if [ ! -f "$SUP_HELPER" ]; then
    _refuse_banner "The supervisor-install resolver is MISSING at $SUP_HELPER." \
      "Nothing was changed. Re-run update-skills.sh to deliver scripts/ to this box."
    return 78
  fi
  if ! _resolve_supervisor_install; then
    case "$SUP_RESOLVE_RC" in
      3) _refuse_banner "The container named with --container does not exist on this host." "Nothing was changed." ;;
      4) _refuse_banner "Several containers could be this box and none was named: a shared host must never be guessed." "Nothing was changed. Re-run with --container <exact container name>." ;;
      *) _refuse_banner "The gateway supervisor definition (LaunchAgent plist / systemd unit / container mounts) does not name an installed openclaw package, so the install it launches cannot be measured. PATH is NOT a substitute: it can be a different copy at a different version." \
           "Nothing was changed." ;;
    esac
    return 78
  fi
  if ! command -v openclaw >/dev/null 2>&1; then
    _refuse_banner "The \`openclaw\` CLI is NOT ON PATH, so neither the version nor the schema can be measured." \
      "Nothing was changed."
    return 78
  fi
  # v1.6.0: the rebind runs doctor, and this script runs doctor on a launchd box only (its state
  # database is where this script can see and stop its holders).
  if [ "$MODE" = "rebind" ] && [ "$SUPERVISOR" != "launchd" ]; then
    _refuse_banner \
      "--rebind-workspaces runs \`openclaw doctor --fix --force\` with the gateway stopped, and this script does that on a launchd box only; this gateway's supervisor is '$SUPERVISOR'." \
      "Nothing was changed. On this box, stop the gateway, run \`openclaw doctor --fix --force --non-interactive\` where its state lives, start the gateway, and confirm \`python3 $MIGRATOR workspace-moves <root>/state/openclaw.sqlite\` reports repointed=0."
    return 78
  fi
  if [ "$SUPERVISOR" = "docker" ]; then
    # CAN016: the blanket refusal's premise (binary lives in the image) is FALSE
    # on the fleet's real layout — the openclaw package sits on a bind-mounted
    # persistent prefix (<host>/data/.npm-global), so an on-disk install +
    # docker stop/start + pid + /healthz proof is atomic the same way launchd is.
    if echo "$SUP_UNIT" | grep -q '^container:' && [ -f "$SUP_PKG_ROOT/package.json" ]; then
      _say "docker supervisor with a bind-mounted persistent install (CAN016): upgrading ON DISK at $SUP_PKG_ROOT, then restarting the container and pid-proving it"
    else
      _refuse_banner \
        "This gateway is supervised by DOCKER and its OpenClaw binary lives in the container IMAGE (no bind-mounted install was resolved), which this script cannot build or pull — the binary change and the config change cannot be made atomic." \
        "Nothing was changed. Pull/build the new image, then restart the container and confirm the new pid and /healthz."
      echo "  MANUAL SEQUENCE for an image-baked docker box (each step verified before the next):" >&2
      echo "    1. docker stop openclaw                # unless-stopped does not revive an explicit stop" >&2
      echo "    2. pull/build the new image" >&2
      echo "    3. bash $0 --detect      # confirm the shape and the config path" >&2
      echo "    4. migrate the config with: python3 $MIGRATOR apply <cfg> <tmp> && \\" >&2
      echo "       python3 $MIGRATOR verify <cfg> <tmp> && cat <tmp> > <cfg>" >&2
      echo "    5. docker start openclaw ; then confirm the pid is STABLE for 25s" >&2
      return 78
    fi
  fi
  # Only launchd, and docker with a bind-mounted install, can be stopped,
  # restarted and pid-proven here. A systemd unit (or any gateway no supervisor
  # above owns) would be "upgraded" on disk while the old process keeps
  # answering /healthz.
  if [ "$SUPERVISOR" != "launchd" ] && { [ "$SUPERVISOR" != "docker" ] || ! echo "$SUP_UNIT" | grep -q '^container:' || [ ! -f "$SUP_PKG_ROOT/package.json" ]; }; then
    _refuse_banner \
      "The gateway supervisor is '${SUP_SOURCE:+$SUP_SOURCE unit, detected as }$SUPERVISOR', and this script can only stop, restart and pid-prove a launchd gateway or a docker container with a bind-mounted install. Installing here would leave the running gateway on the OLD build and still report success." \
      "Nothing was changed. Upgrade the install (${SUP_PKG_ROOT:-the unit ExecStart path}) and restart the gateway by hand (systemctl restart), then confirm the new pid and /healthz."
    return 78
  fi
  if [ "$MODE" != "rebind" ] && [ "$SUP_LAYOUT" != "release-launcher" ] && ! command -v "$NPM_BIN" >/dev/null 2>&1; then
    _refuse_banner "npm ($NPM_BIN) is NOT ON PATH, so the binary cannot be installed or rolled back." \
      "Nothing was changed. Refusing to start a procedure whose rollback is already impossible."
    return 78
  fi

  OLD_VERSION="$(_measured_version)"
  if [ -z "$OLD_VERSION" ]; then
    _refuse_banner "\`openclaw --version\` did not report a measurable version." \
      "Nothing was changed. Without the current version there is no rollback target, so this procedure must not start."
    return 78
  fi

  # v1.6.0 --rebind-workspaces: the "target" is the build that is installed now; nothing is installed.
  [ "$MODE" = "rebind" ] && TARGET_VERSION="$OLD_VERSION"
  if [ -z "$TARGET_VERSION" ]; then
    TARGET_VERSION="$("$NPM_BIN" view openclaw version 2>/dev/null | tr -d '[:space:]')"
  fi
  if [ -z "$TARGET_VERSION" ]; then
    _refuse_banner "Could not determine a target version (\`npm view openclaw version\` returned nothing)." \
      "Nothing was changed."
    return 78
  fi

  if [ -f "$OC_CONFIG" ]; then
    python3 "$MIGRATOR" detect "$OC_CONFIG" >/dev/null 2>&1; detect_rc=$?
    case "$detect_rc" in
      0)  shape="CLEAN" ;;
      10) shape="LEGACY_LIST" ;;
      *)  shape="UNDETERMINED" ;;
    esac
  else
    shape="NO_CONFIG"
  fi

  if [ "$shape" = "UNDETERMINED" ]; then
    _refuse_banner "The config at $OC_CONFIG could NOT be inspected (see the detector's reason above)." \
      "Nothing was changed. An unreadable config is not a clean config."
    python3 "$MIGRATOR" detect "$OC_CONFIG" 2>&1 | sed 's/^/    | /' >&2
    return 78
  fi

  _say "box       : $(hostname 2>/dev/null || uname -n 2>/dev/null || echo unknown)"
  _say "supervisor: $SUPERVISOR"
  _say "version   : $OLD_VERSION (measured)  ->  $TARGET_VERSION (target)"
  _say "config    : $OC_CONFIG  [shape: $shape]"
  if [ "$SUP_LAYOUT" = "release-launcher" ] && [ "$MODE" != "rebind" ]; then
    _release_launcher_upgrade
    return $?
  fi

  # ── v1.6.0 --rebind-workspaces: READ-ONLY FIRST, against the live box. Nothing repointed = nothing to
  # ── do (exit 0, nothing stopped). Any finding that is not a plain folder move = refuse with the paths
  # ── named (exit 78, nothing stopped). Unreadable = undetermined (exit 3). Only "every finding is a plain
  # ── folder move" goes on to the stopped-gateway window below.
  if [ "$MODE" = "rebind" ]; then
    local wsout wsrc
    wsout="$(python3 "$MIGRATOR" workspace-moves "$OC_ROOT_DIR/state/openclaw.sqlite" 2>&1)"; wsrc=$?
    printf '%s\n' "$wsout" | sed 's/^/    ws| /'
    WORKSPACE_REPORT="$(printf '%s\n' "$wsout" | sed -n 's/^WORKSPACE_MOVES //p' | tail -1)"
    case "$wsrc" in
      0) ;;
      1) _refuse_banner \
           "At least one repointed workspace is NOT a plain folder move (BLOCKED lines above: $(printf '%s\n' "$wsout" | grep '^BLOCKED ' | head -5 | tr '\n' ';' | sed 's/;$//')). \`doctor --force\` would merge or move records this script cannot prove safe." \
           "Nothing was changed. Fix those paths (restore the original folder or link), then re-run --rebind-workspaces."
         echo "WORKSPACE_REBIND ${WORKSPACE_REPORT:-undetermined} result=blocked"
         return 78 ;;
      *) _err "the moved-workspace check is UNDETERMINED: $(printf '%s\n' "$wsout" | tail -1) - nothing was changed"
         echo "WORKSPACE_REBIND undetermined result=undetermined"
         return 3 ;;
    esac
    if ! printf '%s' "$WORKSPACE_REPORT" | grep -q '^repointed=[1-9]'; then
      _ok "no workspace is repointed ($WORKSPACE_REPORT) - nothing to rebind, nothing was stopped"
      echo "WORKSPACE_REBIND ${WORKSPACE_REPORT:-repointed=0} result=nothing-to-do"
      return 0
    fi
    _say "rebind    : $WORKSPACE_REPORT on the installed build $OLD_VERSION (no install)"
  fi

  # "Already on target" needs the supervisor's package at the target AND the live gateway process
  # launched from it AND /healthz 200 (_prove_gateway_on_target). A package at the target under a
  # gateway still running the old build (or no gateway at all) falls through to the full procedure,
  # which restarts the gateway and re-proves it.
  # The proof includes pid start >= package.json ctime, so an in-place reinstall with no restart
  # is not "already on target" either.
  if [ "$MODE" != "rebind" ] && [ "$OLD_VERSION" = "$TARGET_VERSION" ] && [ "$shape" != "LEGACY_LIST" ]; then
    if ! _prove_gateway_on_target; then
      _warn "the package is at $TARGET_VERSION but the gateway is NOT proven running it (above) — running the full procedure to restart and re-prove it"
    # "Nothing to do" is only true if the installed build actually accepts the config.
    elif [ "$shape" = "NO_CONFIG" ] || _config_valid_for_installed_binary; then
      _ok "already on $TARGET_VERSION, gateway running it, non-legacy config the installed build accepts — nothing to do."
      return 0
    else
      _warn "already on $TARGET_VERSION but the installed build REJECTS the config (above) — running the full procedure to migrate it"
    fi
  fi

  if [ "$DRY_RUN" = "1" ] && [ "$MODE" = "rebind" ]; then
    echo ""
    _say "DRY RUN — the rebind plan, in order, touching nothing (no install; the installed build $OLD_VERSION stays):"
    echo "    1. write the maintenance lock  ($LOCK_FILE); quit the OpenClaw Mac app if it runs (now: $(_app_running && echo yes || echo no)); bootout $SELFHEAL_LABEL, then bootout $GATEWAY_LABEL; stop any orphan gateway holding the state database"
    echo "    2. prove quiescence (no pid, config sha stable for ${QUIESCE_PROOF_SECONDS}s); back up the config"
    echo "    2b. (launchd, v1.11.2) with the gateway still serving: a doctor REHEARSAL (doctor --fix --force on a private clone, bounded to the ${DOWN_BUDGET}s rule); one that does not finish refuses (78) BEFORE the stop"
    echo "    3. re-run the read-only moved-workspace check with the gateway stopped (a SQLite open error is retried up to 15s); any finding that is not a plain folder move: roll back, paths named"
    echo "    4. FTS5 repair as for an upgrade, then: openclaw doctor --fix --non-interactive --force (stdin /dev/null, bounded ${DOCTOR_TIMEOUT}s; killed after \"Doctor complete.\" is not a failure); model/provider names must be identical afterwards; the state database must then show repointed=0"
    echo "    5. openclaw config validate; start $GATEWAY_LABEL; stable pid for ${STABILITY_SECONDS}s, /healthz 200, the launched package still $OLD_VERSION"
    echo "    6. delete the config backup this run wrote; release the lock, re-arm $SELFHEAL_LABEL, reopen the Mac app"
    echo "WORKSPACE_REBIND $WORKSPACE_REPORT result=dry-run"
    return 0
  fi
  if [ "$DRY_RUN" = "1" ]; then
    echo ""
    _say "DRY RUN — the plan, in order, touching nothing:"
    echo "    1. write the maintenance lock  ($LOCK_FILE)"
    echo "    1b. (v1.8.0, INSTALL FIRST) install openclaw@$TARGET_VERSION into the gateway's own prefix WHILE THE GATEWAY KEEPS RUNNING (${SUP_PREFIX:-PATH}), prove the prefix MEASURES the target and the package is complete, and refuse (78, gateway untouched) if it does not"
    echo "    2. STOP GUARD: refuse to stop the gateway unless the target build's package.json under the running gateway's prefix already shows $TARGET_VERSION; then bootout $SELFHEAL_LABEL, then bootout $GATEWAY_LABEL (NOT kickstart)"
    echo "    2a. (launchd) BEFORE the gateway bootout: if the OpenClaw Mac app runs (now: $(_app_running && echo "yes, $(_app_version "$(_app_main | cut -f2)")" || echo no)), quit it (AppleScript quit, bounded 20s; then SIGTERM to that exact pid) so its openclaw-node-worker lets go of the state database; it is reopened at the end and on any rollback, after Sparkle finishes a staged app update; while it is quit the three auto-update keys (autoUpdateEnabled, SUEnableAutomaticChecks, SUAutomaticallyUpdate in ai.openclaw.mac) are set to false and read back after the relaunch"
    echo "    2b. (launchd) stop any ORPHAN gateway (not the job's pid) that holds the state database, by identity, and log it"
    echo "    2c. (launchd, v1.11.0) with the gateway still serving: the FTS5 pre-scan, then a doctor REHEARSAL (the new build's doctor --fix on a private APFS clone of the state, bounded to what the ${DOWN_BUDGET}s rule can afford); a rehearsal that does not finish refuses (78) BEFORE the stop and puts the previous build back"
    echo "    3. prove quiescence: no pid, and config sha stable for ${QUIESCE_PROOF_SECONDS}s"
    echo "    4. back up the config"
    echo "    5. $NPM_BIN install -g ${SUP_PREFIX:+--prefix $SUP_PREFIX }openclaw@$TARGET_VERSION   — normally ALREADY DONE at 1b with the gateway up; a reinstall taken here (only under OC_ATOMIC_ALLOW_STOP_BEFORE_INSTALL=1) runs with the job booted out for the whole window, and the package must measure complete before anything is started"
    echo "    6. ask the NEW binary: openclaw config schema  -> which keys does \`agents\` accept?"
    echo "    7. if it accepts \`entries\` and not \`list\`: migrate + verify losslessness; else leave the config alone"
    echo "    7a. (launchd) reap STALE bare openclaw CLI processes holding $OC_ROOT_DIR/state/openclaw.sqlite (never the launchd job's gateway, a node service, the app, or anything started in this run; an orphan gateway is stopped at 2b; the OpenClaw app's own read-only openclaw-node-worker is tolerated, never stopped, if the app could not be quit at 2a), rebuild ONLY the FTS5 indexes the new Node's SQLite flags (7a0), then run the NEW binary: doctor --fix --non-interactive (stdin /dev/null, bounded ${DOCTOR_TIMEOUT}s) so the agent/session database migration finishes BEFORE the gateway starts; a legacy-audit-raw checkpoint refusal drops only that scope's rows and re-runs doctor once; model/provider names must be identical afterwards, else roll back"
    echo "    7a2. (launchd) doctor stops ONLY on 'Failing check workspace-state' (folders moved, a symlink left at each old path): the state database (read-only) is read BEFORE doctor and must prove EVERY finding is a plain folder move (blocked=0); then doctor runs ONCE, with --force from the start, so it rebinds those records (database rows only) without a wasted unforced run inside the down-time rule. Any move that is not plain: doctor runs unforced, refuses, roll back, paths named"
    echo "    7a0. (launchd) FTS5 repair under the same node, bounded ${FTS_TIMEOUT}s: PRAGMA integrity_check on every agent and state database; ONLY the FTS5 indexes it names are rebuilt, ONLY when every finding is an FTS5 finding (any other finding: nothing touched, doctor decides); re-checked after; nothing copied or deleted; a failed or unfinished repair rolls back before doctor runs"
    echo "    7a1. (launchd) doctor spinning on a plugin whose module cannot load (the same ERR_MODULE_NOT_FOUND ${DOCTOR_LOOP_LINES} times, or the bound) is killed; the plugin is named from its output, ONLY plugins.entries.<id>.enabled is set to false (recorded; never the allow list, never install/enable/update), and doctor runs again"
    echo "    7b. map retired values (skills.workshop.autonomous.mode propose -> off) then \`openclaw config validate\` with the NEW binary (job is out, so no gateway to contend with; against a SERVING gateway the check runs on a private copy in a private state dir under known-good/known-bad controls); rejected = roll back"
    echo "    7e. (docker only, v1.9.0) with the container stopped and the config validated: \`openclaw plugins update\` (bounded ${PLUGINS_UPDATE_TIMEOUT}s; the CLI refuses it while the gateway runs, so it can only run here); a failure or timeout rolls back. The result file records this box's stated cold-boot estimate (coldBootSeconds, default ${DOCKER_COLD_BOOT_SECONDS}s — about 4.5 min on a client's container) beside the measured down time"
    echo "    8. stop any orphan gateway again, reap stale state-database holders again; bootstrap $GATEWAY_LABEL; require a STABLE pid for ${STABILITY_SECONDS}s, /healthz 200, and the launched package at $TARGET_VERSION"
    echo "    8b. upgrade proven complete: delete the config backup this run wrote (any rollback keeps it)"
    echo "    9. release the lock (and PROVE it is gone), re-arm $SELFHEAL_LABEL, reopen the OpenClaw Mac app if step 2a quit it"
    echo "    9b. record the gateway's measured down time (stop -> first /healthz 200) in $(_result_file) and print 'DOWN_SECONDS <n>' for the updater"
    echo "    9c. (v1.8.0 THE 5-MINUTE RULE) the window is bounded by the DOWN TIME, not only by the doctor timeout: if the gateway has been down ${DOWN_BUDGET}s less a tenth kept back for the restart and doctor --fix has NOT exited 0, doctor is killed, the config copy is restored, the previous build is started, /healthz 200 is proven, and the run exits 78. After doctor has exited 0 the keep-new-binary rule above stands. OC_ATOMIC_DOCTOR_TIMEOUT=${DOCTOR_TIMEOUT}s still bounds one attempt; OC_ATOMIC_DOWN_BUDGET_SECONDS=${DOWN_BUDGET}${DOWN_BUDGET:+s} bounds the outage"
    echo "    Any failure from step 3 up to and including a failed doctor: restore config AND binary, start the gateway."
    echo "    Any failure AFTER doctor --fix exited 0: the NEW binary and the migrated config stay (the previous build cannot read migrated state); a gateway that answers is left alone (exit 71, STUCK), one that does not gets ONE clean restart, then exit 70."
    return 0
  fi

  # ── 1. LOCK ────────────────────────────────────────────────────────────────
  _lock_acquire || { _refuse_banner "Could not acquire the maintenance lock." "Nothing was changed."; return 78; }

  # ── 1a. Z21 STORE-CAP PRECONDITION (before any replacement) ───────────────
  # Proved on the LIVE supervisor install while the gateway still serves.
  # Unproven affected boxes refuse here: nothing stopped, nothing replaced.
  # Rebind installs nothing new but still needs cap proof before adoption
  # steps that can reset it; rebind therefore runs the same precondition.
  if ! _oc_store_precondition; then
    _lock_release
    _refuse_banner "REFUSING: store-cap precondition unproven (protected stores=${STORE_COUNT:-unknown}, peak need=${STORE_NEEDED:-unknown}). A fresh install resets the cap to stock 64. Raise/verify the cap on the supervisor install first." \
      "Nothing was changed to the running service. Re-run after the cap is proven."
    return 78
  fi

  # ── 1b. v1.8.0 INSTALL FIRST, STOP SECOND ──────────────────────────────────
  # A pinned upgrade whose package is not yet at the target used to stop the gateway
  # HERE, before npm ran. The install is now taken with the gateway LEFT RUNNING and
  # proven on disk first; the stop happens only after that proof (_stop_guard below).
  # (`--target-version` at a prefix that needs the config migration still installs now
  # and then takes the documented window; a package already at the target skips this.)
  if [ "$MODE" != "rebind" ] && [ "$OLD_VERSION" != "$TARGET_VERSION" ] && [ "$ALLOW_STOP_BEFORE_INSTALL" != "1" ]; then
    _forward_install_running; fwd_rc=$?
    if [ "$fwd_rc" -eq 3 ]; then
      # The target is on disk but the package is incomplete: repair it through the normal rollback
      # (it reinstalls OLD with the job held out — #21). No config or database was touched yet. The
      # gateway was NEVER stopped by this branch, but _npm_install_held boots it out for its window, so
      # STATE_QUIESCED=1 tells _rollback to PROVE it back on every exit path (a dark box is blocking).
      STATE_QUIESCED=1
      _rollback "the forward install left the package INCOMPLETE (${SUP_ENTRY:-package.json} missing) — repairing it with the previous build"
      return $?
    fi
    if [ "$fwd_rc" -ne 0 ]; then
      _lock_release
      _refuse_banner "The target build could not be installed with the gateway still running (npm or the on-disk proof failed, details above). The gateway was NEVER stopped, so this box lost no uptime." \
        "Nothing was changed to the running service. Re-run when npm is reachable."
      return 78
    fi
    new_version="$(_measured_version)"
    _ok "binary is now openclaw@$new_version (measured, installed with the gateway up)"
    # v1.8.0: OLD_VERSION is deliberately NOT overwritten here. It is the rollback target, and a
    # pre-doctor failure must reinstall the build that was on disk BEFORE this run. (The stashed draft
    # did overwrite it with the version just installed, which made every rollback a no-op reinstall of
    # the new build — the exact "no way back" state the rollback exists to prevent.)
  fi

  # ── 2-3. QUIESCE AND PROVE IT ──────────────────────────────────────────────
  # v1.8.0 stop guard: the gateway is only stopped once the target build's package.json
  # under the running gateway's prefix ALREADY shows the target (rebind exempt).
  if ! _require_target_installed_before_stop "$MODE"; then
    _lock_release
    _refuse_banner "The gateway was not stopped: the install-first rule refused to take the box down before the target build was on disk (SKILL.md section 7 rule 1). It is still serving." \
      "Nothing was changed. Fix the install, then re-run."
    return 78
  fi
  [ "$SUPERVISOR" = "launchd" ] && _fts_prescan
  if [ "$SUPERVISOR" = "launchd" ]; then
    if ! _doctor_rehearsal; then
      _err "$DOCTOR_WHY"
      if [ "$MODE" = "rebind" ]; then
        # Rebind installs nothing: refuse BEFORE the stop, nothing was touched, the gateway kept serving.
        _lock_release
        _refuse_banner "REFUSING: doctor --fix cannot finish inside the ${DOWN_BUDGET}s down-time rule on this box ($DOCTOR_WHY). The gateway was NOT stopped and nothing was changed." \
          "Re-run only with an attended OC_ATOMIC_DOWN_BUDGET_SECONDS above $DOWN_BUDGET, or after the state is smaller."
        echo "WORKSPACE_REBIND ${WORKSPACE_REPORT:-undetermined} result=refused reason=doctor-rehearsal"
        return 78
      fi
      # Refuse BEFORE the stop: put the previous build back with the gateway still running (the same prefix-only
      # install the forward step made), so the box loses no uptime. A reinstall that cannot be proven goes to the rollback.
      if [ "$OLD_VERSION" != "$TARGET_VERSION" ] && _npm_run_capture "$OLD_VERSION" && [ "$(_measured_version)" = "$OLD_VERSION" ] && _package_complete; then
        _lock_release
        _refuse_banner "REFUSING: the new build's doctor migration does not fit the ${DOWN_BUDGET}s down-time rule on this box ($DOCTOR_WHY). The previous build $OLD_VERSION is back on disk and the gateway kept serving." \
          "No outage. Re-run only with an attended OC_ATOMIC_DOWN_BUDGET_SECONDS above $DOWN_BUDGET, or after the state is smaller."
        return 78
      fi
      STATE_QUIESCED=1
      _rollback "the doctor rehearsal showed the migration does not fit the ${DOWN_BUDGET}s rule and the previous build could not be put back in place"
      return $?
    fi
  fi
  if ! _quiesce; then
    _rollback "the gateway could not be stopped"; return $?
  fi
  # #33: the job is out, so its pid is empty and the proof below would read "nothing running"
  # while an orphan from an earlier run still owns the state directory and rewrites the config.
  if ! _reap_orphan_gateways "after the quiesce"; then
    _rollback "an orphan gateway process still owns the state directory and could not be stopped"
    return $?
  fi
  if ! _prove_quiesced; then
    _rollback "quiescence could not be PROVEN — a live writer would silently revert the migration within about a minute"
    return $?
  fi

  _down_phase "gateway stopped and quiescence proven"
  # ── 4. BACK UP ─────────────────────────────────────────────────────────────
  if [ -f "$OC_CONFIG" ]; then
    ts="$(date +%Y%m%d-%H%M%S)"
    CONFIG_BACKUP="${OC_CONFIG}.bak-pre-atomic-upgrade-${ts}"
    if ! cp -p "$OC_CONFIG" "$CONFIG_BACKUP" 2>/dev/null; then
      CONFIG_BACKUP=""
      _rollback "the config could not be backed up — refusing to change a config we cannot roll back"
      return $?
    fi
    _ok "config backed up: $CONFIG_BACKUP"
  fi

  # ── 5. INSTALL THE NEW BINARY (while nothing is running) ───────────────────
  # v1.8.0: normally already done at 1b with the gateway UP (install first, stop
  # second) — this block then MEASURES the disk and skips. It runs npm HERE only
  # under OC_ATOMIC_ALLOW_STOP_BEFORE_INSTALL=1 (the deliberate pre-1.8.0 order),
  # where the reload below closes the down-time clock.
  if ! { [ "$(_measured_version)" = "$TARGET_VERSION" ] && _package_complete; }; then
    _say "installing openclaw@$TARGET_VERSION ..."
    # Rollback state BEFORE the install it undoes: an npm that dies half-way leaves a half-written
    # tree, and the rollback must repair that, not trust an exit code (#21).
    STATE_BINARY_CHANGED=1
    _npm_install_held "$TARGET_VERSION"; rc=$?
    if [ "$rc" -eq 2 ]; then
      _rollback "the gateway could not be held stopped for the npm window - npm was NOT run, so no respawning gateway can import a half-written package"
      return $?
    fi
    if [ "$rc" -ne 0 ]; then
      _rollback "\`$NPM_BIN install -g ${SUP_PREFIX:+--prefix $SUP_PREFIX }openclaw@$TARGET_VERSION\` FAILED"
      return $?
    fi
    new_version="$(_measured_version)"
    if [ "$new_version" != "$TARGET_VERSION" ]; then
      _rollback "the install reported success but the binary MEASURES $new_version, not $TARGET_VERSION — an exit code is a claim, not a result"
      return $?
    fi
    if ! _package_complete; then
      _rollback "the install measures $new_version but the package is INCOMPLETE (${SUP_ENTRY:-package.json} is missing) - the gateway must not be started on it"
      return $?
    fi
    _ok "binary is now openclaw@$new_version (measured)"
  else
    _ok "binary already at $TARGET_VERSION on disk and the package is complete — no install needed here"
  fi

  # ── 6. ASK THE NEW BINARY WHICH SCHEMA IT SPEAKS ───────────────────────────
  # This is the authority. The transform is only correct against a build that
  # reads `entries`; nothing else in this procedure may assume it.
  schema_file="$(mktemp "${TMPDIR:-/tmp}/oc-schema.XXXXXX")" || {
    _rollback "could not create a temp file for the schema probe"; return $?; }
  if ! openclaw config schema > "$schema_file" 2>/dev/null; then
    rm -f "$schema_file"
    _rollback "\`openclaw config schema\` FAILED on the installed binary — the accepted key set is UNKNOWN, and a migration must never be performed on an unanswered schema probe"
    return $?
  fi
  schema_keys="$(python3 "$MIGRATOR" schema-keys "$schema_file" 2>/dev/null)"; rc=$?
  rm -f "$schema_file"
  if [ "$rc" -ne 0 ] || [ -z "$schema_keys" ]; then
    _rollback "the schema probe could not be parsed — the accepted key set under \`agents\` is UNDETERMINED, so no migration decision can be made"
    return $?
  fi
  wants_entries=0; wants_list=0
  printf '%s\n' "$schema_keys" | grep -qx 'entries' && wants_entries=1
  printf '%s\n' "$schema_keys" | grep -qx 'list'    && wants_list=1
  _ok "installed binary accepts under \`agents\`: $(printf '%s' "$schema_keys" | tr '\n' ' ')"

  # ── 7. REWRITE THE CONFIG TO MATCH — only if the binary asked for it ────────
  if [ "$shape" = "LEGACY_LIST" ]; then
    if [ "$wants_entries" = "0" ]; then
      if [ "$wants_list" = "1" ]; then
        _ok "this build still accepts \`agents.list\` — the config is already valid for it. NOT migrating."
      else
        _rollback "the installed binary accepts NEITHER \`list\` NOR \`entries\` under \`agents\` — this config cannot be made valid for it by this transform"
        return $?
      fi
    else
      staged="${OC_CONFIG}.atomic-staged.$$"
      if ! python3 "$MIGRATOR" apply "$OC_CONFIG" "$staged" 2>&1 | sed 's/^/    | /'; then
        rm -f "$staged"
        _rollback "the transform REFUSED this config (see the reason above) — it will not guess"
        return $?
      fi
      if [ ! -s "$staged" ]; then
        rm -f "$staged"
        _rollback "the transform produced no output"
        return $?
      fi
      # VERIFY BEFORE COMMITTING. Count identical, key set == id set exactly,
      # every entry round-trips through `{...entry, id}`, every other key
      # untouched, resolved workspace unmoved.
      if ! python3 "$MIGRATOR" verify "$OC_CONFIG" "$staged" 2>&1 | sed 's/^/    | /'; then
        rm -f "$staged"
        _rollback "the migrated config FAILED losslessness verification (see the failures above) — it was never installed"
        return $?
      fi
      # `cat >` writes THROUGH the existing inode, so owner, group and mode
      # survive by construction. A cp/mv here would leave a root-run cron's
      # config root-owned and the gateway would get EACCES on reload.
      # QC-ALLOW-NO-CHOWN: redirect through the existing inode — owner/group/mode preserved by construction.
      if ! cat "$staged" > "$OC_CONFIG" 2>/dev/null; then
        rm -f "$staged"
        _rollback "could not write the migrated config into place"
        return $?
      fi
      STATE_CONFIG_CHANGED=1
      rm -f "$staged"
      _ok "config migrated to \`agents.entries\` and PROVEN lossless"
      # Re-read from disk. The verify above ran against the staged file; this
      # proves what actually landed.
      python3 "$MIGRATOR" detect "$OC_CONFIG" >/dev/null 2>&1; rc=$?
      if [ "$rc" -ne 0 ]; then
        _rollback "the config on disk still does not read as migrated after the write (detector rc=$rc)"
        return $?
      fi
      _ok "re-read from disk: the legacy key is gone"
    fi
  else
    if [ "$wants_list" = "0" ] && [ "$wants_entries" = "1" ] && [ "$shape" = "CLEAN" ]; then
      _ok "config carries no legacy key and the new build wants \`entries\` — nothing to migrate"
    else
      _ok "no migration needed for shape $shape"
    fi
  fi

  # ── 7a. MIGRATE THE AGENT/SESSION DATABASE WITH THE NEW BINARY'S DOCTOR ────
  # The gateway is booted out (proven above), the new binary is on disk, and the config is
  # in the shape that binary reads. Doctor only repairs state here; it leaves the (already
  # stopped) service as it found it. Launchd boxes only: see the STATE-DATABASE block.
  if [ "$SUPERVISOR" = "launchd" ]; then
    _down_phase "before doctor --fix"
    if ! _migrate_state_with_doctor; then
      _rollback "$DOCTOR_WHY"
      return $?
    fi
    _down_phase "doctor --fix finished"
  else
    _say "doctor --fix: not run for the $SUPERVISOR supervisor (its state lives where this script cannot see it) - unchanged"
  fi

  # ── 7b. THE NEW BINARY MUST ACCEPT THE CONFIG BEFORE ANYTHING IS CALLED DONE ─
  # Apply the known value map for keys the new build retired (propose -> off, per
  # the vendor's doctor migration), then ask the build itself. An unmapped or
  # still-rejected config rolls back loudly: a config the new build rejects must
  # never be reported as a successful upgrade, and must never reach the gateway.
  if [ -f "$OC_CONFIG" ]; then
    schema_file="$(mktemp "${TMPDIR:-/tmp}/oc-schema.XXXXXX")" || {
      _rollback "could not create a temp file for the workshop-mode probe"; return $?; }
    if openclaw config schema > "$schema_file" 2>/dev/null; then
      staged="${OC_CONFIG}.atomic-staged.$$"
      wm="$(python3 "$MIGRATOR" workshop-migrate "$schema_file" "$OC_CONFIG" "$staged" 2>&1)"; rc=$?
      rm -f "$schema_file"
      if [ "$rc" -ne 0 ]; then
        rm -f "$staged"
        _rollback "the config holds a value the new build rejects and there is no known migration for it: $wm"
        return $?
      fi
      case "$wm" in
        migrated:*)
          STATE_CONFIG_CHANGED=1
          # QC-ALLOW-NO-CHOWN: redirect through the existing inode — owner/group/mode preserved by construction.
          if ! cat "$staged" > "$OC_CONFIG" 2>/dev/null; then
            rm -f "$staged"; _rollback "could not write the workshop-mode migration into place"; return $?
          fi
          _ok "$wm" ;;
      esac
      rm -f "$staged"
    else
      rm -f "$schema_file"
      _rollback "\`openclaw config schema\` FAILED on the installed binary - the workshop-mode value cannot be checked"
      return $?
    fi
    if ! _config_valid_for_installed_binary; then
      _rollback "the NEW build ($(_measured_version)) REJECTS the config (issues above) - refusing to report success on a config the installed binary cannot load"
      return $?
    fi
    _ok "the installed binary accepts the config (openclaw config validate)"
  fi

  # ── 7c. RE-APPLY THE SQLITE STORE CAP (FLEETFIX ONB-SQLITECAP) ──────────────
  # A new OpenClaw install replaces the patched files with stock ones (64 stores). The gateway is
  # down here, so patch with --no-restart: the start below is the one restart, and its stability
  # and /healthz proofs cover the patched build; a failed start rolls back to the old install.
  # Z21: NOT advisory. Missing helper, failed apply, or unproven read-back on
  # the NEW dist rolls back (pre-doctor: previous build restored; post-doctor:
  # _keep_new_binary). The adopted binary must never sit at stock 64.
  # >>> ROWP7-CAP-STEP-BEGIN (extracted verbatim by tests/unit/rowp7-sqlite-cap-on-upgrade.test.sh)
  _cap7c_rc=0
  if [ -f "$SCRIPT_DIR/oc-sqlite-store-cap.py" ]; then
    python3 "$SCRIPT_DIR/oc-sqlite-store-cap.py" --no-restart --root "$OC_ROOT_DIR" ${SUP_PREFIX:+--prefix "$SUP_PREFIX"} 2>&1 \
      | sed 's/^/[oc-atomic-upgrade] /' || _cap7c_rc=$?
  else
    _cap7c_rc=2
    _err "oc-sqlite-store-cap.py is not beside this script ($SCRIPT_DIR) - the store cap was NOT re-applied after this OpenClaw install; the box is on the stock 64-store cap"
  fi
  # Inline proven-check (self-contained for the ROWP7 extraction harness):
  # --check --json rc=0, numeric cap >= need, prefix matches SUP_PREFIX.
  _cap7c_ok=0
  if [ "$_cap7c_rc" -eq 0 ]; then
    _cap7c_out="$(python3 "$SCRIPT_DIR/oc-sqlite-store-cap.py" --check --json --agents "${STORE_NEEDED:-200}" --root "$OC_ROOT_DIR" ${SUP_PREFIX:+--prefix "$SUP_PREFIX"} 2>/dev/null)" && _cap7c_ok=1 || _cap7c_ok=0
    _cap7c_cap="$(printf '%s' "$_cap7c_out" | sed -n 's/.*"cap":[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -1)"
    _cap7c_pfx="$(printf '%s' "$_cap7c_out" | sed -n 's/.*"prefix":[[:space:]]*"\([^"]*\)".*/\1/p' | head -1)"
    { [ "$_cap7c_ok" = "1" ] && [ -n "${_cap7c_cap:-}" ] && [ "$_cap7c_cap" -ge "${STORE_NEEDED:-200}" ] 2>/dev/null; } || _cap7c_ok=0
    if [ -n "${SUP_PREFIX:-}" ] && [ -n "${_cap7c_pfx:-}" ] && [ "$_cap7c_pfx" != "$SUP_PREFIX" ]; then _cap7c_ok=0; fi
  fi
  if [ "$_cap7c_rc" -ne 0 ] || [ "$_cap7c_ok" != "1" ]; then
    _err "post-install store cap unproven on the new dist (apply rc=$_cap7c_rc, need=${STORE_NEEDED:-unknown}) - refusing adoption"
    if declare -F _rollback >/dev/null 2>&1; then
      _rollback "post-install store cap unproven on the new dist (apply rc=$_cap7c_rc, need=${STORE_NEEDED:-unknown}) - refusing adoption at stock cap"
      return $?
    fi
    return 78
  fi
  _ok "store cap proven on the new dist: covers peak need ${STORE_NEEDED:-200} (${STORE_COUNT:-unknown} protected stores)"
  # <<< ROWP7-CAP-STEP-END

  # ── 7d. RE-APPLY THE QWEN SKILL-COLLISION FIX (VPS FIX 5, spec item 5) ────
  # Doctor (7a above) and any plugin re-clone it performs restore the
  # three upstream qwen-mm plugins, each shipping its skill in a folder named
  # "skill" — so all three key as skill "skill" and two are silently dropped.
  # This step sits AFTER the doctor migration above (7a) and BEFORE the
  # gateway start below: fix-qwen-skill-collision.sh renames the video
  # folders to the ONE canonical convention (skill-video-edit /
  # skill-video-memory; core keeps "skill") and repoints the plugin
  # manifests. Idempotent; advisory: a failure never fails the upgrade
  # (update-skills.sh re-runs it on the next roll). Consent re-grant is
  # skipped here (the gateway is down; update-skills.sh owns consent).
  #
  # LIMIT (stated honestly, QC round 2): a STANDALONE `openclaw update
  # repair` run by hand is the external OpenClaw binary - no repo hook exists
  # on it, this repo vendors no qwen plugin source to pre-rename, and no
  # repo script invokes it. The next update-skills.sh roll re-applies the
  # rename; until then the collision is back. Every path THIS repo controls
  # (this step, the container rebind below, install.sh, every roll) re-runs
  # the fixer after the doctor/plugin work that can wipe it.
  # >>> QWENFIX-STEP-BEGIN (extracted verbatim by tests/unit/fix-qwen-skill-collision.test.sh)
  if [ -f "$SCRIPT_DIR/fix-qwen-skill-collision.sh" ]; then
    OPENCLAW_ROOT="$OC_ROOT_DIR" QWEN_FIX_SKIP_CONSENT=1 bash "$SCRIPT_DIR/fix-qwen-skill-collision.sh" "$OC_ROOT_DIR/extensions" 2>&1 \
      | sed 's/^/[oc-atomic-upgrade] /' || true
  else
    _warn "fix-qwen-skill-collision.sh is not beside this script ($SCRIPT_DIR) - the qwen skill rename was NOT re-applied after this install; run scripts/fix-qwen-skill-collision.sh manually (the next update-skills.sh roll also re-applies it)"
  fi
  # <<< QWENFIX-STEP-END

  # ── 7e. DOCKER ONLY: UPDATE THE OFFICIAL PLUGINS WITH THE GATEWAY STOPPED ───
  # v1.9.0 (canary #19): a core upgrade alone leaves the official plugins on the
  # previous build ("Plugin version drift"), and `openclaw plugins update`
  # REFUSES while the gateway runs — so the only safe place for it is this
  # stopped window, after the config validates and before the start. The
  # container is stopped (quiesced and proven above), so no gateway can answer
  # while it runs; the bounded run is killed at the timeout and any non-zero
  # exit rolls back like any other step failure. Launchd boxes never run it
  # here (their upgrade path is unchanged); OC_ATOMIC_SKIP_PLUGINS_UPDATE=1
  # opts out deliberately. NOTE: the roll's host step (agent-pull-run.py
  # host-openclaw) does not call this script — it needs the same step there.
  if [ "$SUPERVISOR" = "docker" ] && [ "$MODE" != "rebind" ]; then
    if ! _docker_plugins_update; then
      _rollback "$PLUGINS_UPDATE_WHY"; return $?
    fi
    if [ "$SKIP_PLUGINS_UPDATE" != "1" ]; then
      _ok "plugins update: official plugins updated with the gateway stopped (rc=${PLUGINS_UPDATE_RC})"
    fi
  fi

  # ── 8. START, AND PROVE IT STAYED UP ───────────────────────────────────────
  # #33: an orphan gateway that owns the state directory makes the LaunchAgent exit 78, which reads
  # as a bad binary. Stop it by identity first; a stale CLI that grabbed the database since doctor
  # would stop the start too.
  if ! _reap_orphan_gateways "before the gateway start"; then
    _rollback "an orphan gateway process still owns the state directory - the start would exit 78 and look like a bad binary"
    return $?
  fi
  _reap_state_holders "before the gateway start" || _warn "starting the gateway anyway; the start proof below decides"
  if ! _start_gateway; then
    _rollback "the gateway could not be started after the upgrade"
    return $?
  fi
  if ! _prove_started; then
    _rollback "the gateway did not stay up after the upgrade"
    return $?
  fi
  if ! _prove_gateway_on_target; then
    _rollback "the gateway is not running the target build - exit 0 would be a false success"
    return $?
  fi

  # ── 8b. THE UPGRADE IS PROVEN COMPLETE: DELETE THE BACKUP THIS RUN MADE ────
  # Reached only after the model/provider check (7a), `config validate` (7b), the stability window,
  # /healthz 200 and the launched package at the target (8). Any failure above went through _rollback.
  _drop_config_backup

  # ── 9. RELEASE ─────────────────────────────────────────────────────────────
  STATE_QUIESCED=0
  _restore_selfheal
  # v1.8.0: the lock goes in the same step as the proven restart, and its removal is verified.
  _lock_release || _warn "the maintenance lock is still on disk — fix before the next roll"
  _app_restore || true
  _mac_app_check || true
  # The gateway was proven answering at step 8; close the down-time clock and write the number.
  _down_mark_serving
  _down_record || true

  echo ""
  if [ "$MODE" = "rebind" ]; then
    _ok "WORKSPACE REBIND COMPLETE (no install; openclaw $(_measured_version) measured)"
    _say "  workspaces: $WORKSPACE_REPORT"
    [ "$DOCTOR_LATE" = "0" ] || _say "  doctor : killed at the ${DOCTOR_TIMEOUT}s bound after \"Doctor complete.\"; every later check passed"
    _say "  config : ${CONFIG_BACKUP:+backup retained at $CONFIG_BACKUP (could not be deleted)}${CONFIG_BACKUP_GONE:+backup deleted: $CONFIG_BACKUP_GONE}"
    _say "  mac app: ${APP_REPORT:-not running when this began - left closed}"
    _say "  downtime: ${DOWN_SECONDS:-0}s measured (stop -> first /healthz 200; rule: at most 300s) — result file $(_result_file)"
    echo "WORKSPACE_REBIND repointed=0 result=rebound"
    return 0
  fi
  _ok "ATOMIC UPGRADE COMPLETE"
  _say "  binary : $OLD_VERSION -> $(_measured_version) (measured)"
  _say "  config : ${CONFIG_BACKUP:+backup retained at $CONFIG_BACKUP (could not be deleted)}${CONFIG_BACKUP_GONE:+backup deleted: $CONFIG_BACKUP_GONE}"
  [ -z "$PLUGIN_QUARANTINED" ] || _say "  plugins: entry DISABLED because its module fails to load:$PLUGIN_QUARANTINED  (restore steps in $PLUGIN_RECORD)"
  [ -z "$WORKSPACE_REPORT" ] || _say "  workspaces: $WORKSPACE_REPORT"
  [ "$DOCTOR_LATE" = "0" ] || _say "  doctor : killed at the ${DOCTOR_TIMEOUT}s bound after \"Doctor complete.\"; every later check passed"
  _say "  mac app: ${APP_REPORT:-not running when this began - left closed}"
  [ "$SUPERVISOR" != "docker" ] || _say "  plugins update: rc=${PLUGINS_UPDATE_RC:-skipped} (run with the gateway stopped, step 7e; cold boot estimate ${DOCKER_COLD_BOOT_SECONDS}s — about 4.5 min on a client's container)"
  _say "  downtime: ${DOWN_SECONDS:-0}s measured (stop -> first /healthz 200; rule: at most 300s) — result file $(_result_file)"
  if [ "${DOWN_SECONDS:-0}" -gt 300 ]; then
    _warn "the gateway was down ${DOWN_SECONDS}s — OVER the 300s rule. The roll tool reads this number and calls the box red."
  fi
  return 0
}

# ─────────────────────────────────────────────────────────────────────────────
main() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --detect)  MODE="detect"; shift ;;
      --upgrade) MODE="upgrade"; shift ;;
      --rebind-workspaces) MODE="rebind"; shift ;;
      --dry-run) DRY_RUN=1; shift ;;
      --container)
        [ $# -ge 2 ] && [ -n "$2" ] || { _err "--container needs the exact container name"; exit 2; }
        DOCKER_CTR="$2"; export OC_ATOMIC_CONTAINER="$2"; shift 2 ;;
      --target-version)
        [ $# -ge 2 ] || { _err "--target-version needs a value"; exit 2; }
        TARGET_VERSION="$2"; shift 2 ;;
      -h|--help) sed -n '1,/^#   Non-numeric values of the numbers above/p' "${BASH_SOURCE[0]}"; exit 0 ;;
      *) _err "unknown argument: $1"; exit 2 ;;
    esac
  done
  if [ "$MODE" = "rebind" ] && [ -n "$TARGET_VERSION" ]; then
    _err "--rebind-workspaces installs nothing; --target-version does not apply"; exit 2
  fi
  # v1.8.0: MODE_WORD names this run in the result file; the exit trap is what guarantees
  # the lock never outlives the run whatever path it takes (success, refusal, rollback,
  # SIGTERM/SIGINT/SIGHUP). The mode functions set their own narrower traps on top.
  case "$MODE" in
    detect)  MODE_WORD="detect" ;;
    upgrade) MODE_WORD="upgrade" ;;
    rebind)  MODE_WORD="rebind" ;;
  esac
  case "$MODE" in
    detect)  do_detect;  exit $? ;;
    upgrade|rebind)
      trap '_trap_exit' EXIT
      trap 'exit 143' TERM
      trap 'exit 130' INT
      trap 'exit 129' HUP
      do_upgrade; exit $?
      ;;
    *) _err "one of --detect, --upgrade or --rebind-workspaces is required"; exit 2 ;;
  esac
}

main "$@"
