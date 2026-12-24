# HTML QC Rubric — Skill 71 responsive-html stage

Scored by an independent reviewer (author ≠ reviewer) on the compare sheets in
`responsive-html/compare/` produced by `scripts/compare_sheet.py`, plus the page
rendered at 1440 / 768 / 390 from `scripts/render_page.py`. Every criterion is
scored 0–10; every criterion must be **≥ 8** for the stage to close. Any
auto-fail below fails the stage outright regardless of scores.

The palette, fonts, logo, and banned-pattern list referenced here come from the
run's brand file (`intake.json` → `brand_file`). Never score against tokens an
agent invented.

## Criteria (each 0–10, each must be ≥ 8)

1. **Brand palette fidelity** — every visible color (text, backgrounds, borders,
   SVG fill/stroke) is a brand palette color or a logo-only color inside a
   `data-brand="logo"` element. No invented tints, no "close enough" shades.
   10 = exact tokens only; below 8 = any off-palette color visible.
2. **Brand typography** — every text element's first font family is a brand
   font; the brand fonts actually load (`document.fonts.check` true). 10 = only
   brand fonts render everywhere; below 8 = any system/banned font renders.
3. **Logo / masthead present** — on a BlackCEO page the B masthead / CEO logo is
   visible in the first viewport at 1440, 768, and 390. 10 = present and crisp at
   every width; below 8 = missing or cropped at any width.
4. **Section-by-section match to final mockup** — score EACH section separately
   (record one score per section; every section must itself be ≥ 8). Ground
   colors, composition, image slot placement, and heading scale must match the
   final mockup piece for that section. 10 = visually identical layout; below 8
   = any section whose structure, ordering, or visual weight drifts from the
   mockup. **Measured floor (Item 16):** `scripts/compare_sheet.py` runs a
   structural drift pass beneath this score: it renders
   `final-mockups/mockup.html` and `responsive-html/index.html` at 1440 and
   390 and fails the validator if the section count differs, the section
   order differs, any section's image-placement class changed, or any
   heading-to-body font-size ratio drifts by more than 15% from the mockup.
   The per-section drift table is in `responsive-html/compare/
   compare-report.json`. Gross structural drift can no longer be scored an
   8 by anyone; the reviewer's score sits on top of that floor.
   **Required close evidence (Update Plan Item 16):** the approved final
   mockup is the design source of truth for this stage; the reviewer scores
   fidelity against the mockup, never against the page's own internal
   consistency. The stage cannot close unless the parity sheets at 1440
   and 390 and the drift table are on record in `responsive-html/compare/`
   and the drift table's status is `pass`; `scripts/stage_gate.py`
   refuses the close otherwise (check_parity_evidence).
5. **Image crops and sizes match slots** — each image renders at ≥ 90% of its
   slot width from `image-map-upload/image-map.json` (`desktop_slot_px`), with
   the intended crop, no stretching, no distortion, no shrunken image floating
   in empty space. 10 = every slot filled at full width; below 8 = any slot
   under-filled or wrongly cropped.
6. **CTA hierarchy and styling** — primary CTA is the brand gold accent and the
   visually dominant action at every width; secondary CTAs are visually
   subordinate; no repeated identical black rectangles. 10 = clear hierarchy
   matching the mockup; below 8 = flat hierarchy or off-brand button styling.
7. **Copy parity** — every paragraph, heading, and button label in
   `copy/public-copy.md` appears in the DOM `innerText` (whitespace-normalized),
   and nothing that is not public copy appears. 10 = exact parity; below 8 = any
   missing public copy or any leaked private text.
8. **Mobile readability (390px)** — body text ≥ 18px computed, public microcopy
   ≥ 16px, buttons ≥ 56px tall, no horizontal overflow, tap targets do not
   overlap. 10 = clean at 390; below 8 = any cramped or overflowing element.
9. **Tablet reflow (768px)** — layout reflows sensibly between the 390 and 1440
   presentations: no desktop layout squeezed, no mobile layout stretched, no
   horizontal overflow. 10 = intentional 768 presentation; below 8 = broken or
   degenerate middle layout.
10. **No banned page pattern** — none of the `banned_page_patterns` from the
    brand file appears anywhere on the page (for BlackCEO: beige minimalism,
    Inter/system fonts, identical black CTA rectangles, ≥ 40% empty section
    width at 1440, numbered black circles on a thin rail, repeated identical
    card grids, purple/blue SaaS gradients, glassmorphism, emoji icons, every
    section centered, same image ratio everywhere, warm amber "cozy shop" stock
    look). 10 = none present; below 8 = any banned pattern present.
    **Measured by code (Item 15):** six of these patterns are enforced
    mechanically by `scripts/validate_page.py`'s layout metrics, with
    thresholds in the brand file's `layout_thresholds` object: section
    signature monotony (over 60% of sections sharing one signature of column
    structure, image placement, alignment, and background fails), image
    ratio monotony (all content images in one aspect-ratio class with 3 or
    more images fails), centering monotony (over 70% fully center-aligned
    sections fails), repeated card grids (3 or more near-identical sibling
    elements fail unless allowlisted), empty width (a section whose content
    spans under 60% of its width at 1440 fails), and CTA sameness (2 or more
    CTAs with identical dimensions and background fail unless a single-CTA
    design is declared). Declared style traits and declared series from the
    run's selection record exempt the metrics they govern and print as
    DECLARED lines (Amendment 6). The validator's measured values and
    DECLARED lines appear in `validate-page.json` under `checks.layout`;
    cite them in the review. The reviewer still judges the patterns code
    cannot see: beige minimalism outside the Cream token, SaaS gradients,
    glassmorphism, emoji icons, numbered black circles, and the warm amber
    stock look.
