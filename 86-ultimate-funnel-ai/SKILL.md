---
name: ultimate-funnel-ai
description: "Plan, connect, measure and improve a client's ad-to-outcome campaign as one campaign record: confirm the offer and audiences, match every ad promise to its page, give each audience page two versions, count what visitors saw and did once, keep undo points, run Convert & Flow's own split tests, send named alerts, reconcile the numbers daily, write the weekly report and give one plain next recommendation. Use when the owner asks for ads matched to pages, wants to know which ads brought people who showed up or booked, or wants an ad-to-result campaign improved step by step. A request for ads alone stays with Skill 48, a focused page with Skill 71, a multi-step funnel with Skill 49, and a seasonal sale launch with Skill 83."
version: 1.0.25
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

## How to ask the engine

Every action is asked for with one command, run from the skill folder `86-ultimate-funnel-ai/` (where
`INSTALL.md` places it: `~/.openclaw/skills/86-ultimate-funnel-ai/` on a Mac and
`/data/.openclaw/skills/86-ultimate-funnel-ai/` on a server box):

```bash
python3 -m ufa.campaign.commands.run --client <id> --run <id> --action <name> --inputs-file <json> [--target-file <json>] [--approval <id>]
```

- `--client <id>` is the client id, `--run <id>` is the campaign run id, and `--action <name>` is the
  action's name from `ufa/core/contracts/actions.json` or one of the commands the composition adds
  (`ufa/campaign/composition/own_actions.py`).
- `--inputs-file <json>` names a JSON file holding one object: the action's own inputs, keyed by the
  input names its action gives in `ufa/core/contracts/actions.json`. It holds `{}` when the action
  takes no inputs.
- `--target-file <json>` is optional and holds the target object `{"kind": "<kind>", "id": "<id>"}`
  when the target is not the campaign. Left out, the target is worked out from the action and the
  inputs (`ufa.campaign.commands.dispatcher.target_of`).
- `--approval <id>` is optional; name the owner's approval id when the action needs the owner's yes.
- The script prints the Result as one JSON line: its `state` (`done`, `waiting_on_owner`, `refused`,
  `failed`), `message` (one plain line to tell the owner), `details`, `recovery_action`,
  `next_actions`, `failure_code` and `evidence`. Read the `state` and `message` first.
- Exit codes: `0` done or waiting, `3` refused, `4` failed.
- The script goes to the same dispatcher chat and Command Center use, with no model call and no
  network of its own.

### What only the owner may decide

The engine speaks for the agent, so five actions are decided by the owner alone: `offer.answer`,
`audiences.decide`, `ads.choose`, `recipe.keep` and `test.give_numbers`. Send the action first with no approval. Nothing is saved: the
Result is `waiting_on_owner`, and its `details` hold the `approval_id` and, in `plan`, the exact words.
`offer.answer` takes one `name` and `value`, or `answers`: a list of them, for one yes to all.

1. Show the owner the words in `plan`, all of them and unchanged, also when they are long (up to 2,500
   characters), and the code: the first 6 characters of the `approval_id`.
2. The owner says yes in Telegram or the OpenClaw chat ("yes" and the code), or on the approval in
   Command Center. For a yes in chat, hand over the owner's real message:
   `python3 ../shared-utils/owner_approval/owner_approval.py chat-decision --request-id <approval_id> --decision approve --channel telegram|webchat --source-message-ref <channel>:<chat>:<message>`.
   A yes on another channel does not open these five; ask for it in Command Center.
3. Send the same action with the same inputs again, with `--approval <approval_id>`.

Never write the yes yourself. A yes is for those words, that campaign and that version, and it is used
once: when the words, the offer or the proposed audiences changed, send the action with no approval and
ask again. One decision at a time, because each saved answer makes a new version of the offer.
If an answer is refused, tell the owner plainly what was not saved and why, and never say it was saved.
A pending yes is not a refusal: show its exact words and ask for the yes.
`ads.choose` also needs the owner's own `PICK:` reply, kept first with Skill 48's `scripts/ad_selection.py`.

Four other forms of the same command:

```bash
python3 -m ufa.campaign.commands.run connect --client <id> --location <id> --domain <host>
python3 -m ufa.campaign.commands.run prove --client <id>
python3 -m ufa.campaign.commands.run count --client <id> --run <id> --kind sign_up|payment|booking|attendance --file <json>
python3 -m ufa.campaign.commands.run move --client <id> [--campaigns-only]
```

- `connect` stores the client's one Convert & Flow account as its binding. It is the first command
  for a new client. An ad draft also needs the client's own PLAi workspace and ad account: add
  `--ad-workspace-id`, `--ad-account-id` and `--channel` (and `--page-id`, `--dataset-id` where the
  channel has them), now or by running `connect` again.
- `prove` runs the capability proof over Skill 6 and stores what each operation allows. It is the
  second command for a new client, before `campaign.start`.
