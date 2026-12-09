# LATER — things Trevor has put off, kept where the build can see them

Trevor's order, December 8 2026 (status row J4, source P2#121): the industry answer
selecting an industry pack goes on the **later** list. The December 6 job kept that
list at `ai-workforce-dec6-fixes/control/LATER.md`, which lives on the operator's
portable drive and is not present on any box or in any repository, so "on the later
list" could not be checked from the code. This file is the copy that travels with the
repository.

Rules for this file:

- Append only. An entry is removed when the item is built and proven, and the removal
  names the commit or pull request that built it.
- One entry per item, with the order id and the exact words of the order.
- Nothing here is built until Trevor says so. Being on this list is not approval.

## Entries

### LATER-J4 — The industry answer picks an industry pack

- **Order:** the industry answer selecting an industry pack (status row J4; source P2#121).
- **Trevor's words:** "(put on the 'later' list)" — the item is deliberately not built now.
- **Still open, measured on main `e38a6bf96` (December 9 2026):** the interview records
  the owner's industry answer, but nothing converts that answer into an `industryPack`.
  `shared-utils/industry-detector.py` and
  `23-ai-workforce-blueprint/scripts/record-industry-pack.sh` exist, and
  `23-ai-workforce-blueprint/scripts/answers_to_config.py` says so in its own header:
  "the industry answer is never converted into a pack here and industryPack is never
  written by hand." The documented pass-through is
  `update-interview-state.sh --industry-pack <blob>`, and no caller anywhere in the
  repository passes `--industry-pack`.
- **Why it is not built now:** it was put off by the December 6 document itself
  (Addendum Part E) and needs Trevor's word, not a builder's.
- **The fix, when Trevor says so:** have the interview's industry answer (or its
  research blob) reach `record-industry-pack.sh` through the existing
  `update-interview-state.sh --industry-pack` pass-through, then prove one build whose
  `.workforce-build-state.json` records `industryPack.slug` with a source.
- **Proof the item is on this list (not built):**
  `tests/unit/later-list-industry-pack.test.py` reads this file and the two program
  files named above; it fails on `main` before this file existed.

### LATER-DEC6-HELD — Items the December 6 document put off by name

Carried over from `ai-workforce-dec6-fixes/control/LATER.md` (December 7 07:21), so the
repository copy is not thinner than the operator's copy:

- Approving by text message or WhatsApp (nothing in the repositories can send there).
- The 24-hour health number; the rest of the 587 server errors; automatic restart after
  a skill update; the "put away" label.
- The `.gitignore` pair under `persona_service` and the four `af-coverage.json` copies
  (Skills 47, 48, 49, 56).
- The three review mutations nobody ever wrote down.
- Decision list to Trevor (section 4): 1..13 + F5, D1, D2, D3, D4 defaults.
- 7C.2 "found and deliberately not built" list: the approval-voiding design,
  anti-extraction false-positive rate, `SKILL_UPDATED` restart, SOP--drama-song wording
  align after F11, the rest of the 587 server error replies, text-message/WhatsApp
  asking, the put-away label, the >24h health number.
- LINK-B follow-up: re-pin `ensure-cc-access.test.sh` write-count assertions; seed
  `fake-cloudflare-api.py` id counter from the fixture (test-only).
- E8 referee leftover: the E9 join must bump `35-social-media-planner/skill-version.txt`
  and `57-social-media-in-a-box/skill-version.txt`.
- RR-E15e leftover: `scripts/rescue-escalation-section.md.tpl` on main is still V3 and
  lacks the shared paragraph.
