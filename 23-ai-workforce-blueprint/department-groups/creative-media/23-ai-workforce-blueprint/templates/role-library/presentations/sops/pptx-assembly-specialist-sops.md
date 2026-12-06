# SOPs Mirror -- PPTX Assembly Specialist

**Source:** presentations/pptx-assembly-specialist.md
**Extract:** Section 9 (Standard Operating Procedures) verbatim mirror.
**Authority:** This file mirrors the role file. The role file is authoritative. If they diverge, the role file wins and this mirror must be regenerated.

---

## 9. Standard Operating Procedures (Numbered)

Master authority: universal-sops/CLIENT-WEBINAR-DECK-SOP.md
> **Phase-Code Map (per FIX of the short-code reconciliation):** the numeric short codes below resolve to manifest ids in `universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json` (manifest_version 70, 53 phases) exactly per the Director's Phase-Code Map (director-of-presentations.md Section 9). This role's own phases: assembly `P8-ASSEMBLE` (order 8), PDF export `P8.1-PDF-EXPORT` (8.1), workbook `P8.25-WORKBOOK` (8.25), notes sync `P9.5-NOTES-SYNC` (8.7); the render this role receives comes from `P4-RENDER` (4.9) and its image QC from `P-IMAGE-QC` (4.95); final aggregation is `P-QC-AGGREGATE` (8.65) and delivery is `P9-DELIVER` (9). The manifest id is the canonical key when reading a manifest row.

> **Phase-Code Map (per FIX of the short-code reconciliation):** the numeric short codes below resolve to manifest ids in `universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json` (manifest version: read it from the file; the live read at regeneration was manifest_version 75, 56 phases) exactly per the Director's Phase-Code Map (director-of-presentations.md Section 9). This role's own phases: assembly `P8-ASSEMBLE` (order 8), PDF export `P8.1-PDF-EXPORT` (8.1), workbook `P8.25-WORKBOOK` (8.25), notes sync `P9.5-NOTES-SYNC` (8.7); the render this role receives comes from `P4-RENDER` (4.9) and its image QC from `P-IMAGE-QC` (4.95); final aggregation is `P-QC-AGGREGATE` (8.65) and delivery is `P9-DELIVER` (9). The manifest id is the canonical key when reading a manifest row.

### SOP 9.1 -- PPTX Build with Embedded Speaker Notes

**When to run:** when the engine dispatches P8-ASSEMBLE (its inputs are renders/slide-*.png and working/deliverables/PRESENTERS-SPEECH.md).

**Inputs:**
- renders/slide-*.png (all slides, zero-padded, in order)
- working/deliverables/PRESENTERS-SPEECH.md
- working/copy/slides.json

**NATIVE TEXT/ELEMENT OVERLAYS ARE ELIMINATED (Decision 5C -- AF-OVERLAY-DELIVERED).**

This role NEVER composites native PPTX text. The legacy `pptx_text_overlays.json` native-text-overlay subsystem (the overlays dict read, the `add_textbox` loop, strike support, the typography-safe assembler spec, the gradient scrim) is REMOVED.

**Archival reference -- decommissioned overlay subsystem specification (preserved by U003 rescue):**

The eliminated subsystem included: a strike-capable overlay support mechanism with `{"strike": true}` property on any run, requiring OOXML `<a:rPr>` with `strike="sngStrike"` set via `run.font._rPr.set("strike", "sngStrike")` (python-pptx direct XML manipulation); and a Typography-Safe Assembler Spec (former SOP 9.4) with six non-optional rules: (1) autofit banned (`noAutofit`), (2) fixed-box sizing from pptx_text_overlays.json, (3) rendered-text-height measurement with collision assert, (4) bottom-anchoring for price/hook entries, (5) build-time collision assert across all slide overlays, and (6) a bottom-up gradient scrim (rgba 0,0,0,0.65) behind overlay text boxes on photographic backgrounds. The full specification is preserved in the U003 rescue backup archive. Every slide ships as a SINGLE composed GPT Image 2.6 Sunburst image with its text baked in by the model; the only legitimate PPTX text part is the off-slide speaker-notes pane.

