# Role library import plan (F59)

How the Skill 86 procedures reach a client's box and that box's Command Center without losing
anything the client wrote. This is a plan for a person to follow. Nothing in Skill 86 runs it.

No department and no role is added. The nine roles below exist already.

## One authoritative source

| What | The one source | What every other copy is |
| --- | --- | --- |
| A procedure page, UFA-01 to UFA-06 | `23-ai-workforce-blueprint/department-groups/marketing-growth/universal-sops/funnel-optimization/` | A link in `universal-sops/funnel-optimization/` |
| A procedure page, UFA-07 | `23-ai-workforce-blueprint/department-groups/technology-automation/universal-sops/signature-page-craft/` | A link in `universal-sops/signature-page-craft/` |
| Which role uses which procedure | the Skill 86 entry of `23-ai-workforce-blueprint/skill-department-map.json` | The stamped "Skills You Operate" part of each role file |
| A role | `23-ai-workforce-blueprint/templates/role-library/<department>/<role>.md` | The role's `how-to.md` on the box, and its rows in Command Center |
| What the client wrote | `owner-procedures.md` in the department's folder on that box | Nothing. It has no other copy, so back it up |

A copy is never edited. Change the source, then let the updater bring it.

## The roles and their procedures

| Role | Role file | Procedure it owns |
| --- | --- | --- |
| marketing/funnel-strategist | `23-ai-workforce-blueprint/templates/role-library/marketing/funnel-strategist.md` | `universal-sops/funnel-optimization/SOP-UFA-01-CAMPAIGN-SETUP.md` |
| paid-advertisement/facebook-instagram-ad-run-producer | `23-ai-workforce-blueprint/templates/role-library/paid-advertisement/facebook-instagram-ad-run-producer.md` | `universal-sops/funnel-optimization/SOP-UFA-02-ADS-AND-PAID-LAUNCH.md` |
| web-development/landing-page-specialist | `23-ai-workforce-blueprint/templates/role-library/web-development/landing-page-specialist.md` | `universal-sops/funnel-optimization/SOP-UFA-03-PAGES-IN-CONVERT-AND-FLOW.md` |
| crm/automation-workflow-specialist | `23-ai-workforce-blueprint/templates/role-library/crm/automation-workflow-specialist.md` | `universal-sops/funnel-optimization/SOP-UFA-04-FORMS-TAGS-AND-WORKFLOWS.md` |
| marketing/marketing-analytics-specialist | `23-ai-workforce-blueprint/templates/role-library/marketing/marketing-analytics-specialist.md` | `universal-sops/funnel-optimization/SOP-UFA-05-TRACKING-TESTS-AND-WEEKLY-REPORT.md` |
| funnels/funnel-qa-conversion-verification-specialist | `23-ai-workforce-blueprint/templates/role-library/funnels/funnel-qa-conversion-verification-specialist.md` | `universal-sops/funnel-optimization/SOP-UFA-06-ALERTS-UNDO-AND-RECOVERY.md` |
| web-development/conversion-rate-optimization-cro-specialist | `23-ai-workforce-blueprint/templates/role-library/web-development/conversion-rate-optimization-cro-specialist.md` | `universal-sops/signature-page-craft/SOP-UFA-07-1-CHOOSE-THE-LOOK.md` and the two pages after it |
| marketing/conversion-copywriter | `23-ai-workforce-blueprint/templates/role-library/marketing/conversion-copywriter.md` | None. Writes words inside UFA-02 and UFA-03 |
| graphics/ad-creative-specialist | `23-ai-workforce-blueprint/templates/role-library/graphics/ad-creative-specialist.md` | None. Makes pictures inside UFA-02 |

## What the import does, and what it does not do

Command Center reads role files with `POST /api/sops/import-role-library`. It reads only
`how-to.md` files of roles below the departments folder. It adds or updates rows it made itself
(`source` is `role-library`), in one transaction, and leaves alone every row without that source.
A row that holds fuller steps than the file keeps them.

It does **not** read `universal-sops/`. So the UFA pages do not become rows of their own. A
specialist reaches them through the "Skills You Operate" part of the role's `how-to.md`, which
names `universal-sops/funnel-optimization/`, and opens the page from the box's skills folder.

It has a pruning switch: with `prune_missing` true it takes away role-library rows whose file is
gone. **This plan never uses it.** A box may hold roles this release does not know.

## The plan, for one box

A person who may write to that box does this, after the release is merged and tested.

1. **Back up.** Copy the departments folder and the Command Center database to a dated folder. Note
   how many procedure rows have no source; that is the client's own work.
2. **Look for client lines.** For each of the nine roles the box has, compare its `how-to.md` with
   the role file of the version it was made from. Lines the client added go into the
   department's `owner-procedures.md`, which updates do not replace. A role the client declined
   stays absent.
3. **Update by the numbered path.** Run the normal updater (`update-skills.sh`). It finds the
   numbered folder `86-ultimate-funnel-ai` by itself. It replaces the numbered folders it ships and
   `universal-sops/`, so nothing of the client's may live in either. A numbered folder the client
   made is left alone.
4. **Refresh the roles.** The updater's own role refresh rewrites only `how-to.md` of roles whose
   library text changed. Check that the nine files name `universal-sops/funnel-optimization/`.
5. **Check the folder first.** `GET /api/sops/import-role-library` says which departments folder it
   would read and writes nothing. If that is not this client's folder, stop.
6. **Import without pruning.** Send `POST /api/sops/import-role-library` with this body, or run
   `npm run db:import:role-library` in the Command Center folder without `--prune`:

   ```json
   {"departments_path": "<the folder the check named>", "prune_missing": false}
   ```

   When the box has a `CRON_SECRET`, send it as an `Authorization: Bearer` header, for the check in
   step 5 too. Never put it in the address and never print it.
7. **Prove it.** The answer must say `pruned: 0`. The number of rows without a source must equal the
   number from step 1. Open one of the nine roles in Command Center and follow it to its UFA page.
8. **Import once more.** The second answer must report nothing inserted and nothing updated.

## Required record

The backup's place and time, the two counts of rows without a source, the check's folder, both
import answers, and the list of client lines moved in step 2 (or "none").

## Stopping rule

Stop when the check names another folder, when the count of rows without a source changes, when
`pruned` is not 0, or when a client line has no place yet. To go back, restore the database copy and
the departments folder of step 1; the skill folder goes back by the updater's own rollback.

## Failing example

To tidy up, someone sends the import with `prune_missing` true from a folder that holds only the
marketing department. Every role-library row of the other departments is taken away in one go. What
should have happened: `prune_missing` stays false, the check in step 5 shows the wrong folder, and
nothing is sent.
