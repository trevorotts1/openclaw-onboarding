# SOP-UFA-03: PAGES INSIDE CONVERT & FLOW

**Cluster:** Funnel Optimization (`universal-sops/funnel-optimization/`)
**Owner:** web-development/landing-page-specialist
**Owner's role file:** `23-ai-workforce-blueprint/templates/role-library/web-development/landing-page-specialist.md`
**Covers:** building, installing as a draft, publishing on the client's yes, audience pages, the main address and the split test
**Runs after:** `SOP-UFA-01-CAMPAIGN-SETUP.md`; takes the ads from `SOP-UFA-02-ADS-AND-PAID-LAUNCH.md`

---

## Before you start

- Take the page plan from handoff 01-b and the chosen ads from 02-b.
- Every page lives inside the client's own Convert & Flow account, installed through Skill 6.
  There is no outside host and no other way in.
- The landing-page specialist builds and repairs. The conversion-rate-optimization
  specialist reviews and never builds. One person never does both on the same page.
- A funnel of several steps is `page_set.build` (Skill 49, or Skill 56 when the client picks
  that style). The steps below then apply to each of its pages.

## Steps

1. **Settle the look.** Follow `SOP-UFA-07-1-CHOOSE-THE-LOOK.md`. Do not build
   before the client has approved the board that page asks for.
2. **Build the page.** `page.build` runs Skill 71 with design system 2, the promise, the
   temperature of the visitor and the ad match brief. The page keeps the promise of the ad
   in the ad's own words.
3. **Pass the check and the look.** `page.check` measures the page. Then hand it over for
   `SOP-UFA-07-2-THE-LOOK-AND-REPAIR.md` and do the repairs that page sends back.
4. **Place the form.** Take the form for this page and version from
   `SOP-UFA-04-FORMS-TAGS-AND-WORKFLOWS.md` and put that form, and no other, on the page.
5. **Install a draft.** `page.install` puts the page in as a draft. A long page goes in as
   several code blocks: aim for 180 KB a block, never above 256 KB, cut only between
   sections, with the shared style in the first block. Every block is found by its name and
   read back.
6. **Show the draft.** Give the client the preview of the real draft on a phone width and a
   desktop width. A page still marked as needing a look is never offered.
7. **Publish on a yes.** `page.publish` needs a `publish` yes for this exact revision and a
   receipt for every block. Afterwards the live page is read back and compared.
8. **Add the audience pages.** Each audience page is its own page with its own approved tag.
   A visitor without an approved tag gets the default page.
9. **Set the main address.** The small chooser goes in the first block of the main page. It
   sends a visitor only to approved addresses on the same domain, and leaves the visitor
   where they are when the tag is unknown.
10. **Start a split only through Convert & Flow.** Take the registered test from handoff
    05-e. `split.start` needs a `traffic_routing` yes, a connected domain, two stored
    versions that both passed, and an even split. Until a live proof exists it says "not yet
    proven live" and gives the steps to do by hand. Two loose pages sharing one ad are not a
    split test.
11. **Change words safely.** `page.change_text` changes exact words and stores a new
    revision. A change to the look goes back to step 3.

## Required record

For each page and version: the stored revision, the passing check and look results, one
receipt per installed block, the recorded `publish` yes for that revision, and the live
read-back with its time. For a split: the two page ids, the `traffic_routing` yes and
whether it is proven live or done by hand.

## Handoffs

| Id | To (one owner) | Evidence handed over | Stop when |
| --- | --- | --- | --- |
| 03-a | web-development/conversion-rate-optimization-cro-specialist | The page brief: promise, visitor temperature, brand file and intake, for the choice of look | The brief has no promise or no brand file |
| 03-b | web-development/conversion-rate-optimization-cro-specialist | The built revision and its measured check report, for the look | A measured check still fails |
| 03-c | crm/automation-workflow-specialist | The page key, each version and the fields the page asks for | The page key or the version is missing |
| 03-d | marketing/marketing-analytics-specialist | The live address, the release id and the read-back | The live page does not match the approved revision |
| 03-e | funnels/funnel-qa-conversion-verification-specialist | The release id and the last good revision to go back to | There is no last good revision |
| 03-f | paid-advertisement/facebook-instagram-ad-run-producer | The live address each ad leads to, with one test sign-up that reached the client's records | The page is still a draft, or the test sign-up did not arrive |

## Stopping rule

Stop when a block cannot be found by its name, when what is read back differs from what was
sent, when the yes names another revision, or when the domain is not connected. Leave the
live page as it is, keep the evidence and say on the card what did not match. Do not install
the page again to see whether it helps: read the state first.

## Failing example

A page went in as four blocks. The third receipt never came back. The specialist sees the
page looks right in the editor and publishes it.

This fails. One block has no receipt, so nobody knows whether the old or the new third block
is on the page. What should have happened: read the draft back by block name, compare the
third block with the stored revision, install only that block again if it differs, and
publish when all four receipts match.

## Where the detail lives

`06-ghl-install-pages/SKILL.md` (every install and publish), `71-blackceo-signature-page/SKILL.md`
(one page), `49-signature-funnel/SKILL.md` and `56-sales-page-assets/SKILL.md` (pages with
steps), `86-ultimate-funnel-ai/ufa/campaign/routes/` (main address) and
`86-ultimate-funnel-ai/ufa/experiments/native_split/` (split test).
