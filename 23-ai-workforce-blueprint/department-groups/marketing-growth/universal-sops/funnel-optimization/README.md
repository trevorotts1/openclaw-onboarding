# Funnel-Optimization SOP Cluster (`universal-sops/funnel-optimization/`)

The SHARED, cross-department procedure for how one ad-to-outcome campaign is set up, advertised,
built into pages inside Convert & Flow, wired to forms and follow-up, counted, tested, reported,
and put back when something breaks. These seven procedures are the handoffs between the existing
specialists. Each one has one named owner, the record it must leave behind, the evidence that
proves it, and the condition that stops it.

This cluster does NOT re-implement any skill. The authoritative instructions stay where they
already live and are linked, never edited here:

- Ads: `universal-sops/fb-ad-craft/` (Skill 48) and `48-facebook-ad-generator/`.
- One landing page: `universal-sops/signature-page-craft/` and `71-blackceo-signature-page/`.
- A multi-step funnel: `universal-sops/funnel-craft/` and `49-signature-funnel/`.
- Putting pages, forms and the split test into Convert & Flow: Skill 6
  (`06-ghl-install-pages/`, cluster `universal-sops/form-craft/`).
- Fields, tags, workflows and records: Skill 44 (`44-convert-and-flow-operator/`,
  `universal-sops/funnel-automation-build-quality-rubric.md`).
- The campaign engine itself: `86-ultimate-funnel-ai/`, whose `SKILL.md` and `INSTRUCTIONS.md`
  remain the routing authority.

<!-- CRAFT_INTENT_TRIGGERS_V1 -->
## Intent triggers

This craft cluster (`universal-sops/funnel-optimization/`) is the execution playbook for the skill(s) below. A specialist reaches for it when the client's plain-language request matches any of these intents — the client never has to name the skill or type its slash command. Source of truth: `23-ai-workforce-blueprint/skill-department-map.json` (Layer D).

| Skill | Reach for this craft when the client says… |
|---|---|
| **86** ultimate-funnel-ai | "match my ads to pages and test them" · "fill my class and keep improving the campaign" · "show which ads brought people who showed up" · "improve my ad to booking results" |

Dept-scoped: only the task department's craft is offered. Operate the owning skill per the SOPs in this cluster **before** authoring by hand. Rule-Zero paid-call approval (USD announce + budget cap) still applies. Doctrine: `universal-sops/native-skill-invocation.md`.
<!-- END CRAFT_INTENT_TRIGGERS_V1 -->

## Files

| File | Subject | Owner role |
|---|---|---|
| `SOP-UFA-01-CAMPAIGN-SETUP.md` | Campaign setup: offer, audience, website scan, promises | `marketing` / `funnel-strategist` |
| `SOP-UFA-02-ADS-AND-PAID-LAUNCH.md` | Ads tied to promises, and the paid launch gate | `paid-advertisement` / `facebook-instagram-ad-run-producer` |
| `SOP-UFA-03-PAGES-IN-CONVERT-AND-FLOW.md` | Pages inside Convert & Flow: build, install as a draft, publish on the owner's yes, audience pages, the main address and the split test | `web-development` / `landing-page-specialist` |
| `SOP-UFA-04-FORMS-FIELDS-TAGS-WORKFLOWS.md` | Forms, fields, tags and workflows | `crm` / `automation-workflow-specialist` |
| `SOP-UFA-05-TRACKING-TESTS-REPORT.md` | Tracking, counting, tests and the weekly report | `marketing` / `marketing-analytics-specialist` |
| `SOP-UFA-06-ALERTS-UNDO-RECOVERY.md` | Alerts, undo and recovery | `funnels` / `funnel-qa-conversion-verification-specialist` |
| `../signature-page-craft/SOP-UFA-07C-VERSION-B-AND-LEARNING.md` | UFA-07 part 3: Version B and learning (the full UFA-07 set lives in the `signature-page-craft` cluster) | `web-development` / `conversion-rate-optimization-cro-specialist` |

## Every handoff in one table

| Procedure | One owner | Evidence it must leave | Stop condition |
|---|---|---|---|
| UFA-01 | `marketing` / `funnel-strategist` | Confirmed offer record, binding and access report, one mapped promise per ad | Conflicting facts, an unmapped promise, or an unconfirmed offer |
| UFA-02 | `paid-advertisement` / `facebook-instagram-ad-run-producer` | Approved creative records tied to promises, the verified draft, the paid-launch yes | Any mismatch with the approved words, or no current paid-launch yes |
| UFA-03 | `web-development` / `landing-page-specialist` | Installed draft page revisions, the destination with every page's own address, the publish yes | Publishing without the owner's yes, or a split on a page that is not published |
| UFA-04 | `crm` / `automation-workflow-specialist` | The form's field and tag list, the workflow id, one verified test submission | A workflow write with no yes covering it, or an unverified submission path |
| UFA-05 | `marketing` / `marketing-analytics-specialist` | Figures with denominators, the reconciliation outcome, the registered test, the period report | Untrusted numbers, or a decision asked from words alone |
| UFA-06 | `funnels` / `funnel-qa-conversion-verification-specialist` | The alert record, the earlier revision put back, the verified result | An unknown outcome that has not been reconciled first |
| UFA-07 | `web-development` / `conversion-rate-optimization-cro-specialist` (repairs by the landing-page specialist) | The design record, the look receipt, the Version B record and the decision | A blocked look, unapproved words, or a change outside the one named idea |

## Rules that hold for the whole cluster

- A builder never checks its own work. The owner named here reviews the handoff; the specialist
  who built the thing repairs it.
- Nothing is published, spent, sent or switched on without the owner's yes for that exact action,
  asked again at the moment of action.
- Every page a visitor sees lives inside the client's own Convert & Flow account. A page-only or
  ads-only request keeps its specialist routing and does not start a campaign here.
- No new department and no new role is created by this cluster. Clients' own custom departments,
  roles and hand-written procedures are never removed or overwritten by it.
