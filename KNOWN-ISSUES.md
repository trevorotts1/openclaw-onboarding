# Known OpenClaw Core Issues

These are defects in the OpenClaw core runtime that the onboarding repo
CANNOT patch directly (they live in the npm package, not in our skills or
scripts). Documented here so fleet operators recognize the symptoms fast,
apply the workaround, and file upstream. Last reviewed 2026-05-26 against
the openclaw dist installed on the fleet.

---

## 1. Memory embeddings stall blocks the agent loop

**Symptom:** Owner messages get no response. Logs show repeated
`embeddings rate limited; retrying`. The agent loop blocks BEFORE the LLM
call is ever made, because the memory-search embeddings step has no
timeout and sits in a retry spin while the embeddings provider rate-limits.

**Root cause:** The memorySearch embeddings call is awaited synchronously
ahead of the model call with no cap on retry/backoff. A throttled provider
therefore stalls the whole turn rather than degrading gracefully.

**Mitigation status: AUTO-APPLIED by install.sh (PRD 2.6, v11.8.3+)**

`install.sh` Step 7a (`configure_active_memory`) now automatically writes
the full fallback object and cache settings into `openclaw.json` whenever
BOTH a Gemini key AND an OpenAI key are present at install time. A QC check
(`qc_check_memory_search_fallback`) immediately asserts the keys are present
and auto-remediates if not.

You should NOT need to apply this workaround manually on boxes installed
with v11.8.3 or later. To verify a box is protected:

```bash
python3 -c "
import json
cfg = json.load(open('~/.openclaw/openclaw.json'.replace('~', __import__('os').path.expanduser('~'))))
ms = cfg.get('agents',{}).get('defaults',{}).get('memorySearch',{})
fb = ms.get('fallback')
print('OK' if isinstance(fb, dict) and fb.get('provider') and ms.get('cache') else 'MISSING')
"
```

**Manual workaround (boxes installed before v11.8.3 or single-provider
installs that later gained a second key):**

Config knobs confirmed present in the running dist:

- `memorySearch.fallback.provider`
- `memorySearch.fallback.model`
- `memorySearch.fallback.apiKey`

Configure a FAST fallback embeddings provider so a rate-limit on the
primary provider trips over to the fallback instead of spinning. Recommended:
point the fallback at a low-latency local or secondary-key provider distinct
from the primary. If the stall persists even with a fallback set, reduce
memory-search pressure by leaving caching on:

- `memorySearch.cache.enabled = true`
- `memorySearch.cache.maxEntries` (raise if the box has RAM headroom)

You can also disable memory search entirely as a last resort
(`memorySearch.enabled = false`) to confirm it is the cause.

**Upstream ask:** add an `embeddingTimeoutMs` (or equivalent) so the
embeddings step fails open to the LLM call after N ms instead of blocking
the turn indefinitely.

---

## 2. Stalled long-thinking-model session, recovery=none

**Symptom:** A session hangs with a log line like:

```
stalled session ... activeWorkKind=model_call lastProgress=model_call:started recovery=none
```

Seen with `deepseek-v4.1-flash` at `thinking=high` plus a deep message queue.
The model call starts, makes no further progress, and the StallWatchdog
reports `recovery=none` so nothing auto-recovers. The queue stays wedged.

**Root cause:** The stall watchdog detects the lack of progress but, for a
model call that has already entered the `model_call:started` state, it has
no recovery action wired (recovery=none), so it only observes the stall.

**Workaround (config knobs confirmed present in the running dist):**

- `agentTimeoutMs` / `agentTimeoutSeconds` -- set a bounded agent timeout so
  a wedged turn is force-ended instead of hanging forever. Pick a ceiling
  comfortably above your slowest legitimate deep-thinking turn (for high
  thinking on a heavy reasoning model, several minutes).
- When it happens live: `docker compose up -d --force-recreate` (or restart
  the container) to clear the wedged queue, OR swap the agent to a faster
  model (lower `thinking`, or a non-deep-reasoning model) until the backlog
  drains.

