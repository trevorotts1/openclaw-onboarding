# Role library import plan (Skill 86)

How the roles that run UFA-01 to UFA-07 reach a box that already has a workforce, and its
Command Center, without losing anything the client wrote.

**This is a plan. Nothing in it has been run.** Each box needs the owner's word first, and one
person who carries it out.

## What reaches a box, and what it can touch

| Step | What it changes | What it never changes |
|---|---|---|
| The numbered updater (`update-skills.sh`) | The skill folders and `universal-sops/` | The client's workspace files, except the next row |
| Role refresh (`refresh-stale-roles.py --apply`, run by the updater) | `how-to.md` of a role whose library text changed. It writes the new text over the old one and **keeps no copy** | `IDENTITY.md`, `SOUL.md`, `MEMORY.md`, `HEARTBEAT.md`, and a department the client declined |
| Role library import into Command Center | Rows of the `sops` table with `source='role-library'`, matched by department and role | Rows the client or the owner wrote. Their `source` is different, and the import skips them |

So the one place where client work can be lost is a `how-to.md` the client edited. The steps below
save it first. The updater refreshes these nine roles once their library pages list Skill 86:

- `marketing/funnel-strategist`
- `marketing/conversion-copywriter`
- `marketing/marketing-analytics-specialist`
- `paid-advertisement/facebook-instagram-ad-run-producer`
- `web-development/landing-page-specialist`
- `web-development/conversion-rate-optimization-cro-specialist`
- `graphics/ad-creative-specialist`
- `crm/automation-workflow-specialist`
- `funnels/funnel-qa-conversion-verification-specialist`

No department and no role is added. A role the client does not have is left out and reported.

## Before the update

1. Set four names in the shell: `DEPARTMENTS`, the client's departments folder; `SAVED`, a new, empty
   folder outside the workspace and outside the skills folder; `DATABASE`, Command Center's database
   file; and `COMMAND_CENTER`, its address on this box.
2. Copy every `how-to.md` and `owner-procedures.md` there, with its folder:

   ```bash
   (cd "$DEPARTMENTS" && find . \( -name how-to.md -o -name owner-procedures.md \) -print0 | tar --null -T - -cf -) | tar -xf - -C "$SAVED"
   (cd "$DEPARTMENTS" && find . -name how-to.md | wc -l) && (cd "$SAVED" && find . -name how-to.md | wc -l)
   ```

   The two counts must be equal and above nought.
3. In Command Center's folder, back up its database with `npm run db:backup`. If `DATABASE_PATH` is
   set, that command does not back up the live file: stop Command Center, copy the file
   `DATABASE_PATH` names together with any `-wal` file beside it, and start it again.
4. Write down how many rows each source owns. `role-library` is the library. Every other line is not:

   ```bash
   sqlite3 -readonly "$DATABASE" "select coalesce(source,'client'), count(*) from sops where deleted_at is null group by 1"
   ```

## The update

5. Run the numbered updater the normal way. Do not copy folders by hand.
6. Compare every role page with its saved copy:

   ```bash
   (cd "$SAVED" && find . -name how-to.md -exec diff -u {} "$DEPARTMENTS/{}" \;)
   ```

   Lines that begin with `-` were in the client's page and are no longer there. "No such file" means
   the folder moved: find the page at its new place and compare it there. For each line, decide
   with the client: old library text, which can go, or the client's own step, which must be kept.
7. Move each step the client owns into that department's `owner-procedures.md`, in the client's own
   words. No refresh writes to that file. Also add it to the client's recorded procedures
   (`canonicalReconciliation.customSops` in the workforce build state, through Skill 23), because a
   later workforce build writes `owner-procedures.md` again from that list.
8. Compare once more. Every step the client owns must now be in `owner-procedures.md`.

## The import

9. Ask Command Center which folder it would read. This writes nothing:

   ```bash
   curl -s "$COMMAND_CENTER/api/sops/import-role-library"
   ```

   The folder must be `DEPARTMENTS`. When `CRON_SECRET` is set, send it as the bearer header, and never print it.
10. Import, adding and updating only:

    ```bash
    curl -s -X POST "$COMMAND_CENTER/api/sops/import-role-library" \
      -H 'Content-Type: application/json' -d '{"prune_missing": false}'
    ```

    From Command Center's own folder the same import is
    `npm run db:import:role-library -- "$DEPARTMENTS"`. Never add the prune option. It hides library
    rows whose folder is missing, and a folder can be missing for a day for many reasons.

## Read back

11. The answer must say `ok`, a `scanned_roles` equal to the count from step 2, and `pruned` nought.
12. Run the count from step 4 again. Every line except `role-library` must be the same number as
    before. The `role-library` line may only be the same or more.
13. Open two of the nine roles in Command Center. Each must show the same steps as its `how-to.md`. A
    row that already held richer steps keeps them. That is by design.
14. Import a second time. `inserted` and `updated` must both be nought.

## Undo

- **A role page:** copy its saved `how-to.md` back over the new one. The next update will offer the new text again.
- **The import:** stop Command Center, put the backed-up database back, and start it. Anything saved in
  Command Center after the backup is lost with it, so do this only on the same day and with the owner's word.
- **The skill:** put the earlier skill folder back, as `INSTALL.md` says.

## Stop

Stop, change nothing more, and tell the owner when any of these is true:

- the two counts in step 2 differ, or the backup in step 3 is missing;
- a line in step 6 might be the client's and nobody can say;
- step 9 names another folder;
- the count of any rows outside `role-library` changed, or `pruned` is not nought;
- a department the client declined came back.

## Limits

- The import reads `how-to.md` only. It does not read `owner-procedures.md` or `universal-sops/`, so
  the UFA pages themselves are read by the agents from the skills folder and do not appear as rows in
  Command Center.
- The import matches a row by department and role. If the client's own row already uses that name, the
  library's version is skipped and the answer says so.
