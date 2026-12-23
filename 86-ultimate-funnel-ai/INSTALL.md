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
   prerequisites are listed by name, never by value, in `PREREQS.json`: `python3`,
   `jsonschema`, Skills 6, 44 and 71 at minimum versions (required), the job skills the
   engine calls when a campaign needs them (Skills 5, 23, 29, 36, 38, 45, 48, 49, 50, 55,
   56, 66, 74 and 83, optional), `GOHIGHLEVEL_LOCATION_ID`,
   `GOHIGHLEVEL_ALLOWED_LOCATION_IDS` and `GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN`.
   Nothing outside Convert & Flow is a prerequisite: no hosting account, no hosting
   token and no Skill 8.

3. **Confirm the folder is complete.** These files must exist inside the skill folder:
   `SKILL.md`, `INSTALL.md`, `INSTRUCTIONS.md`, `EXAMPLES.md`, `CORE_UPDATES.md`,
   `QC.md`, `PREREQS.json`, `skill-version.txt`, `CHANGELOG.md`,
   `ultimate-funnel-ai.skill`, `docs/role-library-import-plan.md`,
   `ufa/core/contracts/INDEX.md` and `tests/F01/`.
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

## Minimum versions of the skills Skill 86 calls

| Skill | Folder | Minimum version this skill was written against |
| --- | --- | --- |
| Skill 6 | `06-ghl-install-pages` | `v27.1.122` |
| Skill 44 | `44-convert-and-flow-operator` | `v2.1.55` |
| Skill 71 | `71-blackceo-signature-page` | `1.3.42` |

The optional job skills (their minimum versions are in `PREREQS.json`) are called only when
a campaign asks for their job: Skill 48 for ad batches, Skill 49 and Skill 56 for multi-step
and direct-response funnels, Skill 23 for the whole-funnel order of work, Skill 55 for offer
facts, Skills 45, 66 and 74 for ad pictures, Skill 50 for follow-up words, Skill 38 for
conversations, and Skill 83 for a seasonal launch. Skills 5, 29 and 36 are reported access
doors and list readers; they are prerequisites that are reported on, never called to do work.

A later version of any of them is fine. A missing skill folder is reported by the
prerequisite checker and never filled in silently.

## Operating procedures and the role-library import

Seven operating procedures govern the handoffs between specialists. They live outside this
skill folder and arrive with the updater's `universal-sops/` refresh:

| Procedure | Installed path |
| --- | --- |
| UFA-01 to UFA-06 | `universal-sops/funnel-optimization/` |
| UFA-07 (three pages) | `universal-sops/signature-page-craft/`, with part 3 also linked from `universal-sops/funnel-optimization/` |

The skill-department map points Skill 86 at the `funnel-optimization` cluster
(`execution_sops`), and each procedure names one owner role that already exists: no new
department and no new role. To bring the role library into Command Center without losing
client-authored work, follow `docs/role-library-import-plan.md`: update first, preview the
import path, then import with pruning off.

## Update and rollback

The weekly updater (`update-skills.sh`, the numbered-folder path) replaces the installed
`86-ultimate-funnel-ai/` folder from the repository and refreshes the `universal-sops/`
tree in the same run, so the procedures above land with the skill. Nothing of this skill
lives outside that folder except records the engine writes into the store, files under the
run's workspace folder, and the procedures in `universal-sops/`, so replacing the folder
and the tree loses nothing. To roll back, restore the previous copy of the folder and of
`universal-sops/`; the `CHANGELOG.md` inside the skill folder names what changed.

## Not part of this install

- No hosting account, hosting token or hosting service. Every page lives inside the
  client's own Convert & Flow account.
- No key, setting or account of the cloud app's web host or database. Phase one puts
  none of those on a box.
- Nothing is installed on a client machine by this document. Trevor tests live
  separately.
