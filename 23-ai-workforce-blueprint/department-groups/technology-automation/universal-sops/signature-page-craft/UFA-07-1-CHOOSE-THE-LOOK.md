# UFA-07, PAGE 1: CHOOSE THE LOOK

**Cluster:** `universal-sops/signature-page-craft/`
**Owner:** `web-development/conversion-rate-optimization-cro-specialist`, who chooses and reviews and never builds
**Builds and repairs:** `web-development/landing-page-specialist` (UFA-03)
**The standard:** `71-blackceo-signature-page/references/visual-standard.md`. Read it there. This page does not restate it.
**Required record:** `responsive-html/design-record.json` and the approved `design-board/production-record.json`

## Before you start

- 01-D: the offer, the audience and the client's brand file. The brand gives the colours, the logo and any treatment the client forbids.

## Steps

1. Choose the art direction and the layout with one command:

   ```bash
   python3 shared-utils/signature_launch/design/recipes/recipes.py \
     --brand brand.json --intake intake.json --answers client-answers.json --last-layout LAST_LAYOUT_ID
   ```

   It picks one of eight art directions, then one of ten layouts that suit it, and gives one sentence of reason for each. The same inputs always give the same answer. Leave out `--last-layout` for a client's first page. Write the client's last layout id into intake.json as last_layout before the picture stages start; the picture prompts and the page build both read it there.
2. Read both reasons against the brand file. The client's style answers decide first. The client's last layout is not used again unless it is the only one left. An art direction never changes the client's colours or a font the client supplied.
3. If the command prints `REFUSED:`, fix what it names, or ask the client. Do not pick a layout by hand.
4. When the page's pictures exist, make the Design Board as `71-blackceo-signature-page/references/design-board.md` says.
5. Show the client the board in the client's own chat: the client's colours and logo, the page's real pictures, and the two reasons in plain words. Do not send wireframes or a list of layouts.
6. Record the client's answer with `71-blackceo-signature-page/scripts/design_board.py approve`. A changed picture or colour makes that approval stale, and the board is shown again.

## Required record

`design-record.json` names the art direction, the layout and the design of each section.
`production-record.json` holds the board the client saw and the approval of that board.

## Hand-offs

| No. | What | To | Evidence | Stop |
|---|---|---|---|---|
| 07-1-A | The chosen look, to be built | UFA-03, `web-development/landing-page-specialist` | `design-record.json` and the approved board | The approval is missing or stale |
| 07-1-B | The board, to be approved | The owner | The owner's own answer, recorded with its id | No answer: the page is not built |

## Stopping rule

No page is built from a look the client has not approved. If the client says no, change what the
client named and show a new board.

## One failing example

The specialist likes another layout better than the one the command gave, writes it into the
record and tells the client it was "the best match".

**Expected result: stop.** The layout has no reason behind it and may be the client's last one. Put
the command's answer back. If the client dislikes it, record what the client said and choose again.
