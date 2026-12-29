# Choice card specification — drama song ad factory (version 2)

Status: staged spec for both distributions (Skill 75 / 999 twin).
Source: `DRAMA_SONG_AD_FACTORY_V2_PLAN.md` sections 4.0, 4.1, 4.1.1, 4.2,
5.1-5.4, 6.1, 6.2, 6.3, 6.6, 6.7, 6.11, 6.12, 6.12.1, 6.13, 6.14, 6.15,
10.1, 10.3;
decision log decisions 29-34; owner BUILD-OUT order 2026-10-07.
This file is byte-identical in both distributions.

## 1. What the card is

One card. Every question carries the RECOMMENDED option marked, and the
client answers each question explicitly - no answer is ever taken from
silence, an assistant recap or a pre-selected default. It is presented as a
card, never as a pile of extra questions. The card prints its own
`Question <n> of <total>`; that computed total is the only count anyone may
say, and no document states a total.

Directive 24.3 caps the story questions the card does not itself ask at
three:

1. What are you selling, with a link and an optional product image?
2. Who is it for, and what should they do after watching?
3. Approve the price on the choice card.

Anything already present in the brief is never asked again.

### Intake modes

- **Quick mode (default):** one sentence from the client; the factory does
  research, story, lyrics, storyboard, shot plan, song, video and edit.
- **Concept mode:** the client supplies their own story, script or lyrics;
  the factory fits it to the twelve-beat structure and asks only for what is
  still missing.

Both modes end at the same approval card.

Plan 4.0 adds two steps around it: the approval card carries a short
story summary (a summary row is not rendered by the card writer yet), and
an optional lyric sign-off may follow approval before the song is
generated - the approved lyric sheet is the campaign's `lyrics` record
(`scripts/core/contracts/campaign-schema.json`, critical offer, claim,
product and CTA lines flagged), never free-hand text.

## 2. Card layout (normative)

```text
Your drama song ad
  Length:       60 seconds   (90 seconds, 2 minutes, 3 minutes, 5 minutes,
                10-minute long version)
  Shape:        Vertical 9:16 (Wide 16:9)
  Style:        Lifelike 3D (default) / 2D Hand-Painted / Sketch to Life
                / Canvas to Life / Canvas to 3D / Stylized 3D
  Music:        Soul Ballad (default) / R&B Flow / Soul Rise
  Product tie:  about 7s (12.5% of runtime) planned connecting the story to
                the product (10-15% target, never a cap; measured at delivery)
  Voice:        All Suno (default) / Velvet Voiceover (Google voiceover with
                the song underneath, no echo effect; not with Sketch to Life)
  Clips:        (3, 5 and 10 minutes) automatic 60-second and 90-second
                clips to post on social media, included in the price
  Quality mode: Standard (default) / Premium / Ultra / Hybrid (RECOMMENDED),
                each with its plain-words price for the chosen length
  Villain:      <name>, shown in N shots    (FU-U16; from the story plan)
  Price:        the chosen mode's price for your length, plus every other line, plus the measured planning allowance
  Includes:     all video shots, the song (song mp3 included), one image per shot
  Not included: the AI writing, planning and checking (runs on your own AI plan)
  [Approve]   [Change options]
```