- If a slide's verbatim text garbles, misspells, or duplicates at image QC, the remedy is NEVER a native overlay. The Slide Image Creator RE-PROMPTS and RE-SEEDS the slide (new prompt, new seed) and re-renders. If the garble PERSISTS after the re-prompt/re-seed loop, it ESCALATES TO A HUMAN — it is never papered over with a native text box.
- The mere PRESENCE of a `pptx_text_overlays.json` file in the run dir at assembly is a hard auto-fail (AF-OVERLAY-DELIVERED). If you find one, HALT and report it to the Director; do not delete it. Route the affected slide back to the re-prompt/re-seed loop.
- A delivered PPTX whose any slide carries a native (non-notes) on-slide text run instead of a composed image is AF-OVERLAY-DELIVERED. `scripts/build_deck.py` enforces this both at preflight (`_chk_no_overlay`) and at the postflight completeness gate.
- The LOGO is the ONLY other picture, and it is NOT native text: on a deck rendered with a URL logo the model places the mark image-to-image (nothing is composited); on a deck rendered with a LOCAL logo file, `assemble_pptx` adds that exact file as a picture shape, top-right, about 13 percent of the slide width, 0.25 inch margin, on every slide (SOP-IMG-05 Rule A). There is no Pillow composite and no `logo_composite_log.json`.

**Steps:**
1. Verify slide count with one Python one-liner that lists `renders/` and compares it to the number of rows in `slides.json`:
   ```bash
   python3 -c "import glob,json,sys; d=json.load(open('working/copy/slides.json')); rows=len(d if isinstance(d,list) else d['slides']); renders=len(glob.glob('renders/slide-*.png')); print(f'slides.json rows={rows} renders={renders}'); sys.exit(0 if rows==renders else 1)"
   ```
   A non-zero exit halts assembly: notify the Director.