- `count` hands one real sign-up, payment, booking or attendance to the engine's counts; the JSON
  file holds the record, and the same record handed in twice is counted once. A booking of an event
  the engine does not know yet also carries `event` (`title`, `starts_at`, `zone`, `owner_id`), and an
  attendance names its booking with `booking_record_id`.
- When Skill 6 cannot read a split test's numbers, `test.give_numbers` takes the two lines of Convert
  & Flow's Stats tab from the owner.
- `move` moves the company's campaigns from this box into the app, once, before the company is switched
  on there. It copies and never deletes, and is safe to run again; afterwards this box writes none of them.

Three steps put an agent's own work on record, and the next step waits for them:

- `full_funnel.start` is the CEO's alone: send it with `--agent ceo`.
- `full_funnel.mark` says how one stage P0 to P5 ended (`stage`, `status`, and the `result_ref` file in
  the run folder). The work order names the status the next stage waits for.
- `follow_up.review` keeps the independent review of a drafted follow-up (`page_key`, `review`): a
  different model from the builder's, and Skill 44's quality report. `follow_up.turn_on` needs it.

`follow_up.write` takes over the emails Skill 50 has written: have Skill 50 work in the run folder's
`email` folder (`email/working/copy/brief.json` and `emails.json`, `email/working/routing/email-match.json`),
then send it. Its `emails` go into `follow_up.draft` as they are. To put an earlier follow-up back, send
`follow_up.restore` with the `export_file` that `follow_up.draft` gave.

When the owner ended a split by hand, send `finish.promote` again with `operator_confirmed`. If the page did
not show the winner yet, wait until it does, ask for a fresh yes and send the same request again. The
result names the client's `next_idea`: build it with `page.build_version_b`, put it in the destination and
send `test.register` under a new test id. The owner may leave out an idea that needs a paid picture (B2)
or real proof (B8); the idea after it is accepted too.

What each idea B0 to B8 changes stands in `ufa/core/contracts/schemas/common.json`, under `idea`. The plan of a yes to
version B says "Version B changes only" and those exact words. For B0, B3 and B4 it goes on with a colon and the owner's own
new words in double quotes, which `words` then carries, or says "The writer chooses the words." A build of anything else
than the yes named is refused.

A `page.restore` that did not verify locks the page. Read the live page, settle it, then send
`page.unlock` (`page_key`).

`page.picture` (`destination_id`) opens the pages a destination names and nobody made here, as a visitor, and keeps
their 390 and 1440 pictures. It changes and sends nothing. A page that sends its visitors to another site gets no picture,
and that site is never opened.

## Long-run rule

A whole campaign never runs in one agent turn. One board card per stage, and every
step is a script that writes a receipt and can be run again, because one agent turn
times out. The screen details, the six stage states and the fixed work-order text are
in `INSTRUCTIONS.md`.

## What stays switched off

The engine is wired: one dispatcher carries every action of `ufa/core/contracts/actions.json` and
the composition's own commands. Four things still stop at the edge, and the engine says so in the
Result:

- **PLAi export only.** With no proven PLAi connection on this machine, a draft comes back as a
  review-only export and `ads.launch` stays switched off.
- **No page reader.** The host interface has no page read yet, so Finish and Recovery get no page
  reading handed in (`Engine(page_read=...)` is left out).
- **No report channel.** With no approved sending channel, `report.send` reports that nothing was
  sent.
- **No live publish yet.** The engine does not press Publish ("owner proof run required"). With the
  yes given and both gates passed, `page.publish` gives the owner the exact clicks. Give the owner
  those lines word for word. Once the owner has clicked, send `page.publish` again with the same
  yes: the engine reads the live address itself and records the page as published only if it finds
  this version there. A domain can show a bot check to every program, and the engine never goes round
  one. Then `page.publish`, `page.restore` and `finish.promote` give, as the plan in their details, a sentence
  that only the owner can confirm: that the page is there. Ask for it with `approval.ask` as the answer says.
  The page is then kept as seen by the owner (`seen_by_owner_at`), never as read by the engine, and the
  engine cannot watch it: tell the owner so.

## Nothing live on its own

Skill 86 asks for the owner's yes before anything is published, spent, sent or
switched on a live route, and asks again at the moment of action. A page in Convert &
Flow is public as soon as its funnel has a domain, without any press of Publish. So
`page.install` puts a page into a new funnel, which has none, and refuses a funnel
that has one before any write. It refuses the same way once a publish yes is given in
that funnel, because the owner then holds the click that chooses its domain. The way on is a new funnel, or the owner's yes to the
sentence the refusal gives as its plan (`approval.ask`, kind `automation_write`,
action `page.install`, that page and revision). Choosing the domain is part of the
publish step; it opens every page of that funnel, so each one needs its own yes, and
the plan the owner reads says so. Whoever has the preview link can open the page
before that. It never calls a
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
