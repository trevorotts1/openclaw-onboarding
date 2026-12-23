# UFA-07, PAGE 2: THE LOOK AND REPAIR

**Cluster:** `universal-sops/signature-page-craft/`
**Owner:** `web-development/conversion-rate-optimization-cro-specialist`, who reviews and never builds
**Builds and repairs:** `web-development/landing-page-specialist` (UFA-03)
**The standard:** `71-blackceo-signature-page/references/visual-standard.md`. Read it there before every look: what is scored, how, and what passes. This page does not restate it.
**Required record:** the look's `packet.json`, `sight-test.json`, `result.json` and one `round-N.json` for each round, with the repair `report.json`

## Before you start

- 03-A: a built page that passes its measured checks, and its look packet.
- You did not build this page, and you are in a different session from the one that did.

## Steps

1. Take the sight test. Read the code word off its picture and type back what you see. If you cannot read it, say so. Never guess, and never ask the builder for the word.
2. Look at the pictures in the packet and score them by the standard. Write one receipt for each look, and give every score its reason and its place on the page.
3. Let the check work out the result: `71-blackceo-signature-page/scripts/visual_check.py verify`. Do not decide it yourself.
4. If it passed, hand the page on (07-2-B).
5. If it failed, hand over the exact failing lines (07-2-A). The landing-page specialist repairs through `71-blackceo-signature-page/scripts/visual_repair.py`. Each failing line gets one allowed repair:
   - use another section design that holds the same words and pictures;
   - move one design value by one step;
   - move a picture's crop;
   - change the section's ground;
   - remake a picture, only with the owner's paid-picture approval.
6. The approved words never change in a repair. After it, look again at the lines that failed.
7. After the page is installed, the same look is taken on the pictures of the installed page.

## Three rounds, then blocked

There are at most three rounds. **Blocked** means the third round still failed. The page stays a
draft. It is not installed, published or offered, and running out of rounds is never a pass.

These are told:

- the landing-page specialist, with the exact lines still failing;
- the stage card, which reads blocked;
- the owner, in plain words: what is still wrong, and what is needed to go on.

A person then decides what changes, for example a new picture or another layout. That makes a new
page revision, which starts again at round one.

## Required record

The packet holds the pictures and their marks. The sight test holds the word read back. The result
names the reviewer and any failing line. Each round and the repair report say what was changed.

## Hand-offs

| No. | What | To | Evidence | Stop |
|---|---|---|---|---|
| 07-2-A | The failing lines, to be repaired | UFA-03, `web-development/landing-page-specialist` | `result.json` with each line and its reason | The third round failed |
| 07-2-B | The passed page, to be installed | UFA-03, `web-development/landing-page-specialist` | `result.json` reading passed for this page revision | The page changed after the look |
| 07-2-C | A blocked page, to be decided on | The owner | The last `round-N.json` and the repair report | No decision: the page stays a draft |

## Stopping rule

Stop when the sight test is missing or wrong. Say that nobody here could see the page, and record no
score. Stop when the reviewer is the builder. Stop after the third round.

## One failing example

Round three ends with one line still failing. It is late, the owner is waiting and the page "looks
fine", so it is marked passed and installed.

**Expected result: stop.** The page is blocked. The landing-page specialist gets the line, the card
reads blocked, and the owner is told what is wrong and asked how to go on.
