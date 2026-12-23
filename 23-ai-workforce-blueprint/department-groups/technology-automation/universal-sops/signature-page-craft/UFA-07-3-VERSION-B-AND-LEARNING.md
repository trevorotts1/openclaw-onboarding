# UFA-07, PAGE 3: VERSION B AND LEARNING

**Cluster:** `universal-sops/signature-page-craft/`, linked from `universal-sops/funnel-optimization/`
**Owner:** `web-development/conversion-rate-optimization-cro-specialist`, who chooses the idea and reads the result and never builds
**Builds and repairs:** `web-development/landing-page-specialist` (UFA-03)
**The standard:** `71-blackceo-signature-page/references/visual-standard.md`. Read it there. Both versions are looked at by it. This page does not restate it.
**Required record:** `version-b.json`, `version-b-diff.json`, the `decision`, and one line in the client's learning ledger

## Before you start

- Version A passed its measured checks and its look.
- 05-E, when an earlier test ended: its decision.

## Steps

1. Choose exactly one idea. The list, B0 to B8, is in `shared-utils/signature_launch/design/version_b/README.md`. A page's first test is B0, the second angle. After that the ledger offers the next idea, from this client's own results only.
2. Write one reason in one sentence, and the one number the idea should move.
3. Check what the idea needs. A new picture needs the owner's paid-picture approval. A proof strip needs real proof. Every word must already be approved copy. Save the approved words for this page as `page/<page_key>/version-b-changes.json` (the changes object of the Version B README) and the approved lines as `page/<page_key>/version-b-approved-copy.md` in the run folder before step 4.
4. Hand the idea over to be built (07-3-A). The builder uses `page.build_version_b`. Everything outside the idea stays as it was, and `version-b-diff.json` proves it.

   Run it from the skill folder `86-ultimate-funnel-ai/`, as `INSTALL.md` places it:

   ```bash
   python3 -m ufa.campaign.commands.run --client <id> --run <id> --action page.build_version_b --inputs-file version-b-inputs.json
   ```

   Inputs: `page_key`, `from_revision`, `idea`, `reason`, `number_to_move`, `picture_approval_id`.

   The target is Version B of the page, `{"kind": "page", "id": "<run id>:<page_key>:B"}`, which
   the command works out from the inputs. It prints the Result as one JSON line and exits `0` done
   or waiting, `3` refused, `4` failed. When the idea makes one paid picture, add `--approval <id>`.
5. Take Version B through the same measured checks and the same look as Version A (UFA-07, page 2).
6. When both have passed, hand the pair over for the test (07-3-B). UFA-05 registers it. UFA-03 starts the split inside Convert & Flow through Skill 6, on the owner's yes.
7. Read the result from the `decision`, never from the numbers on a screen:

| Result | What you do |
|---|---|
| `wait` | Nothing. The test goes on. |
| `repair` | Find the fault it names first. The numbers do not count until it is fixed. |
| `keep_a` | Keep Version A. The idea did not help here. |
| `inconclusive` | Keep Version A and say that nobody won. |
| `recommend_b` | Recommend Version B to the owner. Nothing switches without the owner's yes. |

8. A decided test writes one line in this client's own ledger. Offer the owner one next idea with its reason, and wait for a yes.

## Required record

`version-b.json` holds the idea, the reason and the number. `version-b-diff.json` shows that only the
idea changed. The `decision` holds the numbers. A ledger line comes only from a decision with
numbers, and it never leaves this client's machine.

## Hand-offs

| No. | What | To | Evidence | Stop |
|---|---|---|---|---|
| 07-3-A | One idea and its reason, to be built | UFA-03, `web-development/landing-page-specialist` | The idea, the reason and the number, written down | Two ideas, or words that are not approved |
| 07-3-B | A pair that is ready to test | UFA-05, `marketing/marketing-analytics-specialist` | `version-b-diff.json`, and a passed look for each version | Either version failed, or more than the idea changed |
| 07-3-C | The result and one next idea | The owner | The `decision`, and the owner's yes or no | No yes: the live page stays as it is |
| 07-3-D | The owner's choice, to finish the split | UFA-03, `web-development/landing-page-specialist` | The `decision` and the owner's yes to finish | The result is `wait` or `repair` |

## Stopping rule

Stop when there is more than one idea, when either version has not passed, or when the decision is
not one of the last three in the table. A look, a feeling or a comment never ends a test.

## One failing example

Version B gets a new headline angle and, while the page is open, a new layout too. It wins.

**Expected result: stop before the test.** Two things changed, so nobody could say which one won.
The diff names a change outside the idea and the pair is not offered. Undo the layout and build
Version B with the one idea.
