# Z35 — Readiness decision map (ready-check / consolidation-proof / box-done / fleet controller)

**Status:** binding classification (Z35, ZH-035). Read this before touching a
readiness predicate in any of the four tools. It records which decisions are
genuinely duplicated, which of those actually diverge today, and why the
divergence found here is deliberately NOT unified. Same pattern as
[E10](E10-SHARED-SCRIPT-DRIFT-CLASSIFICATION.md): a blind merge of two
independently-authored gates is the wrong move, so the classification is the
deliverable.

Base: `trevorotts1/openclaw-onboarding` at
`e2641e650e2c4aa54e22f4721263306609bbb9f4`. Fleet-ops is
`trevorotts1/blackceo-fleet-ops`: the Z35 card pins `f01137019…`; the local
checkout inspected here was `723c00c155d5ef0e302840cdc1895ba3d5c0d1cd`.
Nothing from that repository is imported or copied into this one (card B2: pass
a versioned receipt, never import a sibling checkout).

Z07 dependency: the Z35 card says "Wait for 07's published contract before
composing." Z07's first QC round returned the build for correction, so at
this revision Z07 has no published versioned result to consume. This map is
therefore a comparison of today's four tools, not a consumption of Z07's
contract. No consumer was changed. §5 names the fields Z07's versioned
result must carry and the rows that will be re-pointed when Z07 lands.

## 1. Who decides what (B1)

| Decision | ready-check.py | consolidation-proof.py | box-done.py | bfr-roll.py (fleet) |
|---|---|---|---|---|
| Verdict word | `READY-CHECK: READY` / `NOT READY (k failures)` — L619-620 | `CONSOLIDATION-PROOF: CONSOLIDATED` L3793-3796 / `NOT CONSOLIDATED` L3767-3769 / `UNREAD` L3771-3774 / `NOT APPLICABLE` L3700-3701 | `BOX-DONE <slug>: DONE` L85-86 / `UNREAD` L87-88 / `NOT DONE (reasons)` L89-90, exit map L96 | outcome word `updated` / `already-current` / `needs-fix` / `paused` / `needs-decision` / `unreachable` / `updating` — `decide` |
| Exit codes | 0 ready, 1 not ready | 0 consolidated, 1 not consolidated, 2 unread, **3 not applicable** | 0 done, 1 not done, 2 unread | non-zero only on a controller fault; the word carries the verdict |
| Placeholder-slug vocabulary | `PLACEHOLDER` L43 + `is_ph()` L64 | `PLACEHOLDER_SLUGS` L723-726 + `is_placeholder_slug()` L729-734 | via the converter | not modelled |
| Eleven-department ids | `TEN`/`ELEVEN` L40-41 | `DEPARTMENT_IDS` L80-84 / `TEN` L85 / `ELEVEN` L86 | via the converter | not modelled |
| Folder decor-key normalisation | `folder_key()` L127-129 **and** `norm()` L63 (two functions, different jobs) | `real_top_level()` L651 / department table | via the converter | not modelled |
| Command Center DB resolution | `cc_db()` L146-165 | `cc_state()` L233 / `cc_dir()` L261-295 / `cc_db_path()` L298-331 / `cc_status()` L397-413 | not modelled (reads the proof file) | not modelled |
| Proof freshness binding | `--pass1/--pass2` hash-set equality L537-550 | machine identity + pinned DB check L3656-3667 | `proof_problem()` L144-205 (roll-id window) | `green_violations()` |
| Updater rc / pause | `--updater-rc` check L474-475, `--downtime-seconds` check L495 | not modelled | `updater_problem()` L208-248 + `_updater_rc_problem()` L272-286 | `updater_rc`, `preflight_paused`, `finished` |

Reading the table as-is: **four verdict words, three exit-code conventions and
three separate freshness bindings already exist and are each consumed by a
different caller.** That is not drift by accident — each vocabulary is the
frozen output shape of its own tool (see the module docstrings, which pin the
last line of stdout as a contract).

## 2. What is genuinely duplicated — and what actually diverges

Only predicates that appear in two tools with the *same job* were compared.
Each was probed with the same inputs on this base by
`tests/unit/z35-readiness-decision-map.test.py::DocumentedDivergences.test_cc_db_selection_disagrees_on_a_symlinked_database`
(see §4). That test is the only executable probe for the §3 divergence; no
file under `scripts/probe/` or `tests/probe/` carries a Z35 prober.

