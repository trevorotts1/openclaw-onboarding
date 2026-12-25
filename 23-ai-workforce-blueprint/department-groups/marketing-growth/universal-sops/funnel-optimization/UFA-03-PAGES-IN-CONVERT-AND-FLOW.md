# UFA-03: PAGES INSIDE CONVERT & FLOW

**Cluster:** `universal-sops/funnel-optimization/`
**Owner:** `web-development/landing-page-specialist`
**Skill:** 86, using Skill 71 to build one page, Skill 49 for a funnel of several steps and Skill 6 for everything inside Convert & Flow
**Required record:** `page_revision`, `skill06_install`, `skill06_publish`, `release`, `destination` and, for a test, `split_run`

The owner of this page builds and repairs. The reviewer in UFA-07 only reviews. Every page a
visitor sees lives in the client's own Convert & Flow account.

## Before you start

- 01-B: the page plan is saved.
- 04-A: the form copy for this page version exists.
- 07-1-A: the look is chosen and the client approved the Design Board.
- Skill 71's intake for this run is answered: the client chose design style A, B or C and the client's brand file is in the run folder.
- 07-2-A, for a repair: the exact lines that failed the look. Start at step 3.
- 07-2-B, before a draft goes in: the look passed.
- 07-3-A, for a test: one idea for Version B, with its reason. Build it with `page.build_version_b`, then go to step 2.
- 05-D, to start a test: the registered test.
- 07-3-D, to finish a test: its decision, and the version the owner chose.
- 06-A: when an alert sent a page back, start at step 1 with the fault it names.

## Steps

**Build**

1. Build the page with `page.build` and design system 2. A funnel of several steps goes through `page_set.build`.

   Run every command in this procedure from the skill folder `86-ultimate-funnel-ai/`, as `INSTALL.md` places it:

   ```bash
   python3 -m ufa.campaign.commands.run --client <id> --run <id> --action page.build --inputs-file page-build.json
   ```

   Inputs: `page_key`, `page_kind`, `promise_id`, `offer_revision`, `design_system`, `visitor_temperature`, `ad_match_brief`, `form_id`, `picture_limit`, `picture_approval_id`.

   The command prints the Result as one JSON line and exits `0` done or waiting, `3` refused, `4`
   failed.
2. Measure it with `page.check`. Fix what it lists.
3. Hand the page to the reviewer (hand-off 03-A). When lines fail, repair only those lines and hand it back. The approved words do not change in a repair.

**Install, not published**

4. Put the passed page into Convert & Flow with `page.install`, into a new funnel. A funnel that already has a domain shows the page to everyone at once, before any press of Publish, so the install is refused there: use a new funnel, or ask the owner for a yes to the plan the refusal gives. Skill 6 places the code in named blocks and reads each block back.

   ```bash
   python3 -m ufa.campaign.commands.run --client <id> --run <id> --action page.install --inputs-file page-install.json
   ```

   Inputs for `page.install`: `page_key`, `version`, `revision`, `funnel_id`, `funnel_name`, `page_id`, `page_name`, `path`, `seo`, `chooser_file`.
5. Confirm the check of the installed page's pictures passed. A page that passed on our side and fails there is not ready.

**Publish**

6. Show the owner the page by its preview link, which opens for whoever holds it, and ask for a yes to publish this version. Say that choosing the funnel's domain is part of it and opens every page of that funnel.
7. Publish with `page.publish`. The first live publish for a client is a proof run with the owner present.

   ```bash
   python3 -m ufa.campaign.commands.run --client <id> --run <id> --action page.publish --inputs-file page-publish.json --approval <id>
   ```

   Inputs for `page.publish`: `page_key`, `version`, `revision`, `page_id`. Put the id of the owner's `publish` yes after `--approval`. When the answer lists clicks (`by_hand`), give them to the owner word for word, then run the same line again with the same yes: only a page the engine reads back live is recorded as published.
8. If the wrong code went in, put the earlier code back with `page.put_back`. In a funnel with a domain it needs the owner's yes too.

**Audience pages and the main address**

9. Build one page for each kept audience, each with its two versions.
10. Save the published addresses with `destination.save`. The main address uses the default page. Its chooser code sits first in the main page, in both versions, and sends a visitor only to the pages on its own list, on the same domain.

**The split test**

11. When UFA-05 has registered a test, ask the owner for a yes to split the traffic, then start it with `split.start`. It needs a connected domain and both versions stored, and it splits evenly.

    ```bash
    python3 -m ufa.campaign.commands.run --client <id> --run <id> --action split.start --inputs-file split-start.json --approval <id>
    ```

    Inputs for `split.start`: `experiment_id`. Put the id of the owner's `traffic_routing` yes after `--approval`.
12. End it with `split.finish`, on the owner's yes, keeping the version the owner chose. Until Skill 6's recording of these screens is approved, the engine lists the clicks for a person to make. Report the split as "not yet proven live" while the engine says so.

    ```bash
    python3 -m ufa.campaign.commands.run --client <id> --run <id> --action split.finish --inputs-file split-finish.json --approval <id>
    ```

    Inputs for `split.finish`: `experiment_id`, `keep`. Put the id of the owner's `traffic_routing` yes after `--approval`.

## Required record

| Record | It must show |
|---|---|
| `page_revision` | The exact version built, checked and looked at |
| `skill06_install` | Every named block placed and read back |
| `skill06_publish` | The owner's approval id and the live address |
| `release` | The version now live, which is the point UFA-06 can restore |
| `destination` | The published address for each promise and audience |
| `split_run` | Both versions, the even split, the start and the finish |

## Hand-offs

| No. | What | To | Evidence | Stop |
|---|---|---|---|---|
| 03-A | A built page, to be looked at | UFA-07 page 2, `web-development/conversion-rate-optimization-cro-specialist` | `page_revision` and the look packet | A measured check still fails |
| 03-B | Published addresses, for the ad links | UFA-02, `paid-advertisement/facebook-instagram-ad-run-producer` | `destination` with the live address | The page is not published yet |
| 03-C | The installed page, for its follow-up | UFA-04, `crm/automation-workflow-specialist` | `skill06_install` with every block read back | A block is missing |
| 03-D | The live page and its split, to be counted | UFA-05, `marketing/marketing-analytics-specialist` | `release`, and `split_run` when a test is on | The live address and the release disagree |
| 03-E | The live page, to be watched | UFA-06, `funnels/funnel-qa-conversion-verification-specialist` | `release` | There is no earlier version to go back to and nobody told the owner |
| 03-F | The publish and split decisions | The owner | The approval for this version or this split | No yes, or the page changed after the yes |

## Links

- Skill 6: `06-ghl-install-pages/INSTRUCTIONS.md`
- Skill 71: `71-blackceo-signature-page/SKILL.md`
- Skill 49: `49-signature-funnel/SKILL.md`
- Craft notes: `universal-sops/funnel-craft/`

## Stopping rule

Never publish without all three: a completed install with every block read back, a passed look of
the installed page, and the owner's yes for this version. If a publish did not answer, open the
live address and read it before doing anything else.

## One failing example

The page passed its look. The specialist installs it. One picture fails to load in the installed
draft, but the owner already said yes, so the page is published.

**Expected result: stop.** The installed page did not pass. Repair the picture, install again,
have the installed page checked again, then ask the owner for a new yes.
