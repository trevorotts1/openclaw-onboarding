# UFA-04: FORMS, FIELDS, TAGS AND WORKFLOWS

**Cluster:** `universal-sops/funnel-optimization/`
**Owner:** `crm/automation-workflow-specialist`
**Skill:** 86, using Skill 44 for fields, tags and workflows, Skill 6 for native forms and Skill 50 for the follow-up words
**Required record:** `routing/form-dependency-plan.json`, `automation_wiring`, `automation_review` and `automation/<page>/receipt.json`

## Before you start

- 01-C: the page plan names what the form asks and the approved tags.
- 03-C, before the follow-up is drafted: the page is installed and read back.
- 06-B: when an alert sent a workflow back, start at step 5 with the fault it names.

## Steps

1. Ask the owner for a yes to write to the account, then settle the fields and tags with `form.prerequisites`. It reuses a field that already matches, makes only what is missing, and reads each one back. It never makes a tag. A missing tag goes back to the owner.

   Run every command in this procedure from the skill folder `86-ultimate-funnel-ai/`, as `INSTALL.md` places it:

   ```bash
   python3 -m ufa.campaign.commands.run --client <id> --run <id> --action form.prerequisites --inputs-file form-prerequisites.json --approval <id>
   ```

   Inputs: `page_key`, `fields`, `tags`.

   The command prints the Result as one JSON line and exits `0` done or waiting, `3` refused, `4`
   failed. Every later step names its own action and inputs; run it with the same line and that
   step's `--action` and `--inputs-file`, and add `--approval <id>` where a yes is named.
2. Read the plan file. Every field on the form must have an id in it. The visit reference is hidden on the form.
3. Build each page version its own copy of the form with `form.build`, so a sign-up shows which version it came from.

   Inputs for `form.build`: `page_key`, `version`, `plan_file`.
4. Send one test sign-up in the approved test location. Confirm that the fields, the tag and the version mark arrived.
5. Write the follow-up with `follow_up.write`. The words come from Skill 50. The owner approves them.

   Inputs for `follow_up.write`: `offer_revision`, `emails`, `audience`.
6. Build the workflow with `follow_up.draft`, on the owner's yes. It is refused until the follow-up words are approved and the installed page is verified. It is built switched off, and its export is read back.

   Inputs for `follow_up.draft`: `page_key`, `form_id`, `start_tag`, `emails`, `re_entry`. Add `--approval <id>` for each yes it needs: `automation_write` and `plan_build`.
7. Have the workflow reviewed by someone who did not build it, on another model (hand-off 04-B). The review uses `universal-sops/funnel-automation-build-quality-rubric.md`.
8. Ask the owner for a yes, then turn it on with `follow_up.turn_on`. It counts as on only when a fresh export shows the trigger active.

   Inputs for `follow_up.turn_on`: `workflow_id`. Add `--approval <id>` for each yes it needs: `publish` and `automation_write`.
9. If a change made it worse, put the earlier workflow back from its snapshot with `follow_up.restore`, on the owner's yes.

   Inputs for `follow_up.restore`: `workflow_id`, `snapshot_file`. Add `--approval <id>` for the owner's `automation_write` yes.

## Required record

| Record | It must show |
|---|---|
| `routing/form-dependency-plan.json` | Each field and tag, reused or made, with its id read back |
| `automation_wiring` | The form, the start tag, the workflow and that it was built switched off |
| `automation_review` | The reviewer, the reviewer's model and the result |
| `automation/<page>/receipt.json` | The export after turn-on, with the trigger active |

## Hand-offs

| No. | What | To | Evidence | Stop |
|---|---|---|---|---|
| 04-A | A form copy for each page version | UFA-03, `web-development/landing-page-specialist` | The plan file and the form id for that version | A field has no id |
| 04-B | A drafted workflow, to be reviewed | UFA-06, `funnels/funnel-qa-conversion-verification-specialist` | `automation_wiring`, then `automation_review` | The reviewer built it, or used the builder's model |
| 04-C | The proven test sign-up, to be counted | UFA-05, `marketing/marketing-analytics-specialist` | The test sign-up with its fields, tag and version mark | Any of the three did not arrive |
| 04-D | The write, the words and the turn-on decisions | The owner | The approval for this write, these words and this workflow | No yes, or the workflow changed after the yes |

## Links

- Skill 44: `44-convert-and-flow-operator/INSTRUCTIONS.md`
- Form craft: `universal-sops/form-craft/`
- Email craft: `universal-sops/email-craft/`

## Stopping rule

Stop when a needed tag does not exist, when a field cannot be read back, when the review has not
passed, or when the export does not show what was asked for. A contact's details never go into a
page address, a tracking event or a report.

## One failing example

The workflow is built and looks right. The specialist who built it also reviews it, scores it
high and turns it on.

**Expected result: stop.** Nobody reviews their own build. Hand it to the reviewer named in 04-B,
keep the workflow switched off, and turn it on only after that review and the owner's yes.
