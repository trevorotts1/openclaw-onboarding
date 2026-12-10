# merge-truth — WS24-f candidate

Status rows R5 and R6 (Addendum Part C, WS24-f). **Two candidate files. Nothing is installed and
nothing live is edited.**

| Candidate | Would replace / install to | What it fixes |
|---|---|---|
| `merge-truth.py` | `~/.claude/tools/merge-truth.py` (new; the room-side call into `bm.py truth`) | the report reads the right repositories; a scope-locked unit reads merged when its `dec6/<unit>` pull request reads MERGED |
| `control-status.py` | `ai-workforce-dec6-fixes/control/status.py` (drop-in, same command line) | a unit in an unknown state is named and the bars still print |

`bm.py` is Trevor's tool. It is CALLED (`truth` only) and never edited. The live mailbox, ledger and
scope lock are read and copied into the lane; none is written. Install is a separate step done by the
main session on Trevor's word (Part D line 21), announced in the same message.

## The three defects, as measured tonight

1. **The report asks GitHub for repositories that do not exist** (rows R5, R6). The December 6 room
   handed requests whose `repo` was the short name `onb`, `cc` or `999`. `bm.py truth` prints, in the
   live report `reports/merge-20261208-1830.txt`, six lines of the form
   `<owner>/onb#list - cannot list open pull requests of <owner>/onb: ... Could not resolve to a
   Repository with the name '<owner>/onb'`. Every pull request in those two requests is unreadable to
   the report, and the merged percent it prints is short by whatever they held.
   Fix: every short name is rewritten to the full repository name from
   `profiles.json` **before** the truth call, in a copy of the mailbox inside the lane.

2. **A frozen, long-merged unit reads "never handed"** (`--scope-lock`). The scope lock is a unit-id
   list; truth reports a locked unit it never saw in a request's `units[]` as
   `scope-locked unit <X> - never handed to the merger`. Live, that is 74 of the 77 locked units.
   Fix: each locked unit is looked up on GitHub by its own branch `dec6/<unit>`; a MERGED read counts
   as merged (the same GitHub authority truth itself uses, re-fetched on main for members), that unit
   is withheld from the scope lock handed to truth, and OPEN or unreadable stays an open item, by name.

3. **`status.py` stops the whole build report on one bad state** (row R5). Live:
   `reports/build-20261208-1900.txt` holds exactly one line, `ledger error: unit E10 has unknown state
   'blocked'`; the last build report with bars is December 7, 11:33 AM. Fix: `blocked` (and any
   other state outside the nine stages) is printed on its own `UNKNOWN STATE: unit <id> is '<state>'`
   line, counted in no bar, and every bar prints.

## Run

```
# the report (read-only; writes only under --work, inside the lane)
python3 -I merge-truth.py report [--ledger FILE] [--scope-lock FILE] [--mailbox DIR]
                                 [--room dec6-ai-workforce] [--prefix dec6/] [--work DIR] [--out FILE]
# the drop-in status
python3 -I control-status.py <ledger.json>
# name mapping only
python3 -I merge-truth.py map onb cc 999
```

Exit: 0 both halves clean; 1 anything open, unknown or unread; 2 tooling failure. `--no-github` and
`--pr-json DIR` exist for a proof that must not reach GitHub; neither ever counts a unit as merged.

## Proof

```
python3 -I proof/24-f/test-merge-truth.py
```
21 properties, `PROOF PASS` at the current head; the last one is the spec's own acceptance: the
report run against a COPY of the December 6 ledger prints the bars and no `could not resolve` line.
