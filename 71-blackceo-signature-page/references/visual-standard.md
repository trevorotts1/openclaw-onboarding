# The written standard for how a page looks

This is the one written standard for two questions no other check asks: is this page beautiful, and
is it likely to convert. The reviewer scores pictures of the page against the eighteen lines below.
Other documents point here and repeat none of it. The same words, as data, are in
`references/visual-standard.json`, which `scripts/visual_check.py` reads; a test keeps the two files
word for word the same, so change both together.

This check stands beside the others and replaces none of them. `references/html-qc-rubric.md` still
asks whether the page matches its approved mockup, and `scripts/validate_page.py` still measures it.

## What is looked at

Pictures of the built page at phone width (390) and desktop width (1440):

- the first screen alone, at each width;
- the full page, at each width, whole and cut into parts of two screens so small type can be read;
- the open form, at each width, when the page has a form.

After Skill 6 installs the page, the look is taken again on the two live pictures Skill 71 already
saves, `ghl-install-test/evidence/mobile.png` and `ghl-install-test/evidence/desktop.png`.

## How to score

Score every line from 0 to 10. The three descriptions are fixed points: a 9 sits between the 10 and
the 8, a 7 or a 6 between the 8 and the 5, and anything worse than the 5 scores below it. When the
phone and the desktop deserve different scores, give the lower one.

Every score needs a reason of at least 40 characters that says what was seen and where on the page.
A place is a section by its number ("section 4"), a part of the full-page picture ("part 2") or one of
these: first screen, first phone screen, first desktop screen, phone screen, top of the page, middle of the page, bottom of the page, foot of the page, header, masthead, logo bar, hero, first button, last button, closing band, closing panel, checkout panel, registration strip, offer strip, proof strip, caption strip, founder letter, footer, open form, form popup, form heading, form button.

Line 17 is scored only when the packet holds an ad match brief. Every other line is always scored.

## Design

### 1. First impression and a clear focal point (`first_impression`)

- **10:** One glance at the first screen, on phone and on desktop, lands on one thing; that thing is the promise or the person who carries it, and the page already feels like this brand and no other.
- **8:** The first screen has one clear focal point at both widths, but a second element pulls a little or the brand feeling takes a moment to arrive.
- **5:** Two or more things compete on the first screen, or nothing leads; the eye wanders before it finds the headline.

### 2. Type: scale, pairing, line length, rhythm (`type`)

- **10:** Headline, subhead, body and small print are clearly different sizes; the two or three faces belong together; lines hold about 45 to 75 characters on desktop and 30 to 45 on the phone; the space around headings repeats all the way down.
- **8:** The sizes are distinct and easy to read and the faces agree, with one or two blocks where a line runs long, a heading wraps badly or the rhythm slips.
- **5:** Sizes sit too close together or jump at random, lines run too wide or too narrow in several sections, or a face looks like a system default.

### 3. Spacing and alignment (`spacing_alignment`)

- **10:** Every edge lines up with something, related things sit close and unrelated things sit apart, and the gaps between sections keep one steady beat at both widths.
- **8:** The spacing is steady and the edges line up, with one or two gaps that are a little too tight or too loose.
- **5:** Gaps look accidental, edges miss each other in several sections, or large empty areas sit beside crowded ones.

### 4. Colour and contrast, with Signature energy (`colour_contrast`)

- **10:** The client's own colours run at full strength: deep darks, clean lights, the hero colour owning whole sections, the accent kept for the action, and every word easy to read on its ground.
- **8:** The client's colours are strong and every word reads easily, with one section that goes pale, flat or safe.
- **5:** The page is muted, grey, beige or pastel, a colour that is not the client's appears, or some words take effort to read on their ground.

### 5. Pictures: quality, crop, fit to the words (`pictures`)

- **10:** Every picture is sharp, well lit and cropped on its subject, and shows what the words beside it say; taking one away would lose part of the story.
- **8:** Pictures are sharp, well cropped and fit the words, with one that is ordinary or only loosely tied to its section.
- **5:** Several pictures look like stock, crop a head or a hand badly, look soft, or could sit beside any words.

### 6. Depth and layering (`depth_layering`)

- **10:** Pictures, words and shapes overlap on purpose: subjects break their frames, cards sit over photos, shadows agree on one light, and what is in front is never in doubt.
- **8:** Several sections have real layers with clean edges and shadows, and the rest are flat by choice.
- **5:** Everything sits flat in stacked boxes, or the shadows and overlaps look stuck on and disagree with each other.

