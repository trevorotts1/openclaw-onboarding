# Version B (D15)

The one builder of the second version of a design system 2 page. Skill 71's own script,
`71-blackceo-signature-page/scripts/build_version_b.py`, is a thin caller of
`shared-utils/signature_launch/design/version_b/version_b.py`.

## One named idea

A request names **exactly one** idea. Two ideas, or none, is refused with nothing written.

| Idea | What changes | Request change |
| --- | --- | --- |
| `B0` Second angle | the words of the hero, one statement band (the `why-*` section) and the form headline | `copy` (hero + statement blocks), `form_headline` |
| `B1` Hero layout | a different hero section from the library, same words, same picture | `hero_block` |
| `B2` Hero picture | the hero picture; one paid picture, needs its recorded approval | `picture` / `picture_entry`, `picture_approval_id` |
| `B3` Opening claim | the second opening claim (the hero headline) | `claim` |
| `B4` Button words | a second approved label on the planned buttons | `button_label` or `button_labels` |
| `B5` Offer strip | on against off | `offer_lines` when turning on |
| `B6` Stay-on-screen phone button | on against off | none |
| `B7` Layout | a different layout from the ten; needed picture slots come from the run's approved pictures | `layout` (optional) |
| `B8` Proof strip place | the proof strip, only with real proof and the launch allowing it | `proof`, `proof_allowed`, `after_section` |

The request also needs `reason` (one sentence) and `number_to_move` (the one number it should
move). Every new word is checked against the run's approved copy (`copy/public-copy.md`) plus
`approved_copy` lines (or `copy/version-b-approved-copy.md`). No idea adds a word that is not
approved copy. `B2` is refused without `picture_approval_id` (and `allow_paid` false); `B8` is
refused without substantiated proof and `proof_allowed`.

Beside the run-wide files (`copy/public-copy.md`, `copy/version-b-approved-copy.md` and
`version-b-request.json`), one run may hold several audience pages. Each page keeps its approved
words in `page/<page_key>/version-b-changes.json` (a changes object: the request change keys of
the table above, such as `copy` and `form_headline`) and its approved lines in
`page/<page_key>/version-b-approved-copy.md`. The engine's `page.build_version_b` command passes
them to `build_version_b.py`: the changes file as `--changes` for `B0`, `B3` and `B4` only, the
approved lines as `--approved-copy` for every idea. A changes file left on the page does not stop an
idea that takes no words. Among those three, write it again for each idea: `B3` or `B4` handed the
words of `B0` is refused.

## Building

```python
from version_b import build_version_b, VersionBError
result = build_version_b(run_dir, request)      # or <run_dir>/version-b-request.json
```

The builder applies the idea to the run's copy manifest, public copy, conversion plan, layout
and image map, builds Version B with D13's assembler, compares A and B part by part, and
refuses when anything outside the part the idea names changed (`VersionBError`, nothing
written). Outputs written into the run folder after all checks pass:

- `responsive-html/index.html`, `responsive-html/page.txt`, `responsive-html/paste-ready.html`,
  `responsive-html/design-record.json`, `final-mockups/mockup.html`
- `version-b.json`: `idea`, `reason`, `number_to_move`, `unchanged`
- `version-b-diff.json`: the D15 diff receipt, naming the idea, `changed` parts,
  `only_named_idea`, `unchanged`, the A and B page hashes, and any `B2` approval/picture
- Version B's `copy/copy-manifest.json`, `copy/public-copy.md`, `conversion-plan.json` and image map

The result holds `version_b` (the F01 `version_b_record` shape, with `file` and `sha256` of
`version-b.json`), `diff` (the diff receipt), `design_record`, `files` written and `offer`.

## Offering the pair

`offer_gate(a_checks, b_checks)` allows the pair only when **both** Version A and Version B
passed the same measured design checks (a passing `validate_design.py` report: `passed` true,
no failures, measured) and the same look (a passing `look_receipt` shape or D11 result file,
average 8.5 or more, no failing lines or automatic fails). Pass `checks={"a": {...}, "b": {...}}`
in the request to get `offered` on the result; without checks it is `False` with reasons.

## Tests

```
python3 -m unittest discover -s shared-utils/signature_launch/design/version_b/tests -p 'test_*.py' -v
```
