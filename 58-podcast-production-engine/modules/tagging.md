# Module: Fish Audio Voice Direction for Drama 3 (Pipeline Step 6)

**Owns:** the voice direction written into every script during Step 6 (Draft in Final Draft
format) of the canonical 18 step pipeline. This module governs what a direction is, where it goes,
how often it changes, and which syntax is legal. The draft module writes the prose; this module
governs how that prose is performed.

**Model:** the render step (Step 11) synthesizes on Fish Audio model `drama-3`, selected via the
HTTP header, using the client's own private voice `reference_id`. Drama 3 is directed like an
actor: it takes plain-language direction, so a script that only says to sound nice wastes it. The
render module accepts only a model on the approved list in
`30-fish-audio-api-reference/production-policy.json`. A free tier is forbidden for client content.

**Hard rules:** a flat script with no direction is a quality failure, and an over directed script
that fights itself is also a quality failure. Directions and tags are excluded from the spoken word
count. No em dash characters and no triple backtick or code fence markers anywhere.

## 1. The three tools

- A DIRECTION is plain language in square brackets, placed before the words it applies to, for
  example `[tired but proud, like she just set down a heavy bag]`. It holds until the next
  direction replaces it. Write it the way a director briefs an actor: a feeling, plus how the
  feeling comes out.
- A SOUND OR PAUSE is a short square bracket cue at the exact spot it should happen, for example
  `[shaky breath]`, `[small laugh]`, `[long pause]`.
- A WORD TAG wraps only the words it changes, with an opening tag and a closing tag, for example
  `<whisper>not anymore</whisper>`. Exactly seven word tags exist: `whisper`, `emphasis`, `soft`,
  `fast`, `slow`, `stress`, `forceful`. No other angle bracket tag is legal. A word tag opens and
  closes inside one paragraph and one speaker turn, and word tags never nest.

## 2. Step one: write the performance plan

Before any script text is written, write a performance plan for every beat of the Style Engine
arc. The plan is saved with the job and is never spoken. For each beat, answer five questions:

- What does the speaker feel in this beat?
- Who is the speaker talking to, in one picture? For example, one tired woman in a parked car.
- How fast and how loud is the delivery?
- What is different by the end of the beat?
- What should the listener feel?

A script whose directions do not follow its own performance plan is sent back.

## 3. Step two: direct the whole script

1. Open every beat with a full direction: a feeling plus how it comes out.
2. Give a new direction roughly every two to three sentences, and every time the feeling changes.
   Long steady passages keep the last direction; do not repeat a direction just to fill space.
3. Never write the same direction twice in a row.
4. Use word tags on the two or three words in each beat that matter most: one or two per paragraph at most.
5. Place a pause before a big reveal and after a line that hurts.
6. Use sounds sparingly, about one per minute. Too many sound fake.
7. Keep every direction under 15 words.
8. Never put words meant to be heard inside square brackets. Never write a direction as plain
   text, such as the words pause here, because the voice will read it aloud.
9. Direct the energy with a direction, never with punctuation abuse. No stacked exclamation points
   and no all capitals.

## 4. Weak and strong directions

A one word direction is weak. Expand it.

| Weak | Strong |
|---|---|
| `[sad]` | `[holding back tears, trying to keep her voice even]` |
| `[happy]` | `[smiling so big you can hear it, a little out of breath]` |
| `[serious]` | `[low and steady, done explaining herself]` |
| `[nice]` | `[soft and close, like talking to a friend at midnight]` |

## 5. Tone and Style Engine

The respondent's speaking tone answer (the voice governor) sets the range for the whole script. A
calm, quiet speaker never suddenly shouts; an edgy, fiery speaker is never flattened.

Each Style Engine file names short starting words for its arc. They are starting points only:
expand each one into a full direction before it goes into a script.

- Counter Intuitive: dry, amused, sure of a secret. Watch for sounding smug.
- Vulnerable: soft, honest, close to the microphone. Watch for crying the whole way through.
- Provocative: firm, unafraid, building. Watch for yelling.
- Passionate: bright, lifted, hopeful. Watch for one loud level from start to end.

## 6. Mandatory direction locations

At minimum, a direction is present at each of these locations:

- The cold open. Set the opening feeling with the first direction.
- Every major beat transition in the Style Engine arc.
- The vulnerability and transparency beat. Soften and slow it.
- Each big reveal. A pause before, a shift after.
- The closing passage. Build, then land.

## 7. More than one voice

A multi voice script (two or more speakers) is written as turns, one speaker per turn, in the
dialogue format the mode file gives. Each turn is voiced by itself: the host's turns with the
host's saved voice, and each guest's turns from that guest's own recording. Do not write a speaker
tag inside Duo or Roundtable text. Each speaker gets their own performance plan and their own
directions inside their own turns. A single voice script never contains a speaker tag. The checker
still understands the speaker tag `<|speaker:N|>` for a script voiced in one request, which this
engine does not do today.

## 8. Calibration sample

CALIBRATION ONLY. Never copy this passage into an episode.

    [quiet and close, like she is finally telling a friend the truth]
    I used to cry in my car before work. [small pause] Every single morning.

    [a tired laugh, then honest]
    Then I would fix my face, walk in, and ask everybody else if they were okay.

    [voice tightens, slower]
    Nobody asked me. <soft>And I told myself that was fine.</soft>

    [long pause]
    [firm now, like a door closing]
    It was <stress>not</stress> fine.

## 9. Older models

When the account is explicitly set to `s2.1-pro`, use square bracket directions only: that model
does not take the seven word tags or the plain-language depth above, and the episode gate runs
with tag syntax `square`. The legacy S1 parentheses set is retired from this engine.

## 10. Downstream episode QC hooks

- Tier 1 check 7, tag syntax integrity: square brackets are balanced, never nested and never
  empty; every word tag is one of the seven, opens and closes inside one paragraph and one speaker
  turn, and never nests; every speaker tag is inside the declared cast size.
- Tier 1 check 8, tag count exclusion: spoken word counts are recomputed with every direction,
  word tag and speaker tag stripped.
- Tier 1 check 6, speakable characters: after stripping, no angle bracket or other unspoken symbol
  may remain, so an unknown or misspelled tag fails the gate.
- Tier 1 check 4, no labels: no plain text stage direction survives.
- Rubric dimension 10, Audio Direction Quality: judges whether the directions follow the
  performance plan, are specific instead of one word, change with the feeling, and enhance the
  delivery without clutter. This runs on the judge tier, distinct from the writer model.
