# WHERE WE ARE — rewritten 7:34 PM Eastern, December 8 2026 (WS25-b, from 25-a's rebuilt ledger)

Source of every number on this page: `control/ledger.json` rebuilt from GitHub by 25-a at 6:53 PM
December 8 (`lanes/WS25/evidence/25a/ledger.after.json`, sha256 `0d323b396fd4`, printed by
`status.py` exit 0), plus the GitHub reads named where a line needed a fresh one. Nothing here is
typed from memory. This rewrite is on a lane copy: the live job folder is another window's and
nothing was installed into it.

## Bars (`status.py`, exit 0, 6:57 PM December 8)
BUILD 100% 55/55 | CHECKED 100% 55/55 | MERGED 98% 54/55
ALL built 75/75 (100%), merged 74/75 (99%)
CORE built 20/20, passed 20/20, merged 20/20 | Conversion path: 8 of 8 merged
Fix rounds: 3 total; at the limit (2): E8

## The one open unit
F3's Command Center half, cc#905 (`dec6/F3`, head `16009d6d25c5`, MERGEABLE). F3's Onboarding half,
onb#4112 (`646f34a73db5`), is MERGED. cc#905 carries no QC ticket on its head `b6178e1a8ed4`
(ledger `handin.not_handed`). Every other one of the 75 is MERGED.

## Pins (`pins_pending`, evidence read December 8)
PIN-A: BLOCKED — cc#905 is OPEN, so not every cc unit is merged. cc#891 MERGED. cc `origin/main`
`d78a334a3` = tag v8.0.15's commit.
PIN-B: every onb unit MERGED (onb `origin/main` `df67567d8`; F5's content landed at `07bb16ca7`).
999's 7C pull requests 521 522 523 524 527 538 MERGED; 999#526 (`dec6/F5`) is OPEN as a leftover —
its content landed via #538 (verified: #538's files include the whole
`.claude/skills/drama-song-ad-factory` tree plus `CONTROL/release-pin.json`). Closing #526 is
Part D line 13, not a build step.

## Leftover pull requests still OPEN (read 7:20 PM December 8)
onb 4105 (`dec6/join-onb-1`, CONFLICTING) · onb 4151 (`fix/paired-acceptance-link7-o2`, UNKNOWN) ·
onb 4129 (`dec6/F5`, MERGEABLE) · cc 902 (`dec6/join-cc-1`, CONFLICTING) · cc 905 (`dec6/F3`,
MERGEABLE) · cc 929 (`batch/blackceo-command-center/20261207-114148-n9`, UNKNOWN) · 999 526
(`dec6/F5`, CONFLICTING) · 999 534 (`fix/helper-pins-sync-a3b474167`, UNKNOWN). Proof of where each
one's content landed is WS25-e's ticket; closing any of them is Part D line 13.

## Open pull requests per repository (GitHub search API, 7:20 PM December 8)
openclaw-onboarding 285 · blackceo-command-center 18 · 999-setup 24. This is the stale-PR backlog,
not dec6 work: every one of the 75 dec6 units but F3's cc half is merged.

## Repository main heads as fetched this session (7:19 PM December 8)
openclaw-onboarding `df67567d87377111b428a2382860dc8858f936b8`
blackceo-command-center `d78a334a31802134e206ecd0092dc6d467278ccb`
999-setup `faf2ea0bbbd3295b0d747478b8565e1f0f086461`

## Engine (batch merger)
NOT READ by this unit: `bm.py` is off limits to a build agent (`_DEC8-RULES.txt`) and no
`--status` output was produced this session. Anyone resuming must read
`bm.py pack --status` themselves; do not inherit a number from this page.

## Loops
NOT READ by this unit. The nine loop ids in the ledger's `loops` field are the December 6 ones and
were not re-checked with CronList; this session has no scheduled jobs of its own.

## What changed in this rewrite
`versioncount` moved from a unit to `watch` (it is not a `dec6/` pull request; the carry rule makes
it batch-only). The denominator note now spells out the 75. E10 is MERGED (cc#932 `21741899187f`).
PIN-A and PIN-B carry their December 8 evidence. 31 decisions were appended to `DECISIONS.md`
(D20 to D49, with D20b as D12's update note): the 20 order files the audit found with no entry, the
4 read-only acknowledgments, and every order after 12:15 PM December 7 — FIX-AGENT-RULES (2:30 PM
Dec 7), LOST-WORK-AUDIT (4:45 PM Dec 7), the merge tick's 4:48 PM Dec 7 and 9:35 AM Dec 8 blocks,
SQLITECAP (2:15 PM Dec 8) and the December 8 fix window's order file (5:22/5:40/5:50 PM Dec 8).
No old entry was edited. WS25-b proof:
`working/dec8-ws25/25-b/order-entry-proof.py` — 24 order files with no entry before (20 orders +
4 acknowledgments), 0 after.

## Next actions
1. cc#905 is the last unit. It needs a QC ticket on its head before any hand-in; that is the owning
   window's call, not this unit's.
2. 999#526 close (Part D 13) once #538's landing is accepted; PIN-B then has nothing open.
3. PIN-A unblocks when cc#905 merges.
4. Nothing here was installed, deleted or merged by WS25.