2. Verify presenter_notes.json has exactly slide_count_final entries. If fewer entries than slides: flag missing notes to the Director. Do not assemble with missing notes.
3. **AF-OVERLAY-DELIVERED guard.** Confirm there is NO `pptx_text_overlays.json` anywhere in the run dir (working/copy/, working/checkpoints/, or the run root). If one exists, HALT and report it to the Director; do not delete it. Route the affected slide(s) back to the Slide Image Creator's re-prompt/re-seed loop (then human escalation if garble persists). Native text overlays are eliminated; assembly composites ONLY the single GPT Image 2.6 Sunburst image per slide (plus the off-slide speaker-notes pane and, on a local-logo deck, the exact logo picture per SOP-IMG-05 Rule A).
3a. **Canonical assembler only (AF-CANONICAL-RENDER-BYPASS).** The deck is assembled by the canonical renderer `scripts/build_deck.py` `assemble_pptx()`, invoked ONLY through `scripts/run_signature_deck.py`. That function adds ONLY `add_picture` (full-bleed kie.ai image) + `add_picture` (the exact local logo file, when the deck has one) + the off-slide notes pane, and emits ZERO `add_textbox`. You do NOT hand-write or run a parallel per-deck assembler (no `working/phase*_assemble.py`, no improvised renderer). A hand-rolled per-deck assembler/renderer is AF-CANONICAL-RENDER-BYPASS (and AF-RENDERER); a locally fabricated slide canvas (`Image.new(...)` for a 2048×1152 card, or a PowerPoint-drawn typography card) is AF-LOCAL-CANVAS. The python in step 4 is the REFERENCE SPEC of the canonical assembler's image-only behavior, not a license to author a separate assembler. In the shipped path the assembler reads the verified `working/renders/slide-NN.png` set that the render step produced; `working/media-library/` is the QC-passed delivery and upload copy. A gate is skippable ONLY via an explicit, LOGGED owner/founder `owner_skip_approval` token in `process_manifest.json`.
3b. **Workspace discipline (AF-DH1 prevention):** All intermediate files (prompts, renders, QC logs, manifests, scripts) MUST remain under `working/`. Output PPTX goes to `working/deliverables/{deck_slug}-FINAL.pptx` and PDF to `working/deliverables/{deck_slug}-FINAL.pdf`. Nothing may hard-code `BUNDLE_DIR = ~/Downloads/<DECK>` or any client delivery path as its working directory -- that path is owned exclusively by Delivery Concierge SOP 9.0. Verify now; refuse to proceed if any of these conditions are violated.
4. Reference only: canonical `build_deck.assemble_pptx()` behaves as follows (do not write this file):
   ```python
   from pptx import Presentation
   from pptx.util import Inches  # Inches ONLY -- no Pt/RGBColor: this assembler
   # draws ZERO native text, so text-formatting primitives are deliberately absent.
   import json, os, glob, re

   # Configuration
   SLIDE_WIDTH_INCHES = 10.0   # build_deck.SLIDE_WIDTH_IN
   SLIDE_HEIGHT_INCHES = 5.625  # build_deck.SLIDE_HEIGHT_IN
   MEDIA_DIR = "working/media-library"
   NOTES_FILE = "working/copy/presenter_notes.json"
   OVERLAYS_FILE = "working/copy/pptx_text_overlays.json"  # ELIMINATED — present == AF-OVERLAY-DELIVERED (halt)
   OUTPUT_FILE = "working/deliverables/{deck_slug}-FINAL.pptx"

   prs = Presentation()
   prs.slide_width = Inches(SLIDE_WIDTH_INCHES)
   prs.slide_height = Inches(SLIDE_HEIGHT_INCHES)

   with open(NOTES_FILE) as f:
       notes = {item["slide_number"]: item["presenter_note"] for item in json.load(f)}

   # AF-OVERLAY-DELIVERED: native text overlays are ELIMINATED. The assembler
   # composites ONLY the single composed GPT Image 2.6 Sunburst image per slide (all text is
   # baked into the image by the model) plus the off-slide speaker-notes pane. If a
   # pptx_text_overlays.json exists, HALT (do not read it) — it is an auto-fail.
   if os.path.exists(OVERLAYS_FILE):
       raise SystemExit(
           "AF-OVERLAY-DELIVERED: pptx_text_overlays.json is present. The native-text "
           "overlay path is eliminated (Decision 5C). HALT and report it to the "
           "Director; do not delete it. Re-prompt/re-seed the affected slide; "
           "escalate to a human if garble persists.")

   blank_layout = prs.slide_layouts[6]  # blank layout

   image_files = sorted(glob.glob(os.path.join(MEDIA_DIR, "slide-*.png")),
                       key=lambda x: int(re.search(r'slide-(\d+)', x).group(1)))

   for idx, img_path in enumerate(image_files):
       slide_number = idx + 1
       slide = prs.slides.add_slide(blank_layout)

       # Full-bleed composed image (the ONLY visual on the slide; all text baked in
       # by GPT Image 2.6 Sunburst; the shipped assembler also adds the exact local logo file as a
       # second picture, top-right, when the deck has one, SOP-IMG-05 Rule A).
       # ONLY add_picture is permitted -- there is NO add_textbox / add_shape /
       # placeholder-text call anywhere in this assembler. Text-on-slide is absent
       # by construction, not by discipline.
       pic = slide.shapes.add_picture(img_path, Inches(0), Inches(0),
                                      Inches(SLIDE_WIDTH_INCHES), Inches(SLIDE_HEIGHT_INCHES))

       # Speaker notes (off-slide pane — the ONLY legitimate PPTX text part)
       if slide_number in notes:
           notes_slide = slide.notes_slide
           notes_slide.notes_text_frame.text = notes[slide_number]

   def assert_image_only(prs):
       # AF-OVERLAY-DELIVERED structural guard. Every on-slide shape must be a
       # picture; no shape may expose a non-empty on-slide text frame. The off-slide
       # speaker-notes pane (slide.notes_slide) is NOT a slide shape and is exempt.
       for i, slide in enumerate(prs.slides, start=1):
           for shape in slide.shapes:
               if shape.has_text_frame and shape.text_frame.text.strip():
                   raise SystemExit(
                       f"AF-OVERLAY-DELIVERED: slide {i} has a native on-slide text "
                       f"run. The deck is image-only (text baked into the single "
                       f"GPT Image 2.6 Sunburst image). Re-prompt/re-seed the slide; never overlay.")

   assert_image_only(prs)  # structural ban on text-on-slide, enforced in code
   os.makedirs("working/deliverables", exist_ok=True)
   prs.save(OUTPUT_FILE)
   print(f"Saved: {OUTPUT_FILE}")
   ```
5. Run the one sanctioned command for this phase:
   ```bash
   bash scripts/presentation-canonical-entry.sh --run-dir <run-dir> --slides working/copy/slides.json --out out.pptx --phase P8-ASSEMBLE
   ```
   It runs the pre-assembly deck-harmony checkpoint and then attests `P8-ASSEMBLE` against the deck that `build_deck.assemble_pptx()` assembled inside the render dispatch that produced `renders/`. When the engine runs this step by script, this phase runs no command of yours.
