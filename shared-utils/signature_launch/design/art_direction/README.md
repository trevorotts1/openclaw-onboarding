# Art direction profiles

**Component:** `art-direction` · **Owner:** S71 · **Used by:** design system 2 (`design_system: 2`) only. A design system 1 run never calls it.

Eight named looks and a rule for picking one for a client. A look is a recipe for feeling. It never holds, picks or changes a color, and it never replaces a font the client supplied.

| Direction | Suits styles, best first | Pace | Motion |
|---|---|---|---|
| Editorial Luxe | A, C | airy | soft |
| Bold Stage | A, C, B | dense | lively |
| Warm Community | B, C | balanced | soft |
| Modern Authority | C, A | balanced | soft |
| Quiet Wellness | B, C, A | airy | soft |
| Faith and Purpose | C, A, B | airy | soft |
| Street Energy | C, A | dense | lively |
| Heritage Classic | A, C | balanced | none |

## Files

- `directions.json`: the eight directions. Each has two choices for the display, body and accent font, a shape language, a density (`airy`, `balanced`, `dense`), the photo treatments it favors (ids from Skill 71's `references/composition-treatments.json`), a motion level (`none`, `soft`, `lively`), who it fits, what to avoid, and the two word lists the chooser reads.
- `art_direction.py`: the chooser.
- `public-fonts.json`: the open-source families of the Google Fonts directory, saved on the date inside it, so no test goes online. To add a font to a direction, check it is in this list. The accent font is also the button font (`tokens.page_css`), so an accent choice must stay easy to read on a button. To refresh the list, save the directory again and change the date.
- `tests/`: the tests.

## Choosing

```python
intake = {**answers_file, **intake_json}   # intake.json alone holds no audience or offer answer
direction, reason = choose(brand, intake)
```

`brand` is the client's parsed brand file. `intake` is the run's `intake.json` laid over the answers file it names in `answers_file`. `reason` is one sentence to show and record.

The client's A, B or C style is a filter that runs first: a direction that does not suit it is never returned, even when the client's look reference names it. Then each source keeps the directions it points to most, in this order:

1. the client's own fonts and look reference (`creative_direction`, `visual_direction`);
2. the audience and offer answers (`audience`, `offer_name`, `offer_description`, `offer_transformation`);
3. the brand file's `page_design_rules`;
4. how well the direction suits the client's style.

File order breaks a full tie, so the same inputs always give the same answer. Only answers the client gave count; a default or an open proposal in the answers file is skipped. In a look reference or a page rule, the rest of a sentence after "no", "never", "avoid" and the like does not count for a direction.

An unknown design style raises `ValueError`; a brand that is not a parsed brand file raises `TypeError`. With no style recorded yet the chooser still answers, and the reason says so.

The direction is not the page's Creative Direction. It never sets `creative_direction` or `selection_mode`, and it gives no agent the right to pick an outside image style. Where a style forbids a photo treatment (Style A takes no shaped crop), the style wins over the direction's favorites.

## Fonts

`fonts_for(brand, direction)` returns `fonts`, `fonts_source`, `font_rationale` and `font_reviewer`, the font fields of `visual-mockup/page-visual-bible.json`.

- A supplied font is kept under every direction.
- A missing font is taken from the direction only when the brand file's `font_policy` says `derive-document`; the first choice the brand does not ban is used and `fonts_source` is `derived`.
- `font_reviewer` is always empty here. Derived fonts need the same reviewer approval as before, and Skill 71's `validate_visual_direction.py` refuses them until the reviewer is named.
- A role stays empty when nothing may fill it: the policy does not allow deriving, the brand bans both choices, or the supplied font is on the brand's own banned list. It is never swapped silently.

## Tests

From the repository root:

```bash
python3 -m unittest discover -s shared-utils/signature_launch/design/art_direction -p "test_*.py" -v
```