**Upstream ask:** wire a recovery action for `activeWorkKind=model_call`
stalls (cancel + requeue the turn) so the StallWatchdog can report a
non-`none` recovery instead of merely observing the wedge.

---

## 3. KIE nano-banana-2 image slug is account/region-dependent (422)

**Symptom:** Skill 37 closeout Infographic #2 (the "How Work Flows" diagram)
fails on submit with a KIE 422 like `model name not supported` for
`nano-banana-2`, even though the same slug works on other KIE accounts.
Seen on a client KIE account 2026-05-27; it had worked elsewhere in
a prior release.

**Root cause:** Model availability on KIE is gated per account/region.
`nano-banana-2` (Gemini 3.1 Flash Image) is not enabled for every KIE
account, so a request that is valid on one account returns 422 on another.
This is a KIE provisioning behavior, not a slug typo.

**Workaround (already wired into the repo):**
`37-zhc-closeout/scripts/generate-infographics.sh` and
`generate-visual-intelligence.sh` both use `gpt-image-2-6/sunburst-text-to-image`
as the PRIMARY (AGENTS.md N43 pins the fleet to `gpt-image-2-6/sunburst-*`) and
`nano-banana-2` as the FALLBACK. The retry loop detects a `model name not
supported` / 422 submit error on the primary and switches to the fallback EARLY
instead of burning both primary attempts. Override the primary explicitly with
`ZHC_IMAGE_MODEL` if a given account has a different preferred slug.

**Per-account availability remedy:** Skill 74 (`74-kie-live-adapter`) live
model discovery is the path that answers "which KIE models does THIS account
actually have?" at run time, so a 422 like this is reported from the account's
own live model list instead of being found by a failed submit. Discovery
reports; it never silently registers or swaps a model (see AGENTS.md N43 for the
pinned image models). Until a box runs Skill 74, the fallback chain above stays
the safety net.

**KIE consumers:** Skill 37 is a KIE consumer (it generates the closeout
infographics and the celebration video), alongside the other KIE skills listed
in `CREDENTIALS.md` under "KIE.ai API Key". Shared KIE rules:
`07-kie-setup/references/kie-common-rules.md`.

**Upstream ask:** none (KIE account provisioning, not an OpenClaw defect).
The fallback chain is the durable fix.

---

## 4. Mac-tunnel goes offline every few minutes (CF error 1033 / 530) on Wi-Fi

**Symptom:** Client Mac reports the OpenClaw dashboard/tunnel is unreachable. Connector
log (`/Library/Logs/com.cloudflare.cloudflared.err.log`) shows repeated:

```
failed to accept QUIC stream: timeout: no recent network activity
```

All 4 edge connections drop simultaneously; CF returns error 1033 or 530 for ~6s
before reconnect. On wired Ethernet the problem is rare or absent.

**Root cause (confirmed: Mac tunnel keepalive, 287 drops in 22h):**
cloudflared defaults to `--protocol quic` (UDP/7844). Consumer Wi-Fi routers age out
idle UDP NAT mappings in minutes. When the mapping expires, QUIC collapses before
cloudflared can recover it. The root LaunchDaemon also had `KeepAlive = {SuccessfulExit: false}`
meaning a clean exit zero would never auto-restart -- a latent respawn bug.

**This is a fleet-wide class issue for every Wi-Fi Mac-tunnel client.** Wired-Ethernet
boxes are mostly unaffected (longer NAT idle timers), but all Wi-Fi Mac boxes are exposed.

**Fix: 4-layer defense in depth (see `platform/mac/tunnel-hardening/`):**

| Layer | Effect | Privilege |
|---|---|---|
| A | `--protocol http2` in root daemon (TCP -- no UDP NAT expiry) | sudo |
| B | `KeepAlive=true` unconditional + `RunAtLoad=true` | sudo |
| C | 20s edge ping (keeps QUIC NAT warm; safety net) | no sudo |
| D | AC no-sleep (`pmset`) + */5 watchdog | sudo + no sudo |

Quick remediation for an existing box (Layer C alone stops most drops with no password):