| Duplicated decision | Implementations | Result |
|---|---|---|
| Placeholder-slug rejection | `ready-check.is_ph` × `consolidation-proof.is_placeholder_slug` | **AGREE** on every case probed, including `dept-` prefix/suffix decor and `No_Custom_Teams` case/underscore folding. Two copies, identical semantics. |
| Eleven-department ids | `ready-check.ELEVEN` × `consolidation-proof.ELEVEN` | **AGREE** — byte-identical tuples in the same order. |
| Folder decor-key normalisation | `ready-check.folder_key` × `ready-check.norm` | **DIVERGE** — different functions for different jobs. `folder_key` strips `dept-`/`-dept` decor; `norm` does not. This is by design (`folder_key` mirrors `core-company-convert._folder_key`; `norm` is the generic slug folder) and both are used in `resolves()` L130-145 for their distinct roles. Not a defect. |
| Command Center DB selection | `ready-check.cc_db` × `consolidation-proof.cc_db_path` | **DIVERGE, materially** — see §3. |
| Proof freshness | `--pass1/--pass2` × machine identity + pin × roll-id window | Three *different* proofs of three different things: intra-roll idempotence, box identity, and current-roll binding. Not duplicates. |
| Updater rc agreement | `box-done._updater_rc_problem` × `bfr-roll.green_violations` | Both require `updater_rc==0` and `rc==0` and refuse `preflight_paused=yes`. bfr-roll adds the `finished` stamp; box-done adds the both-fields-must-agree rule. Compatible, additive, not duplicated logic. |

**Conclusion for B1:** one material divergence exists (the CC DB selection in
§3) and one cosmetic near-duplicate pair (placeholder vocabularies) that is
currently in sync.

## 3. The one material divergence: which Command Center database is "the" one

`ready-check.cc_db` (L146-165) walks the `dir=` line of
`skills/.command-center-state`, then three hard-coded candidates, and returns
the first `DATABASE_PATH` that `is_file()`. `consolidation-proof.cc_db_path`
(L298-331) uses the same state file but **refuses a symlinked database path**
(F5A: the Dec-12 false alarms were caused by a legacy CC database symlink).

Probed on this base with one live DB and one symlink: `ready-check` resolves
the symlink and returns `…/live/linked.db`; `consolidation-proof` returns
`None`. They disagree about which database a box has — so a box can be
`READY-CHECK: READY` while `CONSOLIDATION-PROOF: UNREAD (no Command Center DB
path)`. Both outcomes are individually safe (unread is never a pass, and
ready-check's use of the DB is to *count SOP row ids that are present*, which a
resolved symlink does not fabricate). They are not the same decision.

### Why this is NOT unified here

`shared-utils/cc_paths.py` is the repo's declared single resolver (its own
docstring: "Every tool that opens the CC database must import this module
instead of keeping its own candidate list"), and WS16 owns the single
resolver. Verified at this head: `scripts/ci/fast-guards.d/cc-paths-baseline.txt`
has 205 rows and none names `scripts/ready-check.py` or
`scripts/consolidation-proof.py`, so there is no baseline hand-off row for
either file. The guard
`scripts/ci/fast-guards.d/cc-paths-single-resolver.sh` currently fails on
this branch and on the pristine base for these two files (pre-existing),
because the baseline has no rows for them. The divergence is owned by the
guard's failure message and by WS16's single-resolver work, and is frozen
here only by this section and the lock test
`test_cc_db_selection_disagrees_on_a_symlinked_database`. Adopting
`cc_paths.cc_db_path()` inside `ready-check.cc_db` would (a) change which DB an
existing roll's snapshot records, which alters the meaning of every stored
`cc_db_path` in `state-snapshots/*.json`, and (b) belong to WS16, not Z35.
Z35's card forbids reorganising an updater or changing interfaces for style,
so this stays a recorded divergence. Per B3, a documented no-change
disposition is valid; the evidence is §3 above plus the lock test.

The complementary case (a box where `consolidation-proof` got `NOT APPLICABLE`
from a *readable* tree — exit 3 is a success code) is already refused by
`box-done.proof_problem` L203-204, which maps `NOT APPLICABLE` to a NOT DONE
reason. Negative control preserved; see §4 row `partial`.

## 4. Five-state mapping: old behavior → new behavior (B4)

"old" = the base at `e2641e65…`; "new" = after this unit. **Every row is
unchanged**: Z35 delivers the classification and the lock, not a behavior
change, because no in-scope decision was proven safe to unify (see §3 and §5).
The mapping is therefore a static proof that the five states are already
distinct at each CLI boundary, with the decision point that enforces each.

