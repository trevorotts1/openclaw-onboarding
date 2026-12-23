# SOP-UFA-04: FORMS, FIELDS, TAGS AND WORKFLOWS

**Cluster:** Funnel Optimization (`universal-sops/funnel-optimization/`)
**Owner:** crm/automation-workflow-specialist
**Owner's role file:** `23-ai-workforce-blueprint/templates/role-library/crm/automation-workflow-specialist.md`
**Covers:** the fields and tags a form needs, one form per page version, the follow-up and the workflows
**Runs after:** the page plan of `SOP-UFA-01-CAMPAIGN-SETUP.md`; works beside `SOP-UFA-03-PAGES-IN-CONVERT-AND-FLOW.md`

---

## Before you start

- Take the page key, the versions and the fields from handoff 03-c.
- Everything is written through Skill 44 and Skill 6, into the client's own location only. The
  location must be on the allowed list; if it is not, nothing is written.
- Two procedures already say how the work is done well: `universal-sops/form-craft/` for a form
  and `universal-sops/funnel-automation-build-quality-rubric.md` for a workflow. Use them.

## Steps

1. **List what the form needs.** Name each field, its type and why it is asked. A field nobody
   uses is left out.
2. **Settle fields and tags.** `form.prerequisites` needs an `automation_write` yes. It uses an
   existing field again when name and type fit, by its id, and creates only what is missing. It
   writes one value, reads it back, and saves the plan to `routing/form-dependency-plan.json`.
3. **Leave tags alone.** A tag comes into being the first time it is used. Do not create tags
   ahead of time, and do not reuse a tag that means something else.
4. **Build one form per version.** `form.build` makes a separate copy for each page version. A
   hidden field carries the version's own mark, so a sign-up always says which version it saw.
5. **Write the follow-up.** `follow_up.write` gets the messages from Skill 50. Every message
   keeps to the confirmed facts of the offer record.
6. **Draft the workflow.** `follow_up.draft` needs an `automation_write` yes and builds the
   workflow switched off. Save its export file; that file is the way back. The eight workflow
   specifications are in `86-ultimate-funnel-ai/workflows/`.
7. **Test it switched off.** Walk one test contact through every branch on paper or in the
   workflow's own test: the wait times, the exits, the person who already bought, the person who
   said stop.
8. **Turn it on by a yes.** `follow_up.turn_on` needs a `publish` yes for that workflow.
9. **Give each conversation one responder.** `conversation.assign` names who answers: a person or
   the client's agent, never both.
10. **Respect consent every time.** Consent that is unknown means do not send. A person who said
    stop is out of every workflow, including the ones that recover a missed step.

Installing the ready-made set of fields and workflows starts with `snapshot.plan`, which only
reads and lists what would be made. `snapshot.install` needs an `automation_write` yes.
`snapshot.retire` needs an `automation_write` yes and takes away only what this set made and nobody
changed since. Anything of the client's that clashes is left as it is and listed.

## Required record

`routing/form-dependency-plan.json` with each field's id and its read-back; the form id and
version mark of every page version; for each workflow its id, its export file, whether it is on or
off, and the yes that turned it on.

## Handoffs

| Id | To (one owner) | Evidence handed over | Stop when |
| --- | --- | --- | --- |
| 04-a | web-development/landing-page-specialist | The form id and version mark for each page version, with the field read-back | A field was not read back |
| 04-b | marketing/marketing-analytics-specialist | Which step of which workflow marks a sign-up, a booking, an attendance and a payment | One result is marked in two places |
| 04-c | funnels/funnel-qa-conversion-verification-specialist | Each workflow id with its export file and its on or off state | The export file is missing |

## Stopping rule

Stop at once on an answer of 401 or 403: the key or the permission is wrong, and trying again
does not fix it. Stop when a field exists under the same name with another type, when the plan's
read-back differs, or when a workflow of the client's own would have to change. Say which one, and
wait for the client.

## Failing example

The client already has a field called "Budget" that holds free text. The form needs a list of
three budget ranges. The specialist changes the type of the existing field so the form fits.

This fails. The field belongs to the client, and years of answers may depend on it. What should
have happened: the clash is reported, a new field with its own clear name is created after the
`automation_write` yes, and the client's "Budget" field stays untouched.

## Where the detail lives

`44-convert-and-flow-operator/SKILL.md` (records and workflows), `06-ghl-install-pages/SKILL.md`
(forms on the page), `50-email-engine/SKILL.md` (the messages),
`38-conversational-ai-system/SKILL.md` (conversations) and
`86-ultimate-funnel-ai/ufa/installation/snapshot/inventory.md` (the ready-made set).
