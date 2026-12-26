# QC Checklist: Ultimate Funnel AI (Skill 86)

Run every command from the repository root, with Python 3.11 and the network off.
Each line is PASS or FAIL. A FAIL names the file and the smallest correction.

## 0. Packaging parity

- PASS when these files exist in `86-ultimate-funnel-ai/`: `SKILL.md`, `INSTALL.md`,
  `INSTRUCTIONS.md`, `EXAMPLES.md`, `CORE_UPDATES.md`, `QC.md`, `PREREQS.json`,
  `skill-version.txt`, `CHANGELOG.md`, `ultimate-funnel-ai.skill`.
- PASS when `ufa/core/contracts/INDEX.md` and `tests/F01/` exist, and every folder
  under `tests/` that holds `test_*.py` runs green.
- PASS when every changed `.py` and `.json` parses and every changed `.sh` passes
  `bash -n`.

## 1. Frontmatter and version

- PASS when `SKILL.md` starts with a `---` frontmatter block that has `name`,
  `description` and `version`, with no repeated top-level key.
- PASS when the `version:` line of `SKILL.md` equals `skill-version.txt` (both
  `1.0.18`) and `skill-version.txt` ends with a newline.
- PASS when `sha256sum` of the changed files is unchanged by a second run of the
  guard.

## 2. Registration

- PASS when `23-ai-workforce-blueprint/skill-department-map.json` has exactly one
  entry for skill `86`, slug `ultimate-funnel-ai`, `client_facing: true`, with the
  six departments, nine roles (one primary, `marketing/funnel-strategist`), four
  intent triggers and `execution_sops: ["funnel-optimization"]`.
- PASS when every role pair exists in the role library `_index.json`, and the map
  check finds no orphan and no missing skill folder.
- PASS when `SOP-00-Owner-Task-Routing.md` carries one routing row and one Step 2
  line for Skill 86 and the seasonal and full-funnel lines already there are
  unchanged.
- PASS when `SOP-07-Full-Funnel-Build-Orchestration.md` Step 1 carries the ad-to-result
  exception for Skill 86 and its seasonal exception is unchanged; the Skill 83 read
  receipt matches SOP-07's exact bytes and heading count.
- PASS when `extensions/full-read-guard/manifest.d/signature.json` has exactly one
  entry for `86-ultimate-funnel-ai` and the guard's own test passes.

## 3. Instructions

- PASS when the which-skill table in `INSTRUCTIONS.md` equals
  `ufa/core/contracts/which-skill.json` row for row; the guard script fails on any
  difference.
- PASS when `INSTRUCTIONS.md` routes `let me drive`, `manual mode` and `drive it
  myself` to `campaign.set_mode` with `drive_it_myself`, and `you do it` and `do it
  for me` to `do_it_for_me`, for the campaign in hand and never starting a new one.
- PASS when `INSTRUCTIONS.md` carries the exact sentence: "The app is not turned on
  for you yet. I can do it here."
- PASS when `INSTRUCTIONS.md` states that a simple page-only request cannot start
  advertising.
- PASS when `INSTRUCTIONS.md` names the six stage states and the fixed work-order
  text, and neither the SOP-07 exception nor the fixed work-order text names a card
  status or event that Command Center lacks.

## 4. Paths and storage

- PASS when `INSTALL.md` names `~/.openclaw/skills/` for a Mac and
  `/data/.openclaw/skills/` for a server box and carries the TYP check block at the
  top.
- PASS when no file of the skill writes outside its skill folder and the run's
  workspace folder.
- PASS when no engine file under `86-ultimate-funnel-ai/ufa/` calls a program that
  exists only on a Mac.

## 5. Linux and checks

- PASS when `scripts/ci/fast-guards.d/skill-86-ultimate-funnel.json` names a suite in
  the GitHub job that runs on Linux, and its script runs every test folder under
  `86-ultimate-funnel-ai/tests/`.
- PASS when `bash scripts/ci/fast-guards.d/skill-86-ultimate-funnel.sh` exits 0 on
  Linux (GitHub's checkpoint). A pass on a Mac alone does not count as the Linux run.

## 6. Evidence

Record the command and its exit code for each check. Never write a pass without a
command. No test reads a credential, calls a provider, opens a browser or touches the
live client accounts.
