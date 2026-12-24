# Design tokens

**Component:** `design-tokens` v1.0.0 · **Owner:** S71 · **Implements:** doc 16 §1 (component inventory, "Launch design tokens and brand loader") and doc 16 §2 (brand source of truth).

## Purpose

Resolve one client's approved brand file into the shared design token
document every Signature Launch page consumes, so pages share one
versioned client brand instead of arbitrary per-page palettes.

## Inputs

A parsed brand record (dict) in the Skill 71 brand file form
(`71-blackceo-signature-page/assets/brand/brand.schema.json`):
`palette{gold, navy, cream}`, `logo_only_colors{black, white}`,
`color_tolerance`, `fonts{display, body, accent}`, `banned_fonts`,
`font_policy`, `logo{files, masthead_files}`, `founder_photos`,
`people_rule`, `default_creative_direction`, `page_design_rules`,
`banned_page_patterns`.

A value that is absent, empty, or a `*_MUST_SUPPLY` sentinel
(`TREVOR_MUST_SUPPLY` / `CLIENT_MUST_SUPPLY`) is **missing data**.

## Outputs

`resolve_tokens(brand)` returns the token document described by
`tokens.schema.json`:

- `colors` — role tokens (`accent` from `palette.gold`,
  `ground_dark` from `palette.navy`, `ground_light` from
  `palette.cream`, `logo_black` / `logo_white` from
  `logo_only_colors`) plus the raw brand palette verbatim, so consumers
  are not forced through the role mapping.
- `typography` — brand font names plus the brand's `banned_fonts` list
  and `font_policy`, carried through untouched.
- `assets` — logo/masthead/founder-photo references as recorded.
- `spacing` / `radii` — design-library default scales. The brand file
  form carries no spacing fields, so these are component-owned defaults,
  labeled `source: "library_default"`; they are never presented as
  client brand values.
- `rules` — people rule, creative direction, page design rules and
  banned page patterns from the brand file.
- `missing` — every brand-sourced field that is absent or a sentinel,
  as `{field, state: "must_supply"}`.
- `complete` — `true` only when nothing brand-sourced is missing.

`tokens_to_css(resolution)` renders a `:root` block of `--sl-*` custom
properties. Only resolved values are emitted: a missing brand value
produces **no** variable, so components fall back to inherited page
styling rather than an invented brand value.

## Design system 2 foundation

`resolve_tokens(brand, foundation=True, design_style="A"|"B"|"C")` adds
one key, `foundation`, built from `../foundation.json` and the brand's
own colors. Without `foundation=True` the document is exactly what it was
before and the CSS gains only the `--sl-color-on-accent` line.

| Part | CSS variables |
|---|---|
| Eight fluid type sizes with a line height each | `--sl-text-<step>`, `--sl-leading-<step>` |
| Line lengths | `--sl-measure-phone`, `--sl-measure-desktop` |
| Ten spacing steps and the section rhythm | `--sl-space-1` to `--sl-space-10`, `--sl-section-rhythm` |
| Corners of the client's style (A square, B round, C soft) | `--sl-radius-sm/md/lg/pill/button` |
| Four shadows and a hairline, from the brand's dark color | `--sl-shadow-1` to `--sl-shadow-4`, `--sl-hairline` |
| Three durations and two easings | `--sl-duration-*`, `--sl-ease-*` |
| The text color that is safe on a ground | `--sl-color-on-accent`, `--sl-color-on-ground-dark`, `--sl-color-on-ground-light` |
| See-through mixes, off by default | `--sl-mix-*` |

`page_css(resolution)` adds the rules that use those variables. `../design.css`
gives the popup button (`.sl-popup-submit`) the label color that is safe on the
brand's accent: `color: var(--sl-color-on-accent, var(--sl-color-logo-white, inherit))`.

A page without the foundation gets that one variable too, worked out by the
same safe-pairs code and written in its `:root` block: `tokens_to_css()` writes
`--sl-color-on-accent` on every page, old design or new. Nothing else about an
old page changes. When no brand text color is readable on the accent (4.5 to 1
or more), or the accent or a text color is missing, the line is not written and
the label stays as it was. An old page is never refused for a color. With the
foundation, `page_css()` also repeats the label rule as `.sl-popup .sl-popup-submit`.

`foundation.safe_pairs` lists every text color on every ground with its
contrast and one of `body` (4.5 to 1 or more), `large type only` (3 to
4.5) or `never` (under 3). An extra palette color is listed as
`palette.<key>`.

Two optional brand keys are read. `type_sizes` (`small`, `body` or
`opening`, in px on a phone) replaces a size; a value under its floor
(16, 18, 40) is refused by name. `allow_own_color_mixes: true` switches
the mixes on. A palette value that is not `#RRGGBB` is refused by name.
When no brand color is safe on a ground, that `--sl-color-on-*` variable
is not written and `missing` names it with the state `no_safe_pair`.

## Failure behavior

Missing brand data is never invented: no fallback palette, no default
font name, no lookalike logo or person. Font derivation, when the
brand's `font_policy` allows it, is a separate documented workflow
(rationale + reviewer) owned by the page skill; this component only
reports the missing state.

## Tests

`tests/test_tokens.py` (stdlib unittest): tokens resolve from a fixture
brand; a second, different brand resolves to its own values (nothing is
hardcoded to one client); sentinel values resolve to `None` and are
named in `missing`; CSS output omits unresolved variables.
`tests/test_foundation.py`: the design system 2 foundation, and the
default output against `tests/golden/`: the output before the foundation
plus the one `--sl-color-on-accent` line, and the readable label on an
old page whose accent fails against white.
`tests/test_design_guard.py`: the GitHub guard pair that runs every
test folder under the design folder.
