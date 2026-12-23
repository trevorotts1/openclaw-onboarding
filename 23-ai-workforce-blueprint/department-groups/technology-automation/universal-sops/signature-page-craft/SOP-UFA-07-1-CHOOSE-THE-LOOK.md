# SOP-UFA-07, PAGE 1: CHOOSE THE LOOK

**Cluster:** Signature Page Craft (`universal-sops/signature-page-craft/`)
**Owner:** web-development/conversion-rate-optimization-cro-specialist
**Owner's role file:** `23-ai-workforce-blueprint/templates/role-library/web-development/conversion-rate-optimization-cro-specialist.md`
**Builds and repairs:** web-development/landing-page-specialist. The owner of this page reviews and never builds.
**Next page:** `SOP-UFA-07-2-THE-LOOK-AND-REPAIR.md`

---

## Steps

1. **Take the brief.** Handoff 03-a brings the promise, the visitor's temperature, the brand file,
   the intake and the client's answers.
2. **Put the client first.** A style the client picked and fonts the client supplied win over
   every suggestion. Colours come from the client's brand and are never changed here.
3. **Let the rules pick.** From the repository or skills folder run
   `python3 shared-utils/signature_launch/design/recipes/recipes.py --brand brand.json --intake intake.json --answers client-answers.json --last-layout <id>`.
   It names one art direction of the eight and one layout of the ten, each with one sentence of
   reason. Give it the layout of this client's last page: the same one is not used twice in a row
   while another fits.
4. **Handle a refusal.** `REFUSED:` means something is missing. Get that one thing. Never pick by
   hand to get past it.
5. **Check borrowed fonts.** When the fonts were worked out and not supplied, one named reviewer
   says yes or no to them before anyone builds.
6. **Show the client.** The landing-page specialist makes one Design Board per page from the
   page's real pictures (`71-blackceo-signature-page/references/design-board.md`). Show it with
   the two sentences of reason. Record the client's yes with
   `python3 scripts/design_board.py approve` in the Skill 71 folder.

## Required record

The art direction and the layout with their two reasons, kept with the run; the named reviewer's
answer when fonts were worked out; and the client's recorded approval of the Design Board. After
the build, `responsive-html/design-record.json` must name the same direction and the same layout.

## Handoffs

| Id | To (one owner) | Evidence handed over | Stop when |
| --- | --- | --- | --- |
| 07-a | web-development/landing-page-specialist | The chosen direction and layout, the two reasons and the approved board | The client's approval is missing or belongs to an older board |

## Stopping rule

Stop when the rules refuse, when a needed picture does not exist yet, or when the client says no
to the board. After a no, change what the client named and show the board again. Nothing is built
on a board without a yes.

## Failing example

The client's last page used the `cover-story` layout and did well. The reviewer skips the rules,
picks `cover-story` again and tells the builder to start; the board can follow later.

This fails twice: the choice has no recorded reason, and the client never saw it. What should have
happened: the last layout is given to the command, the answer comes with its reason, and the board
is approved before the build starts.

## Where the detail lives

`shared-utils/signature_launch/design/art_direction/` (the directions),
`shared-utils/signature_launch/design/recipes/` (the layouts) and
`71-blackceo-signature-page/references/design-system-2.md` (the order of the work).