### 7. Variety from section to section with one family feel (`variety_one_family`)

- **10:** No two neighbouring sections share a layout, the ground and the scale keep changing, and still every section plainly belongs to the same page.
- **8:** Neighbouring sections differ and the family feeling holds, with one pair that looks alike or one section that feels borrowed.
- **5:** The same picture-beside-text block or card row repeats down the page, or the sections look as if they came from different sites.

### 8. Phone design, judged as its own design (`phone_design`)

- **10:** The phone page reads as if it was designed first: its own crops, generous type, wide buttons within reach of the thumb, and no moment that looks like a squeezed desktop.
- **8:** The phone page is comfortable and complete, with one or two sections that are plainly the desktop section stacked.
- **5:** The phone page is the desktop page made narrow: small type, long grey runs of text, pictures cropped by accident or columns too thin to read.

### 9. Polish: nothing broken, cramped, cut or orphaned (`polish`)

- **10:** Nothing is broken, cramped, cut off or orphaned at either width: no single word stranded on a line, no picture edge out of place, no uneven button.
- **8:** Nothing is broken or cut off; one or two small marks remain, such as a stranded word or a slightly uneven gap.
- **5:** Several small faults show at a glance: stranded words, crowded edges, a cut shape, uneven buttons or a section that looks unfinished.

### 10. Not a template: could this be mistaken for a generic AI page (`not_a_template`)

- **10:** Nobody would take this for a generic AI page: at least three choices on it, such as a crop, a headline turn or a section shape, could only have been made for this brand and this offer.
- **8:** It does not look generic; most sections carry a choice made for this brand, and one or two could sit on another site.
- **5:** With the logo covered it could be any company's page: rows of like cards, everything centred, gradient panels, icon lists or stock scenes.

## Conversion

### 11. The promise is understood in five seconds (`promise_in_five_seconds`)

- **10:** From the first screen alone, in five seconds, a stranger can say what they get, who it is for and why it matters to them.
- **8:** From the first screen alone a stranger can say what they get and who it is for, once they have read the line under the headline.
- **5:** The first screen may be handsome or clever, but a stranger has to scroll or guess to say what is being offered.

### 12. The first button is visible, obvious and says the outcome (`first_button`)

- **10:** The first button is on the first screen at both widths, is the strongest shape there, and its words name the outcome the visitor gets.
- **8:** The first button is on the first screen at both widths and easy to find, and its words say what happens, though the outcome could be sharper.
- **5:** The first button blends in, sits at the very edge of the screen, or says something empty such as Submit, Learn more or Click here.

### 13. The path down the page pulls the eye to the next step (`path_down`)

- **10:** Each section makes the next one wanted: a line, a look, a shape or a colour leads the eye down, and a button appears where a visitor is ready for it.
- **8:** The page pulls the eye down and buttons come at sensible places, with one section where the pull goes slack.
- **5:** Sections could be shuffled without anyone noticing, there are dead stops, or a long stretch passes with no next step.

### 14. The offer is clear when it arrives (`offer_clear`)

- **10:** When the offer arrives it is unmistakable: what is included, what it does for the visitor and what to do next can all be taken in without reading every word.
- **8:** The offer is complete and clear once read, with one part that has to be looked for.
- **5:** The offer is buried in text or spread over several sections, and a visitor could reach the button unsure what they are getting.

### 15. Doubts are answered at the buttons (`doubts_answered`)

- **10:** Beside or under every main button a short line answers the doubt a visitor has at that moment, in words that are specific to this offer.
- **8:** Most main buttons carry a useful line of reassurance; one is missing it or carries a general one.
- **5:** Buttons stand alone, the reassurance sits far from them, or it is a stock phrase that answers nothing.

### 16. The form looks short and safe (`form_short_safe`)

- **10:** The open form asks only for what the offer needs, fits the phone screen, says what happens next on its button and looks like part of the same page. On a page with no form of its own, the button and the words around it make the next step look just as short and safe.
- **8:** The open form is short and tidy and its button is clear, with one field, label or line that could go or be plainer. On a page with no form of its own, the next step looks safe with one thing left unsaid.
- **5:** The form looks long, cramped or unlike the page, its button says Submit, nothing says what happens to the visitor's details, or the page has a form and no picture shows it open. On a page with no form of its own, the visitor cannot tell where the button leads.

### 17. Match with the ad, when there is one (`ad_match`)

- **10:** The first section carries the ad's promise in the ad's own words, with the same offer, the same feeling and the same look, so the click feels like one step.
- **8:** The ad's promise and offer are on the first screen in the ad's own words, and the look is close though not the same.
- **5:** The promise is reworded, sits below the first screen or is mixed with another one, or the page looks as if a different company made it.