6. Verify the output file exists at working/deliverables/{deck_slug}-FINAL.pptx and is non-empty.
7. Open the PPTX with python-pptx and verify: slide count == slide_count_final, first and last slide images are correct, first slide has a non-empty notes field, AND no slide carries any native on-slide text run (every shape on every slide is a picture; the only text part is the off-slide notes pane). A native on-slide text run is AF-OVERLAY-DELIVERED.
8. Notify the Director that `working/deliverables/` files are ready (PPTX + PDF). Do NOT copy any file to ~/Downloads or to `delivery/`; Delivery Concierge SOP 9.0 owns final packaging. Touching the delivery directory from this role is an AF-DH1 trigger.

**Outputs:**
- working/deliverables/{deck_slug}-FINAL.pptx (the assembled deck — image-only slides + off-slide speaker notes; NO native text overlays)
- working/deliverables/{deck_slug}-FINAL.pdf (the portable-document export, produced in SOP 9.2)

**Hand to:** SOP 9.2 (render to PDF for QC), then after Phase 6 QC passes -- hand to Delivery Concierge (ROLE-13) who runs SOP 9.0 to package the clean client bundle. Do NOT copy output files to Downloads directly.

**Failure mode:** If any slide image file is missing or corrupt: halt. Do not assemble with a gap. Notify the Director: "Assembly blocked: slide-NN.png is missing or corrupt. Media Librarian must re-verify."

Garbled-text remedy (NO native overlay — Decision 5C): if a slide's rendered text garbled or misspelled at Phase 5 image QC, the remedy is the Slide Image Creator's RE-PROMPT / RE-SEED loop (new prompt + new seed, re-render the single composed image), and if the garble PERSISTS, HUMAN ESCALATION. This role NEVER writes or reads a pptx_text_overlays.json and NEVER composites a native text box. If you reach assembly and find a pptx_text_overlays.json present, HALT (AF-OVERLAY-DELIVERED) and report it to the Director; do not delete it. Route the slide back to the re-prompt/re-seed loop.

**Deterministic-renderer path (`scripts/build_deck.py`) -- automatic per-slide speaker notes:**

When the deck is assembled via the deterministic fleet renderer `scripts/build_deck.py` (the zero-AI-at-runtime path) the renderer injects per-slide speaker notes AUTOMATICALLY -- you do NOT hand-build a `presenter_notes.json` for this path. The behavior is:

1. **Auto-discovery (non-fatal).** Before assembling, `build_deck.py` searches, in order, for the presenter speech at: `working/presenter-speech/speech.md`, `working/delivery/PRESENTERS-SPEECH.md`, `working/presenter-speech/PRESENTERS-SPEECH.md`, and finally `PRESENTERS-SPEECH.md` in the bundle directory. The FIRST file found wins.
2. **Phase ordering is tolerated.** The deck render is Phase 4; the presenter speech is a Phase 9 artifact written by the Presenters Speech Writer. So at render time the speech is FREQUENTLY absent. When no speech file is found, the renderer logs a clear "no presenter speech found yet ... rendering WITHOUT per-slide notes (non-fatal)" message and assembles the deck with no notes. **A missing speech NEVER blocks the render.** Per-slide notes are a best-effort enrichment, not a render gate. (The full bundle is still enforced separately by the postflight AF-BUNDLE-COMPLETE gate, which requires the speech artifacts to exist before the run can be reported "done.")
3. **`parse_speech_chunks` -- the two marker forms.** When a speech IS found, `build_deck.parse_speech_chunks(speech_text)` splits it into `{slide_no: spoken_text}`. It recognises BOTH per-slide marker forms, anchored to the start of a line, case-insensitive:
   - a markdown heading: `## Slide 7` (1-3 leading `#`s -- `# Slide 7` / `### Slide 7` all match), and
   - an inline marker: `SLIDE 7` (no heading hashes).
   For each marker, the spoken text is everything from the END of the marker/title line up to the start of the next marker (or end of file), stripped of surrounding whitespace. The marker line itself (including any slide title after the number) is a structural cue and is NOT spoken text -- it is dropped. If the same slide number appears more than once, the LAST occurrence wins.
4. **Injection.** For every rendered slide whose ordinal has a non-empty parsed chunk, the renderer sets `slide.notes_slide.notes_text_frame.text` to that chunk. A slide with no chunk gets no notes part at all (never an empty injection).
5. **Mismatch policy (safe in both directions).** Chunk count and slide count need not match. EXTRA chunks (a slide number in the speech that the deck does not contain) are simply skipped -- they match no slide. Deck slides with NO chunk are left with empty/absent notes. A count mismatch is never an error and never halts assembly.

