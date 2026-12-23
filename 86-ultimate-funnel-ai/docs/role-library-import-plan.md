# Role-library import plan (non-pruning)

Skill 86's seven operating procedures (UFA-01 to UFA-07) do not replace any role's own
how-to file. This plan covers the one import that carries the role library into Command
Center, so a client box gains the specialists' current procedures without losing work the
client wrote themselves. It is a plan to run on a box after an update, by the operator.
Nothing in this build runs it live.

## What the import does and does not do

- Command Center's role-library import (`POST /api/sops/import-role-library`, documented in
  that repository's `docs/SOP-LAYERS.md`) upserts one SOP row per role-library role, keyed
  `role-library:<dept>/<role>`, with `source = 'role-library'`.
- It never deletes or rewrites a client-authored SOP: rows with `source` unset (starter,
  hand-authored, learning-loop and auto-research work) are untouched, and a slug already
  owned by such a row is skipped, never taken over.
- Pruning is opt-in and stays off here: `prune_missing: false`. With pruning off, a role
  that disappears from disk leaves its old row alone; nothing is soft-deleted by this import.
- The UFA procedures themselves travel a different path: they live in the `universal-sops`
  tree and arrive with the numbered updater (below). This import is how the roles that own
  them receive their matching library rows. The generic department starter library alone
  does not update specialists, so the import below is the step that reaches them.

## Steps

1. **Update by the numbered path first.** Run the box's weekly updater
   (`update-skills.sh` from the onboarding package). It replaces the numbered skill folder
   `86-ultimate-funnel-ai/` and refreshes the whole `universal-sops/` tree, so
   `universal-sops/funnel-optimization/` and the three UFA-07 pages in
   `universal-sops/signature-page-craft/` land with their links intact. No wave list edits
   are needed: the folders are numbered, and the updater copies numbered folders.
2. **Preview without writing.** `GET /api/sops/import-role-library` reports the departments
   path it would scan. Confirm it names this box's departments tree. If it names somewhere
   else, stop and fix the path (the `departments_path` argument, the `ROLE_LIBRARY_PATH`
   setting, or the workspace departments folder, in that order).
3. **Import with pruning off.**
   `POST /api/sops/import-role-library` with `{ "prune_missing": false }`.
   The CLI form is `npm run db:import:role-library [departmentsPath]` — never with its
   `--prune` flag for this plan.
4. **Verify.** Re-running the import changes nothing the second time (same slugs, same
   rows). Spot-check two things: a client-authored SOP still reads exactly as the client
   left it, and each UFA-01 to UFA-07 owner role now resolves to its library row.
5. **Record.** Keep the import receipt (when, which path, row count before and after) beside
   the box's install record. A green import receipt alone never proves a campaign works;
   Trevor's live testing is still the proof.

## Rollback

- Restore the previous `86-ultimate-funnel-ai/` folder and the previous `universal-sops/`
  tree, then re-run step 3 with pruning still off against the restored departments tree.
  Rows this import wrote are `role-library` rows: re-importing the older tree puts them
  back. Client-authored rows were never touched, so there is nothing of the client's to
  restore.
- Never roll back by enabling pruning, and never delete rows by hand to "clean up" after
  this import.

## Stop conditions

Stop and report instead of importing when the preview names the wrong path, when a slug the
import would write is already owned by a client-authored row (that row wins; the library
copy is skipped and the skip is reported), or when the box's Command Center predates the
import route. An older Command Center means the view is unavailable once, said plainly, and
the procedures still work from disk.