```bash
# No sudo -- push now
bash platform/mac/tunnel-hardening/install-keepalive-agent.sh
bash platform/mac/tunnel-hardening/install-watchdog-agent.sh

# Sudo -- run once per box for full hardening
sudo bash platform/mac/tunnel-hardening/harden-mac-tunnel.sh
```

New installs: `14-install-cloudflared-service.sh` now applies all four layers
automatically at provision time.

**Upstream ask:** cloudflared should default to `--protocol http2` or `auto` on macOS
rather than QUIC-first, given how common consumer Wi-Fi NAT aging is.

See:
- `platform/mac/tunnel-hardening/README.md` -- full spec + verify block
- `38-conversational-ai-system/references/cloudflare-tunnel-troubleshooting.md` -- Layer 2 section
- `docs/OPERATOR-MAINTENANCE.md` -- existing-fleet remediation playbook

---

## 5. WhatsApp auto-install crash-loop (Hostinger Docker VPS only)

**Status: PERMANENTLY RESOLVED by fleet enforcement — no manual action needed on
boxes installed or updated with v12.14.3+.**

**Symptom:** Gateway goes into a crash-restart loop immediately on boot. Logs show
the WhatsApp plugin attempting QR-code pairing setup and then failing. The full
container goes offline; `docker compose logs` shows a repeating cycle of
gateway-start → WhatsApp init → crash → restart every few seconds.

**Root cause:** The Hostinger Docker wrapper (`server.mjs` boot logic) calls
`meetsRequirements()` and auto-installs + enables the WhatsApp plugin on **every**
gateway boot when `WHATSAPP_NUMBER` is set in the project `.env` file
(`/docker/<project>/.env`), regardless of what `openclaw.json` says. A bot that has
never been QR-paired with WhatsApp Web immediately crashes on that auto-install.
Setting `plugins.entries.whatsapp.enabled = false` alone is not sufficient because
the wrapper's boot sequence runs before the gateway reads `openclaw.json`.

**Permanent fix (auto-applied, no manual action needed on v12.14.3+ installs):**

`scripts/apply-fleet-standards.sh` and `install.sh` now:

1. Set `plugins.entries.whatsapp.enabled = false` in `openclaw.json` (prevents
   gateway activation even if the env var is present).
2. Comment out `WHATSAPP_NUMBER=<value>` in `/docker/<project>/.env` so the
   wrapper's `meetsRequirements()` check never triggers the auto-install path.

Both steps are idempotent and non-blocking. Step 2 creates a timestamped backup
before modifying the env file.

**If you are remediating a box manually:**

```bash
# Step 1 — comment out WHATSAPP_NUMBER in the Hostinger env file
# (replace <project> with your project folder name, e.g. openclaw)
ENVF="/docker/<project>/.env"
cp "$ENVF" "${ENVF}.bak-$(date +%Y%m%d%H%M%S)"
sed -i 's/^\(WHATSAPP_NUMBER=.*\)$/# WHATSAPP_NUMBER PERMANENTLY DISABLED\n# \1/' "$ENVF"

# Step 2 — disable in openclaw.json via fleet-standards script
bash ~/.openclaw/skills/scripts/apply-fleet-standards.sh

# Step 3 — force-recreate the container so it picks up the new env
docker compose up -d --force-recreate
```

**Why not just remove the WhatsApp plugin from the image?** The plugin ships with
the Hostinger Docker image (upstream OpenClaw). We cannot prevent its presence, but
we can prevent its activation. The two-layer fix (env file + openclaw.json) is the
durable solution.

**Fleet rule:** WhatsApp is permanently banned fleet-wide. `apply-fleet-standards.sh`
hard-fails if `plugins.entries.whatsapp.enabled = true` after the merge step. See
`FLEET-STANDARDS.md §3` for the full policy.

---

## 6. qwen-mm-plugins skill-id collision (three plugins register as one)