This path is reconciled by `scripts/sync_check.py`: `parse_speech_chunks` is registered in `PIPELINE-MANIFEST.json` under the `P8-ASSEMBLE` phase `emits.checks`, and `sync_check` fails the lockstep gate (drift A8) if that symbol is renamed or removed from `build_deck.py` without updating the manifest.

**REQUIRED -- PER-SLIDE SPEAKER NOTES IN THE NOTES PANE (the self-coaching .pptx; QC enforcement: AF-EMPTY-NOTES-PANE at closeout).**

The shipped `.pptx` must carry, in each slide's NATIVE NOTES pane, that slide's talking points (mirrored from the presenter speech / Presenter Guide), so the FILE ITSELF is self-coaching when opened in PowerPoint. This is in ADDITION to the Presenter Guide PDF. The mechanic is the `slide.notes_slide.notes_text_frame.text` injection above; this rule mandates the OUTCOME.

- **Phase-ordering note (not a render gate).** Because the presenter speech is a later-phase (Phase 9) artifact, the notes pane is FREQUENTLY empty at the Phase-4 render and that is non-fatal at render time (per the auto-discovery rule above). The notes-pane requirement is enforced at CLOSEOUT, after the speech exists: by final delivery, the re-assembled / finalized `.pptx` must have a non-empty notes pane on every audience-facing content slide.
- **Verify (AF-EMPTY-NOTES-PANE).** At closeout, open the final `.pptx` and confirm every content slide's notes pane is non-empty (read `slide.notes_slide.notes_text_frame.text` per slide; structural/section-divider slides with no spoken line are exempt). A final delivery whose content slides ship with empty notes panes (the speech existed but was never injected) fails AF-EMPTY-NOTES-PANE; re-run the deterministic assembly with the speech present so the notes are injected, then re-verify.
---

### Earlier wording kept verbatim (belongs with SOP 9.1 -- PPTX Build with Embedded Speaker Notes)

**When to run:** Phase 6 -- after delivery_verified: true in media_library.json.
- working/media-library/slide-NN.png (all slides, zero-padded, in order)
- working/copy/presenter_notes.json
- working/copy/mission_prd.json (slide_count_final, deck_slug)
- output/[DECK_SLUG].pptx
- The mere PRESENCE of a `pptx_text_overlays.json` file in the run dir at assembly is a hard auto-fail (AF-OVERLAY-DELIVERED). If you find one, HALT, delete it, and route the affected slide back to the re-prompt/re-seed loop.
1. Verify slide count: `ls working/media-library/*.png | wc -l` must equal slide_count_final from mission_prd.json. If it does not, halt and notify the Director.
soffice --headless --convert-to pdf --outdir output/ output/[DECK_SLUG].pptx
This produces output/[DECK_SLUG].pdf. The `soffice --headless --convert-to pdf` command is the documented primary path; the `soffice` binary is the same LibreOffice the Capacity & Reliability Engineer verifies at Step 0.5.
pdftoppm -png -r 100 output/[DECK_SLUG].pdf output/pdf-pages/slide
This produces output/pdf-pages/slide-000001.png through slide-NNNNNN.png.
3. **AF-OVERLAY-DELIVERED guard.** Confirm there is NO `pptx_text_overlays.json` anywhere in the run dir (working/copy/, working/checkpoints/, or the run root). If one exists, HALT: delete it and route the affected slide(s) back to the Slide Image Creator's re-prompt/re-seed loop (then human escalation if garble persists). Native text overlays are eliminated; assembly composites ONLY the single GPT Image 2.6 Sunburst image per slide (plus the off-slide speaker-notes pane and, on a local-logo deck, the exact logo picture per SOP-IMG-05 Rule A).
3b. **Workspace discipline (AF-DH1 prevention):** All intermediate files (prompts, renders, QC logs, manifests, scripts) MUST remain under `working/`. Output PPTX goes to `output/[DECK_SLUG].pptx` and PDF to `output/[DECK_SLUG].pdf`. Nothing may hard-code `BUNDLE_DIR = ~/Downloads/<DECK>` or any client delivery path as its working directory -- that path is owned exclusively by Delivery Concierge SOP 9.0. Verify now; refuse to proceed if any of these conditions are violated.
OUTPUT_FILE = "output/[DECK_SLUG].pptx"
"overlay path is eliminated (Decision 5C). Delete it and re-prompt/re-seed "
"the affected slide; escalate to a human if garble persists.")
os.makedirs("output", exist_ok=True)
5. Run `python3 scripts/run_signature_deck.py …` (P8-ASSEMBLE).
6. Verify the output file exists at output/[DECK_SLUG].pptx and is non-empty.
8. Notify the Director that `output/` files are ready (PPTX + PDF). Do NOT copy any file to ~/Downloads or to `delivery/`; Delivery Concierge SOP 9.0 owns final packaging. Touching the delivery directory from this role is an AF-DH1 trigger.
- output/[DECK_SLUG].pptx (the assembled deck — image-only slides + off-slide speaker notes; NO native text overlays)
- output/[DECK_SLUG].pdf (the portable-document export, produced in SOP 9.2)
- output/[DECK_SLUG].pdf (REQUIRED delivery output, ships alongside the .pptx; also feeds QC)
- output/pdf-pages/slide-NNNNNN.png (one file per slide, for QC)
- output/render_log.json (records `pdf_is_delivery_output` and the `pdf_export_tool` used)
Garbled-text remedy (NO native overlay — Decision 5C): if a slide's rendered text garbled or misspelled at Phase 5 image QC, the remedy is the Slide Image Creator's RE-PROMPT / RE-SEED loop (new prompt + new seed, re-render the single composed image), and if the garble PERSISTS, HUMAN ESCALATION. This role NEVER writes or reads a pptx_text_overlays.json and NEVER composites a native text box. If you reach assembly and find a pptx_text_overlays.json present, HALT (AF-OVERLAY-DELIVERED): delete it and route the slide back to the re-prompt/re-seed loop.

