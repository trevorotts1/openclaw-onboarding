╔══════════════════════════════════════════════════════════════╗
  MANDATORY TYP CHECK - READ THIS BEFORE ANYTHING ELSE
DO NOT SKIP. DO NOT PROCEED UNTIL THIS CHECK IS COMPLETE.

STEP 1: CHECK IF YOU HAVE BEEN TAUGHT THE TEACH YOURSELF PROTOCOL (TYP)

Before you read, learn, or execute ANY instruction in this document, you must
verify that you have already been taught the Teach Yourself Protocol (TYP).

HOW TO CHECK:
- Look in your AGENTS.md, TOOLS.md, or MEMORY.md for any mention of:
  "Teach Yourself Protocol" or "TYP"
- Look in your session context for prior TYP training
- Look for a tab called "Teach Yourself Protocol" in this same document

IF YOU HAVE BEEN TAUGHT TYP:
Proceed to the instructions below. Follow the TYP file storage structure.

IF YOU HAVE NOT BEEN TAUGHT TYP:
NOTE: TYP is recommended. If not yet installed, continue and revisit TYP
later if needed. You can still safely execute this skill without TYP - just
be mindful not to dump large blocks of content into core .md files. Add only
brief summaries and file path references to AGENTS.md, TOOLS.md, and MEMORY.md.

CONFLICT RULE (applies to all skill installs):
If this skill's SKILL.md, CORE_UPDATES.md, or any other file in this skill
folder conflicts with TYP regarding WHICH core .md files to update or WHAT
content to add, always follow this skill's files. The skill takes precedence
over TYP on core file update decisions. TYP governs the storage method (lean
summaries + file paths). The skill governs the content and which files it
touches. When in doubt: skill docs win.


TYP FILE STORAGE INSTRUCTIONS (only read this if TYP confirmed)

WHEN LEARNING THIS DOCUMENT, FOLLOW THIS STRUCTURE:

1. SAVE FULL DOCUMENTATION TO MASTER FILES FOLDER
   Find the OpenClaw master files folder in ~/Downloads/. It may be named:
   - OpenClaw Master Files
   - OpenClaw Master Documents
   - OpenClaw Documents
   - openclaw-master-files
   - openclaw master files
   - OpenClaw Files
   - openclaw-documents
   - Any variation of "openclaw" + "master" or "files" or "documents"
   Search case-insensitively. One word or two words. Plural or singular.
   If no folder is found, create: ~/Downloads/OpenClaw Master Files/

   Save this full document content as a .md file in that folder.

2. DO NOT DUMP FULL CONTENT INTO CORE .MD FILES
   AGENTS.md, TOOLS.md, and MEMORY.md must stay lean.
   Only add a brief summary and a file path reference to where the full
   documentation lives. Never paste thousands of lines into core files.

3. USE THE LABELED SECTIONS BELOW TO KNOW WHAT GOES WHERE
   Look for sections marked:
   [ADD TO AGENTS.md]
   [ADD TO TOOLS.md]
   [ADD TO MEMORY.md]
   Only add what is labeled. Nothing else goes into core files.

EXECUTION DISCIPLINE - MANDATORY BEFORE YOU START
╚══════════════════════════════════════════════════════════════╝

# INSTALL - Ultimate Funnel AI (Skill 86)

Skill folder name: `86-ultimate-funnel-ai`.
Display name: Ultimate Funnel AI.
Version: `1.0.12` (the same value as `skill-version.txt` and the `version:` line of
`SKILL.md`).

## Where the skill lives

| Box | Skills folder | Skill folder |
| --- | --- | --- |
| Mac mini (macOS) | `~/.openclaw/skills/` | `~/.openclaw/skills/86-ultimate-funnel-ai/` |
| Server box (Linux, Docker, VPS) | `/data/.openclaw/skills/` | `/data/.openclaw/skills/86-ultimate-funnel-ai/` |

On a server box only `/data/.openclaw/` survives a restart, and skills live under
`/data/.openclaw/skills/`. On a Mac the skills folder is
`~/.openclaw/skills/`. The onboarding installer and updater copy numbered skill
folders into the right folder by themselves, so no wave list edits are needed.

## What the skill may write

No file of Skill 86 writes outside the skill folder and the run's workspace folder.
The skill folder is the installed `86-ultimate-funnel-ai/` folder named in the table
above. The workspace folder is the run's working folder inside the box's workspace
folder. Settings, secrets and other skills' folders are never written by this skill.

## Steps