**Status: WIRED INTO THE UPDATE PATH (VPS FIX 5, 2026-12-10; QC round 2
wording corrected) —
`scripts/fix-qwen-skill-collision.sh` now runs automatically on every
`update-skills.sh` roll, on fresh `install.sh` (after its own doctor run),
inside `scripts/oc-atomic-upgrade.sh` after doctor on both the `--upgrade`
path (step 7d) and the container rebind path (fetched beside the atomic
upgrader by `scripts/self-update.sh`), so a repo-driven doctor/plugin
re-clone is re-renamed in the same run, before the gateway restarts. LIMIT:
a standalone hand-run `openclaw update repair` is the external OpenClaw
binary — no repo hook exists on it and this repo vendors no qwen plugin
source to pre-rename — so the collision returns until the next roll.
Confirmed on a pilot Mac box, 2026-09-05.**

**Symptom:** Only one of the three `qwen-mm-plugins-*` skills is ever usable, with
no error visible to the end client. A doctor/startup warning shows the real cause:

```
[skills] plugin skill name collision: "skill" resolves to both
/…/extensions/qwen-mm-plugins-core/skill and
/…/extensions/qwen-mm-plugins-video-edit/skill;
only the first will be published
```

**Root cause:** OpenClaw derives a plugin skill's id from the **directory
basename**, not the `name:` field inside `SKILL.md`. The three
`qwen-mm-plugins-{core,video-edit,video-memory}` plugins each ship their skill in
a directory literally named `skill/`, so all three resolve to the same skill id
(`skill`), collide, and OpenClaw silently keeps only the first one it loads and
drops the other two.

**Fix (ONE convention, VPS FIX 5):** `qwen-mm-plugins-core` keeps `skill/`;
`qwen-mm-plugins-video-edit` renames to `skill-video-edit/` and
`qwen-mm-plugins-video-memory` to `skill-video-memory/`, with the `skills`
field repointed in every manifest that references it (trees previously
renamed to `<plugin-id>-skill/` migrate to these same names)
(`.codex-plugin/plugin.json` — a string, `.claude-plugin/plugin.json` — an array,
`.qoder-plugin/plugin.json` — a string). `scripts/fix-qwen-skill-collision.sh`
does this for all three plugins, idempotently, with a backup of every manifest it
edits:

```bash
bash scripts/fix-qwen-skill-collision.sh
# then re-grant capability consent per plugin if the script could not do it for you:
openclaw plugins enable <plugin-id> --accept-capabilities
# then restart the gateway
openclaw gateway restart
```

Skips cleanly (exit 0) on a box that does not have the plugins installed. Exits
non-zero and leaves any unrecognized manifest untouched if the layout does not
match what is expected — it never guesses.

**Why this cannot be fixed at the source, and why it is wired into the update
path:** these plugins clone from Alibaba's upstream `github.com/QwenLM/Qwen-MM-Plugins`
via a local marketplace, so we cannot patch the directory name in the upstream
repo, and this repo vendors no copy of the three plugins whose shipped folder
names could be pre-renamed. Worse, doctor/plugin convergence **re-clones** these
plugins from upstream, which wipes the rename and reintroduces the collision.
The fixer is therefore applied by the update path itself — every
`update-skills.sh` roll, fresh `install.sh`, atomic-upgrade step 7d, and the
container-rebind after-doctor block — instead of by hand. Run
`scripts/fix-qwen-skill-collision.sh` manually only when debugging, or after a
standalone hand-run `openclaw update repair` (external binary; no repo hook
exists on it, so the next roll is what re-applies the rename).

---

## 7. `doctor --fix` on a large state can outrun the 300 s down-time rule

**Symptom:** `oc-atomic-upgrade.sh` installs the new build, `doctor --fix` is killed at the 300 s rule, the box is rolled
back (an outage for nothing). Seen on boxes with 59 to 82 agent databases or about 12 GB under `agents/`.