### SOP 9.2 -- Export the Deck to Portable-Document Format (System-Wide Delivery Output + Final QC; manifest id `P8.1-PDF-EXPORT`, order 8.1)

**System-wide rule:** EVERY deck the system produces emits a portable-document-format (`.pdf`) export ALONGSIDE the `.pptx`, so a recipient without PowerPoint can open the deck. The portable-document export is a REQUIRED, verified DELIVERY output of every assembly run -- not merely a transient artifact for QC. The same export both ships to the client and feeds the per-page PNGs the QC Specialist reads. This applies to ALL decks fleet-wide.

**When to run:** Immediately after the PPTX is built (SOP 9.1 complete).

**Inputs:**
- working/deliverables/{deck_slug}-FINAL.pptx

**Steps:**
1. Convert the PowerPoint file to a portable-document-format file using LibreOffice Impress in headless mode (the same LibreOffice headless convert path the design-intelligence-library uses for deck rasterization, cited in `45-design-intelligence-library/library/_system/PPT-ANALYSIS-SOP.md` and `sops/SOP-IMG-02-DIU-INTEGRATION-AND-SEEDING.md`):
   ```bash
   soffice --headless --convert-to pdf --outdir working/deliverables/ working/deliverables/{deck_slug}-FINAL.pptx
   ```
   This produces working/deliverables/{deck_slug}-FINAL.pdf. The `soffice --headless --convert-to pdf` command is the documented primary path; the `soffice` binary is the same LibreOffice the Capacity & Reliability Engineer verifies at Step 0.5.
2. Verify the PDF was created and is non-empty. This `.pdf` is the delivery export, not a throwaway.
3. **Documented fallback if `soffice` is unavailable.** If `soffice` is not on the path or the convert fails, attempt the fallbacks IN ORDER and record which one succeeded in render_log.json (`pdf_export_tool`):
   a. `libreoffice --headless --convert-to pdf --outdir working/deliverables/ working/deliverables/{deck_slug}-FINAL.pptx` (the `libreoffice` launcher is an equivalent alias for `soffice` on installs where the `soffice` shim is absent; cited in `45-design-intelligence-library/library/_system/PPT-ANALYSIS-SOP.md`, which uses `libreoffice --headless --convert-to pdf`).
   b. If neither LibreOffice binary is present, render each per-slide PNG from working/media-library/slide-NN.png into a single PDF using a Python image-to-PDF library already in the box's Python environment (for example, Pillow's `Image.save(..., save_all=True)` to write a multi-page PDF from the ordered slide PNGs). This produces a faithful image-only portable-document export that still opens without PowerPoint.
   c. If no fallback can produce a non-empty PDF, HALT the assembly delivery, flag to the Director and the Capacity & Reliability Engineer that the portable-document export tooling is missing, and request LibreOffice be installed before delivery. Do NOT deliver a deck without its portable-document export; the system-wide rule is not waivable.