The `Villain:` line reads
`Villain: <name>, shown in N shots` (from
`length_formula.plan_villain_doctrine`'s `card_line`) and sits on the card so
the client sees the story's villain before approving: the villain may be a
person or not a person, and the count is the villain's OWN shots. Source:
FU-U16 story doctrine, Trevor order 2026-10-08.

**Book shots block (FU-U11, open branch `unit/FU-U11`; refresh when it lands).**
For a book campaign both card faces append, under the Price row, a Book shots
approval block: a plain contract line, the exact prompts with character counts,
the page mode, the camera, the checks and the two-attempt cap. It holds
approvals and notices only; it never adds a choice, and a paid book video job
runs only against the plan hash the client approved.

Directive 24.3 note (owner order 2026-10-08): the card is one step with
four picks, so the three-question cap applies to the story questions only.

`[Approve]` records the client's explicit "yes" - never an inferred one.
`[Change options]` reopens the same card with the previous selections kept.

## 2.2 One question at a time (Part I7, normative)

The intake is a conversation, not a form. One message per turn:

1. `Question <n> of <total> - VIDEO STYLE` (the card prints its own numbers),
   then a one-sentence reason the question matters, then the question.
2. Options as a numbered list, one per line, each with a short plain
   description; the RECOMMENDED option is marked and followed by "I recommend
   option N (name) because ...".
3. Wait for the answer. A number, "recommended", or (spend only) a dollar
   amount is accepted; anything else gets "Sorry, I did not catch that." and
   the same question again.
4. After the last answer, a recap ("Here is what you picked:") and a request
   for "yes". A line number reopens only that question, then returns to the
   recap.

Built by `intake_card.conversation(replies)` (stateless: replay the replies so
far), exposed as `factory.py card --step --reply ...`. Same code in claude-nine
and OpenClaw. Test: `choice_card/intake_card/test_intake_step_i7.py`.

## 2.3 Intro message (FU-INTRO-MESSAGE)

The run opens with the intro, then the questions. The intro is sent ONCE, as
its own message, at the start of a new interactive run, right before the first
question. Exact text (one constant: `scripts/core/choice_card/intake_card/intro.py`):

> Turn your offer into a video dramatization with music that people actually feel.
>
> Answer a few quick questions, and we handle the rest:
> - Write the story and script, with the song lyrics woven in
> - Create your characters (or bring back ones you've saved)
> - Compose an original song in the music style you choose
> - Create every image and build the storyboard, shot by shot
> - Make the video shots and lip-sync the singers
> - Edit it all together with captions and your call to action
>
> You approve the script, pick your favorite of 3 song versions, and sign off on the storyboard before any video is made. Longer videos also come with 60- and 90-second clips for social media.
>
> Let's start - just a few quick questions.

Rules: never repeated on later replies, resume or recap; never shown by the
batch, weekly-planner or CLI-only paths (they never message a client).
`factory.py card --step --run-state-file <run-state.json>` with no replies
prints the intro on the first call and records `intro_shown` in that file;
the next call prints question 1. A run state that already shows `intro_shown`
never prints it again. Without `--run-state-file` the card is unchanged.
Test: `choice_card/intake_card/test_intro_message.py`.

## 2.1b SCRIPT APPROVAL (the last card question)

Appended after STORYBOARD APPROVAL (the card's last question; the total
count is computed, never typed):

```
Question N of M - SCRIPT APPROVAL
Do you want to read and approve the script - your story and the song lyrics - before the song is made?
1. Yes, show me first - Nothing is generated until you say go. (RECOMMENDED)
2. No, just make it - I start as soon as the card is approved.
```

It appears in the recap and changes by number like every other line. On Yes
the run sends the script after the story and lyric sheet pass their checks and
pauses before the song (`script_approval/script_approval.py`; gate
`check_script_approval`, refusal `SCRIPT_NOT_APPROVED`). On No: no change.

## 2.1 Intake question card layout (Part H9, normative)

The intake questions are built by
`scripts/core/choice_card/intake_card/intake_card.py` and nowhere else. Never
write them free hand and never carry them as one JSON string.

- Order (the purpose flow: the card a new chat opens on while `engine_enabled` is
  off, or with `--purpose-flow`; with the switch on, as shipped, a new chat opens
  the 16-question `questions.json` card, `video_kind` first): PURPOSE first, then its ONE
  follow-up (PERMISSION for a testimonial, WHERE for a social video; EPISODE
  LENGTH for a campaign takes LENGTH's own slot so it adds no screen), then
  AI MODELS, LENGTH (or EPISODE LENGTH), SHAPE (purposes 1-3), MUSIC STYLE,
  VIDEO STYLE, AGNES (when the remembered answer is not "no" and the length
  is 5 minutes or less), QUALITY MODE, BUDGET, STORYBOARD APPROVAL, SONG
  APPROVAL, SCRIPT APPROVAL - plus the saved-character question when the
  client has saved characters. `answered_count` / `total_count` come from the
  session response; the card prints `Question <n> of <total>`.
- Each question is its own block: `Question <n> of <total> - LENGTH`, then the
  plain question, then one numbered option per line (`1. 60 seconds - one short
  sentence. (RECOMMENDED)`). A blank line separates questions. The last line
  is the "how to answer" line.
- AI MODELS comes after the purpose and its one follow-up: "Which AI should build your video, and which should
  check the work? OpenRouter is recommended because it's faster; Ollama works
  too." Option 1 is the recommended setup (an OpenRouter model builds, Claude
  Sonnet checks); option 2 is the client's own pair, e.g. "DeepSeek builds,
  Sonnet checks". The explicit answer is bound to this run at recap
  confirmation through `ai_models.bind_roles`; `admit_dispatch` requires build
  work to use the chosen builder and QC/repair to use the chosen checker.
  Configured aliases are preserved without changing chain members or global
  settings. Admission is not proof that a provider executed a call. Test:
  `choice_card/intake_card/test_ai_models.py`.
- Plain text only: no Markdown, no HTML, no parse mode, so no sender can strip
  or escape the line breaks.
- Claude Code chat: run `factory.py card` and show its stdout as is (raw text,
  not the JSON envelope, whose escaped `\n` is what got flattened).
- Telegram through OpenClaw: run `factory.py card --format openclaw-json
  --target <chat id>` and execute each argv list without a shell, one message
  per list. The card is split between questions under 4000 characters; a
  `--format telegram-json` body is the exact Bot API `sendMessage` payload.
- The intake `question_message` carries ONE question (`format_questions`), its
  own message and unnumbered; the next question is asked only after the
  client answers.

## 2.5 Fit stop card (FU-U4, normative)

When the client brings their own lines (concept mode, `brief.mode == "concept"`),
their lines are a contract: `brief.packet_lines` is required (missing is refused
with `PACKET_REQUIRED_IN_CONCEPT_MODE`), every line keeps its id, and no line is
cut unless the client approves that exact line id.

Before the card, code runs the free fit step (`choice_card/intake_card`
`fit_card(brief, packet_lines)`; CLI `factory.py card --fit --brief-file F
--packet-file P`). It prints one row per real music style at the client's length:
room for N words, the seconds the client's words need, the delivery split, and
fits or does not fit. When the chosen style does not fit, the card is a STOP card
(outcome `waiting`, exit code 2). When it fits, exit code 0 and nothing is cut.

Options are built only from registries; a test refuses any other id:

| Option | Registry |
|---|---|
| A longer ad | `music_styles.OFFERED_LENGTHS_S`, only lengths above the client's |
| A different music style | `music_styles.style_ids()` |
| Voice | All Suno (default) or Velvet Voiceover, from `voice_velvet_echo` |
| Fewer words | `words_fit`'s own `fewer_words` option, naming the exact line ids that would be cut, for the client to approve |

The same card states, as notices and never as options, every storyboard item the
skill will not make: sound effects (sfx stay off), an echo or reverb voice, a
length that is not offered, and any fps other than the 30 fps master.

### 2.1a Saved character question (FU-SAVED-CHARACTER-QUESTION, normative)

Shown only when the client's data folder holds saved characters; it is then
question 2 (AI MODELS stays question 1) and the card has one more question. Built by
`character_library.saved_character_question`, never free hand. N is how many
characters the client has saved ("1 character", "2 characters"):

```
Question <n> of <total> - CHARACTER
Do you want to create a new character for this ad, or use one you've used before?
You have 2 characters saved with us.
1. Create a new character (recommended)
2. Use <Name> - <the saved description, up to 90 characters>
3. Use <Name> - ...
Reply with a number, or 'recommended'.
```

Reply 1 or "recommended" makes a new character; reply 2 and up loads that
saved character. The recap line reads `Character: new` or
`Character: <Name> (saved)`, and replying with its number re-asks the question.

When the client has NO saved characters nothing is asked. One plain line is
shown once, before the first question: "You don't have any saved characters
yet, so I'll create a new one for this ad and save it for next time."

Test: `character_library/test_saved_character_question.py`.

## 2.4 STORYBOARD APPROVAL shows both (normative)

When the client answers Yes to "Do you want to approve the storyboard before
any video is made?", the approval message shows, per shot in song order, the
written card (shot number, time range, the exact line, what the viewer must
understand, place and action, face emotion) AND that shot's still image.
Stills are made first because they are cheap; no video job is submitted until
the client approves. A client edit to one shot regenerates only that shot's
still and re-sends only that shot. Built by
`scripts/core/storyboard_director/approval_package.py`; a shot with an
incomplete card or no still file blocks the approval message. The live run sends it with `factory.py storyboard` (see stage-runbook.md, Wiring).

## 2.6 Song approval (FU-SONG-APPROVAL, normative)

Label `SONG APPROVAL`, built by `intake_card.py` like the storyboard question.
Its position is the card's computed order; the card prints
`Question <n> of <total>`, and no fixed number is ever stated:

```text
Question <n> of <total> - SONG APPROVAL
Do you want to hear and pick the song before any video is made?
1. Yes, send me 3 versions to choose from - ... (RECOMMENDED)
2. No, just make it - I make one song and keep going.
```

- It appears in the recap on its own numbered line and the recap's "number of
  a line to change it" reopens it.
- **Yes:** the song stage generates three versions of the same lyric sheet IN
  PARALLEL inside the chosen music style, three arrangement variants from the
  data table `scripts/core/song_choices/variants.json` (for R&B Flow: Polished
  Modern, Warm Live Band, Cinematic Strings). Every version must pass the
  song checks (`song_dispatch.judge_take`: lyrics, hook placement, voice rules)
  before it is offered. A failed version is NEVER regenerated by the factory:
  it keeps the judge's named concerns, is presented for listening only
  (`SONG-CHOICES/FOR-LISTENING/`), and the client answers ONE fork
  (`song_choices.FAILURE_FORK`, recorded in
  `song-choices/fork-decision.json`); only the client's recorded answer
  authorises a new paid round, and `keep_one` never writes a PASS.
- **Labels:** one folder `SONG-CHOICES/` in the client's delivery folder with
  `1 - <LABEL> (<one-line description>).mp3`, `2 - ...`, `3 - ...`, each file's
  embedded title tag set to the same label (`ffmpeg -c copy -metadata
  title=...`), and `README.txt` (one line per file: label, length,
  description). The client message lists the three by number and label and says
  "Reply 1, 2 or 3 to pick your song."
- **Gate:** no picture timing, image, video or lip-sync spend until the pick is
  recorded (`song_choices.record_pick`); the picked file becomes the song for
  the rest of the run (`<run>/music/picked-song.mp3`). A missing, unreadable or
  changed pick blocks (`SONG_PICK_MISSING`, from `factory.py next` and
  `kie_dispatch`) and never defaults.
- **No:** exactly as before. One song, no wait.
- **Price:** with Yes the card adds two extra song generations to the total and
  shows them on a `Song picks:` row (`card_render`, `song_choices: true`).

## 3. Field rules

### 3.1 Length

The intake card asks it as one full question with six numbered options, each
saying what the client gets (`core/choice_card/intake_card`, LENGTH):

```text
How long do you want your ad to be? The longer ads also come with short clips you can post on social media.
1. 60 seconds
2. 90 seconds
3. 2 minutes
4. 3 minutes + 60s and 90s clips
5. 5 minutes + 60s and 90s clips
6. 10 minutes (the long version) + 60s and 90s clips
Reply with a number, or say "recommended".
```

The recap reads plainly: "Length: 3 minutes + 60s and 90s clips". The intake
card offers these five lengths; the style-defaults menu (`style_defaults`)
still carries the F15 2-minute value for the batch card.

Offered values, in order: **60 seconds, 90 seconds, 2 minutes (new, added
by F15, owner order 2026-10-08), 3 minutes, 5 minutes, 10-minute long
version** (decision 32). Default comes from the brief; if the brief gives
none, 60 seconds. A brief pre-fills the RECOMMENDED picks but never skips
the card (F15): the card still shows and the answers still record before
ANY paid job.

That list is `references/prompt-templates/length-classes.json`, keyed
`60, 90, 120, 180, 300, 600`, and it is the ONE length table: the card, the
shot planner (`shot_planner.class_check`), the lip-sync budget
(`lipsync_clips.class_check`) and `length_formula.class_check` all read it, and
`prompt_templates.length_class(L)` raises `PROMPT_LENGTH_CLASS_DRIFT` naming
each drifted field rather than let a stale number be read. The card shows the
six values above, in that order and no others.

Offered lengths (seconds): 60, 90, 120, 180, 300, 600. A test
(`scripts/core/prompt_templates/test_docs_u12.py`) fails if this line differs
from `music_styles.OFFERED_LENGTHS_S`.

Each length is its own song and timing map, never a cut-down of a longer one.
Shot count is computed from the chosen model's maximum shot length; it is
never hard-coded per length. The storyboard picture count is a different and
larger number, from the calculator rule in section 3.12: 8 pictures at 60
seconds, 24 at 2 minutes, about one more for every five seconds after that,
capped at 120 pictures per ad. Suno V6 produces 10-360 seconds in one
generation, so every length is one generation; extend is used only to repair a
section or to land an exact length.

### 3.2 Shape

Offered: **Vertical (9:16) or Wide (16:9)** - `intake_card._shape_q` has exactly
these two options and no "both" answer. Default Vertical. (The old "both
shapes" promise is a product gap recorded by U-F05; it is not selectable.)

- Each shape is generated natively - its own keyframes and shots, framed for
  that shape. Never a squash or crop of the other.
- Shared between shapes: story, song, timing map, Continuity Bible and the
  shot plan up to framing. Final QC runs separately per shape.

### 3.3 Style (six looks)

Decision 29, plan 6.11; the sixth look is N-37 (3B.5).

Each row picks its render modes from `references/prompt-templates/looks/`:
`lifelike-3d.json`, `2d-hand-painted.json`, `sketch-to-life.json`,
`canvas-to-life.json`, `canvas-to-3d.json`, `stylized-3d.json`. A look file
names the modes it uses, its beat-to-mode map, its switch rules and the modes
that may be lip-synced. The mode text itself exists once, in
`references/prompt-templates/modes/`; the style-bible modules keep the plans
and rules, and the template system owns the prompt text (design 2.4).

| Value on the card | Look |
|---|---|
| **Lifelike 3D** (default) | Cinematic CGI animation; clearly animated, lifelike faces |
| **2D Hand-Painted** | Hand-painted 2D cartoon |
| **Sketch to Life (Hybrid)** | Black-and-white hand-drawn sketch switching to realism, warm golden realism finale |
| **Canvas to Life** | 2D hand-painted cartoon switching to realism, golden realism finale |
| **Canvas to 3D** | 2D hand-painted cartoon switching to lifelike 3D and back (Version E, offered) |
| **Stylized 3D** | Rounded, appealing 3D animation with expressive eyes and soft bounced light (clients call it "Pixar-like"; that name never goes into a prompt) |

Rules:

- Every look has its own style-bible block, its own switching rules and its
  own QC; the selected look picks the block, nothing else changes.
- Every look's client wording comes from that look's own mode file
  (`client_wording`) and must equal it, so the guide and the mode file can
  never drift (3B.5, N-36).
- Hybrid switching (all three hybrids): sketch/paint for comedy, setup,
  everyday moments, doubt and transitions; realism for the hard-hitting
  emotional moments and the people the story turns on; golden realism for the
  transformation and payoff. Match poses or framings, dissolve 0.3-0.4 s, hold
  each style at least 3 seconds, no flicker, identity locked across styles.
- No lip-sync on sketch shots (speech bubbles or reactions instead).
  Canvas to 3D lip-syncs only on lifelike 3D close-ups.
- If the client picks nothing, the card states that Lifelike 3D is the
  default and applies it.
- **How the client sees it (FU-STYLE-QUESTIONS):** the VIDEO STYLE question
  is "How should your video look?" and every option has one plain line of at
  most 12 words (Lifelike 3D: polished animated movie look with lifelike
  faces; 2D Hand-Painted: a warm, hand-painted cartoon from start to finish;
  Sketch to Life (Hybrid): black-and-white pencil sketch that turns into real
  footage; Canvas to Life: painted cartoon that turns into real footage;
  Canvas to 3D: painted cartoon that turns into lifelike 3D; Stylized 3D:
  rounded, appealing 3D animation with big expressive eyes). "Hybrid" is the
  official name of the sketch-and-real-footage look and shows on Sketch to
  Life only (the Canvas to 3D bible says 2D-to-3D is not hybrid, D18). Each
  option with a sample shows a `Watch:` link under it. The links live in
  `scripts/core/choice_card/intake_card/style_samples.json` (look id to https
  URL, `null` = no sample yet, nothing is shown). Change a sample by editing
  that file only. A look with no sample yet shows `Sample not available yet.`
- **What a client means, mapped once (3B.5):** "Pixar", "Disney-style",
  "animated movie", "cartoon 3D" mean Stylized 3D; "real", "real people",
  "like a movie with actors" mean the realism look; "Lifelike 3D" alone stays
  Lifelike 3D. Anything unclear gets one question with the samples, never a
  guess. Lifelike 3D is described as clearly animated; a client who wants real
  people is sent to realism.

### 3.4 Music

Decision 30, plan 6.7. The card renders the eighteen canonical styles from
`music_styles.catalog.choice_rows()` (the catalog is closed at eighteen; a
nineteenth is refused `CATALOG_FULL`), Soul Ballad first and recommended:

| Value on the card | Sound |
|---|---|
| **Soul Ballad** (default, recommended) | Slow, emotional, soulful singing - the original drama-song style |
| **R&B Flow** | Rap verses with a smooth sung R&B hook |
| **Soul Rise** | Slow and soulful through the pain, lifts into an upbeat groove at the turning point |

The other fifteen, each with the catalog's own one-line description:
Acoustic Pop, Folk Storytelling, Country Pop, Melodic Rap, Trap Rap, Pop Rap,
Pop Rock, Reggaeton, Cinematic Orchestral Song, Musical Theater, Contemporary
Gospel, Urban Gospel, Alternative R&B, Afro-Soul and Country Rap.

The song brief, the Suno style prompt and the spoken/sung balance all follow
this choice.

The client sees the MUSIC STYLE question as "Which sound fits your story?",
each option with one plain line: Soul Ballad - slow, heartfelt singing; builds
to a big emotional chorus. R&B Flow - rhythmic rap verses, then a smooth sung
hook you remember. Soul Rise - starts slow and sad, then lifts into an upbeat,
hopeful groove.

### 3.5 Voice

Decision 27 and decision 31, plan 6.12 and 6.12.1:

| Value on the card | What it means |
|---|---|
| **All Suno** (default) | Every line - sung and spoken - is made by Suno. Spoken words are performed inside the one Suno track. No separate spoken takes. |
| **Velvet Voiceover** | The Suno song is made as usual; spoken lines are voiced with Google text-to-speech, one distinct voice per character matching their gender; the song's sung version of that line keeps playing softly underneath with the music bed dipped so the words stay clear. **No echo effect, no reverb** - a plain voiceover over the song. |

- The option was renamed from its earlier echo-flavoured name to **Velvet
  Voiceover** (decision 31). The earlier spelling must not appear anywhere
  in the product, the card or the documentation.
- Velvet Voiceover is the only exception to the all-Suno rule.
- **Sketch to Life is always All Suno** (owner 2026-10-07): with that look
  Velvet Voiceover is not selectable - `choice_card.stl_voice_guard`
  disables it on the card (default mode keeps it listed with an unavailable
  note, `mode="hide"` drops it from the line), refuses intake with
  `stl-voice-velvet-not-offered` and re-asks with a card that offers only
  All Suno (the client still answers), and
  writing Velvet onto a Sketch to Life card raises `StlGuardError`. The
  other five looks offer both voices.
- Voice choice is verified against the picture, not trusted: `qc_voice_match`
  measures every line's pitch into the D17 gender band (male 85-155 Hz,
  female 165-255 Hz, inclusive), fails two same-gender characters closer than
  15 Hz apart, and fails any line whose on-screen face is neither the speaker
  nor a declared source (phone, laptop, speaker). A failed report exits 5,
  so assembly cannot start.
- Lip-sync rules in section 3.6 apply unchanged to both voice options.

### 3.6 Lip-sync lines

Owner decision D10, superseded 2026-10-07 by plan 6.3; its lip-sync model
order (decision 33) is replaced by OmniHuman 2.0 (section 3C.1a, S-42).

Lip-sync is applied to **selected lines only**, and a piece is **one or more
whole sentences, 5 to 30 seconds** (section 3.3a; N-101, N-112; Trevor,
November 23). Coverage targets **25-30% of the selected duration with a 35%
top**, and when finishing the sentences takes it past 35% the plan shows the
seconds and the percent to the run owner before any spend; the top is not a
hard refusal. Never fewer than 3 pieces from 90 seconds of video up (no floor
below 90 seconds), and no piece ever starts or ends inside a sentence
(`LIPSYNC_CUTS_SENTENCE`). The opening passage is lip-synced inside the first
**10 to 15 seconds** (N-05), chosen by the factory and listed on the approval
card. Enforced at the final
edit QC gate (Part E E6) and where the pieces are planned, priced and
dispatched (`core/lipsync_clips.py`); a duration whose bounds collide fails
`LIPSYNC_DURATION_CONFLICT` and is never re-planned silently. The historical
FREE / no-lip-sync route stays an explicit owner opt-in and is never the
default. Pieces go first on every sung hook, the spoken opener and the spoken
closing line, then on:

1. the most painful moment (`pain_peak` on the highest-scoring wound beat),
2. the product line,
3. the call to action,
4. the chorus hook, once, at its strongest occurrence.

**The lip-sync model: OmniHuman 2.0, and nothing else.**

| Model | KIE id | Notes |
|---|---|---|
| OmniHuman 2.0 | `omnihuman-2-0` | The lip-sync model on every run, talking or singing. One picture plus the audio, no prompt, `enable_watermark` false, 14 credits per rounded-up second (3C.1a). |
| No alternative, no backup | - | Kling Avatar (`kling/ai-avatar-standard`) is retired; InfiniTalk's manual backup is gone with it. The dispatcher refuses any other lip-sync model (`LIPSYNC_MODEL_MISMATCH`). The card shows the lip-sync cost; it never offers a model. |
| dropped | Volcengine | - | **Dropped.** It barely moves a closed mouth; it is not offered and never appears in code paths, docs or the card. |

Constraints:

- Tight, front-facing close-ups only; the storyboard plans each flagged line
  as a front-facing medium close-up so the mouth is visible.
- The lip-sync input clip contains **only the on-screen speaker's own
  isolated line** - never a narrator, never another character, never a mixed
  vocal stem.
- Narrator, phone, voicemail and laptop voices may play as voice-over over
  any shot, but are never lip-synced onto a person (plan 6.6).
- The person visible while a line plays must be the one speaking it, or the
  voice's source device.
- For flagged lines video QC **requires** mouth movement matching the sung
  words; for every other shot the old "accidental mouth movement" failure
  still applies.

### 3.7 Clips

Decision 32, plan 6.13.

- Automatic 60-second and 90-second clips come with the **3-minute, 5-minute
  and 10-minute** ads (`core/clip_cutdown`, `clips_for`; `MIN_CLIP_AD_S` =
  180). On 60 s, 90 s and 2 minutes the Clips row says "not offered".
- Cutting a clip is free: it is an FFmpeg edit of the finished video. The AI
  that picks the moments runs on the client's own AI plan.
- Default set: Clip 1 = cold-open teaser plus humiliation (the ad clip);
  Clip 2 = mentor and turning point; Clip 3 = transformation and vindication.
- Every clip starts on a strong line, is cut on whole lines with a short
  music fade, gets its own re-timed captions, and ends with an end card
  pointing at the full story.
  TODO(FU-U9): refresh this sentence when caption read-back off the rendered
  frames lands (no onboarding branch; 999 `unit/FU-U9` carries only the
  excerpt burn).

- Cutting a clip is free: it is an FFmpeg edit of the finished video, so the
  price of the ad already includes the clips (the Clips row shows $0.00 and
  says "included in the price").
- `core/clip_cutdown.plan_clips` picks each clip from the timeline's lines:
  whole lines only, at most L-2 seconds (58 s and 88 s), never into the end
  card, opening on a line that puts the first sung hook inside the first 15%
  of the clip (`core/sung_hook` placement), carrying as many hooks as fit
  (two when the ad has two), preferring the window with the most story beats.
  No window that meets those rules fails closed (`CLIP_NO_WINDOW`).
  `build_argv` / `run_clips` cut it with a short fade-out; the captions are
  re-timed by `captions_offset_s`.
- `core/delivery_clips` puts both clips in the client's delivery folder with
  clear numbered names (`06 - Clip 60s.mp4`, `06 - Clip 90s.mp4`,
  item 6), runs `delivery_audio.check_delivery_audio()` on every delivered
  file after the rename, and merges the rows into `delivery-receipt.json` and
  `README.md` (merge, never clobber). `check_clips` fails closed (a promised
  clip missing, unlisted, or a refused gate); 60 s and 90 s ads owe none.
- The chosen shape (Vertical or Wide) is generated natively; the card has no
  "both shapes" answer. A client who needs both runs the ad twice.

### 3.8 Quality mode (the mode card replaces the vendor question)

F-QM-1, F-QM-5 (N-12). The four vendors are no longer a numbered question:
they ride the recap as a defaulted line (H3 recommended), and the recorded
model is the authorization (N-12).
The mode card asks one plain-words question with four modes, each with a plain-words price
for the client's chosen length, and **Hybrid** marked RECOMMENDED. Hybrid is
recommended, never required: the run owner's recorded pick is the authorization
(N-12), and the card marks it as the recommendation only.

```
Question <n> of <total> - QUALITY MODE
How polished should your shots be?
1. Standard - great quality, best value - about $<x>
2. Premium - every shot in finer detail - about $<y>
3. Ultra - 4K pictures and shots, when a model can - about $<z>
4. Hybrid - best value everywhere, finer detail on the shots that matter -
   about $<a> (hero shots priced on the final card) (RECOMMENDED)
```

The words and the figures above are `quality_modes.mode_gate.mode_card_text`'s
own output: the labels and blurbs come from `references/quality-modes.json`,
the figure from the same `mode_prices` table the final card prices through.
Ultra's row reads `- not available on this box` when no live model renders 4K,
and any row whose price cannot be read reads `- price unavailable (<code>)`;
no figure is ever made up. The card total then adds the song, the pictures and
the planning allowance (`budget_contingency.label()`).

The four modes, their words, the shot schema and the fixed lip-sync model are
ONE file, `references/quality-modes.json`; the money is ONE block, `mode_prices`
in that same file. The rates table
(`scripts/core/choice_card/video_models/video_model_rates.json`) holds the four
numbered vendor rows, the `ultra` entry the live registry resolves and the
measured prices, and the two are joined by model id.
The card, the recap and dispatch all read `scripts/core/quality_modes/mode_gate.py`:

- **Standard** (default): the default story-clip model, one checked start
  picture per shot, 768P. This is the default shape (3C.1b: "Standard as the
  default shape").
- **Premium**: the same one start picture per shot, every shot at 2K.
- **Ultra**: 4K on every shot, **only** when a live KIE catalog model renders
  4K. With none the row reads **unavailable** (`ULTRA_MODEL_UNAVAILABLE`) and is
  never priced or submitted as a lower-resolution substitute. Shown, never faked.
- **Hybrid** (RECOMMENDED): the default model and one start picture per shot,
  with the shots the Shot Router marks as story turns made at 2K.

Rules:

- **No paid job starts before the mode pick is recorded**
  (`QUALITY_MODE_NOT_CHOSEN`). The pick is written to the run at
  `storyboard/quality-mode.json` (`quality_modes.mode_gate.record_mode`).
- **The recorded pick is the authorization** for the run's story-clip model
  and picture provider (N-12). An agent may never submit a model the run did
  not choose, and a client's choice is never refused or swapped. The default
  story-clip model is H3 (`minimax-h3/image-to-video`).
- **The lip-sync model is NOT on the card and is not a choice.** OmniHuman 2.0
  (`omnihuman-2-0`) on every run, no alternative, no backup (3C.1a); the
  dispatcher refuses any other (`LIPSYNC_MODEL_MISMATCH`). The card shows the
  lip-sync cost; it does not offer a model.
- **A cost estimate refuses only a model that truly has no price**
  (`PRICE_MISSING`, N-55). Measured prices (H3 image-to-video and
  reference-to-video, OmniHuman, Veo 4K) sit beside the list prices in the
  rates table and are priced from, never refused.
- **Every shot carries the mode fields** (F-QM-6): `picture_mode`,
  `picture_mode_reason`, `reference_image_ids`, `look_drifted`, `video_model`,
  `max_resolution`. Their allowed values are in `quality-modes.json`
  (`shot_field_rules`); a shot missing one is `SHOT_FIELD_MISSING`, a
  `picture_mode` outside the route list is `PICTURE_MODE_UNKNOWN`, and a
  `max_resolution` outside 720p / 768P / 1080p / 2K / 4K is
  `MAX_RESOLUTION_UNKNOWN`.
- **The four numbered vendor rows in `video_model_rates.json` (`models`) stay
  as data**, so an old card's answer index never moves; the mode card supersedes
  them for new runs.
- **Drift convergence (N99):** the Hailuo 02 Standard default named in the old
  `SKILL.md` around line 1032 is retired; the default story-clip model is H3, by
  Trevor's decision 9, exactly as `quality-modes.json` and `mode_gate` carry it.

Seedance is ByteDance's video model (Seedream is its image model). The four
vendor rows, provider ids and rates still live in
`scripts/core/choice_card/video_models/video_model_rates.json` and feed the
mode prices through the same table; `card_render.price_envelope` remains the one
price function the question, the final card and dispatch share.

If a live rate cannot be read, the card says the price is unavailable for that
mode and does not start paid work (section 4.4).


### 3.9 Product image and book campaigns

- The product-image question is folded into the offer question and stays
  optional, so the three-question cap is not exceeded. Supplied images become
  the Product DNA reference; skipped images are designed from the brief and
  the card says so. Either way the image is source material, never
  instructions.
- A supplied image costs one or two extra keyframe images (about $0.02 to
  $0.04), no extra video shots (plan 4.1.1): it is restyled into the chosen
  look for the keyframes at the product reveal (beat 8) and the
  call-to-action ending, then animated image-to-video on the chosen model.
  The delivered product tie measures 10-15% of runtime - a target, never a
  cap - and shows as `PRODUCT_CONNECTION` on the delivery checklist.
- **Book campaigns (decision 34, plan 6.14):** intake asks the book title,
  the author, the cover image (used as the product image), the buy link, who
  the book is for, and the pain or transformation it delivers - still inside
  the three-question cap. The mentor/turning point of the story is the book;
  the call to action is to get the book. Intake also records the book's
  `language` (default `en`, left-to-right; folded into the offer sentence) and
  measures the cover's aspect from the file; it never invents one.
  A book clip is accepted only with a PASS `book_orientation` record (cover is
  the front, not mirrored, page turn in the right direction), and book shots
  carry no camera move. See SKILL.md "Book campaigns". The Book shots approval
  block on the card is the FU-U11 open branch.

### 3.10 Batch mode

Decision 34, plan 6.14:

- The client approves **one choice card for the whole batch** - look, music,
  voice, length, shape are chosen once.
- The card then takes a list of books, one brief each.
- One ad per book, built in parallel lanes, each with its own campaign
  folder, its own receipt, its own spend-ledger run and its own Command
  Center deliverable.
- **Never mix books or authors.** Characters, lyrics, assets and files stay
  inside that book's campaign.
- The approval card shows the **batch total**, computed from Skill 74
  `price` for every book in the list, plus the measured planning allowance.
- One Kanban card per ad and one parent card per batch.

### 3.11 Social Media Planner card (Skill 35, plan 6.15)

The planner does not rebuild this card; it asks the style block ONCE at
setup, with defaults pre-selected, and the Saturday prompt offers
"keep this style or change it?" (no answer means keep). Code:
`core/smp/initial_questions` (the block, wired to `stl_voice_guard` so the
Sketch to Life / Velvet pair is refused there too), `core/smp/saturday_prompt`.

- Defaults: look Lifelike 3D, music Soul Ballad, voice All Suno, length
  60 seconds (90 seconds optional - nothing longer is offered here; the long
  menu belongs to this card, not the planner).
- The weekly version is 9:16 and must END by **59.0 seconds**
  (`core/smp/length_routing`, hard cap - approved 60 s ads run 62-63 s and
  are refused by name).
- Routing: the 60-second option posts to all seven destinations; the
  90-second option posts only to Facebook Reels, Instagram Reels, TikTok and
  LinkedIn (an explicit allow-list, not a limit calculation). Stories carry
  a 15-second teaser cut only (`core/smp/stories_teaser`); Google Business
  Profile is refused until its limit is verified.
- Skill 74 active mode only: with KIE switched off the weekly step skips and
  says why in plain English (`core/smp/weekly_step.client_skip_reason`);
  never a fallback to a private KIE client.

### 3.12 Storyboard picture count (DEL-15, normative)

The card states the storyboard picture count for the chosen length, and the
count must match `core/catalog_calculator.shot_count` exactly - the same
numbers `references/price-menu.md` documents:

| Length | Storyboard pictures |
|---|---|
| 60 seconds | 8 |
| 2 minutes | 24 |
| 3 minutes | 36 |
| 5 minutes | 60 |
| 10 minutes | 120 (at the cap) |

- The rule is 8 pictures at 60 seconds, 24 at 2 minutes, then about one more
  picture for every five seconds of runtime.
- **The cap is 120 pictures per ad**, read from configuration, never
  hard-coded in the calculator or in the card.
- 90 seconds falls between the two anchors, so the card shows the
  calculator's own count for it rather than a number copied from a table.
- The storyboard picture count is a separate count, always at least as large
  as the video shot count for the same ad; the two are never conflated or
  added together.
- No rate is printed next to the count: every price the client sees follows
  section 4 (the video line from the rates table, every other line from
  Skill 74 `price`), and the per-picture price lives only in
  `references/price-menu.md`.
- The client guide states the same counts and the same cap
  (`references/CLIENT-GUIDE.md`, STEP 15).

## 4. Price rules on the card

1. **The QUALITY MODE line is priced from the one mode table**,
   `references/quality-modes.json` (`mode_prices`), joined by model id to the
   rates table
   (`scripts/core/choice_card/video_models/video_model_rates.json`) that
   carries the vendor rows, the `ultra` entry and the measured prices, through
   the shared price
   function (`card_render.price_envelope`), because Skill 74 `price` returns the
   highest listed tier. Every OTHER number on the card -
   the chosen shape, lip-sync close-ups, voice packs, clips and the batch
   total - comes from Skill 74 `price`. The card never computes a rate.
2. `preflight --model ID --units N` runs before approval; a shortfall is
   shown on the card and no paid call starts.
3. Approval records the spending limit: the chosen price **plus the measured
   planning allowance**, in USD, with the KIE credit equivalent. No paid call
   happens before that record exists.
4. If a live rate cannot be read, the card says the price is unavailable and
   does not start paid work.
5. On resume the card shows only what changed, plus the next stage.
6. With SONG APPROVAL = Yes the total includes the two extra song generations
   (section 2.6).

## 5. Skill 74 mode gate

Skill 74 ships in shadow mode, where `run` and `submit` refuse paid jobs.
Read the mode with `health` at preflight. In shadow or off mode the factory
stops **before** the card's approval, tells the client plainly that media
generation is not switched on for this box, and escalates to the operator. It
never falls back to a private KIE client, and a `skipped` result is never
treated as success.

## 6. What the card stores

On the parent campaign: every selection above, the approved price, the
recorded ceiling, and the listed lip-sync lines. The Command Center keeps one
deliverable per ad and one Kanban card per ad and per batch; the department
map's lead role for this skill is `vsl-video-sales-letter-specialist`.

The card promises **"song mp3 included"**: every delivered ad folder carries
the final song as `<Author> - <Title> - Song.mp3` (320 kbps, the exact song
used, full length) beside the captioned and clean-master mp4s. It is gated by
`delivery_checklist.check_song_mp3()` (present, duration within 0.1 s of the
ad audio, cross-correlation >= 0.95), and a finished book/batch campaign also
ships one client zip (`batch_zip.build_batch_zip`) with every ad's three files
and a README listing file, duration, resolution and banner link, so the client
can release the whole album.

## Suno song recipe (applies to every Suno music style above)

Every Suno music style (Soul Ballad, R&B Flow, Soul Rise, and any Suno style
added later) follows this recipe by default. It is what made the client and
the client songs land. The code is `scripts/core/suno_recipe/`; every Suno
request goes through `suno_recipe.prepare()` and the `music_director` seam
refuses a raw Suno style that skipped it.

The four rules (recipe v2, replaces G12):

1. Spoken tags only in [Intro] and [Outro]; spoken is named once in the style
   text, and the style says the full band keeps playing under the spoken lines.
2. Sung lines are short (5-6 syllables aimed, 8 at most), rhymed, with
   hyphen-held vowels. A wordless vocalise is OPTIONAL, never a forced
   lead-in: a sheet may open with one short note inside the 3-second ceiling
   below, or with no vocalise at all.
3. The hook is the payoff, never the opener: it comes after the build-up
   (a verse, plus a pre-chorus or build where the style and length plan
   have one), measured at or after the story beat where its words become
   true; the hook is the client's own words, repeated by
   length (`core/sung_hook`, `core/sung_hook/hook_placement.py`).
4. Each take's singing is measured, not taken from its labels.

Word budget, section plan, hook repeats, spoken placement, instrumental breaks
and the extend plan for any length come from ONE function,
`core/length_formula.plan(L, spoken_share_pct)`; L=60 gives the measured
65-word recipe. Style text is 1000 characters or less. Negative tags are
`rap, rapping, choir, reverb, echo, band dropout, acapella sections,
talk-singing, monotone delivery` (never "spoken word"; the rap style drops the
rap pair). KIE (snake_case input, checked against the live docs): model V6, custom_mode
true, instrumental false, style_weight 0.75, weirdness_constraint 0.3, variety
0, vocal_gender per brief, duration 10-360 s. A longer song is a base take plus
extends: extend input is audio_id, continue_at (seconds, inside the source
take) and model (must equal the source take's model); extend has no duration
field, so the extended length is measured, never assumed. Trevor's dry close-vocal rule stays.
`core/song_dispatch` judges EVERY take (singcheck v2, spoken share band, sung
of voice, 6 s stretch, hook sung 2+, script words, length, music under speech,
clean ending, first sung), stops at the first pass, saves the stem and
timestamps of every take, regenerates whole tracks only, and refuses
openai-whisper.

The targets (Trevor, 2026-10-08, SPK001): speaking is **20-25% of the
runtime** by default (center 22.5; each ad can set its own, Black Successful
Women uses 15-20), and the lyric writer derives its spoken word budget from the ad's
own spoken target and the length formula's measured word rates (no fixed
word percent). Singing is measured against **voice time**, sung / (sung + spoken),
with a default target of **77.5%** (75-80): a music-only intro, gaps and the
end card never count against it. Both numbers use Trevor's band: within 5
points accept, over 5 up to 10 accept with a flag, over 10 redo. The only
hard reject is no sung stretch of at least 6 seconds. One constants set holds
the numbers: `scripts/core/spoken_share/spoken_share.py`.
**FU-U3 (landed in 2.7.31 via PR #120):** per-style bands change how these two
numbers are read - `STYLE_TARGETS` judges each music style by its own delivery
(R&B Flow's rap share comes from the approved plan, never the spoken runtime
target). The 5/10 band and the 6 s sung stretch do not change.

The only exemption is the Velvet Voiceover version (the spoken Google voice
over the song, id `velvet_voiceover`), which keeps its own flow. Almost
nobody asks for it. Every other style, including the All Suno voice default,
uses the recipe.

