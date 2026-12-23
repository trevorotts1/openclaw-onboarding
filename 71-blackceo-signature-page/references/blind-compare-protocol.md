# Blind comparison: design system 1 against design system 2

**Status: not yet proven.** The kit is ready; Trevor's proof run has not happened. Until it has, no
report, page or message may say that the new pages are better than the old ones by any measure.

The tool is `scripts/blind_compare.py`. It calls no model, buys nothing and publishes nothing.

## What it compares

Three frozen briefs, the teaching cases of the Standard copy guide, in
`tests/fixtures/blind_briefs/`:

| Brief | Page | Visitor |
|---|---|---|
| `return-to-yourself` | opt-in page, long-form copy | cold |
| `own-your-week` | sales page, standard copy | warm |
| `unwritten-chapter` | event page, long-form copy | hot |

Each folder holds `brief.json` (the intake answers and what its twelve pictures show), `brand.json`
and `copy/`. They are fictional and TEST-ONLY. Never edit one to help a page: a changed brief is a
new comparison.

Each brief is built twice from the same copy, brand file and pictures, by design system 1 and by
design system 2. Only the design differs. Both pages are pictured at phone and desktop width, which
makes six pairs.

## Before the proof run

The proof run needs one real set of pictures: twelve for each brief, 36 in all. They cost money, so
nobody makes them before Trevor says go. They are made once and used by both builds. Everything else
can be rehearsed for nothing with any pictures already at hand: leave out `--proof-run`.

## The steps

1. **Freeze the pictures.** Make the twelve pictures of each brief from the `pictures` list in
   `brief.json`, with the slot ids it gives (`IMG-001` to `IMG-012`).
2. **Build each brief twice.** Start two run folders with the brief's `intake`, its `brand.json` as
   `private/brand.json` and its `copy/`. Give one `"design_system": 2`; leave that out of the other.
   Put the same twelve picture files in both. For `own-your-week`, give `conversion_plan.py` the
   brief's `reassurance` line. A layout with more than twelve picture places uses a frozen picture
   twice; it never gets a new one.
3. **Prepare the comparison**, from a session that will not score:

   ```
   python3 scripts/blind_compare.py prepare PROOF --proof-run \
     --brief return-to-yourself OLD_RUN NEW_RUN \
     --brief own-your-week OLD_RUN NEW_RUN \
     --brief unwritten-chapter OLD_RUN NEW_RUN
   ```

   It refuses a pair of runs that was not built from the frozen copy, brand file and the same
   pictures, runs the measured checks on all six pages, pictures them, shuffles, seals the answer key
   and prints the key's fingerprint.
4. **Write the fingerprint down** somewhere outside the `PROOF` folder, before the first vote.
5. **Trevor votes** on `PROOF/pairs/pair-1` to `pair-6`, each with a `left.png` and a `right.png`.
   Two questions: which page would you put your name on, and which would you click?

   ```
   python3 scripts/blind_compare.py vote PROOF 1 --name left --click right --voter Trevor
   ```

   A vote is cast once. After a mistake, prepare again into a new folder; that costs nothing.
6. **The look scores** `PROOF/look/page-1` to `page-6`, which are the same twelve full-page pictures
   under other numbers. For each page, a session that built none of the pages and did not run
   `prepare` opens `private/visual-check/look-only/packet.json` and follows its steps: the sight
   test, then two separate looks.
7. **Report**: `python3 scripts/blind_compare.py report PROOF`. Before every vote and every look is
   in, it lists what is still open and the key stays sealed. After that it opens the key, judges the
   comparison once and writes `report.md` and `outcome.json`. Check that the fingerprint in the
   report is the one written down in step 4.

## The four conditions

The claim "drastically better" is made only when all four hold:

1. Trevor picks the new page in at least five of the six pairs. A pair counts only when both of
   Trevor's answers name the new page.
2. The model prefers the new page on all three briefs: the new page's look scores higher. Level is
   not a preference.
3. The new pages average 8.5 or more and at least 1.5 points above the old ones.
4. The new pages pass every measured check: `validate_page.py`, `validate_design.py` and
   `conversion_check.py`.

If any one fails, the claim is not made. The report names the condition, the briefs and the lines
that failed, and still says "not yet proven".

## How it stays blind

- The pictures are written again as bare dots: no text, colour profile, camera data or real date.
  Files are called left and right, or by a page number.
- Sides, pair order and page order are shuffled by the computer's own random source.
- All six look packets name one builder session, so they read the same.
- The open form is pictured for both pages of a brief, or for neither.
- A page that shows a word such as "design system" or "version B" is refused.
- A vote or a look on a picture that changed after the shuffle is refused.

## What it does not show

A blind vote shows that a page looks and reads better. It does not show more sign-ups: only a real
split test does.

The seal stops a look by mistake, not a break-in: whoever sets out to decode the key file can. That is
why the fingerprint is written down, the voter gets only the `pairs` folder, and the scoring session
is another one. The tool cannot see who types a vote; only Trevor may cast one in the proof run.
