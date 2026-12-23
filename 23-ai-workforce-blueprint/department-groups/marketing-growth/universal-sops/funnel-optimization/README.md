# Funnel Optimization SOP Cluster (`universal-sops/funnel-optimization/`)

The shared procedures for running a campaign from the ad to the real result, and for making it
better: seven procedures, UFA-01 to UFA-07. They say who does which part, what proof that person
leaves behind, and when to stop. They do not repeat how Skills 6, 44, 48, 49 and 71 do their own
work; each page names that skill's own procedure and leaves it in charge. The engine behind all of
them is Skill 86 in `86-ultimate-funnel-ai/`.

<!-- CRAFT_INTENT_TRIGGERS_V1 -->
## Intent triggers

This craft cluster (`universal-sops/funnel-optimization/`) is the execution playbook for the skill(s) below. A specialist reaches for it when the client's plain-language request matches any of these intents — the client never has to name the skill or type its slash command. Source of truth: `23-ai-workforce-blueprint/skill-department-map.json` (Layer D).

| Skill | Reach for this craft when the client says… |
|---|---|
| **86** ultimate-funnel-ai | "match my ads to pages and test them" · "fill my class and keep improving the campaign" · "show which ads brought people who showed up" · "improve my ad to booking results" |

Dept-scoped: only the task department's craft is offered. Operate the owning skill per the SOPs in this cluster **before** authoring by hand. Rule-Zero paid-call approval (USD announce + budget cap) still applies. Doctrine: `universal-sops/native-skill-invocation.md`.
<!-- END CRAFT_INTENT_TRIGGERS_V1 -->

## The seven procedures

Each procedure has one owner. Nobody else signs its record.

| Procedure | File | Owner |
| --- | --- | --- |
| UFA-01 | `SOP-UFA-01-CAMPAIGN-SETUP.md` | marketing/funnel-strategist |
| UFA-02 | `SOP-UFA-02-ADS-AND-PAID-LAUNCH.md` | paid-advertisement/facebook-instagram-ad-run-producer |
| UFA-03 | `SOP-UFA-03-PAGES-IN-CONVERT-AND-FLOW.md` | web-development/landing-page-specialist |
| UFA-04 | `SOP-UFA-04-FORMS-TAGS-AND-WORKFLOWS.md` | crm/automation-workflow-specialist |
| UFA-05 | `SOP-UFA-05-TRACKING-TESTS-AND-WEEKLY-REPORT.md` | marketing/marketing-analytics-specialist |
| UFA-06 | `SOP-UFA-06-ALERTS-UNDO-AND-RECOVERY.md` | funnels/funnel-qa-conversion-verification-specialist |
| UFA-07 | three pages in `universal-sops/signature-page-craft/`, listed below | web-development/conversion-rate-optimization-cro-specialist |

UFA-07 sits with the page craft because it is about how a page looks and how a page learns:

- `universal-sops/signature-page-craft/SOP-UFA-07-1-CHOOSE-THE-LOOK.md`
- `universal-sops/signature-page-craft/SOP-UFA-07-2-THE-LOOK-AND-REPAIR.md`
- `universal-sops/signature-page-craft/SOP-UFA-07-3-VERSION-B-AND-LEARNING.md`. The third page also
  has a link in this folder, because the result of a test (UFA-05) goes straight to it.

## How to read a page

- **The client** is the owner of the business the campaign belongs to. **A yes** is that person's
  recorded approval of one named thing. It is checked again at the moment the action runs, and it
  does not cover anything that changed afterwards.
- **An action** such as `page.publish` is one line of
  `86-ultimate-funnel-ai/ufa/core/contracts/actions.json`, which also says which yes it needs (the
  three `snapshot` actions are described in `86-ultimate-funnel-ai/ufa/installation/bindings/`). The
  work order on the stage card carries the exact command. Nobody types an action from memory.
- **A handoff** has a number. The page that sends it says what evidence goes with it and what stops
  it. If the evidence is missing, the receiver sends it back and does not start.

## Every handoff, from whom to whom

| Handoff | From | To |
| --- | --- | --- |
| 01-a | marketing/funnel-strategist | paid-advertisement/facebook-instagram-ad-run-producer |
| 01-b | marketing/funnel-strategist | web-development/landing-page-specialist |
| 01-c | marketing/funnel-strategist | marketing/marketing-analytics-specialist |
| 02-a | paid-advertisement/facebook-instagram-ad-run-producer | graphics/ad-creative-specialist |
| 02-b | paid-advertisement/facebook-instagram-ad-run-producer | web-development/landing-page-specialist |
| 02-c | paid-advertisement/facebook-instagram-ad-run-producer | marketing/marketing-analytics-specialist |
| 03-a | web-development/landing-page-specialist | web-development/conversion-rate-optimization-cro-specialist |
| 03-b | web-development/landing-page-specialist | web-development/conversion-rate-optimization-cro-specialist |
| 03-c | web-development/landing-page-specialist | crm/automation-workflow-specialist |
| 03-d | web-development/landing-page-specialist | marketing/marketing-analytics-specialist |
| 03-e | web-development/landing-page-specialist | funnels/funnel-qa-conversion-verification-specialist |
| 03-f | web-development/landing-page-specialist | paid-advertisement/facebook-instagram-ad-run-producer |
| 04-a | crm/automation-workflow-specialist | web-development/landing-page-specialist |
| 04-b | crm/automation-workflow-specialist | marketing/marketing-analytics-specialist |
| 04-c | crm/automation-workflow-specialist | funnels/funnel-qa-conversion-verification-specialist |
| 05-a | marketing/marketing-analytics-specialist | web-development/conversion-rate-optimization-cro-specialist |
| 05-b | marketing/marketing-analytics-specialist | funnels/funnel-qa-conversion-verification-specialist |
| 05-c | marketing/marketing-analytics-specialist | marketing/funnel-strategist |
| 05-d | marketing/marketing-analytics-specialist | paid-advertisement/facebook-instagram-ad-run-producer |
| 05-e | marketing/marketing-analytics-specialist | web-development/landing-page-specialist |
| 06-a | funnels/funnel-qa-conversion-verification-specialist | web-development/landing-page-specialist |
| 06-b | funnels/funnel-qa-conversion-verification-specialist | crm/automation-workflow-specialist |
| 06-c | funnels/funnel-qa-conversion-verification-specialist | marketing/marketing-analytics-specialist |
| 07-a | web-development/conversion-rate-optimization-cro-specialist | web-development/landing-page-specialist |
| 07-b | web-development/conversion-rate-optimization-cro-specialist | web-development/landing-page-specialist |
| 07-c | web-development/conversion-rate-optimization-cro-specialist | web-development/landing-page-specialist |
| 07-d | web-development/conversion-rate-optimization-cro-specialist | web-development/landing-page-specialist |
| 07-e | web-development/conversion-rate-optimization-cro-specialist | marketing/marketing-analytics-specialist |

The words of a page or an ad come from marketing/conversion-copywriter through the skill that is
writing it, and a finished picture comes back to the ad-run producer. Both are work inside one
procedure: its owner still signs the record.

## One source

The real files of this folder live in
`23-ai-workforce-blueprint/department-groups/marketing-growth/universal-sops/funnel-optimization/`;
`universal-sops/funnel-optimization/` holds one link for each. Edit the real file. A client's own
procedure never goes in either folder, because an update replaces both: see
`86-ultimate-funnel-ai/docs/role-library-import-plan.md`.
