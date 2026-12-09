# WS17 hands WS21 the exact patch (WS17-a item 3)

`resume-workforce-build.sh` is WS21's file; WS17 does not edit it. The patch is
`docs/dec8/WS17-to-WS21-hop4-department-count.patch` (verified with `git apply --check`
against this branch).

What it changes: the HOP-4 writer that stamps `buildCompletedAt` compares
`done_count_now` with `total_count_now`, both read from the build record's `.departments`
(the operator Mac: 37 of 64, parked since August 19). On a converted box the tree on
disk holds the ten heads, General and the custom departments, so the record can never
reach "all done". The patch counts the tree the way the one lister does
(`migrate-departments-to-ten.py --list-departments <tree> --json`) and counts a listed
folder as done when the record has a done department with that id. When the lister is
absent or prints nothing, the two original lines stand (no change on an unconverted box).

What WS21 must still prove before applying (spec: "proof first, then fix"):
1. `--list-departments --json` ships (WS4 Part B) and its JSON is an array of ids, or an
   object with `departments`; the patch reads both shapes.
2. The id the lister prints for a head matches an id in the record, or the mapping from
   the old 64 record ids to their consolidated heads (MOVE-MAP) must be added to the
   `done` side. If the ids differ, a head is counted not-done and the writer stays
   conservative (never stamps early). That direction fails safe.
3. Un-parking Trevor's own build is Part D, not this patch.