4. Extract PDF pages to PNG using pdftoppm (for QC):
   ```bash
   pdftoppm -png -r 100 working/deliverables/{deck_slug}-FINAL.pdf working/deliverables/pdf-pages/slide
   ```
   This produces working/deliverables/pdf-pages/slide-000001.png through slide-NNNNNN.png.
5. Verify: page count from the PDF (and from pdftoppm) matches slide_count_final AND matches the PPTX slide count. If the PDF has fewer pages than expected (LibreOffice sometimes drops slides with very large images), flag to the Director and do not deliver until the page counts match.
6. Write a render_log.json to working/deliverables/render_log.json: `{ "pptx_path": "...", "pdf_path": "...", "pdf_is_delivery_output": true, "pdf_export_tool": "soffice|libreoffice|pillow-image-pdf", "page_count": N, "slide_count_final": N, "pptx_slide_count": N, "counts_match": true, "rendered_at": "ISO timestamp" }`.
7. Run the assembly quality gate (Gate 6): assert BOTH working/deliverables/{deck_slug}-FINAL.pptx and working/deliverables/{deck_slug}-FINAL.pdf exist, are non-empty, and have matching page/slide counts. Halt delivery on any failure.
8. Send the PDF path and the pdf-pages directory to the QC Specialist for Phase 6 QC. The same `.pdf` is carried forward as a delivery output to the Media Librarian / Delivery Concierge.

**Outputs:**
- working/deliverables/{deck_slug}-FINAL.pdf (REQUIRED delivery output, ships alongside the .pptx; also feeds QC)
- working/deliverables/pdf-pages/slide-NNNNNN.png (one file per slide, for QC)
- working/deliverables/render_log.json (records `pdf_is_delivery_output` and the `pdf_export_tool` used)

**Hand to:** QC Specialist -- Presentations (Phase 6 final deck QC); the `.pptx` and the `.pdf` together travel to the Media Librarian / Delivery Concierge for delivery.

**Failure mode:** If `soffice` is not installed: run the documented fallback chain in step 3 (libreoffice alias, then the Pillow image-to-PDF fallback) and flag to the Director and Capacity & Reliability Engineer. The C&RE should have verified LibreOffice is available in the Step 0.5 capacity probe. If no path can produce a non-empty portable-document export, HALT delivery and request LibreOffice be installed; never deliver a `.pptx` without its `.pdf` (the system-wide rule).

---

### Earlier wording kept verbatim (belongs with SOP 9.2 -- Export the Deck to Portable-Document Format (System-Wide Delivery Output + Final QC; manifest id `P8.1-PDF-EXPORT`, order 8.1))

a. `libreoffice --headless --convert-to pdf --outdir output/ output/[DECK_SLUG].pptx` (the `libreoffice` launcher is an equivalent alias for `soffice` on installs where the `soffice` shim is absent; cited in `45-design-intelligence-library/library/_system/PPT-ANALYSIS-SOP.md`, which uses `libreoffice --headless --convert-to pdf`).
b. If neither LibreOffice binary is present, render each per-slide PNG from working/media-library/slide-NN.png into a single PDF using a Python image-to-PDF library already in the box's Python environment (for example, Pillow's `Image.save(..., save_all=True)` to write a multi-page PDF from the ordered slide PNGs). This produces a faithful image-only portable-document export that still opens without PowerPoint. Native text overlays added in SOP 9.1 are baked into the rasterized PDF only when the PNG already carries them; when overlays were applied natively (SOP 9.3 / 9.4), prefer a LibreOffice path so the overlay text is preserved, and flag the limitation if only the image fallback is available.
6. Write a render_log.json to output/render_log.json: `{ "pptx_path": "...", "pdf_path": "...", "pdf_is_delivery_output": true, "pdf_export_tool": "soffice|libreoffice|pillow-image-pdf", "page_count": N, "slide_count_final": N, "pptx_slide_count": N, "counts_match": true, "rendered_at": "ISO timestamp" }`.
7. Run the assembly quality gate (Gate 6): assert BOTH output/[DECK_SLUG].pptx and output/[DECK_SLUG].pdf exist, are non-empty, and have matching page/slide counts. Halt delivery on any failure.

### SOP 9.3 / 9.4 -- ELIMINATED (Decision 5C, AF-OVERLAY-DELIVERED)

The former SOP 9.3 (Native-Text Overlay Fallback) and SOP 9.4 (Typography-Safe
Assembler Spec with six rules: autofit ban, fixed-box sizing, rendered-height assertion,
bottom-anchoring, collision assert, and bottom-up gradient scrim) are **removed**.
The full specification is archived in the U003 rescue backup.

