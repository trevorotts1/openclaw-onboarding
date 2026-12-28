# INSTRUCTIONS - Ultimate Funnel AI (Skill 86)

This is the day-to-day operating file for Skill 86. Read `SKILL.md` first. This file
covers routing a request, the two ways to work, the which-skill table, the six stage
states and the fixed work-order text.

## 1. Route a request

1. **Resolve an existing campaign before creating a new one.** Check for a matching
   run by client, offer, destination and request ID and resume it. Never start a
   second campaign while a matching one exists.
2. **Seasonal sale exception survives.** A seasonal launch sale (Black Friday or
   another seasonal sale) stays with Skill 83 `black-friday-launcher`. It is never a
   P0 to P5 full-funnel request and never starts here.
3. **Full funnel, or page plus automation.** That request uses the CEO's SOP-07 path.
   Link the Skill 86 work to that path when ads, measurement or ongoing improvement
   are asked for. A campaign on a verified existing page may attach without rebuilding
   the whole funnel.
4. **Specialist requests keep their owner.** A request for ads alone stays with Skill
   48. A focused single page stays with Skill 71. Multi-step production stays with
   Skill 49. Installation stays with Skill 6. Workflow-only work stays with Skill 44.
   The dedicated direct-response stack stays with Skill 56 when the owner picks that
   style.
5. **A simple page-only request cannot start advertising.** It goes to Skill 71 for
   one focused page or Skill 49 for a multi-step funnel, and no ad is proposed,
   drafted or launched for it. A page-only request never creates an ads stage.
6. **Arbitrary mentions of "ad" or "page" never take a specialist's request.** Route
   by the intent of the whole request, never by a single word in it. Combined
   ad-to-result requests route under Marketing.
7. **Respect declined departments.** When a department the work needs was declined or
   its role is unavailable, return a named dependency gap. Never invent a department
   or a role.
8. **Look up every job in the which-skill table below.** A job with no row is refused
   and reported, never guessed.

## 2. Two ways to work

The campaign record carries the working mode: `do_it_for_me` (the default) or
`drive_it_myself`. Both ways read and write the same campaign record, page revisions
and approvals, so the owner can switch either way at any moment and lose nothing.

| The owner says | Mode command | Working mode |
| --- | --- | --- |
| "let me drive" | F09's `campaign.set_mode` for the campaign in hand | `drive_it_myself` |
| "manual mode" | F09's `campaign.set_mode` for the campaign in hand | `drive_it_myself` |
| "drive it myself" | F09's `campaign.set_mode` for the campaign in hand | `drive_it_myself` |
| "you do it" | F09's `campaign.set_mode` for the campaign in hand | `do_it_for_me` |
| "do it for me" | F09's `campaign.set_mode` for the campaign in hand | `do_it_for_me` |

These phrases are routed to the mode command for the campaign in hand and never
start a new campaign. A change of mode stores the new working mode on the Campaign
and emits one `mode` event. In `drive_it_myself` the engine does the one step the
owner asked for, stops, and says what can be done next. Switching either way cancels
only agent steps that have not started; schedules, alerts and reports carry on in
both modes.

When the app is not turned on for this client, say exactly:

> The app is not turned on for you yet. I can do it here.

Then carry on in chat one step at a time. With no Command Center, or when Command
Center cannot be reached, say "Say go and I will do the next step." and wait.

## 3. Which skill does which job

The table below is printed from F01's frozen data file
`ufa/core/contracts/which-skill.json` and must equal it row for row. The engine
decides which skill a job needs from that one file. The guard script compares this
table with the data file and fails when the two differ.