| State | ready-check | consolidation-proof | box-done | Enforced at |
|---|---|---|---|---|
| **healthy** | `READY-CHECK: READY`, exit 0, no `FAIL` line | `CONSOLIDATION-PROOF: CONSOLIDATED agents=… expected=…`, exit 0, no `REASON` line | `BOX-DONE <slug>: DONE`, exit 0, empty reasons | ready-check L619-620 · proof L3793-3796 · box-done L83-96 |
| **broken** | `… NOT READY (k failures)`, exit 1, one `FAIL <n> …` per failure | `… NOT CONSOLIDATED (k reasons)`, exit 1, one `REASON <id> …` per failure | `… NOT DONE (reason; reason)`, exit 1 | ready-check L619 · proof L3763-3769 · box-done L83-90 |
| **unknown** | `… NOT READY (1 failures)` after `WARN unread: snapshot unread`, exit 1 | `… UNREAD (…)`, exit 2 | `… UNREAD (…)`, exit 2 | ready-check L388-390 · proof L3648-3686, L3771-3774 · box-done L87-88 |
| **partial** | fails closed: unread inputs are `WARN` and the check they would have fed still runs; a failed subcheck lands in `fails` → exit 1 | `failed` beats `unread` at the verdict (L3763 before L3771); `NOT APPLICABLE` (exit 3) is a success code **and** is refused downstream | `NOT APPLICABLE` from the converter is NOT DONE naming it (L203-204); a finished interview with no departments tree is NOT DONE via `decide` L365-373 (refusal L368-371) | the ordering of L3763 vs L3771; box-done L203-204 |
| **interrupted** | `--pass1`/`--pass2` absent → `WARN 4 idempotent: … skipped`, never READY-by-default | machine-identity mismatch → `UNREAD (snapshot from a different box)` | no current roll id, stale proof, stale/absent updater receipt, `finished=` absent, `preflight_paused=yes`, rc disagreement → NOT DONE naming the input | ready-check L550 · proof L3656-3667 · box-done L347-353, L144-205, L208-248, L272-286 |

Pins are carried by box-done's roll-id window (L144-205, L208-248) and by
fleet-ops `green_violations` requiring `boxdone.rc == "0"` for this roll
(tools/bfr-roll.py L2189-2194). Pending evidence is named in the reason text of
every non-green row, never dropped.

### Negative controls and the decision point that enforces each

| Negative control | Enforced at |
|---|---|
| a symlinked CC DB must never be opened | `consolidation-proof.cc_db_path` L316-317, L327-328 |
| a `READY-CHECK: READY` line alone cannot make a box done | `box-done.decide` L289-377 requires the **converter** word `consolidated` first; the proof file is only consulted on that path |
| `NOT APPLICABLE` can never be green | `box-done.proof_problem` L203-204; `not_applicable()` L3615-3640 returns `None` for an unreadable departments tree so it degrades to UNREAD, never exit 3 |
| a stale proof from an older roll never decides | `box-done._in_roll_window` L129-141 + L178-180, L191-194 |
| `updater_rc` and `rc` that disagree never decide | `box-done._updater_rc_problem` L280-282 |
| an unfinished or paused updater never decides | `box-done._updater_rc_problem` L273-276 |
| a killed updater run is not "updated" | bfr-roll `decide` `lr_state == "running"` branch |
| unread is never a pass | proof L3771-3774; box-done L87-88; ready-check L388-390 |

## 5. What this unit changed

`tests/unit/z35-readiness-decision-map.test.py` locks §1-§4: it re-derives each
AGREE row by calling both implementations, asserts the DOCUMENTED DIVERGE row
really does diverge (so a future "cleanup" that silently unifies it fails the
lock and has to update this document), and parses the four tools for their
verdict lines and exit codes so a renamed or re-coded verdict fails here.

No predicate, exit code, verdict word or reason string was changed. The
placeholder vocabularies were **not** collapsed into one constant: they live in
two files that are independently fetched onto a box (`bfr-roll` curls each by
pin — see `PROOFVERIFY`/`BOXDONE`), so a shared constant would have to travel
as a third file or a cross-import, which the unit's "no new shared package"
rule forbids. They are in sync today and the lock fails the moment they are not.

### Deferred to Z07

B2 is a documented no-change disposition. The Z35 card's Ownership clause
("Wait for 07's published contract before composing") is a lock, and Z07 has
no published versioned result yet (its first QC round RETURNed the build).
No consumer was changed until that contract lands. When Z07 publishes, its
versioned result must name: the authoritative verdict word and exit code per
tool, the version identifier for the receipt, the fields that bind a receipt
to one roll and one box, and which of today's §1/§2 rows it supersedes. The
rows re-pointed then will be the §1 verdict-word and exit-code rows, the §2
proof-freshness row, and the §3 CC DB selection row, by replacing each
ad-hoc comparison with a reference to the versioned Z07 decision. Until
then §1/§2 stand as the comparison of today's four tools.
