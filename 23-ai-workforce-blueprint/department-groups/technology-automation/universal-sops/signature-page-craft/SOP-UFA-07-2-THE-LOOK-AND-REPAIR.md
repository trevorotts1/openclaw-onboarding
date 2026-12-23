# SOP-UFA-07, PAGE 2: THE LOOK AND REPAIR

**Cluster:** Signature Page Craft (`universal-sops/signature-page-craft/`)
**Owner:** web-development/conversion-rate-optimization-cro-specialist
**Owner's role file:** `23-ai-workforce-blueprint/templates/role-library/web-development/conversion-rate-optimization-cro-specialist.md`
**Builds and repairs:** web-development/landing-page-specialist. The owner of this page reviews and never builds.
**The standard:** `71-blackceo-signature-page/references/visual-standard.md`. It is the only one. This page does not restate it.
**Next page:** `SOP-UFA-07-3-VERSION-B-AND-LEARNING.md`

---

## Steps

Run the commands in the `71-blackceo-signature-page/` folder.

1. **Check that you may review.** You did not build this page and you are in a session of your
   own. If either is untrue, hand the review to someone for whom both are true.
2. **Check the measured report.** Handoff 03-b brings it. A page that fails a measurement goes
   back before anyone looks at it.
3. **Prove you can see.** Make the packet with `python3 scripts/visual_check.py packet` and take
   the sight test with `python3 scripts/visual_check.py sight-test`. If it fails, write "no model
   here can see pictures" and stop. No score from a session that cannot see is accepted.
4. **Look and score.** Open the standard and score its lines in its order, by its own pass rule.
   Every score has a reason that names a place on the page.
5. **Send back what failed.** `python3 scripts/visual_repair.py <run_dir>` runs the rounds. Each
   failing line gets one allowed repair, and the landing-page specialist makes it. The words of
   the page never change in a repair. A new paid picture needs its own recorded approval.
6. **Look again, only at what failed.** Three rounds at most.
7. **Look once more when it is installed.** The same command with `--live` looks at the two
   pictures taken of the installed page.

## Required record

`private/visual-check/<stage>/result.json` with the scores, and
`private/repairs/<stage>/report.json` with each repair and the proof that the words did not
change. Both name the revision that was looked at.

## Handoffs

| Id | To (one owner) | Evidence handed over | Stop when |
| --- | --- | --- | --- |
| 07-b | web-development/landing-page-specialist | The failing lines by number, the place of each on the page, and the round | This was the third round |
| 07-c | web-development/landing-page-specialist | The passing result for this exact revision, so that it may be installed | The page changed after the look |

## Stopping rule

Three failed rounds means blocked. The stage card says so, names the lines that still fail, and
goes to the landing-page specialist and the client. A page never passes because the rounds ran
out, because it is late, or because the client likes it. A page changed after its look has no look.

## Failing example

After the third round one line still fails. The reviewer, who also moved the button while waiting,
raises that score by a point "because it is nearly there" and passes the page.

This fails twice: the reviewer repaired the page, and a score was raised to end the work. What
should have happened: the repair stays with the landing-page specialist, the page is marked
blocked with that one line named, and a person decides what to change next.

## Where the detail lives

`71-blackceo-signature-page/references/visual-standard.md` (the standard) and
`71-blackceo-signature-page/references/design-system-2.md` (the rounds and the allowed repairs).
