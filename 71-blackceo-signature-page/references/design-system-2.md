# Design system 2: the switch, the wiring and the repair loop (D16)

Design system 2 is Skill 71 made stronger with the shared page design system in
`shared-utils/signature_launch/design/`. It is not a new skill and it adds no stage: the
fifteen stage IDs and the frozen event schema stay as they are. A run that does not ask
for design system 2 is design system 1 and behaves exactly as before, byte for byte.

## The one switch: intake

`scripts/write_intake.py` gains three flags (D16):

- `--design-system 1|2`: `2` turns the new system on. With no flag, `intake.json` carries
  no `design_system` value and the run is design system 1.
- `--traffic-temperature cold|warm|hot`: the visitor temperature D08's conversion plan
  reads; nothing recorded means cold.
- `--ad-match <file>`: the ad match brief JSON (F62), recorded in `intake.json` as an
  object; its `promise` is the ad's own words.

For a design system 2 run `intake.json` also records
`brand_flags: {"layout_thresholds": {"single_cta_design": true}}`, and the run-local brand
file (when the run has its own readable one) gets `layout_thresholds.single_cta_design:
true`. One button treatment is intended on a design system 2 page; the old CTA-sameness
metric must not punish it.

## The order of the work

1. Intake (the three flags above).
2. Copy (unchanged).
3. Run `python3 ../shared-utils/signature_launch/design/conversion/conversion_plan.py
   <run_dir>` once, after the copy stage and before the D13 assembler. Its `needs` list
   names what still needs an approved sentence; a page whose copy has no small line under
   its buttons fails the conversion check until one approved sentence is named with
   `--reassurance <sentence>`.
4. D13 assembler: `python3 scripts/assemble_page.py <run_dir>` (design system 2 only; it
   refuses design system 1 and writes nothing).
5. The page checks: `scripts/validate_page.py`, `scripts/validate_design.py` (D12; writes
   `responsive-html/validate-design.json`) and the D08 conversion check
   (`conversion_check.py`).
6. The look and its repair loop: `scripts/visual_repair.py <run_dir>` (D11 and D16).
7. Version B and the learning ledger (D15), install (Skill 6), and the live look.

## The stage contract wiring

The `responsive-html` stage contract adds three validators, each of which prints "not
applicable" and exits 0 for design system 1:

- `python3 scripts/validate_design.py {run_dir}` (D12 measured checks; records
  `responsive-html/validate-design.json`);
- `python3 ../shared-utils/signature_launch/design/conversion/conversion_check.py
  {run_dir}` (D08);
- `python3 scripts/visual_check.py verify {run_dir}` (D11). A design system 2 run cannot
  close `responsive-html` without a passing look receipt.

The `ghl-install-test` stage contract adds

- `python3 scripts/visual_check.py verify {run_dir} --live` (the look on the two live
  pictures Skill 71 saves at install).

## The look

The written standard is `references/visual-standard.md` (data in
`references/visual-standard.json`): eighteen lines and seven automatic fails. The reviewer
is always a session other than the builder; the sight test comes first (a wrong or missing
word gives "no model here can see pictures" and no score is accepted), the page is scored
twice, and a spread over 1.5 takes a third look whose middle one counts. Every score needs
a reason of 40 characters or more that names a place on the page. The commands are
`scripts/visual_check.py packet`, `sight-test` and `verify`.

## The repair loop (three rounds at most)

`scripts/visual_repair.py <run_dir>` (with `--look-only` or `--live` passed through) runs
the look for at most three rounds. A failed look names the lines and the places; each
named defect maps to one allowed repair:

| Allowed repair | What it does |
| --- | --- |
| `swap_section_design` | rebuilds the page with another section design that takes the same copy and picture slots |
| `move_token_step` | moves one design token (type or spacing) one step along its own scale |
| `recrop_picture` | moves the picture's `object-position` one step (no new picture, no spend) |
| `change_ground` | changes the section's ground role to its other allowed ground |
| `remake_picture` | only with a recorded paid-picture approval; never without one |

Copy is never changed by a repair: the hashes of every file under `copy/` are taken before
and after, and a change refuses the round. After each repair only the failed lines (and the
lines behind any automatic fail) are scored again; the average still covers every line, with
each line's newest score. After the third failed round the page
stops: `round-3.json` reads `blocked` (its `reported_status` keeps D11's `failed`), the
repair report names the exact lines still failing, and the look reads blocked. A page never
passes by running out of rounds.

A reviewer that stopped before its first score, a misread sight-test word included, is followed
once in that round by a second reviewer in a session of its own, on a new packet with a new
word. Each packet still takes one try, and a second stop ends the look.

The paid-picture approval is a Command Center `paid_asset_budget` record, verified live
through `shared-utils/signature_launch_contract/approval_record.py` for the run's own
account (this box's account when the run names none), the sha256 of this page
(`responsive-html/index.html`) and the picture slot named in the request. It is asked for as
a `paid_asset_budget` request whose location is that account, whose action is
`picture.remake`, whose object key is `<slot>` and whose plan sha256 is the sha256 of
`responsive-html/index.html` (with the spend cap the request needs), and its id is given
with `--paid-picture-approval`. A file under the run folder, or a yes that is unknown,
expired, taken back, for another account, another page or another slot, never counts. With
no approval a remake writes nothing and calls nothing. When one is verified, the remake
command comes from `--remake-cmd` or `SKILL71_PICTURE_REMAKE_CMD`; with no route
configured the approved request is recorded and the provider action stays switched off.

## The same through OpenClaw and claude-nine

The one thing that differs is who does the looking: an OpenClaw reviewer session, or a
claude-nine reviewer subagent whose model comes through 9Router. Both get the same packet,
take the same sight test first, write the same Review Receipt v2 files and run the same
repair loop. A reviewer command comes from `--reviewer-cmd`, `SKILL71_REVIEWER_CMD`, or the
runtime template (`--runtime` / `SKILL71_RUNTIME`): `openclaw agent exec --message-file
<brief>` for OpenClaw (`agent --local` on one older than 2026.8.1), `claude --print --session-id ... <brief text>`
for claude-nine. The reviewer is always started in its own session, never the builder's.

## Artifacts and events

- `intake.json`: `design_system`, `traffic_temperature`, `ad_match`, `brand_flags`.
- `conversion-plan.json`: D08's plan.
- `responsive-html/validate-design.json`: D12's measured report.
- `private/visual-check/<stage>/packet.json`, `sight-test.json`, `result.json` and
  `round-1.json` .. `round-3.json` (one per look round; `lines_scored` names the lines
  looked at again).
- `private/repairs/<stage>/round-<n>-repair.json` and `private/repairs/<stage>/report.json`:
  repairs attempted, exact failing lines, copy hashes before and after, `copy_unchanged`.
- Run events (frozen v1.0 schema): one `item_blocked` with `item_id: "visual-check"` for
  each failed round and one `item_closed` on a pass, stage `responsive-html` (or
  `ghl-install-test` for `--live`). The third failed round makes the Command Center look
  read blocked and moves the linked board card to the existing blocked status.
