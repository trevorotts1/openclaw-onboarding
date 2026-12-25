# Sight test

Before a reviewer scores a page, it must prove it can see pictures (`references/visual-standard.md`).

`letters.json` holds the shapes of thirteen capital letters that are hard to mix up, each a grid of 5 by
7 dots. For every packet `scripts/visual_check.py` picks seven of them at random, never the same letter twice in a row, draws the word as black
squares on white, saves it as `sight-test.png` beside the packet and keeps only a salted hash of the word.
The picture is made on the machine, with no font file, no picture service and no browser.

No finished picture is kept in this folder, for two reasons: a word that never changes can be learned
instead of read, and every PNG file under `assets/visual-standards/` must be listed in that folder's
`manifest.json` as part of the owner's own standard set.

The limit: this catches a model that cannot see and would otherwise invent a score. It does not stop an
agent that decodes the picture with a program instead of looking at it; the packet's steps forbid that.