<!-- WHICH-SKILL-TABLE:BEGIN -->
| Job | What | Skill | Folder | Entry point | Features |
| --- | --- | --- | --- | --- | --- |
| pages_and_forms | Put anything a visitor sees into Convert & Flow: funnels, pages, page code, page title and description, forms, surveys, quizzes, the split test, tracking code on a page, publishing | 6 | 06-ghl-install-pages | tools/playwright_recipes/host.py:run_recipe | F25, F27, F42, F43, F63 |
| records | Fields, tags, workflows, contacts, form submissions and every other read or write of records | 44 | 44-convert-and-flow-operator | tools/engine/caf | F02, F24, F26, F36, F37 |
| funnel_and_page_lists | A read that caf does not have: lists of funnels and pages, redirects, page counts | 29 | 29-ghl-convert-and-flow | references/modules.md | F02 |
| access_doors | Access: which door to try first. A prerequisite that is reported on, never called to do work | 36 | 36-ghl-mcp-setup | GHL-LOOKUP-SOP.md | F02 |
| access_connection | Access: the API key and connection each door needs. A prerequisite that is reported on, never called to do work | 5 | 05-ghl-setup | INSTALL.md | F02 |
| landing_page | One landing page, opt-in or sales: words, pictures and HTML, with design system 2, the look and Version B | 71 | 71-blackceo-signature-page | scripts/shared_page_service.py:main | F22, F61, F62, D01 to D16 |
| funnel_of_steps | A funnel of several steps: main page, checkout, upsell, downsell, thank-you. It brings in its own step skills | 49 | 49-signature-funnel | signature-funnel-entry.sh | F23 |
| direct_response_stack | A direct-response sales-page stack, when the owner picks that style | 56 | 56-sales-page-assets | sales-page-assets-entry.sh | F23 |
| seasonal_sale | A seasonal launch sale. The request stays with that skill | 83 | 83-black-friday-launcher | launcher_core/cli.py:main | F07 |
| offer_facts | The offer's facts, read before anything is asked | 55 | 55-product-bio | product-bio-entry.sh | F06 |
| social_ads | Facebook and Instagram ads: the batch of ten, the texts, the brief | 48 | 48-facebook-ad-generator | scripts/ad_director.py:main | F11 to F16 |
| picture_direction | Ad pictures: how the picture should look | 45 | 45-design-intelligence-library | INSTRUCTIONS.md | F13 |
| picture_model | Ad pictures: which picture model fits | 66 | 66-kie-image | scripts/select_image_model.py:main | F13 |
| picture_job | Ad pictures: the one paid job, and fetching what it made | 74 | 74-kie-live-adapter | scripts/kie_live_adapter.py:main | F13 |
| follow_up_emails | Follow-up emails: the words, handed on as a draft | 50 | 50-email-engine | email-engine-entry.sh | F26 |
| conversations | Conversation journeys | 38 | 38-conversational-ai-system | tools/playbook_engine.py:main | F28 |
| whole_funnel | A whole funnel as one order of work | 23 | 23-ai-workforce-blueprint | master-orchestrator-dept/SOP-07-Full-Funnel-Build-Orchestration.md | F08 |
<!-- END WHICH-SKILL-TABLE -->

## 4. Long runs

A whole campaign never runs in one agent turn. One board card per stage, and every
step is a script that writes a receipt and can be run again, because one agent turn
times out. A pasted `Task ID:` line from another card is never carried into a fresh
card.

## 5. The six stage states

Every step event that makes a card carries one of these six stage states. Command
Center moves the card to its lane and decides nothing else.

| Stage state | Plain words |
| --- | --- |
| `working` | In progress. The card shows the plain line of the last step and which door moved it. |
| `checking` | Being checked. A page's look is a checking state. |
| `waiting_on_owner` | We need something from you. The card shows the question and an Answer button that opens the approval, and it stores the approval id. |
| `failed` | Blocked, our side. The card shows what failed in plain words. A look still failing on the third round reads blocked. |
| `done` | Done. The result link is registered first. |
| `cancelled` | Off the board. The card is kept in history with the note "Cancelled by <name>". |

## 6. Fixed work-order text (K06)

A work order goes to the head agent of the department it names. It names its
department, carries the whole instruction, carries no requester address, and is
tucked under its stage card. It is posted once per stage, never once per step, and
its body is built only from stored fields with no clock time in it. It is always
written fresh and never carries the `Task ID:` line of another card. It is never
addressed to the main agent as the worker. When Command Center cannot be reached or
the board switch is off, the job stays in the store and the engine says in chat "Say
go and I will do the next step."

