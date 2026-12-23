# SOP-UFA-01: CAMPAIGN SETUP

**Cluster:** Funnel Optimization (`universal-sops/funnel-optimization/`)
**Owner:** marketing/funnel-strategist
**Owner's role file:** `23-ai-workforce-blueprint/templates/role-library/marketing/funnel-strategist.md`
**Covers:** the offer, the website scan, the promises, the audiences and the page plan
**Runs before:** every other UFA procedure

---

## Before you start

- Look for a matching campaign first, by client, offer, destination and request id. When
  one exists, open it. A second campaign for the same offer is never started.
- Check the request is for the whole ad-to-result work. Ads alone stay with Skill 48, one
  page stays with Skill 71, a funnel of several steps stays with Skill 49. A whole funnel
  runs through SOP-07 and this procedure is one stage of it.
- A department the client has declined stays declined. Do its share by hand with the
  client, or leave it out and say so.

## Steps

1. **Read what is known.** `offer.read_profile` reads the product bio (Skill 55) and the
   workforce interview. Nothing already answered there is asked again.
2. **Scan the website.** `offer.scan_page` reads one page over plain HTTPS. Every fact keeps
   its address and waits as `unconfirmed`. Another company's page gives its section order
   and nothing else: no words, no claims, no prices.
3. **Ask one question at a time.** Ask only for what is still missing: what is sold, to
   whom, the price, the proof, the next step after sign-up, and the date if there is one.
4. **Confirm the facts.** Show the client the list with its sources. Only a yes from the
   client turns a fact from `unconfirmed` to `confirmed`. Save the offer record.
5. **Choose the path.** Pick the playbook from `86-ultimate-funnel-ai/ufa/campaign/playbooks/`
   that fits: it fixes the primary record, the quality event and the test defaults. If it
   marks the category as restricted or as needing review, stop and get that review first.
6. **Write the promises.** One promise is one sentence an ad can make and a page can keep.
   Each names the confirmed facts it rests on.
7. **Propose the audiences.** Propose them with one reason each. The client decides. Only a
   confirmed set goes on.
8. **Plan the pages.** Decide which page answers which promise and which audience. Run the
   plan's own check; every promise needs a page and every page needs a promise.
9. **Save where each promise leads.** `destination.save` stores the promise, its page, the
   approved tags and the approved default page. A tag that is not on that list changes
   nothing for a visitor.
10. **Check the address.** If the client's domain is not connected in Convert & Flow, the
    first set-up step is the client connecting it there. Nobody else can do it.

## Required record

The stored offer record `<run id>:offer` at a named revision, with every fact marked
`confirmed` and carrying its source. Beside it: the confirmed audience set, the checked
page plan, and one destination record per promise.

## Handoffs

| Id | To (one owner) | Evidence handed over | Stop when |
| --- | --- | --- | --- |
| 01-a | paid-advertisement/facebook-instagram-ad-run-producer | Offer record id and revision, the promises, the confirmed audiences | A promise rests on a fact that is still `unconfirmed` |
| 01-b | web-development/landing-page-specialist | The checked page plan and the destination record of every promise | A promise has no page, or a page has no promise |
| 01-c | marketing/marketing-analytics-specialist | The chosen playbook with its primary record and quality event | The quality event is blank or the client cannot say how it is seen |

## Stopping rule

Stop, and ask the client, when two sources disagree about the same fact, when a promise has
no confirmed fact under it, when the category needs a review that has not happened, or when
the client has not said yes to the audiences. Never fill a gap with a likely answer. The
card says what is missing in one plain sentence and waits on the client.

## Failing example

The website says a class costs 49 dollars. The product bio says 79 dollars. The strategist
keeps 49, because the website is newer, and writes the promise "Join for 49 dollars".

This fails. Two sources disagree and nobody asked. Ads would promise a price the checkout
does not honour. What should have happened: both prices are shown to the client with their
two sources, the client picks one, the losing source is noted for correction, and only then
is the promise written.

## Where the detail lives

`86-ultimate-funnel-ai/INSTRUCTIONS.md` (routing), `86-ultimate-funnel-ai/ufa/campaign/`
(intake, playbooks, audiences, routes), `55-product-bio/` (the bio) and
`23-ai-workforce-blueprint/master-orchestrator-dept/SOP-07-Full-Funnel-Build-Orchestration.md`
(a whole funnel).