### 18. Nothing competes with the main action (`one_action`)

- **10:** One action runs the whole page: no menu, no outside link and no second offer, and everything else stays quieter than the main button.
- **8:** There is one main action and nothing leads away from it, with one element that is a little too loud beside it.
- **5:** A menu, a social link, a second button style or a second offer competes with the main action.

## Automatic fails

Any one of these fails the page, whatever the scores say. An automatic fail is something seen, not a
score, so it counts from every look, a look that is not the middle one included.

- **Unreadable text** (`unreadable_text`): Any words a visitor cannot read at the size and on the ground they are shown.
- **A face under words** (`face_under_words`): Words printed over any part of a face.
- **A broken or empty picture** (`broken_or_empty_picture`): A picture that did not load, an empty frame or a placeholder box.
- **No button on the first phone screen** (`no_button_first_phone_screen`): The first phone screen shows no button a visitor can press.
- **Sideways scroll** (`sideways_scroll`): Anything wider than the screen, so the page moves sideways.
- **Private labels showing** (`private_labels_showing`): A production word meant for the team is on the page, such as a section number, a slot name or a bracketed note.
- **A garbled word** (`garbled_word`): A misspelled, broken or nonsense word, on the page or inside a picture.

## The pass rule

- Every scored line is 8 or higher.
- The average is 8.5 or higher, over every scored line of the page.
- There is no automatic fail.

The page is looked at twice, and both looks must meet the rule. When the two averages differ by more
than 1.5, a third look is taken and only the middle one of the three counts.

After a repair only the lines that failed are scored again. The average of that round still covers every
line: each look's newest score of each line, so a new score replaces the old one, higher or lower. A look
the round before did not count takes the counted look's scores for the lines not scored again. The third look
is still decided on the lines scored in that round alone: their two averages, and the middle one of three.

## How it stays honest

- **A different session.** The reviewer works in a session that is not the builder's. A receipt whose
  reviewer is the builder, or is unknown, does not pass.
- **The sight test comes first.** Each packet holds a freshly drawn picture of a code word. The
  reviewer reads the word back before scoring. A wrong or missing word closes the packet: the answer is
  "no model here can see pictures", and no score is accepted for it. Only a new packet, with a new word,
  opens the look again. `scripts/visual_repair.py` makes one such packet in a round, for a second reviewer,
  when the first one stopped before its first score; a second stop ends the look.
- **The pictures are pinned.** The receipt holds the packet's hash and the packet holds the hash of
  every picture. If a picture or the page changes, the look no longer counts and must be taken again.
- **No made-up score.** The script calls no model. It reads receipts that `scripts/write_review.py`
  wrote in the reviewer's own session, and a score with no reason, or a reason with no place, is refused.

## The commands

```bash
python3 scripts/visual_check.py packet <run_dir>                  # builder side: pictures, standard, plan, ad brief
python3 scripts/visual_check.py sight-test <run_dir> --word <WORD> # reviewer: the word read off the picture
python3 scripts/visual_check.py verify <run_dir>                  # applies the pass rule
```

`packet` writes `private/visual-check/<stage>/packet.json`, whose `steps` tell the reviewer exactly what
to do. The reviewer writes one Review Receipt v2 for each look (`visual-check-1`, `visual-check-2` and,
only when asked for, `visual-check-3`) with the packet as the artifact. `verify` writes the outcome to
`result.json` beside the packet: `passed`, `failed`, `third_look_needed`, `no_sight` or `refused`, with the
failing lines and their reasons.

- A run that does not use design system 2 gets "not applicable" and exit 0.
- `--live` looks at the two live pictures instead (stage `ghl-install-test`).
- `--look-only` scores a page of any design system from pictures the caller names, for example one step
  of a multi-step set: `--picture full-390=<file> --picture full-1440=<file>`, and `form-390` and
  `form-1440` for the open form. The files sit inside the folder given as `<run_dir>` and are 390 or
  1440 pixels wide, or a whole multiple of it. Give each page its own folder.
- The shared popup is opened and pictured by `packet` itself. A form of any other kind has to be
  pictured open by the builder and named with `--picture`; an opt-in page without it gets no packet.

## What a pass does not prove

A pass says one reviewer that can see scored these pictures at or above the bar, twice. It does not
prove that people like the page better, which is a blind comparison, or that more visitors sign up,
which is a real split test on real visitors.
