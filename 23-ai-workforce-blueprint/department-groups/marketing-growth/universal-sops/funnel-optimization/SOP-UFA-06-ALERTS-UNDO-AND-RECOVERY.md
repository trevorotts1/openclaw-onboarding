# SOP-UFA-06: ALERTS, UNDO AND RECOVERY

**Cluster:** Funnel Optimization (`universal-sops/funnel-optimization/`)
**Owner:** funnels/funnel-qa-conversion-verification-specialist
**Owner's role file:** `23-ai-workforce-blueprint/templates/role-library/funnels/funnel-qa-conversion-verification-specialist.md`
**Covers:** what raises an alert, who is told, how a page or workflow is put back, and how that is proven
**Runs when:** an alert opens, a check fails or the client says something is wrong

---

## Before you start

- Every live page has a last good revision from 03-e and every workflow has an export file from
  04-c. If one is missing, that is the first thing to report: there is nothing to go back to.
- The limits that raise an alert are in `86-ultimate-funnel-ai/ufa/releases/restore/alerts.json`.
  They are the same for every client. Do not change them to make an alert go away.

## Steps

1. **Read the alert.** It names the client, the page or workflow, what was seen and since when.
   The kinds are: many page errors, tracking stopped, slow page, disconnected account and a stage
   nobody picked up.
2. **Look once yourself.** Open the same page or record and confirm what the alert says. Write
   down the time and what you saw.
3. **Acknowledge it.** The alert goes from open to acknowledged with your name. While it is not
   recovered, no test on that page names a winner.
4. **Tell the client once.** One message through the client's own agent, in three short parts:
   what broke, what was really stopped, and who is fixing it. Say "stopped" only for what is
   confirmed to have stopped.
5. **Choose the smallest way back.**
   - Wrong words on a stored page: `page.undo` goes back one stored revision.
   - A broken draft: `page.put_back` puts the earlier code back into the draft, block by block.
   - A broken live page: `page.restore` puts the last good release back live. It needs a
     `publish` yes.
   - A broken follow-up: `follow_up.restore` puts the saved export back. It needs an
     `automation_write` yes.
6. **Prove it from outside.** After a restore, read the live page back: its code, its form and its
   scripts must match the release it was put back to. Send one test sign-up. A command that
   returned without an error proves nothing.
7. **Settle what is unknown.** If a send, a publish or a payment may or may not have happened, find
   out before anything is repeated.
8. **Close it.** The alert goes to recovered with one line, "Fixed: <what>". Hand the cause to the
   one role that owns it, so that it does not come back.

## Required record

The alert with its three times (opened, acknowledged, recovered) and its closing line. For a
restore: the release it went back to, the `publish` yes, and the read-back with its time. For
anything unknown: what was checked and what was found.

## Handoffs

| Id | To (one owner) | Evidence handed over | Stop when |
| --- | --- | --- | --- |
| 06-a | web-development/landing-page-specialist | The page, the failing revision, the restored revision and what differed | The page has not been restored and read back |
| 06-b | crm/automation-workflow-specialist | The workflow, the failing step, and each contact whose message is unknown | It is not yet known what was sent |
| 06-c | marketing/marketing-analytics-specialist | The recovered alert with its start and end time, so the counts of those hours are marked | The end time is not proven |

## Stopping rule

Stop after one failed restore. The page is then locked against further switches, the evidence is
kept, and a person is told: a second blind try can hide what went wrong. Stop when the way back
would touch another client, a page that is not part of the alert, or a record the client made by
hand. "Restored" is said only after the read-back matches.

## Failing example

A page shows an error. The specialist runs the restore, sees no error message and closes the
alert with "Fixed: page". The form on the page still belongs to the broken version, and
sign-ups go nowhere until Monday.

This fails. The command was believed and the live page was not read back. What should have
happened: after the restore the live code, the form and the scripts are compared with the last
good release, the wrong form shows up at once, the alert stays open, and one test sign-up is
sent before anyone says "Fixed".

## Where the detail lives

`86-ultimate-funnel-ai/ufa/releases/` (history and restore) and
`86-ultimate-funnel-ai/ufa/measurement/reconcile/` (what the daily check compares).
