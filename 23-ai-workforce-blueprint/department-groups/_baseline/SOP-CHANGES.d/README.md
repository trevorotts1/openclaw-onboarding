# SOP-CHANGES.d — per-PR change fragments

`sop_zero_loss.py` reads its change list as the UNION of the frozen
`../SOP-CHANGES.csv.gz` and every `*.csv` file in this folder.

## Why this folder exists

Every PR used to append rows to `_baseline/SOP-CHANGES.csv.gz`. That file is
binary, so any two PRs that both touched it conflicted at batch merge — #4023
and #4033 were ejected for exactly that. The `.gz` is now the FROZEN baseline:
no future PR edits it.

## Convention

- One file per PR / unit, named `<unit>.csv` (e.g. `sopchanges-d.csv`).
- Plain-text UTF-8 CSV, LF line endings.
- Columns are exactly the `.gz` payload header, in order:

  ```
  key,path,old_sha256,new_sha256,ledger_row,reason
  ```

  A fragment header that differs is a hard error, not a silent skip.
- Rows are the same rows you would previously have appended to the `.gz`.
- Files are read in sorted filename order. Identical rows across fragments
  and the `.gz` collapse to one; nothing is double-counted.

## What a fragment can and cannot do

A fragment can only ADD a listed change. It can never un-list a row the frozen
`.gz` carries, so the union is never looser than the `.gz` alone: a lost byte
still fails the gate unless some row in the union names its old/new hashes
with a ledger id.

A fragment cannot be a control or marker row. Every row is judged as a real
change row, so a fragment that ships no change rows (like this PR's
`sopchanges-d.csv`, which carries only this mechanism's own header and
comments) adds nothing and loosens nothing.
