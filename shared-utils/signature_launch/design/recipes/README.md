# Layouts and the chooser

**Component:** `recipes` · **Owner:** S71 · **Used by:** design system 2 (`design_system: 2`) only. A design system 1 run never calls it.

Ten page layouts and a rule for picking one for a client. A layout only says how each of Trevor's sections is drawn. It never reorders, drops, merges or adds a section.

| Layout | Suits styles | Opens with | Art directions |
|---|---|---|---|
| Cover Story | A | words on a bright photo | Editorial Luxe, Bold Stage, Quiet Wellness, Faith and Purpose, Heritage Classic |
| Spotlight | A | words on a dark photo | Bold Stage, Modern Authority, Faith and Purpose, Street Energy |
| Gallery Walk | B, C | type with a caption strip | Editorial Luxe, Warm Community, Quiet Wellness, Street Energy, Heritage Classic |
| Circle of Trust | B, C | a circle | Warm Community, Modern Authority, Quiet Wellness, Faith and Purpose, Heritage Classic |
| Bold Bands | A | type with a caption strip | Bold Stage, Modern Authority, Quiet Wellness, Street Energy |
| Portrait Frame | B, C | a portrait breaking the frame | Editorial Luxe, Bold Stage, Modern Authority, Faith and Purpose, Street Energy |
| Front Row | B, C | a circle | Bold Stage, Modern Authority, Street Energy |
| Blueprint | A | a split with an offset block | Editorial Luxe, Modern Authority, Quiet Wellness, Street Energy, Heritage Classic |
| Heirloom | A | a portrait breaking the frame | Editorial Luxe, Quiet Wellness, Faith and Purpose, Heritage Classic |
| Open Air | B, C | words on a bright photo | all eight |

Every layout is drawn for both page kinds and both landing copy forms. Style A takes no shaped photo and styles B and C need at least two, so no layout suits A and also B or C.

## Files

- `layouts.json`: the ten layouts, and the copy forms each page kind may use. `forms` holds one list per copy form: `standard` (12 sections) and `long-form` (15), in the copy spec's own order.
- `recipes.py`: the chooser.
- `tests/`: the tests.

One row of a list is one section:

| Field | Meaning |
|---|---|
| `section` | the section id in the copy spec's `sequence` |
| `block` | the section design, an id from `../blocks/BLOCK-IDS.json` |
| `treatment` | how the picture and the words relate, an id from Skill 71's `references/composition-treatments.json`; `null` means the design has no picture |
| `ground` | `ground_light` or `ground_dark`, the color role of `../tokens/` |

A section design always carries the same treatment, in every layout.

Two things are not in a layout. The closing band, the offer strip and the other parts that belong to no numbered section follow the page kind and the conversion plan. And when the approved copy writes section 5 as 5A, 5B and 5C, that section is drawn with `why-three-beats` on the ground and with the treatment the layout gives section 5; any two layouts still differ in half of their sections.

## Choosing

```python
direction, why = art_direction.choose(brand, intake)          # ../art_direction/
layout, reason = choose(brand, intake, direction, last_layout)
rows = layout["forms"][intake["copy_version"]]
```

`last_layout` is the layout id recorded for this client's last page, or `None` for a first page. `reason` is one sentence to show and record.

1. Keep the layouts that suit the page kind, the copy form, the client's style and the art direction.
2. Drop every layout that uses a treatment the brand forbids (`composition_cues.forbidden` in the brand file).
3. When the intake's `pictures_short` says how many pictures more a layout shows than the client sent (`{layout id: count}`), keep only those that lack the fewest: none, when any layout has room.
4. Drop the client's last layout. When it is the only one left it is used again, and the reason says so.
5. Rank the rest: most sections in a treatment the brand prefers (`composition_cues.preferred`), then most sections in a treatment the art direction favors, then file order.

The same inputs always give the same layout and the same reason.

`ValueError` names what is wrong: a page kind, copy form, style or last layout this library does not know, or no layout left. A brand that forbids `caption-over-photo` or `card-overlaps-photo` in style A, or `mask-circle` in style B or C, leaves no layout; so does forbidding `band-light-field` in a style A long-form page under Editorial Luxe, Faith and Purpose or Heritage Classic. The message names the treatment and the layouts that use it. A forbidden treatment is never used to fill the gap.

From a shell, for one page (it picks the art direction first and prints both reasons):

```bash
python3 shared-utils/signature_launch/design/recipes/recipes.py \
  --brand brand.json --intake intake.json --answers client-answers.json --last-layout cover-story
```

A refusal prints `REFUSED:` and the reason, and exits 1.

## Round photos in style C

Skill 71 lets style C use a circle for at most one photo in three (`scripts/design_style.py`). Every layout stays inside that with three personas in section 6. A run that plans more persona pictures is checked by the same rule at the wireframe.

## Tests

From the repository root:

```bash
python3 -m unittest discover -s shared-utils/signature_launch/design/recipes -p "test_*.py" -v
```
