# SOPs Mirror -- Typography Architect

**Source:** presentations/typography-architect.md
**Extract:** Section 9 (Standard Operating Procedures) verbatim mirror.
**Authority:** This file mirrors the role file. The role file is authoritative. If they diverge, the role file wins and this mirror must be regenerated.

---

## 9. Standard Operating Procedures (Numbered)

Master authority: universal-sops/CLIENT-WEBINAR-DECK-SOP.md

### SOP 9.1 -- Weight Ladder and Type Token System

**Purpose:** Replace the one-device-everywhere look (the exact reference failure case Dimension F failure: a black headline with a single teal accent word reused on about 40 of 45 slides) with a named, reusable type token system that gives the deck a real hierarchy.

**The hard rule:** Every design system MUST define a weight ladder of AT LEAST FOUR named weights drawn from the STYLE BLOCK's headline font family, each with an assigned role, and every headline MUST carry a per-word emphasis instruction. A design system with one weight and one accent device is a FAIL.

**Inputs:** working/brand/style_block.md (font families, hexes).

**Steps:**
1. Read the headline font family from the STYLE BLOCK (for example Montserrat). Build the weight ladder using that family. The proven ladder is: Black for hero headlines, ExtraBold for sub-heads, Bold for labels and kickers, Medium-Italic for captions and attributions. If the STYLE BLOCK font has different weights, map to the nearest equivalents and record the mapping.
2. Assign each weight a role and a default size band relative to slide height (hero headline 8 to 12 percent of slide height, sub-head 4 to 6 percent, label 2.5 to 3.5 percent, caption 2 to 2.5 percent). Sizes are guidance for the image prompt, not absolute pixels.
3. Define the per-word color emphasis system: which word(s) in a headline take the accent color, and the rule that emphasis must change meaningfully slide to slide (not the same single accent word position every time). Record the accent-color roles already set by the STYLE BLOCK (Primary = money/value, Secondary = action/urgency/emphasis).
4. Write the token system into design_system.json under `weight_ladder` and `emphasis_system`.
5. **Emit the deterministic type tokens (AF-FONT-FLOOR gate-of-record).** Write `working/typography/type_layout_system.md` — the machine-readable file the coded font-floor gate parses (one `key: value` per line): `min_body_pt:` (smallest body/subhead size, pt-equiv at 1080-tall; >= 18, or >= 22 when `client_dark_theme`/`DARK_OK`; kicker/label/caption tiers exempt), `type_scale_steps:` (4 or 5), `min_contrast_ratio:` (>= 4.5 normal, or >= 7.0 dark), and optionally `min_large_contrast_ratio:` (>= 3.0). Mandatory once a design system exists; this is the artifact `check_font_floor` reads.

**Enforcement check (what auto-fails):**
- Fewer than 4 named weights in the ladder = FAIL.
- Any weight without an assigned role = FAIL.
- No per-word emphasis system defined = FAIL.
- The emphasis rule permits the identical accent word/position on every slide (no variation clause) = FAIL.
- **`working/typography/type_layout_system.md` absent, or `min_body_pt` below 18 (22 dark), or `type_scale_steps` not 4-5, or `min_contrast_ratio` below 4.5 (7.0 dark) = FAIL (AF-FONT-FLOOR, deterministic coded gate).**

**PASS example (illustrative -- substitute your DISCOVERY VARIABLES):** weight_ladder = {Black: hero headlines like "Control vs Clarity"; ExtraBold: sub-heads; Bold: kicker labels like "SHIFT 1"; Medium-Italic: the signature-quote attribution "[Founder Name] and [Co-Founder Name]"}; emphasis_system rotates the accent word so "Clarity" is accented on the contrast slide and "Ownership" is accented on the methodology slide.

**FAIL example (the reference failure case):** one device, "black headline plus a single teal accent word," reused on about 40 of 45 slides; no weight ladder; the one good idea (gold $[ANCHOR]) never carried to the other price beats.

**Outputs:** design_system.json `weight_ladder` and `emphasis_system` blocks.

