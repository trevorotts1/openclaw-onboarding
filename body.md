## Z09 — Validate SOP content, access and identity after consolidation

A SOP row could stay counted while its instructions, department, access
permissions or search result were wrong. `ready-check.py` compared only the
`id` set of `sops` and the digest multiset of the department trees.

### B1 — a per-company map, not an id set

`snapshot` now writes `sop_company_map`: per row the stable SOP id, specialty,
source home, authorized readers, path, body digest, on-disk body digest,
attachment references, indexed flag and the expected target derived from the
move plan (`.sop-files-move.receipt.json`, the receipt `sop_files_home.py`
already writes). Field states keep **absent** (no column), **empty** (null/""),
**unreadable** (DB or table gone) and **custom** filing apart. The active DB is
the existing `cc_db()` resolver — the same one Z22 owns; this change does not
fork it.

### B2 — client content outside known machine blocks

`client_files` hashes the client bytes **outside** balanced `CORE-05`,
`CORE-FILES`, `dept-head-identity` and `CEO_ORCHESTRATOR_RULE_V*` blocks for
AGENTS/USER/TOOLS/MEMORY. Meaningful whitespace and trailing material are kept.
Any unterminated, unmatched, overlapping or unknown-family marker makes
`machine_spans()` return `None` and the **whole file** is hashed — an unexpected
generated marker can never swallow client text. Link destinations are recorded
and resolved: `cycle`, `outside` and `missing` are printed as `SOP-LINK:` lines
and never counted as visible. The repo's own preservation contracts are honoured
— old bytes in a `.bak-unify` sibling, or a tree under `agents-retired/`, read
`SAFE-PRESERVED-CLIENT`, tallied apart and never as head-visible; regenerated
department AGENTS/TOOLS copies are never client content.

### B3 — identity and intended successor

Verify compares by id **and** path. Identical bytes sitting in another team
never stand in for a lost path (`path_identity_verify`). A body change (content
columns or on-disk bytes) or a home/specialty change fails unless an explicit
`state/sop-transformations.json` row supplies the old hash, the new hash and
`authority`; an authorized old digest is dropped from the legacy digest check
too, so the same approved edit is not counted twice. A destination must be
unique (no two rows on one path), accessible (readable on disk) and indexed or
text-searchable by the new head.

### B4 — future retrieval and edit proof stays pending

Verify prints `SOP-PROOF: PENDING future retrieval and edit proof` and never
treats a missing proof as a pass. `verify --rollout` requires
`state/sop-retrieval-edit-proof.json` with retrieval, edit authorization, edit
before/after and an index-or-search hit. This check is read-only: it never
writes a SOP, a file or an embedding, so a parent move can never trigger
re-embedding. Database migration ownership stays with Z26; a missing
`home_department` column reads `PENDING filing`, not FAIL.

### Tests

New `tests/unit/z09-sop-identity.test.py` (12 tests) proves every distinct
rejection point from QC Z09.1–Z09.3: blank body, swapped homes, removed DB,
duplicate-in-another-team, unauthorized reader, deleted learned tail, one valid
path-only move (digest preserved, no body-change fail), rollout proof pending vs
satisfied, unexpected marker retaining the whole file, link cycle and
inaccessible target reported but never visible.

```
python3 -I tests/unit/z09-sop-identity.test.py        # 12 OK
python3 -I tests/unit/fable-f4-ready-check.test.py    # 18 OK
python3 -I tests/unit/k11-pin-blind-writers.test.py   #  8 OK
bash tests/unit/final-bc1-proof-snapshot.test.sh      # 12 PASS
```

🤖 Generated with [Claude Code](https://claude.com/claude-code)
