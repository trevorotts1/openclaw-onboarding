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
Version: `1.0.0` (the same value as `skill-version.txt` and the `version:` line of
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
   prerequisites are listed by name, never by value, in `PREREQS.json`. Required:
   `python3`, `jsonschema`, Skills 6, 44 and 71 at minimum versions,
   `GOHIGHLEVEL_LOCATION_ID`, `GOHIGHLEVEL_ALLOWED_LOCATION_IDS` and
   `GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN`. Optional, each needed for one part of a
   campaign only: the ten skills in the second table below, `GOHIGHLEVEL_API_KEY`
   (media library and records), `KIE_API_KEY` (paid pictures), `MISSION_CONTROL_URL`
   and `MC_API_TOKEN` (stage cards in Command Center; without them the campaign runs
   in chat). A missing optional part stops that part with its name and nothing else.
   Nothing outside Convert & Flow is a prerequisite: no hosting account, no hosting
   token and no Skill 8.

3. **Confirm the folder is complete.** These files must exist inside the skill folder:
   `SKILL.md`, `INSTALL.md`, `INSTRUCTIONS.md`, `EXAMPLES.md`, `CORE_UPDATES.md`,
   `QC.md`, `PREREQS.json`, `skill-version.txt`, `CHANGELOG.md`,
   `ultimate-funnel-ai.skill`, `ufa/core/contracts/INDEX.md`, `tests/F01/`,
   `kits/gtm/README.md`, the eight folders `W01` to `W08` in `workflows/` and
   `docs/role-library-import-plan.md`.
4. **Check the version pair.**

   ```bash
   cat 86-ultimate-funnel-ai/skill-version.txt
   head -6 86-ultimate-funnel-ai/SKILL.md
   ```

   The `version:` line in `SKILL.md` must equal `skill-version.txt` (both `1.0.0`).
5. **Apply the core updates.** Follow `CORE_UPDATES.md`: one pointer in `TOOLS.md`,
   an optional pointer in `AGENTS.md`, and nothing in `MEMORY.md` or the other core
   files.
6. **Run the skill's checks.** From the repository root:

   ```bash
   bash scripts/ci/fast-guards.d/skill-86-ultimate-funnel.sh
   ```

7. **Confirm the procedures.** Beside the skill folders, in the skills folder, these must
   open: `universal-sops/funnel-optimization/README.md` (UFA-01 to UFA-06, one owner
   each) and the three `SOP-UFA-07` pages in `universal-sops/signature-page-craft/`.
   They come with the package; copy none of them by hand. How the roles and Command
   Center get to know them without losing a client's own work is
   `docs/role-library-import-plan.md`.

## What a person sets up, and what stays switched off

Nothing below is done by the installer. Each is done with the client, once, when the
first campaign needs it.

| Part | Who does it and how | Until then |
| --- | --- | --- |
| The client's domain | The client connects it in Convert & Flow | Pages can be built and shown as drafts; the main address and a split test wait |
| A reviewer that can see pictures | Give the box a model that passes the sight test of Skill 71 (`scripts/visual_check.py sight-test`) | A page's look is not scored and the page is not offered |
| The schedule | `python3 86-ultimate-funnel-ai/ufa/operations/scheduler/tick.py --client <client id>`, started by Command Center's `ufa-tick` job or by the box's own schedule. It uses no model | No health check, no daily count, no weekly report |
| Google Tag Manager | By hand, in a new workspace, in the order of `kits/gtm/README.md`. Every advertising tag arrives paused | Only what Convert & Flow records itself is counted |
| The ready-made fields and workflows | Captured and imported by hand (`ufa/installation/snapshot/inventory.md`); everything arrives switched off | Fields and workflows are made one by one, each with its own yes |
| The ad connection (PLAi) | Proven once for this client before the first launch | Ad drafts are a review file for a person; nothing can be launched |
| Sending the weekly report | A channel is connected and the recipient is approved | A person copies the report from the card |

## Minimum versions of the skills Skill 86 calls

| Skill | Folder | Minimum version this skill was written against |
| --- | --- | --- |
| Skill 6 | `06-ghl-install-pages` | `v27.1.122` (the first with the steps that finish and read a split test) |
| Skill 44 | `44-convert-and-flow-operator` | `v2.1.55` |
| Skill 71 | `71-blackceo-signature-page` | `1.3.42` (the first with design system 2) |

Optional, added since the first release. Each is used by one part of a campaign:

| Skill | Folder | Minimum version | Used for |
| --- | --- | --- | --- |
| Skill 23 | `23-ai-workforce-blueprint` | `28.0.28` | The roles, and SOP-07 for a whole funnel |
| Skill 38 | `38-conversational-ai-system` | `v2.0.229` | Conversations |
| Skill 45 | `45-design-intelligence-library` | `v2.2.16` | How an ad picture should look |
| Skill 48 | `48-facebook-ad-generator` | `v2.0.18` | Ad ideas, texts and the brief |
| Skill 49 | `49-signature-funnel` | `v2.1.71` | A funnel of several steps |
| Skill 50 | `50-email-engine` | `v2.0.13` | Follow-up emails |
| Skill 55 | `55-product-bio` | `v2.0.2` | The facts of the offer |
| Skill 56 | `56-sales-page-assets` | `v2.1.9` | The direct-response style |
| Skill 66 | `66-kie-image` | `v2.2.17` | Which picture model fits |
| Skill 74 | `74-kie-live-adapter` | `v1.1.25` | The one paid picture job |

A later version of any of them is fine. A missing skill folder is reported by the
prerequisite checker and never filled in silently.

## Update and rollback

The weekly updater replaces the installed `86-ultimate-funnel-ai/` folder from the
repository. Nothing of this skill lives outside that folder except records the engine
writes into the store and files under the run's workspace folder, so replacing the
folder loses nothing. To roll back, restore the previous copy of the folder; the
`CHANGELOG.md` inside it names what changed.

The updater also replaces `universal-sops/`. A client's own procedure therefore never
lives there or in this folder; it lives in the department's `owner-procedures.md`. Follow
`docs/role-library-import-plan.md` when Command Center has to learn the new procedures:
it imports without pruning, so no client-made procedure is lost.

## Not part of this install

- No hosting account, hosting token or hosting service. Every page lives inside the
  client's own Convert & Flow account.
- No key, setting or account of the cloud app's web host or database. Phase one puts
  none of those on a box.
- Nothing is installed on a client machine by this document. Trevor tests live
  separately.
