# UFA-06: ALERTS, UNDO AND RECOVERY

**Cluster:** `universal-sops/funnel-optimization/`
**Owner:** `funnels/funnel-qa-conversion-verification-specialist`
**Skill:** 86, using Skill 6 to put a page back and Skill 44 to put a workflow back
**Required record:** `alert`, `release` and the read-back of every restore

## Before you start

- 03-E: the live page and the version it can go back to.
- 04-B: a drafted workflow waits for your review. Review it with `universal-sops/funnel-automation-build-quality-rubric.md`, and record who reviewed it and on which model.
- 05-B: tracking stopped, or a day is not trusted.

## What raises an alert

The live pages are checked every 15 minutes. The starting values are in
`86-ultimate-funnel-ai/ufa/releases/restore/alerts.json`.

| Alert | It opens when |
|---|---|
| The page is failing | 3 of the last 5 checks fail |
| Tracking has stopped | Nothing has arrived for 60 minutes |
| The page is slow | It takes over 4 seconds, 3 checks in a row |
| An account or connection dropped | 2 checks in a row |
| A stage is stuck | Nobody picked it up for 30 minutes |

One fault gives one alert. It is open, then acknowledged, then recovered. It is not sent again
while it is open, and no test on that page is decided until it has recovered.

## Steps

1. Acknowledge the alert, so everyone sees who has it.
2. Find what changed last: the page, the form, the workflow, the tracking or the account. Compare it with the last good `release`.
3. Use the smallest undo that fixes it:

| Rung | Use it when | Action |
|---|---|---|
| 1 | A stored page has a wrong change and is not live | `page.undo` |
| 2 | The draft in Convert & Flow is wrong | `page.put_back` |
| 3 | The live page is wrong | `page.restore`, on the owner's yes, naming the release to go back to |
| 4 | The follow-up is wrong | `follow_up.restore`, on the owner's yes, from its snapshot |
| 5 | You cannot tell what is wrong, and work is still going out | `campaign.stop` |

   The first rung is run from the skill folder `86-ultimate-funnel-ai/`, as `INSTALL.md` places it:

   ```bash
   python3 -m ufa.campaign.commands.run --client <id> --run <id> --action page.undo --inputs-file page-undo.json
   ```

   Inputs: `page_key`, `version`, `revision`, `undo_point`.

   The target is the page `{"kind": "page", "id": "<run id>:<page_key>:<version>"}`. The command
   prints the Result as one JSON line and exits `0` done or waiting, `3` refused, `4` failed. The
   other rungs use the same line with their own action, inputs and yes:

   - `page.put_back` — Inputs for `page.put_back`: `page_key`, `version`, `revision`, `page_id`.
   - `page.restore` — Inputs for `page.restore`: `page_key`, `version`, `revision`, `release_id`. Add `--approval <id>` for the owner's publish yes.
   - `follow_up.restore` — Inputs for `follow_up.restore`: `workflow_id`, `snapshot_file`. Add `--approval <id>` for the owner's `automation_write` yes.
   - `campaign.stop` — Inputs for `campaign.stop`: none.

4. After a live restore, read back the page's code, its form and its tracking. All three must match the named release.
5. If the restore fails, the engine locks every switch on that page and tells the owner once. Leave the lock on. Call the owner of the part that failed.
6. After `campaign.stop`, go through its list of work sent without an answer. Read each one at its provider.
7. Watch until the checks pass and the alert reads recovered. Then tell the analyst (hand-off 06-C).

## Required record

| Record | It must show |
|---|---|
| `alert` | When it opened, who acknowledged it and when it recovered |
| `release` | The version that was live, and the version put back |
| The restore's evidence in the run folder | The code, form and tracking as read back |
| `rollback/funnel_rollback.json` | For a failed stage of a full funnel: what is undone and what still stands |

## Hand-offs

| No. | What | To | Evidence | Stop |
|---|---|---|---|---|
| 06-A | A page to be repaired and published again | UFA-03, `web-development/landing-page-specialist` | `alert` and the read-back that shows the fault | The page is still locked |
| 06-B | A workflow to be repaired, or that failed its review | UFA-04, `crm/automation-workflow-specialist` | `alert` or `automation_review` | The workflow is still switched on with a known fault |
| 06-C | The recovery, so decisions can start again | UFA-05, `marketing/marketing-analytics-specialist` | `alert` reading recovered | The fault came back within the same checks |
| 06-D | The restore decision, and any failed restore | The owner | The approval naming the release or snapshot, then the read-back | No yes: only rungs 1, 2 and 5 are open |

## Stopping rule

Never put a live page back without the owner's yes and the name of the release. Never try the same
restore twice in a row without reading the live page in between. Never clear a lock to get moving:
clear it only when the read-back matches.

## One failing example

A live page shows an error. The specialist restores it. The page opens again, so the alert is
marked recovered. Nobody reads the form, which still points at the broken version.

**Expected result: stop.** The page is only restored when the code, the form and the tracking all
match the named release. The form does not, so the restore failed: the lock stays on and hand-off
06-A goes to the landing-page specialist.
