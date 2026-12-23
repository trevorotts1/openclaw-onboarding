# SOP-UFA-02: Ads tied to promises, and the paid launch gate

**Cluster:** Funnel-Optimization (`universal-sops/funnel-optimization/`)
**Owner role:** `paid-advertisement` / `facebook-instagram-ad-run-producer` (one owner)
**Hands in from:** UFA-01 (confirmed offer and mapped promises)
**Hands to:** UFA-03 (pages), and the paid launch itself only through the gate below

---

## 1. Owner, record and stop

- **Owner:** the ad-run producer owns this handoff. Skill 48 writes the batches; the producer
  proves the draft that reaches the ad account is the approved one.
- **Required record:** one creative record per approved ad (approved text, headline, overlay,
  promise id, destinations), the compatible-combination list for its promise, the picture
  records for any picture the ad carries, and the owner's paid-launch yes.
- **Stopping rule:** stop before drafting or launching when any word, headline or overlay in the
  draft differs from the approved creative, when the headline, text and picture do not come from
  creatives that share one promise, when a picture has no stored record, or when the paid-launch
  yes is missing, expired or for a different amount, object or revision.

## 2. Procedure

1. Take the batch of ten from Skill 48 (`universal-sops/fb-ad-craft/` governs how it is made;
   this procedure never edits it). The owner picks; the picks become creative records tied to
   their promise ids from UFA-01.
2. Make pictures only through the paid picture job, only with a recorded paid-asset yes for that
   picture, and store each finished picture before it is combined with words.
3. Draft the ads into the ad account exactly as approved. Read the draft back and compare it
   word for word with the creative records: approved text, headline, overlay and image identity.
4. Launch only when the paid-launch yes covers this action, this object, this revision and this
   amount at this moment. Ask again at the moment of action; an old yes does not carry.
5. Read delivery back after launch and hand the live delivery state to UFA-05. A finished build
   with no live ad is recorded as exactly that, never as launched.

## 3. Evidence

- The creative records, each checked against the creative contract, with `image` null only until
  the picture is made and stored.
- The combination check: every headline, text and picture pairing keeps one promise.
- The draft read-back receipt naming the same creative ids and revisions that were approved.
- The paid-launch approval the launch relied on, with its amount and expiry.

## 4. Failing example

The draft in the ad account carries a headline one word shorter than the approved creative,
because the platform trimmed it on save. **Stop; do not launch.** Today's draft is not the
approved creative, so launching it would spend against words the owner never approved. The
producer records the mismatch, fixes the draft or sends the creative back for re-approval, and
only a draft that reads back word-identical may launch.

## 5. Links

- How the batch, texts and briefs are made: `universal-sops/fb-ad-craft/` (Skill 48). Linked,
  never edited here.
- Picture direction, model choice and the one paid job: Skills 45, 66 and 74, per the
  which-skill table in `86-ultimate-funnel-ai/INSTRUCTIONS.md`.
