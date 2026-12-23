# SOP-UFA-07B: The look and repair

**Cluster:** Signature-Page-Craft (`universal-sops/signature-page-craft/`)
**Procedure:** UFA-07, part 2 of 3 — page design and conversion review
**Owner role:** `web-development` / `conversion-rate-optimization-cro-specialist` (one owner; the
reviewer, who never builds)
**Repairs:** `web-development` / `landing-page-specialist` (the one who built the page repairs it)
**Hands in from:** SOP-UFA-07A (the chosen look) and the built page revision
**Hands to:** SOP-UFA-03 (install and publish), only on a passed look

The written standard for how a page looks lives in Skill 71:
`71-blackceo-signature-page/references/visual-standard.md` (the same words as data in
`references/visual-standard.json`). This page points at it and repeats none of it. Skill 71's
`scripts/visual_check.py` applies it; this page states who does what around that script.

---

## 1. Owner, record and stop

- **Owner:** the conversion-rate-optimization specialist owns the look. The landing-page
  specialist repairs; the repairer never scores their own repair.
- **Required record:** the look receipt for the run — its status, round, average, failing lines
  and automatic fails, and the file and digest of Skill 71's own result file — carried on the
  page revision so a page that still needs its look cannot be offered as finished.
- **Stopping rule:** the look stops, and the page does not advance, when the reviewer is the
  builder or is unknown, when the reviewer cannot read the sight test picture (no sight), when
  a receipt is refused, or when three rounds have failed — the page is then **blocked**, the
  owner is told in plain words which lines kept failing, and nothing is published from it.

## 2. Procedure

1. The builder makes the packet with Skill 71's script (`packet`): pictures of the built page
   at phone and desktop widths, the plan and the ad brief where there is one, and a fresh
   sight test picture. The reviewer works in a different session from the builder.
2. The reviewer takes the sight test first, then scores the pictures against the written
   standard and writes the review receipts the script reads. A score with no reason, or a
   reason with no place on the page, is refused by the script itself.
3. `verify` applies the pass rule from the standard and writes the result beside the packet.
   Until it passes, the page revision carries `needs_look` and is not offered as finished.
4. On a fail, the landing-page specialist repairs only the named failing lines and the round
   is looked at again. Three failed rounds block the page: the look receipt records `blocked`,
   the owner is told, and the choice of remedy (a different look from part 1, new pictures, or
   stopping) is the owner's, recorded with the block.
5. After Skill 6 installs the page, the live look runs on the installed page's own pictures
   before the publish yes is asked for.

## 3. Evidence

- The look receipt on the page revision, checked against its shape, with Skill 71's result
  file named by path and digest.
- The review receipts of a session that is not the builder's, matching the packet's pictures
  exactly; a changed picture voids the look taken from it.

## 4. Failing example

The builder's own session scores the page, the average clears the bar, and the page goes to
publish. **Stop.** A builder never checks their own work, so that receipt proves nothing: the
look is refused, the page stays `needs_look`, and an independent reviewer takes a fresh packet
before the page moves anywhere.

## 5. Links

- The standard and its commands: `71-blackceo-signature-page/references/visual-standard.md`.
- The cluster: `universal-sops/signature-page-craft/README.md` (linked, never edited here).
- Before: `SOP-UFA-07A-CHOOSE-THE-LOOK.md`. After a pass: install and publish per
  `universal-sops/funnel-optimization/SOP-UFA-03-PAGES-IN-CONVERT-AND-FLOW.md`.