**Root cause (measured 2026-12-16):** the upgrader's own pre-doctor work was never the main cost: on one box the FTS5 scan
took about 1 s, on two others everything before doctor took 92 s and 97 s (75 s of it the quiesce proof). What ran past
200 s was `doctor --fix` itself, still inside its migration steps (Gateway config, Database engines, Provider catalog
projection, Runtime tool schemas, Codex session routes, Telegram topic conversations, Chat history headers/labels, Config
audit) when the 300 s rule killed it; a fourth box (72 databases) was killed in "Preserve original state". Boxes that were
upgraded the same day with a larger budget were down 726 s to 786 s. OpenClaw has no flag that moves doctor's migration out
of the stopped window, and it reuses an earlier original-state capture only when no database page changed since.

**What the upgrader does (v1.11.0, launchd Macs):** the FTS5 scan runs read-only before the stop, and then the NEW build's
doctor is REHEARSED on an APFS clone of the state in OpenClaw's own rehearsal posture (private HOME/state/config, channels,
providers and cron skipped, no service repair) while the old gateway still serves, bounded to what the in-window doctor
gets (the 300 s rule minus the quiesce proof). The clone is consistent and private: every SQLite file is an online-backup
snapshot (not a torn file copy), every absolute path in the cloned config under the state dir or HOME is moved into the
clone and any other absolute agent workspace/cwd/agentDir points at an empty private directory, and a killed run removes
the clone (a leftover from an earlier kill is removed at the next rehearsal). A rehearsal that finishes proves the window can afford the migration. One that is still
migrating at the bound means the real window would be killed too, so the run refuses BEFORE the stop (exit 78), puts the
previous build back with the gateway still running, and prints the rehearsal's last lines (the step it was in). That turns
"outage, then rollback" into "no outage". It does not make a slow migration fast.

**Remaining (not fixed):** the stopped window itself is not shorter. Nothing in OpenClaw's documentation moves the state
migration out of the stopped window, so the only change is refuse-before-stop instead of outage-then-rollback. A box whose rehearsal does not fit still cannot be upgraded inside 300 s by this script; it needs a deliberate,
attended `OC_ATOMIC_DOWN_BUDGET_SECONDS` above 300. The rehearsal is skipped (the in-window doctor decides, as before) when the
state cannot be APFS-cloned or doctor exits non-zero on the clone. `OC_ATOMIC_DOCTOR_REHEARSAL=0` turns it off. The 300 s rule
itself is unchanged.

---

## Filing upstream

Issues 1-4 are core-runtime or infrastructure, not onboarding. File against the
openclaw project with the symptom log lines above. Until fixed, the workarounds here
keep the fleet responsive. The recommended fallback-embeddings and agent-timeout values
should be carried in the default onboarding config so fresh installs are protected by
default. Issue #5 (WhatsApp) has been permanently resolved at the fleet-standards layer
and does not require an upstream fix. Issue #6 (qwen-mm-plugins collision) is a defect
in how OpenClaw core derives a skill id from a directory basename; the affected content
itself lives in a third-party upstream repo we do not control, so the fixup script is the
durable remediation until OpenClaw derives skill ids from the manifest instead of the path.

## Release-launcher Macs that OpenClaw reports as "unmanaged" (v1.11.1)

**Symptom:** `openclaw update --dry-run --json --yes --tag <version>` run from `<state>/git-install/openclaw/openclaw.mjs`
prints a top-level `"status":"skipped","reason":"unmanaged-package-install"` and exits 0, because the release folder has no
git metadata and no package-manager global root points at it.

**What the upgrader does:** it asks the same dry run again with the npm prefix the layout was converted from supplied the way
OpenClaw documents for a custom prefix (`NPM_CONFIG_PREFIX`): the launcher's recorded previous package, npm's global prefix,
then `~/.npm-global`, each offered only when it really holds an openclaw package. Checked on one such Mac: with the prefix
OpenClaw reports an owned npm install ("Prepare package release ... beside the serving release"). The prepare then runs with
that same prefix and `--no-restart`, and the run still refuses before any restart when no prepared release at the target is
found under `git-install/releases`.

**Not proven:** the real (non-dry-run) prepare was not run on a real box, so where OpenClaw puts the prepared release in this
case is unconfirmed. The three client boxes of this layout were not touched, so whether they are "unmanaged" is undetermined.