**Hand to:** SOP 9.4 (the per-slide plan consumes these tokens).

**Failure mode:** If the STYLE BLOCK lists only one font with no weight family available, flag to the Director and propose the nearest geometric-sans substitute with a full weight family; do not ship a one-weight system.

---

### SOP 9.2 -- Five-Archetype Layout Rotation Plan

**Purpose:** Kill the cookie-cutter chassis (the reference failure case Dimension F: the identical five-part vertical stack on nearly every slide; V8 rotated image position but kept a rigid recurring chassis). Force a real rotation of WORD-BLOCK placement, not just image position.

**The hard rule:** Every slide is assigned exactly ONE of the five archetypes (A1 to A5 per SOP-DESIGN-03-VARIABLE-LAYOUT-ANTI-TEMPLATE + brand-steward SOP (PRESENTATION-MASTER-DOCTRINE.md §4)). NO two consecutive slides may share BOTH the same archetype AND the same text-anchor position. Across any window of five consecutive slides, at least THREE distinct archetypes must appear.

**Inputs:** SOP-DESIGN-03-VARIABLE-LAYOUT-ANTI-TEMPLATE + brand-steward SOP (PRESENTATION-MASTER-DOCTRINE.md §4) (the five archetypes), arc_allocation.json, slides_copy.md (LADDER, PEOPLE, HOOK_REFRAIN, PURPOSE per slide).

**Steps:**
1. Pull the five archetypes (A1 full-bleed photo with overlay; A2 photo one side, text opposite; A3 photo-top, data-bottom; A4 type-dominant punch; A5 portrait/selfie). Confirm definitions verbatim from SOP-DESIGN-03-VARIABLE-LAYOUT-ANTI-TEMPLATE + brand-steward SOP (PRESENTATION-MASTER-DOCTRINE.md §4).
2. Walk the slide list in order. Assign each slide an archetype by content fit: emotional opens/closes/buildups to A1; teach/contrast slides to A2; loss/math/stat/Wall-of-Wins slides to A3; hook anchors and price-drop slides to A4 (type is the hero); founder-authority slides to A5.
3. After the first pass, run the adjacency check: for each pair of consecutive slides, if both archetype AND text anchor match, reassign one of them (usually by moving the text anchor; A2 left-block becomes A2 right-block, or promote to A4). Repeat until zero adjacency violations remain.
4. Run the window check: in every sliding window of 5 slides, count distinct archetypes; if fewer than 3, diversify.
5. Record the assignment in design_system.json `archetype_plan` as an array of {slide, archetype, text_anchor, reason}.

**Enforcement check (what auto-fails):**
- Any slide without an archetype assignment = FAIL.
- Any consecutive pair sharing both archetype and text anchor = FAIL.
- Any 5-slide window with fewer than 3 distinct archetypes = FAIL.
- Hook-anchor slides NOT assigned A4 = FAIL (hook slides are pure type).

**PASS example:** slides 8 (A2 photo-left, gap) then 9 (A4 type-punch, reframe) then 10 (A1 full-bleed, son story): three archetypes in three slides, no repeat.

**FAIL example (the reference failure case):** the same five-part vertical stack (kicker caps, headline, subhead, footer hook, italic caption) on nearly every slide; no five-archetype rotation of word placement.

**Outputs:** design_system.json `archetype_plan`.

**Hand to:** SOP 9.4 and the Slide Image Creator.

**Failure mode:** If the arc has a long run of same-type content (for example four consecutive pain slides), do not force a false archetype; instead vary the text anchor and the photographic framing within A1/A2 so consecutive pain slides still feel distinct, and note the constraint in the plan.

---

### SOP 9.3 -- Price-Typography System (the full ladder, not one rung)

**Purpose:** Fix the reference failure case Dimension F failure where the one good idea (gold $[ANCHOR] on the anchor) was never carried to the other price beats, so $[DROP1], an off-ladder rung, and the final price landed flat. The price-typography system is defined ONCE and applied to EVERY ladder slide.

