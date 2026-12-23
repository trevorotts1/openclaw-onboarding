# UFA-01: CAMPAIGN SETUP

**Cluster:** `universal-sops/funnel-optimization/`
**Owner:** `marketing/funnel-strategist`
**Skill:** 86, reading the offer facts of Skill 55
**Required record:** `offer`, `audience_set`, `page_plan` and `destination` for this campaign

## When to use it

The owner wants ads, pages and results run as one campaign. A request for ads alone, one page
alone or a seasonal sale goes to its own skill (`86-ultimate-funnel-ai/INSTRUCTIONS.md`, section 1).

## Before you start

- Look for a campaign with the same client, offer and destination, and resume it. Open a new one only when there is none.
- 05-C: when last week's report made a recommendation, start from it.
- 02-A: when an ad came back without a page, settle that first.

## Steps

1. Read what is already known with `offer.read_profile`. It reads Skill 55's product bio and the owner's interview answers.

   Run every command in this procedure from the skill folder `86-ultimate-funnel-ai/`, as `INSTALL.md` places it:

   ```bash
   python3 -m ufa.campaign.commands.run --client <id> --run <id> --action offer.read_profile --inputs-file read-profile.json
   ```

   Inputs: none.

   The file `read-profile.json` holds `{}`. The command prints the Result as one JSON line and exits
   `0` done or waiting, `3` refused, `4` failed. Every later step names its own action and inputs;
   run it with the same line and that step's `--action` and `--inputs-file`.
2. Read the offer page with `offer.scan_page`, one address at a time. The owner's own site gives facts that stay unconfirmed until the owner confirms them. Another company's page gives only the order and kind of its sections, never its words or claims.

   Inputs for `offer.scan_page`: `address`, `own_site`.
3. Ask the owner about what is missing or in conflict. Ask one question, wait for the answer, then ask the next. When a date is corrected, correct it everywhere it is mentioned.

   Send each answer with `offer.answer`, in the owner's own words. Its Result names the next question.

   Inputs for `offer.answer`: `name`, `value`.

   Only the owner decides this, so the first send saves nothing. It comes back `waiting_on_owner` with an
   `approval_id` and the exact words, `plan`, in its details. Show the owner those words and ask for a yes, in
   Telegram, the OpenClaw chat or Command Center. Then send the same inputs again with
   `--approval <approval_id>`. When the owner wants other words, start again with the new words: a yes
   is good for its own words, once. `SKILL.md` of Skill 86, "What only the owner may decide", has each step.
4. Ask the owner to confirm the offer: what it is, who it is for, the price, the dates and the proof behind each claim. For a fact that was found and is right as it stands, send `offer.answer` with its `name` and no `value`, and bring the owner's yes the same way. The offer is confirmed when the Result says `confirmed`.
5. Check the playbook for the offer's category. `needs_review` waits for the owner's review. `restricted_category` limits what an ad and a page may say.
6. Propose the audiences. The owner keeps, changes or drops each one by name.

   Propose with `audiences.propose`, then send all the owner's decisions together with `audiences.decide`:
   one entry for each proposed audience, with its `tag` and `keep`, `change` or `drop`. It waits for the
   owner's yes as in step 3.

   Inputs for `audiences.propose`: `request`.

   Inputs for `audiences.decide`: `decisions`.
7. Make the page plan: one promise for each ad, one page for each kept audience, and a default page for everyone else.

   For an ad that exists, `ads.match_page` gives the `ad_match_brief`. Hand it to `pages.plan` as it came.

   Inputs for `ads.match_page`: `creative_id`, `supplied_ad`, `reference_address`, `intent`.

   Inputs for `pages.plan`: `promise_id`, `page_kind`, `ad_match_brief`, `form_id`, `picture_approval_id`.
8. Save each promise's route with `destination.save`: the promise, where it leads, the approved tags, the default page and the owner's approval of that default.

   Inputs for `destination.save`: `destination_id`, `promise_id`, `target`, `approved_tags`, `default_page_key`, `default_approval_id`, `pages`.
9. If the client has no connected domain in Convert & Flow, tell the owner that connecting one is the first set-up step. A person does it.

## Required record

| Record | It must show |
|---|---|
| `offer` | Every fact with its source, and the owner's confirmation of the facts used |
| `audience_set` | The owner's decision on each audience, one by one |
| `page_plan` | Each promise, its audience and its page, with the default page |
| `destination` | Promise, target, approved tags, default page and its approval id |

## Hand-offs

| No. | What | To | Evidence | Stop |
|---|---|---|---|---|
| 01-A | The promises the ads may make | UFA-02, `paid-advertisement/facebook-instagram-ad-run-producer` | `offer` confirmed and `page_plan` saved | A fact an ad would use is unconfirmed |
| 01-B | The pages to build | UFA-03, `web-development/landing-page-specialist` | `page_plan` and `destination` | An audience has no decision |
| 01-C | What each form must ask, and the approved tags | UFA-04, `crm/automation-workflow-specialist` | `page_plan` and the approved tags in `destination` | A tag in the plan does not exist in the account |
| 01-D | The offer, the audience and the brand, for the look | UFA-07 page 1, `web-development/conversion-rate-optimization-cro-specialist` | `offer`, `page_plan` and the client's brand file | The brand colours or logo are missing |

## Stopping rule

Stop, and hand nothing on, while any of these is true: two sources disagree on a fact, a fact
the campaign uses is unconfirmed, an audience has no decision, an ad has no page, the category
reads `needs_review`, or a tag is unknown. Ask the owner the one question that clears it.

## One failing example

The website says a class starts on the 14th. The product bio says the 21st. The strategist
picks the later date and saves the page plan.

**Expected result: stop.** The date is in conflict and nobody confirmed it. Ask the owner which
date is right, correct every mention, then make the page plan.
