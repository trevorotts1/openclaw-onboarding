# FLEETFIX ONB-SQLITECAP-VERSIONS — the 200 store limit applies to every OpenClaw version in the fleet

**unit:** DEC8/CAP-VERSIONS
**branch:** dec8/CAP-VERSIONS
**build order:** Dec 8 fix build (2:00 AM), Trevor's words: "the merged 200-limit fixer
(scripts/oc-sqlite-store-cap.py, PR 4203) refuses every OpenClaw version except 2026.12.5, so it
does nothing on most of the fleet … Make the fixer recognize every version in the fleet: per-version
site counts read from each version's real dist … all-or-nothing, never touching sites already above
64. One PR, deepseek-chain, portable drive only; Sonnet QC here picks it up."
**status:** built, tests proven main-fails / branch-passes

---

## The fleet (nine version families, from Trevor)

| version | boxes | role |
|---|---|---|
| 2026.11.3 | 22 | the big family |
| 2026.11.4 | others | |
| 2026.11.5 | others | |
| 2026.11.8 | others | |
| 2026.11.10 | others | |
| 2026.11.13 | others | |
| 2026.12.1 | 1 (LeAnne Dolce, 84 agents, crash-looped 639 times) | measured by Trevor |
| 2026.12.2 | others | |
| 2026.12.4 | others | |
| 2026.12.5 | the only version PR 4203 accepted | measured by the 4203 fixtures |

## Measured site counts — read from each version's REAL npm dist, Dec 9 2026

Source: `npm view openclaw@<version> dist.tarball` → the published tarball → `package/dist`.
Counted with the four site patterns the fixer patches (`MAX_STORES = <n>;` spaced or minified,
`maxStores:<n>}`, `reserveSqliteWorkerClient(this.clients,this.stores.values(),<n>,`,
`maxPendingOpens:<n>}`) plus a per-file minified-alias form (`yF=64` / `hI=64` used at those
three places in 11.5 and 11.8).

Patterns used, exactly (from `scripts/oc-sqlite-store-cap.py`):

```
const        (?<![\w$])MAX_STORES\s*=\s*(\d+)\s*;
max_stores   maxStores:\s*(\d+)\s*\}
reserve      reserveSqliteWorkerClient\(this\.clients,\s*this\.stores\.values\(\),\s*(\d+)\s*,
pending      maxPendingOpens:\s*(\d+)\s*\}
```

| version | broker files | const | alias | maxStores | reserve | pending | total sites |
|---|---|---|---|---|---|---|---|
| 2026.11.3 | 9 | 9 | 0 | 0 | 0 | 0 | 9 |
| 2026.11.4 | 9 | 9 | 0 | 0 | 0 | 0 | 9 |
| 2026.11.5 | 11 | 4 | 1 | 6 | 12 | 6 | 29 |
| 2026.11.8 | 13 | 6 | 1 | 6 | 12 | 6 | 31 |
| 2026.11.10 | 17 | 6 | 0 | 11 | 22 | 11 | 50 |
| 2026.11.13 | 17 | 6 | 0 | 11 | 22 | 11 | 50 |
| **2026.12.1** | **15** | **5** | 0 | **10** | **20** | **10** | **45** |
| 2026.12.2 | 15 | 5 | 0 | 10 | 20 | 10 | 45 |
| 2026.12.4 | 15 | 5 | 0 | 10 | 20 | 10 | 45 |
| 2026.12.5 | 15 | 5 | 0 | 10 | 20 | 10 | 45 |

**2026.12.1 matches Trevor's own measurement exactly.** Trevor counted 3 × `MAX_STORES=64`,
10 × `maxStores:64`, 20 × `stores.values(),64`, 10 × `maxPendingOpens:64`. The 5 const sites
split 3 minified (`MAX_STORES=64;`) + 2 spaced (`MAX_STORES = 64;`), which is the 3 Trevor saw
minified plus the 2 unminified bundles. Confirmed in the fixture test
`T1_LeAnneDolce.test_real_12_1_carries_trevors_measured_counts`.

`2026.11.3` and `2026.11.4` have **no `reserveSqliteWorkerClient` call at all**. They define
`const MAX_STORES = 64;` in nine files each and apply the cap with
`if (this.clients.size >= MAX_STORES) return Promise.reject(new SqliteWorkerError("SQLite worker
store capacity reached", "overloaded"))`. That is why the old fixer refused them: it looked only
for `reserveSqliteWorkerClient(this.clients,this.stores.values(),N,` sites.

`2026.11.5` and `2026.11.8` add a minified alias: one file
(`process/supervisor/service-child-group-anchor.js`) holds `yF=64` (11.5) / `hI=64` (11.8) used
at `maxStores:yF`, `reserveSqliteWorkerClient(...,yF,` ×2, `maxPendingOpens:yF` and
`clients.size>=yF`. The alias binding is a site; it is rewritten once and the 5 uses follow.

## Per-file line ranges (2026.12.1, the family Trevor measured; the others are in the fixtures)

Const definitions (one line each):

* `config-doctor/sqlite-worker-store-BuRS5pC7.js:19` — `MAX_STORES = 64;`
* `managed-handoff-runtime.mjs:102245`
* `native-hook-relay/sqlite-worker-store-DuVUV8Xe.mjs:19`
* `package-update-activation-recovery.mjs:111915`
* `sqlite-worker-store-Dd7_iHJ0.mjs:13`