**The hard rule:** Every slide tagged LADDER (ANCHOR, DROP1, DROP2, DROP3, FINAL) MUST render under the same three-part price-typography system: (1) the LIVE price as a flat solid brand-gold hero numeral (a single solid hex; no gradient fill, no glow -- AF-GRAD bans both on type); (2) every DEAD (superseded) price struck through with a single clean DRAWN straight line in the brand accent, shown cumulatively; (3) the price numeral is the hero of the slide (largest type element), per master SOP rule "numbers are heroes." The system is identical across all ladder slides; only which price is live changes.

**Inputs:** arc_allocation.json (ladder positions and slide numbers), the price ladder (from ROLE-07's price_ladder.json), SOP-DESIGN-01-CREATIVE-TYPOGRAPHY-GUIDE (strikethrough/price-typography handling) + typography-architect SOP 9.3 (PRESENTATION-MASTER-DOCTRINE.md §4) (strikethrough handling).

**Steps:**
1. List every LADDER slide and the price that is LIVE on it and the prices that are DEAD (struck) on it, cumulatively. Confirm against price_ladder.json.
2. Define the flat solid gold (the STYLE BLOCK Primary hex, used as a single solid color), the flat treatment for the live price, and the single clean drawn straight strike line for dead prices. Pull the exact gold hex from the STYLE BLOCK Primary.
3. Specify that the strike is a single clean DRAWN straight line composited as part of the price tag, never a font strikethrough and never a diagonal scribble that the image model may garble (the strike is part of the baked image; cross-reference SOP-DESIGN-01-CREATIVE-TYPOGRAPHY-GUIDE (strikethrough/price-typography handling) + typography-architect SOP 9.3 (PRESENTATION-MASTER-DOCTRINE.md §4) strikethrough handling — there is NO native-text fallback, which Decision 5C eliminated).
4. Write the price-typography rule per ladder slide into design_system.json `price_typography`, each entry naming the live price, the struck prices, and the treatment.

**Enforcement check (what auto-fails):**
- Any LADDER slide without a price-typography rule = FAIL.
- The flat-gold/strike system applied to only some ladder slides (for example anchor only) = FAIL.
- A dead price not shown struck cumulatively = FAIL.
- The price numeral not the largest type element on a price slide = FAIL.

**PASS example (gold-standard reference deck):** s35 $[ANCHOR] struck in gold, $[DROP1] in flat solid gold; s51 $[ANCHOR] and $[DROP1] struck, $[DROP2] in flat solid gold; s65 three struck, $[DROP3] in flat solid gold; s73 four struck, $[FINAL_PRICE]/$[VIP_PRICE] in flat solid gold. Same system every rung. (Illustrative -- substitute your DISCOVERY VARIABLES.)

**FAIL example (the reference failure case):** gold $[ANCHOR] on the anchor only; $[DROP1], an off-ladder rung, and the final price rendered flat; the creativity that existed was applied inconsistently.

**Outputs:** design_system.json `price_typography`.

**Hand to:** Slide Image Creator (must apply to every ladder prompt); QC Specialist (Phase 3 and Phase 5 check this).

**Failure mode:** If ROLE-07 has not locked the ladder yet, write the system as a template keyed to ladder POSITIONS (ANCHOR/DROP1/etc.) and bind the actual numbers when price_ladder.json lands; never invent prices.

---

### SOP 9.4 -- Per-Slide Type Plan and Anti-Cookie-Cutter Audit

**Purpose:** Produce the single artifact the Slide Image Creator reads: a per-slide entry that fixes the archetype, the weight/treatment, the text anchor, the emphasis word(s), and (if applicable) the price rule, so the image prompt writer renders decisions instead of inventing them. Then audit the whole deck for repetition before handoff.

**The hard rule:** Every slide in the deck has a complete type-plan entry. The completed plan passes the anti-cookie-cutter audit (the adjacency and window checks from SOP 9.2) before it is handed off.

**Inputs:** outputs of SOP 9.1, 9.2, 9.3; slides_copy.md.

**Steps:**
1. For every slide, write a `type_plan` entry: {slide, archetype, text_anchor, headline_treatment (weight + size band), emphasis_words, sub_treatment, price_rule (or none), hook_treatment (A4 pure-type with image at low opacity, or none), logo_placement (defer to STYLE BLOCK chip)}.
2. For hook-anchor slides, set hook_treatment = "A4 type-dominant, image at 10 to 20 percent opacity behind the words or no image" and confirm the slide carries the hook line as the hero, nowhere else (cross-reference the Hook Doctrine; the hook is NOT a footer).
3. Run the anti-cookie-cutter audit across the full plan: adjacency check (no two consecutive slides identical archetype + anchor) and window check (3 distinct archetypes per 5-slide window). Fix and re-audit until clean.
4. Write design_system.json (machine-readable) and design_system.md (human-readable summary: the weight ladder table, the archetype rotation, the price system, and the per-slide plan).
5. Register in system_registry.json. Notify the Slide Image Creator that the design system spec is required pre-reading before Phase 2, and notify the Director that the spec is delivered.

**Enforcement check (what auto-fails the deck plan):**
- Any slide missing a type_plan entry = FAIL.
- Audit not run before handoff = FAIL.
- Any adjacency or window violation remaining at handoff = FAIL.
- Any hook-anchor slide whose hook_treatment is not A4 pure-type = FAIL.

**Outputs:** working/typography/design_system.json, working/typography/design_system.md.

**Hand to:** Slide Image Creator (mandatory pre-reading, paired with the Brand Steward's archetype palette handoff).

**Failure mode:** If slides_copy.md is incomplete (slides still being written), produce the plan for the locked slides and mark the open slides PENDING; deliver the rest only when copy is final. Never hand off a partial plan as if complete.

---

## AF-DARK-SLIDE — No Dark Slides (AUTO-FAIL)

Slides MUST use LIGHT / bright backgrounds by DEFAULT. DARK or black-background slides are NOT ALLOWED unless the CLIENT EXPLICITLY requests a dark theme via the intake flag `client_dark_theme: true`. Light is the default; dark is opt-in by client request only.

- DEFAULT: Light / bright background slides
- ALLOWED dark: Only when `client_dark_theme: true` is set in working/copy/intake.json
- AUTO-FAIL: Any dark/black/near-black default background without `client_dark_theme: true`

**Before authoring the design system:** check `working/copy/intake.json` for `client_dark_theme: true`. If absent or false, the design system MUST specify light/bright backgrounds for all archetypes. Never prescribe dark, black, or near-black (#000, #111, #222, #1a1a1a) backgrounds in the design system without that flag set.

**Failure message:** `AF-DARK-SLIDE: Dark/black background detected in design brief but client_dark_theme is not set. Light backgrounds are required by default.`

---
## Restored SOP wording (append-only; worker-consolidation loss recovery)

**The hard rule:** Every slide tagged LADDER (ANCHOR, DROP1, DROP2, DROP3, FINAL) MUST render under the same three-part price-typography system: (1) the LIVE price as a flat solid brand-gold hero numeral (a single solid hex; no gradient fill, no glow -- AF-GRAD bans both on type); (2) every DEAD (superseded) price struck through with a DRAWN gold diagonal double-strike, shown cumulatively; (3) the price numeral is the hero of the slide (largest type element), per master SOP rule "numbers are heroes." The system is identical across all ladder slides; only which price is live changes.
2. Define the flat solid gold (the STYLE BLOCK Primary hex, used as a single solid color), the flat treatment for the live price, and the drawn-gold double-strike for dead prices. Pull the exact gold hex from the STYLE BLOCK Primary.
3. Specify that the strike is a DRAWN diagonal line composited as part of the price tag, never a font strikethrough that the image model may garble (the strike is part of the baked image; cross-reference SOP-DESIGN-01-CREATIVE-TYPOGRAPHY-GUIDE (strikethrough/price-typography handling) + typography-architect SOP 9.3 (PRESENTATION-MASTER-DOCTRINE.md §4) strikethrough handling — there is NO native-text fallback, which Decision 5C eliminated).
