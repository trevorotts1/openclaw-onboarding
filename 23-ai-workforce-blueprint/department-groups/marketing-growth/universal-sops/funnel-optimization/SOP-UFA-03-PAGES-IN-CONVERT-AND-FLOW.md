# SOP-UFA-03: Pages inside Convert & Flow — build, install as a draft, publish on the owner's yes, audience pages, the main address and the split test

**Cluster:** Funnel-Optimization (`universal-sops/funnel-optimization/`)
**Owner role:** `web-development` / `landing-page-specialist` (one owner)
**Hands in from:** UFA-01 promises, UFA-02 approved ads
**Hands to:** UFA-04 (the form on the page) and UFA-05 (counting), once the page is published

---

## 1. Owner, record and stop

- **Owner:** the landing-page specialist owns this handoff. Skill 71 builds the page, Skill 6
  installs and publishes it, and this owner proves both happened to the approved revision.
- **Required record:** one page revision per version (stored HTML file, paste-ready file,
  pictures, copy revision, creative ids, form id, design record and look receipt), the
  destination holding every audience page with its own Convert & Flow address and its two
  versions, and the owner's publish yes.
- **Stopping rule:** stop before publishing when there is no current publish yes for this exact
  page revision, when the installed draft is not the examined revision, or when the look has
  not passed for a page that needs one. Stop before splitting traffic when the page is not
  published, or when the test covers any page other than its own.

## 2. Procedure

1. Build the page with Skill 71 (multi-step funnels stay with Skill 49) from the ad match brief,
   so the first section repeats the ad's promise in the ad's own words. Page design and the look
   are governed by UFA-07 in the `signature-page-craft` cluster; this procedure states the
   handoff, not the design rules.
2. Install the page into Convert & Flow as a draft through Skill 6. Read the draft back and
   prove it is the revision that was examined and looked at.
3. For a set of audience pages, give each page its own address in the destination, its rules
   (the approved audience tag among them) and its two stored versions. The main address carries
   the one fixed chooser script; a click arrives with its labels and is sent to the page its
   rules fit, or to the approved default, marked as the default.
4. Publish only on the owner's publish yes for this page at this revision, asked again at the
   moment of action. An unpublished page takes no traffic, whatever its rules say.
5. Start a split test only from the registered experiment for this one page: fixed before the
   first visitor, between its two stored versions, switched through Convert & Flow's own split
   step with its traffic-routing yes. Only a running test sends any of this page's visitors to
   version B, and no other page's visitors are ever split by it.

## 3. Evidence

- The page revision records and the destination record, naming page ids, revisions and states.
- The installed-draft read-back and, after publishing, the published address.
- The publish yes the publish relied on, and the copied decision where Skill 6's gate reads it.
- For a running test: the experiment record and the split step's read-back numbers.

## 4. Failing example

The owner said yes to publishing yesterday's revision, and the page was repaired this morning.
**Stop; do not publish.** The yes covers the revision the owner saw, not this one. The repaired
page goes back through its look, the owner is shown the new revision, and publishing waits for
a yes that names it.

## 5. Links

- Page build and look: `universal-sops/signature-page-craft/` (Skill 71) and UFA-07. Linked,
  never edited here.
- Multi-step funnels: `universal-sops/funnel-craft/` (Skill 49). Linked, never edited here.
- Install, publish gate and the split step: Skill 6 (`06-ghl-install-pages/`), reached only
  through the engine actions in `86-ultimate-funnel-ai/INSTRUCTIONS.md`.
