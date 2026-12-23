# SOP-UFA-02: ADS TIED TO PROMISES, AND THE PAID LAUNCH GATE

**Cluster:** Funnel Optimization (`universal-sops/funnel-optimization/`)
**Owner:** paid-advertisement/facebook-instagram-ad-run-producer
**Owner's role file:** `23-ai-workforce-blueprint/templates/role-library/paid-advertisement/facebook-instagram-ad-run-producer.md`
**Covers:** ad ideas, the client's pick, the texts, the pictures, the drafts and the launch
**Runs after:** `SOP-UFA-01-CAMPAIGN-SETUP.md`

---

## Before you start

- Take the promises, the confirmed audiences and the offer revision from handoff 01-a.
- How an ad is written, pictured and judged is Skill 48's own craft in
  `universal-sops/fb-ad-craft/`. This page adds two things to it: every ad belongs to one
  promise, and no money moves without its own yes.
- PLAi is the only way an ad reaches an ad platform. Its live rewrite of ads
  ("Optimize for Me") stays off.

## Steps

1. **Offer ten ideas.** `ads.propose` gives ten ideas and the full ranked list. Each idea
   names the promise it makes.
2. **Let the client pick.** `ads.choose` keeps what the client picked, from the client's own
   selection receipt. No worker writes that receipt or picks in the client's place.
3. **Write the texts.** `ads.write` writes each chosen ad in full and stores it as its own
   Creative record. A headline, a text and a picture may be mixed only when all of them
   belong to the same promise.
4. **Ask for the picture budget.** Pictures cost money. `picture.make` needs a
   `paid_asset_budget` yes that names the amount.
5. **Order the pictures.** The ad-creative specialist directs them. One order is one job.
   `picture.collect` fetches a finished job; an unanswered order is fetched, never ordered
   again.
6. **Check and store them.** `picture.store` needs a look by someone other than the maker,
   overlay words that match the approved words letter for letter, the usage rights and the
   placement.
7. **Draft the ads.** `ads.draft` saves the drafts, opens them again and compares every
   field. The list of differences must be empty. Without a proven PLAi connection the
   result is a review file for a person, and the card says so.
8. **Pass the launch gate.** Answer these five lines on the card before asking:
   - every ad's page is live and its form was tested (handoff 03-f),
   - tracking was tested on every one of those pages (handoff 05-d),
   - the drafts match the approved ads with no difference,
   - the daily budget, the total and the end date are written down,
   - the connection is proven for this client.
9. **Ask, then launch.** Ask for a `paid_launch` yes that names the drafts and the budget.
   `ads.launch` checks that yes at the moment it acts. A changed ad or budget needs a new yes.
10. **Read what happened.** `ads.read_delivery` reports what the platform says. A figure the
    platform does not give is "unknown", never nought.

Google Search, YouTube and TikTok ads have their own specifications in
`86-ultimate-funnel-ai/ufa/adapters/plai/`. Plans for people who already visited are always
drafts.

## Required record

One Creative record per chosen ad, each with its promise id. The client's selection receipt.
The draft comparison with no difference. The recorded `paid_launch` yes with its amount and
the platform's own reference for what was launched.

## Handoffs

| Id | To (one owner) | Evidence handed over | Stop when |
| --- | --- | --- | --- |
| 02-a | graphics/ad-creative-specialist | The picture order: approved overlay words, size, placement, budget yes | There is no `paid_asset_budget` yes, or the words are not approved |
| 02-b | web-development/landing-page-specialist | The chosen Creative records with their promise ids, for the page's ad match | An ad has no promise, or its promise has no destination |
| 02-c | marketing/marketing-analytics-specialist | The platform reference of each launched ad, its page and its approved tag | The launch status is unknown |

## Stopping rule

Stop when the draft differs from the approved ad in any field, when a line of the launch
gate is not true, when the yes names another budget, or when the platform's answer is
unknown. An unknown launch is looked up on the platform first. It is never sent a second
time to see what happens.

## Failing example

The client approved ten ads at 50 dollars a day. After drafting, one headline was shortened
to fit. The producer launches under the same yes, because "only one word changed".

This fails. The yes was for other words, and the draft comparison shows a difference. What
should have happened: the launch stops, the client sees the old and the new headline side by
side, and a new `paid_launch` yes names the changed draft.

## Where the detail lives

`universal-sops/fb-ad-craft/` and `48-facebook-ad-generator/SKILL.md` (the ads themselves),
`86-ultimate-funnel-ai/ufa/adapters/plai/` (drafts and launch) and
`86-ultimate-funnel-ai/ufa/adapters/graphics/` (picture orders).
