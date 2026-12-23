# SOP-UFA-01: Campaign setup — offer, audience, website scan, promises

**Cluster:** Funnel-Optimization (`universal-sops/funnel-optimization/`)
**Owner role:** `marketing` / `funnel-strategist` (one owner for this handoff)
**Hands to:** UFA-02 (ads), once every promise has one destination

---

## 1. Owner, record and stop

- **Owner:** the funnel strategist owns this handoff and signs it off. Nobody else approves a
  promise into the campaign.
- **Required record:** a campaign record, the confirmed offer record (every fact with its source
  and state), the binding that ties the client's accounts together, the access report for today,
  and one destination record per promise.
- **Stopping rule:** stop the handoff, write nothing further, and report the gap when the offer
  facts conflict, when a fact the ads will repeat is unconfirmed, when the offer is not confirmed,
  or when any ad promise has no destination mapped to it.

## 2. Procedure

1. Resolve an existing campaign first (by client, offer, destination and request id). Resume a
   matching run; never start a second one for the same ask.
2. Read the client's own site and offer sources, and Skill 55's product-bio facts where the
   existing site is thin. Record each fact with where it came from and whether it is confirmed,
   unconfirmed, old or not found. A restricted category (housing, employment, financial or
   other) is recorded, never guessed away.
3. Confirm the offer with the owner. Only confirmed facts may be repeated by ads or pages.
4. Bind the client's accounts (Convert & Flow location, brand, ad account, channel, domain and
   page identity) into the binding record, with no secret value in it. Run the access check and
   keep today's access report: which operations are available, blocked, stale or unknown.
5. Propose the audiences, then confirm them with the owner. Each audience gets a tag the owner
   approved; any other tag is treated as no tag later.
6. Write one promise per audience and map every promise to its destination (page, form, chat or
   booking) before any ad work starts. The destination carries the approved default for an
   unknown click, with its approval id null until the owner has said yes.

## 3. Evidence

- The campaign record at its current revision, naming the offer revision it uses.
- The offer record: facts, each with name, value, source and state; `confirmed: true`.
- The binding record and the access report, both checked against their contracts.
- The destination record(s): promise id, target, source precision and approved default.

## 4. Failing example

The website says one price and the owner names a different one in chat, and the strategist
picks the website figure because it looks more official. **Stop.** The two sources conflict, so
neither figure enters the offer record as confirmed. The handoff stops, the conflict is written
down as an unconfirmed fact with both sources, and the owner is asked which figure is right.
Ads that repeat either figure stay unwritten until the answer lands.

## 5. Links

- Engine routing and precedence: `86-ultimate-funnel-ai/SKILL.md` and `INSTRUCTIONS.md`.
- Offer facts job: `55-product-bio/` (which-skill row `offer_facts`).
- Access doors are reported, never called for work: Skills 36 and 5, and the funnel and page
  lists of Skill 29, per the which-skill table in `86-ultimate-funnel-ai/INSTRUCTIONS.md`.
