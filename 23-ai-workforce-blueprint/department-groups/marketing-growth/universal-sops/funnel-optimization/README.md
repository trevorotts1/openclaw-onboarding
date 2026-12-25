# Funnel Optimization SOP Cluster (`universal-sops/funnel-optimization/`)

The shared procedures for running one advertising campaign from the offer to the weekly
report with **Ultimate Funnel AI (Skill 86)**: seven procedures, UFA-01 to UFA-07. They say
who does each step, what proof the step leaves, and when to stop. They do not restate the
skills they use. Skills 6, 44, 48, 49 and 71 keep their own procedures, and a request for one
of those jobs alone still goes to that skill.

<!-- CRAFT_INTENT_TRIGGERS_V1 -->
## Intent triggers

This craft cluster (`universal-sops/funnel-optimization/`) is the execution playbook for the skill(s) below. A specialist reaches for it when the client's plain-language request matches any of these intents — the client never has to name the skill or type its slash command. Source of truth: `23-ai-workforce-blueprint/skill-department-map.json` (Layer D).

| Skill | Reach for this craft when the client says… |
|---|---|
| **86** ultimate-funnel-ai | "match my ads to pages and test them" · "fill my class and keep improving the campaign" · "show which ads brought people who showed up" · "improve my ad to booking results" |

Dept-scoped: only the task department's craft is offered. Operate the owning skill per the SOPs in this cluster **before** authoring by hand. Rule-Zero paid-call approval (USD announce + budget cap) still applies. Doctrine: `universal-sops/native-skill-invocation.md`.
<!-- END CRAFT_INTENT_TRIGGERS_V1 -->

## Files

| File | Procedure | Owner |
|---|---|---|
| `UFA-01-CAMPAIGN-SETUP.md` | Offer, audiences, website scan and promises | `marketing/funnel-strategist` |
| `UFA-02-ADS-AND-LAUNCH-GATE.md` | Ads tied to promises, and the paid launch gate | `paid-advertisement/facebook-instagram-ad-run-producer` |
| `UFA-03-PAGES-IN-CONVERT-AND-FLOW.md` | Build, draft, publish, audience pages, the main address and the split test | `web-development/landing-page-specialist` |
| `UFA-04-FORMS-FIELDS-TAGS-WORKFLOWS.md` | Forms, fields, tags and workflows | `crm/automation-workflow-specialist` |
| `UFA-05-TRACKING-TESTS-WEEKLY-REPORT.md` | Tracking, counting, tests and the weekly report | `marketing/marketing-analytics-specialist` |
| `UFA-06-ALERTS-UNDO-RECOVERY.md` | Alerts, undo and recovery | `funnels/funnel-qa-conversion-verification-specialist` |
| `universal-sops/signature-page-craft/UFA-07-1-CHOOSE-THE-LOOK.md` | UFA-07, page 1: choose the look | `web-development/conversion-rate-optimization-cro-specialist` |
| `universal-sops/signature-page-craft/UFA-07-2-THE-LOOK-AND-REPAIR.md` | UFA-07, page 2: the look and repair | `web-development/conversion-rate-optimization-cro-specialist` |
| `universal-sops/signature-page-craft/UFA-07-3-VERSION-B-AND-LEARNING.md` | UFA-07, page 3: Version B and learning | `web-development/conversion-rate-optimization-cro-specialist` |

UFA-07 lives with the other page-craft material because it reviews pages. Its third page is
part of this cluster's test cycle: UFA-05 registers a test only on a pair that page has passed.

## The order of work

1. UFA-01 confirms the offer, the audiences and which page answers which ad.
2. UFA-07 page 1 chooses the look. UFA-04 settles the fields, tags and forms. UFA-02 writes the ads.
3. UFA-03 builds each page. UFA-07 page 2 looks at it. UFA-03 repairs what failed.
4. UFA-03 puts the passed page into a funnel without a domain and publishes it on the owner's yes. UFA-04 drafts the follow-up and turns it on.
5. UFA-05 proves the counting. UFA-02 launches the ads on the owner's yes.
6. UFA-06 watches the live pages from the first publish onward.
7. UFA-05 reports each week. UFA-07 page 3 picks one idea for Version B, and the cycle repeats from step 3.

## Rules every page here follows

- **One door.** Every step named like `page.install` is an action of the campaign engine and goes through its one dispatcher. Nobody does the same step by hand beside it.
- **The owner's yes is asked again at the moment of action.** "The owner" is the client's owner. A yes covers only the item, version and amount it named. A changed item needs a new yes.
- **An unknown outcome is read, never repeated.** When a send, order or publish did not answer, read what the provider holds first.
- **Unknown is never written as nought.** A missing number stays missing.
- **Hand-offs have a number.** Each procedure lists what it hands on, to one owner, with the evidence and what stops it. The receiving page lists the same number under "Before you start". Without the evidence, the work has not been handed on.
- **A declined department stays declined.** When a role here was declined or is not staffed, report a named gap and stop. Do not create a role or a department.
- **Not wired yet.** If the engine answers "The campaign engine is not wired on this machine yet, so nothing was run.", tell the owner that and stop.

The authority for the skill itself is `86-ultimate-funnel-ai/SKILL.md` and
`86-ultimate-funnel-ai/INSTRUCTIONS.md`.