The fixed work-order text is:

<!-- WORK-ORDER-TEXT:BEGIN -->
Work order for the next stage of this campaign.

Department: <the department that does the work>
Campaign: <the campaign run id>
Stage: <the stage name>
Exact command: python3 -m ufa.campaign.commands.run --client <id> --run <id> --action <name> --inputs-file <json>
Inputs: <the action's inputs as one JSON object>
What finished means: <what must be true when this stage's work is finished>
Register the result file as this card's deliverable.
This work order is tucked under its stage card and covers this stage once, never once per step.
<!-- END WORK-ORDER-TEXT -->

## 7. Messages from the app, and the cloud door

Every message the app hands over begins with one fixed first line, the header line; it is hidden from the
owner and never part of their words: `origin=<origin tag> | campaign=<run id or no campaign yet> | mode=<working mode> | Use Skill 86 for this campaign.`
Read that line before anything else. The `origin` value is the tag (`studio:<chat id>`); pass the origin
unchanged on every command you run for that turn, as `{"door": "app", "ref": "<origin tag>"}`: add
`--origin <origin tag>` to the end of the command in section 8, on every command of an app message and on no
other. The `campaign` value
names the campaign in hand; when it says `no campaign yet`, start the campaign with phase one's own commands
first, then do what the owner asked. The `mode` value is the stored way of working. A section is written
only when the owner asks for one.

When Command Center reports that this company's app is on, hand every campaign command to the cloud door and
say the app's answer. Do not run the same campaign job here beside it; the app's keeper is the one clock for
that company, and the box's engine is read-only for its campaigns.

If an answer is refused, tell the owner plainly what was not saved and why, and never say it was saved.
A pending yes is not a refusal: show its exact words and ask for the yes.

## 8. How to ask the engine

Every action named in this file is asked for with one command, run from the skill folder
`86-ultimate-funnel-ai/` as `INSTALL.md` places it:

```bash
python3 -m ufa.campaign.commands.run --client <id> --run <id> --action <name> --inputs-file <json> [--target-file <json>] [--approval <id>]
```

`--inputs-file <json>` names a JSON file holding the action's inputs; `--target-file <json>` names
the target when it is not the campaign; `--approval <id>` names the owner's yes when the action
needs one. The command prints the Result as one JSON line: its `state`, `message` (the plain line
to tell the owner), `details`, `recovery_action` and `next_actions`. Exit codes: `0` done or
waiting, `3` refused, `4` failed.

`offer.answer`, `audiences.decide`, `ads.choose`, `recipe.keep` and `test.give_numbers` are decided by the owner alone. Sent with no
approval, each answers `waiting_on_owner` with an `approval_id` and the exact words, `plan`, in its details,
and saves nothing. Show the owner those words. After the owner's yes, in Telegram, the OpenClaw chat or
Command Center, send the same inputs again with `--approval <approval_id>`. `SKILL.md`, "What only the
owner may decide", has the steps.

For a new client the first two commands are `connect` and then `prove`, before `campaign.start`:

```bash
python3 -m ufa.campaign.commands.run connect --client <id> --location <id> --domain <host>
python3 -m ufa.campaign.commands.run prove --client <id>
python3 -m ufa.campaign.commands.run count --client <id> --run <id> --kind sign_up|payment|booking|attendance --file <json>
python3 -m ufa.campaign.commands.run move --client <id> [--campaigns-only]
```

`move` moves the company's campaigns from this box into the app, once, before the company is switched on
there. It asks Command Center first, copies and never deletes, and is safe to run again after a cut. From
then on this box reads those campaigns and never writes one, and starts no new one. Only campaign records
move: when the box also holds pages or quizzes it says so and stops until `--campaigns-only` is added.

`count` hands one real sign-up, payment, booking or attendance to the engine's counts; the same
record handed in twice is counted once. A booking of an event the engine does not know yet also carries
`event` (`title`, `starts_at`, `zone`, `owner_id`); an attendance names its booking with `booking_record_id`.
