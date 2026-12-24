# UFA-05: TRACKING, COUNTING, TESTS AND THE WEEKLY REPORT

**Cluster:** `universal-sops/funnel-optimization/`
**Owner:** `marketing/marketing-analytics-specialist`
**Skill:** 86
**Required record:** `assignment_outcome`, `daily_reconciliation`, `experiment`, `decision`, `report` and `report_delivery`

## Before you start

- 02-E: the ads that launched, and the first delivery reading.
- 03-D: the live page, and the split when a test is on.
- 04-C: one test sign-up arrived with its fields, tag and version mark.
- 07-3-B, before a test: both versions passed the same checks and the same look.
- 06-C: when an alert froze the decisions, wait for its recovery.

## Steps

**Tracking**

1. Set up tracking from the kit in `86-ultimate-funnel-ai/kits/gtm/README.md`. Give each event one sender only. Two senders count the same person twice.
2. Prove it with one visit, one sign-up and one next step in the test location. Each must appear once.

**Counting**

3. Let the outcome ledger count each result once. When someone cancels or gets a refund, a new line is added. The earlier line stays.
4. Read the daily reconciliation. It runs at 07:00 in the client's time zone and compares what we counted with what each source reports. When it says the numbers are not trusted, make no decision that day.

**Tests**

5. Register one test with `test.register`: one page, two stored versions, one idea, one number to move, and how many people and days it needs. These limits cannot be lowered once it is registered.

   Run every command in this procedure from the skill folder `86-ultimate-funnel-ai/`, as `INSTALL.md` places it:

   ```bash
   python3 -m ufa.campaign.commands.run --client <id> --run <id> --action test.register --inputs-file test-register.json --target-file experiment.json
   ```

   Inputs: `page_key`, `baseline_revision`, `challenger_revision`, `version_b`, `metric`, `min_gain_points`, `target_total`, `min_days`, `max_enrollment_days`, `outcome_window_days`, `baseline_rate`, `spend_limit`, `quality`.

   The target file `experiment.json` holds `{"kind": "experiment", "id": "<experiment id>"}`. The
   command prints the Result as one JSON line and exits `0` done or waiting, `3` refused, `4` failed.
   Every later step names its own action and inputs; run it with the same line and that step's
   `--action`, `--inputs-file` and, where named, `--target-file`.
6. Read the numbers with `split.read_numbers`. When Convert & Flow cannot be read, use the owner's numbers with their date. Never fill a gap with nought.

   Inputs for `split.read_numbers`: `experiment_id`. Use `--target-file experiment.json` with `{"kind": "experiment", "id": "<experiment id>"}`.
7. Wait for the decision. It is one of `wait`, `repair`, `keep_a`, `inconclusive` or `recommend_b`. Do not call a winner early.

**The weekly report**

8. The report is composed on Monday at 09:00 in the client's time zone. Check that every number has its source and that each missing number says it is missing.
9. Give one next recommendation, or say it is withheld and why.
10. Ask the owner for a yes to send this one report, then send it with `report.send` to the one approved recipient. "Sent" does not mean read. The sending channel ships switched off. Until it is on, show the report in chat.

    Inputs for `report.send`: `report_id`. Use `--target-file report.json` with `{"kind": "report", "id": "<report id>"}`, and add `--approval <id>` for the owner's `report_delivery` yes.
11. If a send did not answer, find out what happened before sending again. A correction names the earlier report.

## Required record

| Record | It must show |
|---|---|
| `assignment_outcome` | One person, one version, one result, counted once |
| `daily_reconciliation` | Each source, the difference and whether the day is trusted |
| `experiment` | The page, both versions, the idea and the limits set before the start |
| `decision` | The numbers, the limits and one of the five results |
| `report` and `report_delivery` | The report as approved, its recipient and what the channel answered |

## Hand-offs

| No. | What | To | Evidence | Stop |
|---|---|---|---|---|
| 05-A | Proof that counting works, before money is spent | UFA-02, `paid-advertisement/facebook-instagram-ad-run-producer` | The three test events, each once | An event is missing or doubled |
| 05-B | Tracking that stopped, or a day that is not trusted | UFA-06, `funnels/funnel-qa-conversion-verification-specialist` | `daily_reconciliation` | The cause is unknown: decisions stay frozen |
| 05-C | The one next recommendation | UFA-01, `marketing/funnel-strategist` | `report` | The recommendation is withheld |
| 05-D | A registered test, to be split | UFA-03, `web-development/landing-page-specialist` | `experiment` | Another test is already on for this page |
| 05-E | The result of a test | UFA-07 page 3, `web-development/conversion-rate-optimization-cro-specialist` | `decision` | The result is `wait` or `repair` |
| 05-F | The report, to be approved and read | The owner | The approval for this report, then `report_delivery` | No yes, or the recipient is not the approved one |

How Version B is chosen and what is learned from it is
`universal-sops/signature-page-craft/UFA-07-3-VERSION-B-AND-LEARNING.md`.

## Stopping rule

Make no decision and no recommendation while a day is not trusted, an alert is open on the page,
or the test has not reached its limits. Say what is missing and when it will be read next.

## One failing example

Three days in, Version B has six sign-ups and Version A has two. The analyst writes "B is winning"
in the report and asks for the split to be finished.

**Expected result: stop.** The test has not reached the people and days it was registered with, so
the decision is `wait`. The report gives both counts, says the test goes on, and names no winner.