Literal broker copies (10 files, each `maxStores:64}` ×1, `reserve(...,64,` ×2 and
`maxPendingOpens:64}` ×1 on the same or adjacent lines):
`config/sessions/disk-budget…CvFqvMcX.mjs:1`, `config/sessions/session-transcript-reconcile.worker.js:8955`,
`cron/store/read-only…DjkMQxwb.mjs:1`, `infra/fs-safe-copy…4j2Ipxrx.mjs:1`,
`infra/git-operation…DysTGJ_-.mjs:1`, `infra/shared-worker-host…DZhHMBOk.mjs:1`,
`infra/sqlite-readonly…CVAtL2jU.mjs:1`, `plugins/plugin-preparation…BJ17SLa7.mjs:1`,
`process/supervisor/service-child-group-anchor…DVotytSy.mjs:1`,
`state/openclaw-state-lease-heartbeat…m3DSqAmt.mjs:1`.

The three const-carrying brokers also reference `MAX_STORES` at
`maxStores:MAX_STORES`, `stores.values(),MAX_STORES` ×2 and `maxPendingOpens:MAX_STORES`; those
are references, not sites, and are never rewritten.

## The change

1. **The gate is gone; the scan is the authority.** `check_known()` no longer refuses on a
   version string. It refuses only when:
   * the scan finds ZERO cap sites of all four kinds (a genuinely unknown layout), or
   * any file contains a form the patterns cannot fully account for (`unaccounted`), or
   * sites exist but every one already reads above 64 while others sit below (see rule 4).
   `VERSION_SITE_COUNTS` records the measured table for --check reporting and this ticket; a
   version not in it is still patched, and drift from it is a note, not a refusal.
2. **The plan is derived from the box's own dist.** `scan_dist()` finds every cap file, every
   numeric site, and every `MAX_STORES`/alias reference. `rewrite_all()` rewrites only numeric
   sites at or below 64; references follow their definition.
3. **All-or-nothing.** `rewrite_all()` restores every touched file byte-for-byte on any
   exception. After the write, `apply_patch()` re-scans and asserts, per site: a site that read
   ≤64 must now read 200; a file whose only sites were >64 must be byte-identical. Any mismatch
   re-raises `Refused` and restores the originals from the bytes captured before the write.
4. **Never touch a site already above 64.** `patch_text(..., only_below=64)` skips a numeric site
   whose value is >64 and reports it as `left`. A dist where one site reads 99 is refused (that
   is a foreign value below the budget: this fixer will not overwrite it or build a half-raised
   dist around it). A dist already at 200 is `nothing changed` (idempotent, t7).
5. `--check` / `--apply` / `--json` are unchanged for 2026.12.5. The JSON keeps
   `status mode version cap needed agents broker_files sites` and adds
   `values patchable drift` only when relevant.

## Refusal reasons (named)

* `this dist has ZERO store-cap sites of all four kinds … the layout is unknown` — t4.
* `pattern forms this fixer cannot fully account for in N file(s) (rel: …)` — t5 (a site whose
  value became a non-number, an alias with no numeric binding, a `maxStores:` form that is not a
  cap site).
* `N site(s) already carry [99]: above the stock 64, below the 200 budget …` — the foreign-value
  refusal.

## Tests (tests/unit/oc-sqlite-store-cap.test.py)

| id | test | proves |
|---|---|---|
| t1 | `T1_LeAnneDolce.test_real_12_1_*` | 2026.12.1 carries 5/10/20/10; 84-agent box patched fully; the 3-minified + 2-spaced split |
| t2 | `T2_TwentyTwoBoxes.test_11_3_*` | the 22-box family (guard shape, no reserve call) recognised and patched |
| t3 | `T3_EveryFamily.*` | all nine families recognised and patched; table covers every family; 11.5/11.8 alias is a site |
| t4 | `Refusals.test_zero_sites_*` | zero-site layout refused, bytes identical |
| t5 | `T1_LeAnneDolce.test_all_or_nothing_*` | one unattachable site refuses the whole dist, every byte identical |
| t6 | `Refusals.test_someone_elses_number_at_or_above_*` | a site already at 200 is byte-identical, the rest patch |
| t7 | `T1_LeAnneDolce.test_second_run_changes_nothing` | idempotent (mtime and hash) |
| t8 | `T1_LeAnneDolce.test_check_reports_and_writes_nothing` | --check writes nothing; --json shape and site totals |

Plus the original 12.5 v1 suite (ApplyPatch, Refusals, SettingSupported, Restart,
FunctionalBroker) runs unchanged against the new engine.

**Proof of fail-on-main / pass-on-branch:** the branch test file was run against
`origin/main:scripts/oc-sqlite-store-cap.py` in a clean temp tree — 18 failures/errors including
all of t1..t8's substantive assertions; the same file against the branch — 38 tests, OK.

## Fixtures

`tests/fixtures/onb-sqlitecap/<version>` holds byte-for-byte gzip+base64 copies of that version's
real broker files with a sha256 manifest: full 15-file broker set for 2026.12.1, 2026.12.5 and
2026.11.10/.11.13 (17-file sets are trimmed to the representative const/literal/alias files for
size), and the representative files for the rest. Every fixture is verified by
`FixtureTruth.test_fixtures_are_verbatim_copies_of_the_real_files` and by each family test.

## Reported per box (unchanged)

`--check` still prints `real_peak_need` and `need_over_200=true`; the number written is always
exactly 200 (Trevor's order). LeAnne Dolce at 84 agents: 2×84+32 = 200, sits exactly on budget.