11. **No placeholders** — no visible bracket placeholders (`[LIKE_THIS]`), no
    "PLACEHOLDER", "NOT WIRED", "TODO", "lorem ipsum", `{{` templates, no empty
    image boxes. 10 = none anywhere; below 8 = any visible placeholder. (When
    `intake.test_run` is true, a validator reports these as WARN instead of
    FAIL — the reviewer still records the score honestly.)
12. **Composition treatments** — every image slot's declared `data-treatment`
    (one id from `references/composition-treatments.json`) is rendered with its
    CSS equivalent and the page meets the per-page composition budget
    (`scripts/validate_page.py` measures it: section classifier, shape corner
    test, light-field luminance and texture, face-zone, two-pass legibility).
    Legibility guardrails hold: no words over a face, a 5 to 10 percent safe
    margin, contrast 4.5:1 for body and 3:1 for display type at the worse of
    the p5 and p95 backdrop, a scrim of 55 percent or more under body copy on a
    photo, no more than 60 words directly on a photo, and a light field that is
    both light and textured. 10 = every declared treatment measures as declared;
    below 8 = a declared mask is a rectangle, an overlay measures as a split, or
    any guardrail fails.
13. **Accessibility** — a person who cannot use a mouse, or who cannot see the
    page, can still use it. Check all five, and record each as its own line in
    the reviewer receipt before scoring:
    - **Heading order.** Headings go down in steps from one `<h1>`; no level is
      skipped on the way down (an `<h3>` never follows an `<h1>`). Headings mark
      real sections; nothing is styled to look like a heading while being a
      `<div>`.
    - **Descriptive links.** Every link and button says where it goes or what it
      does from its own words. No "click here", "read more", "learn more",
      "submit" alone, and no bare URL as the label.
    - **Meaningful alternative text.** Every `<img>` carries `alt` text that says
      what the image shows and why it matters here; decorative images carry
      `alt=""` instead of filler; text baked into an image is repeated in the
      `alt`. The founder photo's `alt` names the founder.
    - **Keyboard operation.** Every interactive element (link, button, form
      field, custom control) is reachable with Tab in reading order, shows a
      visible focus outline, and works with Enter/Space. No control is a click-only
      `<div>`/`<span>`. Nothing traps focus and no content is reachable only by
      hover.
    - **Form-error messaging.** Every required field is marked as required in
      text or `aria-required`, an invalid field is named by a message tied to it
      (`aria-describedby` or an adjacent live message) that says what to fix, the
      message is not carried by color alone, and focus moves to the first invalid
      field on submit.
    10 = all five hold at 1440, 768 and 390, and keyboard-only operation reaches
    the primary CTA and the form; below 8 = any of the five fails at any width.
    Judge from the rendered page and the DOM; `scripts/validate_page.py` does not
    measure accessibility, so this criterion is never scored from a validator
    report.

## Auto-fails (any one = stage FAIL regardless of scores)

- Any banned font from the brand file's `banned_fonts` renders on the page.
- Any off-palette color outside `color_tolerance` renders outside a
  `data-brand="logo"` element.
- Missing logo/masthead on a BlackCEO page (not visible in the first viewport
  at any required width).
- A generated (non-real) image in the founder slot of a BlackCEO page — the
  founder photo must be one of `founder_photos` (SHA-256 verified by
  `validate_page.py`).
- Visible placeholder text when `intake.test_run` is false.

## Reviewer receipt

The reviewer's `private/receipts/responsive-html.json` must list every
`compare-<width>-NN.png` file by name with a score, e.g.:

```json
"compare_scores": {
  "compare-1440-01.png": 9,
  "compare-390-01.png": 8
}
```

`stage_gate.py close responsive-html` fails if any compare file on disk is not
listed. The reviewer must be a different agent from the HTML builder and must
open each compare image.

## Design system 2: additional close checks (D16)

For a run that declares design system 2, `responsive-html` cannot close on the rubric scores alone. The stage contract also runs `scripts/validate_design.py <run_dir>` (the measured design checks, which write `responsive-html/validate-design.json`), the D08 conversion check (`shared-utils/signature_launch/design/conversion/conversion_check.py <run_dir>`) and the look (`scripts/visual_check.py verify <run_dir>`). A passing look receipt is required: every scored line at least 8, the average at least 8.5, no automatic fail. The look's repair loop (`scripts/visual_repair.py`) may repair only within its allowed repairs; copy is never changed by a repair, and a page that has not passed in three rounds is blocked rather than passed. After Skill 6 installs the page, `ghl-install-test` also runs the look on the two live pictures (`scripts/visual_check.py verify <run_dir> --live`). For design system 1 every added check answers "not applicable" and exits 0, so the rubric closes exactly as before.