1. **Read first.** Read `SKILL.md`, then `INSTRUCTIONS.md`, in full.
2. **Check the prerequisites.** The installer and updater call the shared checker;
   run it by hand if needed:

   On a Mac:
   ```bash
   HOME="$HOME" bash "$HOME/.openclaw/skills/shared-utils/check-skill-prereqs.sh" "$HOME/.openclaw/skills/86-ultimate-funnel-ai"
   ```

   On a server box:
   ```bash
   OPENCLAW_ROOT=/data/.openclaw bash /data/.openclaw/skills/shared-utils/check-skill-prereqs.sh /data/.openclaw/skills/86-ultimate-funnel-ai
   ```

   Exit 2 means installed with missing prerequisites and is informational. The
   prerequisites are listed by name, never by value, in `PREREQS.json`.
   Required: `python3`, `jsonschema`, Skills 6, 44 and 71 at minimum versions,
   `GOHIGHLEVEL_API_KEY`, `GOHIGHLEVEL_LOCATION_ID` and
   `GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN`.
   Optional, each with the job that needs it: the other skills in the table below,
   `GOHIGHLEVEL_ALLOWED_LOCATION_IDS` (without it only the box's own location can be written),
   `KIE_API_KEY` for ad pictures, `MISSION_CONTROL_URL` with `MC_API_TOKEN` for
   Command Center's approvals and board cards, `COMPANY_SLUG` (Command Center's own company
   name for this client) for `follow_up.draft`, and `UFA_MODEL_ROLES` for the models.
   A missing optional one switches off that job only, and the engine says so by name.
   Hosting is never a prerequisite: no hosting account, no hosting token and no Skill 8.

3. **Confirm the folder is complete.** These files must exist inside the skill folder:
   `SKILL.md`, `INSTALL.md`, `INSTRUCTIONS.md`, `EXAMPLES.md`, `CORE_UPDATES.md`,
   `QC.md`, `PREREQS.json`, `skill-version.txt`, `CHANGELOG.md`,
   `ultimate-funnel-ai.skill`, `ufa/core/contracts/INDEX.md`, `tests/F01/`,
   `kits/gtm/README.md`, `pages/chooser/chooser.template.html`, the eight `workflows/`
   folders and `docs/role-library-import-plan.md`.
4. **Check the version pair.**

   ```bash
   cat 86-ultimate-funnel-ai/skill-version.txt
   head -6 86-ultimate-funnel-ai/SKILL.md
   ```

   The `version:` line in `SKILL.md` must equal `skill-version.txt` (both `1.0.12`).
5. **Apply the core updates.** Follow `CORE_UPDATES.md`: one pointer in `TOOLS.md`,
   an optional pointer in `AGENTS.md`, and nothing in `MEMORY.md` or the other core
   files.
6. **Confirm the procedures arrived.** See "The seven procedures" below. Both folders
   must open from the skills folder:

   ```bash
   head -1 universal-sops/funnel-optimization/UFA-0*.md universal-sops/signature-page-craft/UFA-07-*.md
   ```

   Nine files must each print a title. A "No such file" line means the
   `23-ai-workforce-blueprint/` folder beside them is missing or old.
7. **Run the skill's checks.** From the repository root:

   ```bash
   bash scripts/ci/fast-guards.d/skill-86-ultimate-funnel.sh
   ```

## Minimum versions of the skills Skill 86 calls

| Skill | Folder | Minimum version this skill was written against |
| --- | --- | --- |
| Skill 6 | `06-ghl-install-pages` | `v27.1.122` |
| Skill 44 | `44-convert-and-flow-operator` | `v2.1.55` |
| Skill 71 | `71-blackceo-signature-page` | `1.3.42` |
| Skill 23 (optional) | `23-ai-workforce-blueprint` | `28.0.28` |
| Skill 38 (optional) | `38-conversational-ai-system` | `v2.0.229` |
| Skill 45 (optional) | `45-design-intelligence-library` | `v2.2.16` |
| Skill 48 (optional) | `48-facebook-ad-generator` | `v2.0.18` |
| Skill 49 (optional) | `49-signature-funnel` | `v2.1.71` |
| Skill 50 (optional) | `50-email-engine` | `v2.0.13` |
| Skill 55 (optional) | `55-product-bio` | `v2.0.2` |
| Skill 56 (optional) | `56-sales-page-assets` | `v2.1.9` |
| Skill 66 (optional) | `66-kie-image` | `v2.2.17` |
| Skill 74 (optional) | `74-kie-live-adapter` | `v1.1.25` |

A later version of any of them is fine. A missing skill folder is reported by the
prerequisite checker and never filled in silently.

## The seven procedures

