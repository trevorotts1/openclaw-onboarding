# SOP-UFA-05: TRACKING, COUNTING, TESTS AND THE WEEKLY REPORT

**Cluster:** Funnel Optimization (`universal-sops/funnel-optimization/`)
**Owner:** marketing/marketing-analytics-specialist
**Owner's role file:** `23-ai-workforce-blueprint/templates/role-library/marketing/marketing-analytics-specialist.md`
**Covers:** the tracking plan, the count of real results, tests between two versions and the weekly report
**Runs after:** `SOP-UFA-03-PAGES-IN-CONVERT-AND-FLOW.md` and `SOP-UFA-04-FORMS-TAGS-AND-WORKFLOWS.md`

---

## Before you start

- Take the quality event from 01-c, the ad references from 02-c, the live address from 03-d and
  the marking steps from 04-b.
- What counts is what is in the client's own records: a sign-up, a booking, an attendance, a
  payment, a refund. What an ad platform claims is shown beside it and never replaces it.

## Steps

1. **Write the tracking plan.** One plan per page. Each event has one name, one meaning and one
   sender. Start from `86-ultimate-funnel-ai/kits/gtm/`; its `README.md` gives the set-up a person
   does by hand.
2. **Test one of each.** Send one test sign-up through each version. Follow it from the page to
   the client's records. Consent refused must mean no advertising event is sent.
3. **Switch the schedule on.** The box runs
   `python3 86-ultimate-funnel-ai/ufa/operations/scheduler/tick.py --client CLIENT_ID`. It uses no
   model. The live pages are checked every 15 minutes, the numbers are reconciled daily at 07:00,
   and the report is due on Monday at 09:00, all in the client's own time.
4. **Reconcile daily.** Compare the client's records with the platform's figures. Repeats are
   dropped. When the two cannot be explained, the day is marked as not trusted and no test is
   decided on it.
5. **Register the test before it runs.** `test.register` names one page, one idea, one number to
   move and the two revisions. Then hand it over to be started (05-e). A test that starts first and
   is explained later is not a test.
6. **Read, do not peek and stop.** `split.read_numbers` reads each version's visits and sign-ups.
   A missing count is "not counted". The rules in the registered plan say when the test is old
   enough and large enough to be read.
7. **Record the decision.** The evaluation gives one of five answers: wait, repair, keep A,
   inconclusive, or recommend B. Take the answer as it is. To keep one version, `split.finish`
   needs a `traffic_routing` yes.
8. **Write the weekly report.** It covers the last full Monday to Sunday; the first Monday of a
   month adds the month before. Every figure has its count, what it is a share of, and where it
   came from. It ends with one recommendation, never two.
9. **Send it by its own yes.** `report.send` needs a `report_delivery` yes and the approved
   recipient. "Sent" is not "delivered" and not "read". A confirmed failure is tried once more.
   When it is unknown whether it went out, that is found out first.

Sending ships switched off. Until a channel is connected, a person copies the report from the card.

## Required record

The tracking plan of each page. The outcome records, one per real result. For each test: the
registered plan and its one Decision record with the counts it used. For each report: the stored
report, the approved recipient and what the channel answered.

## Handoffs

| Id | To (one owner) | Evidence handed over | Stop when |
| --- | --- | --- | --- |
| 05-a | web-development/conversion-rate-optimization-cro-specialist | The Decision record with its counts, for the lesson and the next idea | The numbers are marked as not trusted |
| 05-b | funnels/funnel-qa-conversion-verification-specialist | The failed check with its page, time and last good reading | The failed check names no page |
| 05-c | marketing/funnel-strategist | The weekly report with its one recommendation | A figure has no count or no source |
| 05-d | paid-advertisement/facebook-instagram-ad-run-producer | The tracking test of each page an ad leads to, with its time | One event did not arrive, or arrived twice |
| 05-e | web-development/landing-page-specialist | The registered test with its id, the two revisions and the end rule | Version A or Version B has no passing look, or another test runs on that page |

## Stopping rule

Freeze every decision when the numbers are not trusted, when an alert is open for that page, or
when a version changed during its test. A frozen test keeps running; nobody names a winner. Stop a
report that holds a figure nobody can trace. Never put a zero where the count is missing.

## Failing example

Version B shows 9 sign-ups from 60 visits and Version A shows 5 from 58. Tracking for Version A
stopped on Thursday for most of a day. The analyst reports "B is winning".

This fails. A's count is not low, it is missing, and the test is far too young. What should have
happened: the day is marked as not trusted, 05-b sends the fault to the checking specialist, the
report says "not decided: one day of counts is missing for A", and the test runs on.

## Where the detail lives

`86-ultimate-funnel-ai/ufa/measurement/` (records and reconciliation),
`86-ultimate-funnel-ai/ufa/experiments/` (tests), `86-ultimate-funnel-ai/ufa/reports/` (the report)
and `86-ultimate-funnel-ai/ufa/operations/scheduler/schedule.json` (the times).