The native PPTX text/element-overlay path no
longer exists: there is no `pptx_text_overlays.json`, no `add_textbox` loop, no
strike support, no rendered-height/collision asserts, and no gradient scrim. Every
slide is a SINGLE composed GPT Image 2.6 Sunburst image with its text baked in by the model;
the only legitimate PPTX text part is the off-slide speaker-notes pane.

- Garbled / misspelled text is fixed ONLY by the Slide Image Creator's re-prompt /
  re-seed loop (new prompt + new seed, re-render the composed image), then HUMAN
  ESCALATION if it persists. A native text overlay is never the remedy.
- The mere presence of a `pptx_text_overlays.json` file at assembly, or any native
  (non-notes) on-slide text run in the delivered PPTX, is a hard auto-fail
  (AF-OVERLAY-DELIVERED), enforced by `scripts/build_deck.py` `_chk_no_overlay` at
  preflight and at the postflight completeness gate.
- The LOGO is NOT native text: a URL logo is placed by the image model (image-to-image),
  and a local logo file is added by `assemble_pptx` as a picture shape (SOP-IMG-05
  Rule A). There is no Pillow composite.

---

### SOP 9.5 -- Governed Motion Audit (P8.15-MOTION, Skill 72 MG-036)

The ONE narrow exception to the single-composed-image rule: a complete,
authenticated Skill 72 motion composition may be embedded in a slide as a
media shape. It is not native text, not an overlay, and never a substitute
for the composed still: the slide's composed image IS the component's
poster (byte-identical), and the movie plays on top of it.

- **Election first.** Motion exists only when the deck elected it (intake
  `want_motion_graphics`, default NO). Hard cap: 2 pieces per deck.
  Slot A is slide 1; Slot B is a section divider. No election, no embed.
- **Authentication, never trust.** A component is embedded only after
  `build_deck.py` validates its governed MG-035 package in the current
  run: package record, MG-034 QC verdict pass, poster parity, render
  receipt binding, artifact hashes, silent 1920x1080 30 fps H.264,
  4.0 to 8.0 seconds, at most 20 MB. Any failure degrades the slide to
  its static still with a `MOTION_*` reason code in
  `working/checkpoints/motion.json`. Never embed an unvalidated MP4,
  never rename an MP4 to a slide PNG, and never wave a package through
  because its filename looks right.
- **This role's phase.** P8.15-MOTION (script `scripts/motion_phase.py`)
  runs after assembly: it re-proves every claimed embed against the
  delivered deck's media parts by hash, records pieces that landed
  after assembly as `produced_late_not_embedded`, and writes
  `working/checkpoints/slide_media_manifest.json` for the webinar
  build. A record claiming an embed the deck does not carry fails the
  phase.
- **Production contract (Item 34 R2, adopted at dispatch 2026-10-17).**
  Production is OUT of pipeline: there is no in-pipeline render phase,
  no render script, and no second motion ledger. For a deck whose
  intake election is YES (`want_motion_graphics`, recorded in
  `working/checkpoints/motion.json`'s election block, which cites
  this contract), the run's Director of Presentations launches ONE
  Skill 72 Motion Graphics V2 job per elected slot, in
  `powerpoint_graphic` mode, once the slide plan and copy lock (the
  job's inputs are THIS run's brand: the run's STYLE BLOCK, brand
  palette and logo, plus the slot slide's approved verbatim copy
  strings from the locked slides.json; no new copy is authored for
  motion). Skill 72's own pipeline governs the job end to end (job
  package, its approval policy, a readiness-proven render adapter,
  the MG-034 QC gate, MG-035 packaging). The finished governed
  package is staged into the run's `working/motion/slide-NN/`
  workspace (manifest.json, renders/artifacts.json,
  delivery/poster.png, and the package/ directory) BEFORE
  P8-ASSEMBLE runs: assembly authenticates and embeds whatever is
  staged at that moment, and this role's audit then proves it. A
  package that lands after assembly is never waited on and never
  retro-embedded by the run; it is recorded
  `produced_late_not_embedded` and the deck stands complete on its
  static slides.
- **Fallbacks stay separate.** The PDF/export fallback for a motion
  slide is the labeled poster derivative, never the diagnostic deck
  and never an obscured movie. Playback inside Microsoft PowerPoint
  is UNVERIFIED on every platform; claim embed structure and hashes
  only.

Full contract: `72-motion-video-plus/references/integration-contracts.md`.

---