UFA-01 to UFA-07 say who does each step of a campaign, what it leaves as proof and when
to stop. They are read in two folders beside the skill folders:

| Folder | Procedures | Owners |
| --- | --- | --- |
| `universal-sops/funnel-optimization/` | UFA-01 to UFA-06, and a `README.md` with the order of work | `marketing/funnel-strategist`, `paid-advertisement/facebook-instagram-ad-run-producer`, `web-development/landing-page-specialist`, `crm/automation-workflow-specialist`, `marketing/marketing-analytics-specialist`, `funnels/funnel-qa-conversion-verification-specialist` |
| `universal-sops/signature-page-craft/` | UFA-07, in three pages | `web-development/conversion-rate-optimization-cro-specialist` |

Every owner is a role that already exists. No department and no role is added, and a
declined department stays declined: the work that needs it is reported as a named gap.
How these procedures reach the roles on a box that already has a workforce, without
losing the client's own steps, is `docs/role-library-import-plan.md`.

## Asking the engine for a job

From the skill folder (`86-ultimate-funnel-ai/`, placed as above), one command asks the engine for
any action:

```bash
python3 -m ufa.campaign.commands.run --client <id> --run <id> --action <name> --inputs-file <json> [--target-file <json>] [--approval <id>]
```

`--inputs-file <json>` names a JSON file holding the action's inputs, `{}` when it takes none;
`--target-file <json>` names the target when it is not the campaign; `--approval <id>` names the
owner's yes when the action needs one. The script prints the Result as one JSON line and exits `0`
done or waiting, `3` refused, `4` failed.

For a new client, `connect` and then `prove` are the first two commands, before `campaign.start`:

```bash
python3 -m ufa.campaign.commands.run connect --client <id> --location <id> --domain <host>
python3 -m ufa.campaign.commands.run prove --client <id>
python3 -m ufa.campaign.commands.run count --client <id> --run <id> --kind sign_up|payment|booking|attendance --file <json>
python3 -m ufa.campaign.commands.run move --client <id> [--campaigns-only]
```

`connect` stores the client's one Convert & Flow account as its binding; `prove` stores what each
operation allows; `count` hands one real sign-up, payment, booking or attendance to the engine's
counts, and the same record handed in twice is counted once; `move` moves the company's campaigns into
the app, once, before the company is switched on there. No client types `move`: the owner presses
"Move my campaigns from this box" in Command Center (Settings, Connect Funnel Studio), which starts it.

## The schedule

One command runs whatever is due for one client: health checks, the daily
reconciliation, the weekly report and waiting steps.

```bash
python3 86-ultimate-funnel-ai/ufa/operations/scheduler/tick.py --client CLIENT_ID
```

Exit 0 means every job that was due ran, 1 means one failed, 2 means nothing could run.
This install does not add it to the box's own scheduler. That is done once for each
client, with the owner's word.

The engine is wired through `ufa/campaign/composition/`. If a script says the engine is missing
its wiring on this machine, that folder is missing from the install: stop there and say so, and
install the skill folder complete.

## What ships switched off

| Switched off | Until |
| --- | --- |
| Launching ads | The client's own ad connection is proven on this box. Until then the drafts come out as an export for a person to review. |
| Sending the weekly report by message | A sending channel is approved. The report is shown in chat. |
| The first live publish | The owner is present for one proof run. |
| Starting and finishing the split without a person | Skill 6's recording of those screens is approved. The engine lists the clicks. |

## Update and rollback

**The numbered updater path.** `install.sh` and `update-skills.sh` find every folder whose
name starts with a number, so `86-ultimate-funnel-ai/` is installed and updated like any
other skill, by its `skill-version.txt` and its content. No list is edited by hand. Both
scripts deliver `universal-sops/` as its own tree. Its procedure files are links into the
`23-ai-workforce-blueprint/` folder beside it, so the two are always delivered together.

The weekly updater replaces the installed `86-ultimate-funnel-ai/` folder from the
repository. Nothing of this skill lives outside that folder except records the engine
writes into the store and files under the run's workspace folder, so replacing the
folder loses nothing. The same update can refresh a role's `how-to.md`. When a client has
edited one, follow `docs/role-library-import-plan.md` before the update. To roll back,
restore the previous copy of the folder; the `CHANGELOG.md` inside it names what changed.

## Not part of this install

- No hosting account, hosting token or hosting service. Every page lives inside the
  client's own Convert & Flow account.
- No key, setting or account of the cloud app's web host or database. Phase one puts
  none of those on a box.
- Nothing is installed on a client machine by this document. Trevor tests live
  separately.
