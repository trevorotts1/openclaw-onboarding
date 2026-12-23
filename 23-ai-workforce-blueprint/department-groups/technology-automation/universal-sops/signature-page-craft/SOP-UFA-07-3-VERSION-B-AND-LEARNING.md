# SOP-UFA-07, PAGE 3: VERSION B AND LEARNING

**Cluster:** Signature Page Craft (`universal-sops/signature-page-craft/`), also reached from `universal-sops/funnel-optimization/`
**Owner:** web-development/conversion-rate-optimization-cro-specialist
**Owner's role file:** `23-ai-workforce-blueprint/templates/role-library/web-development/conversion-rate-optimization-cro-specialist.md`
**Builds and repairs:** web-development/landing-page-specialist. The owner of this page chooses the idea, reviews and never builds.
**Before this page:** `SOP-UFA-07-2-THE-LOOK-AND-REPAIR.md`; Version A has passed there

---

## Steps

1. **Read what was learned.** Open this client's own learning ledger. An idea already tested
   on the same kind of page with the same visitor temperature is not tried there again. With
   nothing learned yet, begin with idea `B0`.
2. **Choose one idea.** Take exactly one from the list `B0` to `B8` in
   `shared-utils/signature_launch/design/version_b/README.md`. Write one sentence that says why it
   should help this visitor, and name the one number it should move.
3. **Hand it over to be built.** In the `71-blackceo-signature-page/` folder the landing-page
   specialist runs
   `python3 scripts/build_version_b.py <run_dir> --idea B0 --reason "<sentence>" --number-to-move "<number>" --design-system 2`.
   The words the idea needs go in with it (`--changes`, `--claim`, `--form-headline` or
   `--button-label`). A new word that is not approved copy is refused.
4. **Check that only one thing changed.** Read `version-b-diff.json`. Anything changed outside the
   named idea means no test.
5. **Pass Version B like Version A.** Same measured checks, same look, same pass rule: go through
   `SOP-UFA-07-2-THE-LOOK-AND-REPAIR.md` with it.
6. **Have it registered.** The analytics specialist registers the test before it starts
   (`universal-sops/funnel-optimization/SOP-UFA-05-TRACKING-TESTS-AND-WEEKLY-REPORT.md`). The split
   runs only inside Convert & Flow
   (`universal-sops/funnel-optimization/SOP-UFA-03-PAGES-IN-CONVERT-AND-FLOW.md`).
7. **Learn from the number.** Take the result from the Decision record that comes back in handoff
   05-a, and from nothing else. Add that whole record to the ledger, unchanged, whether the
   idea won or lost; a record without a number verdict is refused. A winner becomes the new
   Version A and the next idea is tried against it.

## Required record

`version-b.json` (the idea, the reason, the number, what stayed the same), `version-b-diff.json`,
Version B's own passing look, and one line in this client's learning ledger: the Decision record
itself.

## Handoffs

| Id | To (one owner) | Evidence handed over | Stop when |
| --- | --- | --- | --- |
| 07-d | web-development/landing-page-specialist | The one idea, the reason, the number to move and the approved words it may use | There is more than one idea, or a word is not approved |
| 07-e | marketing/marketing-analytics-specialist | `version-b.json`, its diff and the passing look of both versions | Either version has no passing look |

## Stopping rule

Stop when anything outside the named idea differs, when either version has not passed, or when the Decision
says to wait. "Inconclusive" is an answer: keep Version A and choose another idea. Lessons stay
with the client they came from; they are never carried to another client.

## Failing example

Version B gets a new headline and also a new picture, because both "felt weak". B wins. The
reviewer writes: "new headline works".

This fails. Two things changed, so nobody knows which one won, and the next page is built
on a lesson that was never shown. What should have happened: the headline is tested first against the same
picture, its result is written down, and the picture becomes the next idea.

## Where the detail lives

`shared-utils/signature_launch/design/version_b/README.md` (the ideas and the builder) and
`shared-utils/signature_launch/design/learning/README.md` (the ledger).
