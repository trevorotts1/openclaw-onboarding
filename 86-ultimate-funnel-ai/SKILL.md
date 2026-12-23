---
name: ultimate-funnel-ai
description: "Plan, connect, measure and improve a client's ad-to-outcome campaign as one campaign record: confirm the offer and audiences, match every ad promise to its page, give each audience page two versions, count what visitors saw and did once, keep undo points, run Convert & Flow's own split tests, send named alerts, reconcile the numbers daily, write the weekly report and give one plain next recommendation. Use when the owner asks for ads matched to pages, wants to know which ads brought people who showed up or booked, or wants an ad-to-result campaign improved step by step. A request for ads alone stays with Skill 48, a focused page with Skill 71, a multi-step funnel with Skill 49, and a seasonal sale launch with Skill 83."
version: 1.0.0
---

# Ultimate Funnel AI (Skill 86)

Skill 86 runs one client's advertising-to-sale campaign as one record. It asks the
existing skills to do their own jobs (ads by Skill 48, pages by Skills 71 and 49,
installation by Skill 6, CRM work by Skill 44) and adds what is missing between them:
matching each ad promise to the right page, a page for each audience behind the same
ad, two versions of every audience page with Convert & Flow's own split test between
them, one main address that sends a visitor to the right page, counting real outcomes
once, undo, testing one change at a time, named alerts, and a plain weekly
recommendation.

## Read this first

Read these files in this order before doing any work:

1. `INSTALL.md` - where the skill lives on a Mac and on a server box, and what it needs.
2. `INSTRUCTIONS.md` - how to route a request, the two ways to work, the which-skill
   table, the six stage states and the fixed work-order text.
3. `EXAMPLES.md` - worked examples with the expected answer.
4. `CORE_UPDATES.md` - the exact pointer text for AGENTS.md, TOOLS.md and MEMORY.md.
5. `QC.md` - the checks run on this skill.
6. `PREREQS.json` - the machine-readable list of prerequisites, names only and never values.

The engine lives in `ufa/`. Its frozen contracts, the which-skill data file and the
step list live in `ufa/core/contracts/`. The same folder is where the engine's tests
live (`tests/Fnn/`).

## Home and roles

Skill 86 needs no new department. The eleven existing departments cover it.

- **Home:** Marketing and Growth.
- **Primary role:** `marketing` / `funnel-strategist`.
- **Other roles, bound as non-primary so each department sees the skill when its part
  of the work arrives:** `paid-advertisement` / `facebook-instagram-ad-run-producer`,
  `marketing` / `conversion-copywriter`, `web-development` / `landing-page-specialist`,
  `graphics` / `ad-creative-specialist`, `crm` / `automation-workflow-specialist`,
  `marketing` / `marketing-analytics-specialist`, `web-development` /
  `conversion-rate-optimization-cro-specialist`, `funnels` /
  `funnel-qa-conversion-verification-specialist`.
- **Map entry:** `23-ai-workforce-blueprint/skill-department-map.json`, skill `86`,
  slug `ultimate-funnel-ai`. Its `execution_sops` names one cluster: `funnel-optimization`.
- Respect declined departments. When a role the work needs is unavailable or its
  department was declined, return a named dependency gap. Never invent a department
  or a role.

## Routing precedence

1. Resolve an existing campaign before creating a new one. Check for a matching run by
   client, offer, destination and request ID; resume a matching run.
2. The seasonal sale exception survives: a seasonal launch sale (Black Friday or
   another seasonal sale) stays with Skill 83 `black-friday-launcher`. It is never a
   P0 to P5 full-funnel request and never starts here.
3. A full funnel, or a page plus automation, uses the CEO's SOP-07 path. Link the
   Skill 86 work to that path when ads, measurement or ongoing improvement are asked
   for. A campaign on a verified existing page may attach without rebuilding the whole
   funnel.
4. A request for ads alone stays with Skill 48.
5. A focused single page stays with Skill 71.
6. Multi-step production stays with Skill 49.
7. Installation stays with Skill 6.
8. Workflow-only work stays with Skill 44.
9. The dedicated direct-response stack stays with Skill 56 when the owner picks that style.
10. A simple page-only request cannot start advertising. It goes to Skill 71 (one
    focused page) or Skill 49 (a multi-step funnel), and no ad is proposed, drafted or
    launched for it.
11. Arbitrary mentions of "ad" or "page" never take a specialist's request. The
    which-skill table in `INSTRUCTIONS.md`, printed from the frozen data file
    `ufa/core/contracts/which-skill.json`, is the one place a job's skill is looked
    up. A job with no row is refused and reported, never guessed.
12. Combined ad-to-result requests route under Marketing. Specialist routing for
    Skills 6, 44, 48, 49, 71 and 83 is preserved.

## Two ways to work

The campaign record carries the working mode: `do_it_for_me` (the default) or
`drive_it_myself`. Both read and write the same campaign record, page revisions and
approvals, so the owner can switch either way at any moment and lose nothing.

- Say `let me drive`, `manual mode` or `drive it myself` and Skill 86 routes the
  request to F09's mode command (`campaign.set_mode`) with `working_mode` set to
  `drive_it_myself`, for the campaign in hand.
- Say `you do it` or `do it for me` and it routes to the same mode command with
  `working_mode` set to `do_it_for_me`.
- These phrases act on the campaign in hand and never start a new campaign.
- When the app is not turned on for this client, say exactly: "The app is not turned on for you yet. I can do it here." Then carry on in chat one step at a time.

## Long-run rule

A whole campaign never runs in one agent turn. One board card per stage, and every
step is a script that writes a receipt and can be run again, because one agent turn
times out. The screen details, the six stage states and the fixed work-order text are
in `INSTRUCTIONS.md`.

## Nothing live on its own

Skill 86 asks for the owner's yes before anything is published, spent, sent or
switched on a live route, and asks again at the moment of action. It never calls a
hosting service outside Convert & Flow: every page a visitor sees lives inside the
client's own Convert & Flow account. No key, setting or account of the cloud app's
web host or database is placed on any box. No file of this skill writes outside the
skill folder and the run's workspace folder.

## Files in this folder

| File | What it is |
| --- | --- |
| `SKILL.md` | This overview, home and roles, precedence and the long-run rule. |
| `INSTALL.md` | Install on a Mac or a server box; skills folders and storage boundary. |
| `INSTRUCTIONS.md` | Day-to-day routing, mode phrases, which-skill table, six stage states, work-order text. |
| `EXAMPLES.md` | Worked examples with expected answers. |
| `CORE_UPDATES.md` | Exact pointer text for the core files. |
| `QC.md` | The checks this skill must pass. |
| `PREREQS.json` | Prerequisite names only, never values. |
| `skill-version.txt` | Version, equal to the `version:` line above. |
| `CHANGELOG.md` | Release notes for this skill folder. |
| `ultimate-funnel-ai.skill` | Packaged copy of the skill documents and engine. |
| `ufa/` | The engine package. Start at `ufa/core/contracts/INDEX.md`. |
| `tests/` | Engine tests, one folder per feature. |
