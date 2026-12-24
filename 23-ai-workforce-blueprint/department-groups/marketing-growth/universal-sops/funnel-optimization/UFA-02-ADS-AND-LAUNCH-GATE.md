# UFA-02: ADS TIED TO PROMISES, AND THE PAID LAUNCH GATE

**Cluster:** `universal-sops/funnel-optimization/`
**Owner:** `paid-advertisement/facebook-instagram-ad-run-producer`
**Skill:** 86, using Skill 48 for the ads, Skills 45 and 66 for the picture's look and model, and Skill 74 for the paid picture job
**Required record:** `creative`, `picture_job`, `media_upload`, `plai_draft` and, after launch, `plai_launch`

Skill 48's own steps stay in `universal-sops/fb-ad-craft/`. This page covers what the campaign
adds: each ad is tied to one promise, and no money moves without the owner's yes.

## Before you start

- 01-A: the offer is confirmed and the page plan is saved.
- 03-B, before launch only: every page an ad leads to is published.
- 05-A, before launch only: the counting is proven.

## Steps

1. Offer ten ad ideas with `ads.propose`, each tied to one promise in the page plan.

   Run every command in this procedure from the skill folder `86-ultimate-funnel-ai/`, as `INSTALL.md` places it:

   ```bash
   python3 -m ufa.campaign.commands.run --client <id> --run <id> --action ads.propose --inputs-file ads-propose.json
   ```

   Inputs: `promise_ids`, `goal`.

   The command prints the Result as one JSON line and exits `0` done or waiting, `3` refused, `4`
   failed. Every later step names its own action and inputs; run it with the same line and that
   step's `--action` and `--inputs-file`.
2. The owner picks. `ads.choose` keeps only what the owner's own reply named. No worker picks for the owner. If the ten ideas change after the pick, ask again.

   Inputs for `ads.choose`: `ad_set_id`, `creative_ids`.
3. Have the chosen ads written in full with `ads.write` (hand-off 02-B). Each becomes a `creative`.

   Inputs for `ads.write`: `ad_set_id`.
4. Ask the owner for a picture budget. Order each picture once with `picture.make`. The cost is held once and the order is never sent again.

   Inputs for `picture.make`: `creative_id`, `width`, `height`, `cost_limit`. Add `--approval <id>` for the picture budget yes.
5. Fetch it with `picture.collect`. If the answer is unknown, fetch again. Do not order again.

   Inputs for `picture.collect`: `task_id`.
6. Have the picture reviewed by someone who did not make it (hand-off 02-C). Then store it with `picture.store`, with its usage rights, its placement and the exact words on it.

   Inputs for `picture.store`: `file`, `sha256`, `usage_rights`, `placement`.
7. Prepare the drafts with `ads.draft`. If the ad connection is unproven on this machine, the result is an export for a person to review and the launch stays switched off. Tell the owner that.

   Inputs for `ads.draft`: `channel`, `ad_set_id`, `creative_ids`, `links`.
8. Show the owner the exact ads, the account, the dates and the budget. Ask for a paid launch yes for that set and that amount.
9. Launch with `ads.launch`. It is refused unless the draft still matches the yes, the account and workspace are the client's own, and every link is on the approved list.

   Inputs for `ads.launch`: `draft_ref`, `budget`. Add `--approval <id>` for the paid launch yes.
10. Read delivery with `ads.read_delivery`. "In review" is not running. Say "running" only when the platform reports delivery.

   Inputs for `ads.read_delivery`: `channel`, `period`.

## Required record

| Record | It must show |
|---|---|
| `creative` | One ad, its promise and its final words |
| `picture_job` | One order, its held cost and its result |
| `media_upload` | The stored picture, its rights, its placement and who reviewed it |
| `plai_draft` | The draft exactly as the owner saw it |
| `plai_launch` | The owner's approval id, the budget and what the platform answered |

## Hand-offs

| No. | What | To | Evidence | Stop |
|---|---|---|---|---|
| 02-A | An ad whose promise has no page | UFA-01, `marketing/funnel-strategist` | The `creative` and the promise it names | The ad is held out of the draft until the page plan covers it |
| 02-B | The chosen ads, to be written in full | `marketing/conversion-copywriter` | The owner's pick, then one `creative` for each ad | A line claims something the offer does not confirm |
| 02-C | A picture to be directed and reviewed | `graphics/ad-creative-specialist` | `picture_job`, then the review inside `media_upload` | The reviewer made the picture, or the words on it differ from the approved words |
| 02-D | The launch decision | The owner | The approval for this ad set and budget | No yes, or anything changed after the yes |
| 02-E | The launched ads, to be counted | UFA-05, `marketing/marketing-analytics-specialist` | `plai_launch` and the first delivery reading | Delivery is unknown |

## Stopping rule

Stop before any spend when the owner's yes is missing, is for another set or amount, or is older
than a change to the draft. Stop when a link leads to an unpublished page. Stop when a launch did
not answer: read the platform first and never send the launch a second time.

## One failing example

The owner approved four ads and a daily budget. The producer then swaps one picture for a better
one and launches with the same yes.

**Expected result: stop.** The draft no longer matches what the owner approved. Show the owner the
new set, get a new yes, then launch.
