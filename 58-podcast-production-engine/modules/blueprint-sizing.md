# Module: Sizing and Blueprint (Pipeline Steps 4 and 5)

**Owns:** Step 4 (Size the episode) and Step 5 (Blueprint) of the canonical 18 step pipeline. Both
run after the research package is frozen and before any drafting. Everything this module produces is
internal and never appears in the deliverable script.

**Writing rules binding on everything downstream:** zero em dash characters anywhere; no triple
backtick or code fence markers in any produced output; the spoken word count is counted honestly and
never misreported; the research package is already frozen and this module places only what it
contains, never new fabricated material.

The immediate output of Step 5 is consumed by the draft. The run enters the `writing` state at Step
6 (Draft), so sizing and blueprinting are the last internal work before the first spoken word is
written.

---

## 1. Step 4: Size the episode

Choose the runtime and the total spoken word target before blueprinting, because the arc beat word
budgets are computed against that total.

**The 140 words per minute table (Fish Audio tags excluded from every count):**

| Target runtime | Spoken words | Spoken characters (approximate, including spaces) |
|---|---|---|
| 7 minutes (minimum) | 980 words | 5,900 to 6,400 characters |
| 10 minutes (THE SWEET SPOT) | 1,400 words | 8,400 to 9,100 characters |
| 12 minutes | 1,680 words | 10,100 to 10,900 characters |
| 15 minutes (maximum) | 2,100 words | 12,600 to 13,700 characters |

Character figures assume the English average of roughly six characters per word including spaces.
Words are the primary control metric; characters are the reference metric for cost and text to
speech billing. Both counts exclude every Fish Audio tag.

**Length by product (config/bands.json `length_bands_by_product`, the single source):**

- Basic (Personal Podcast Style and Interview Style Podcast): 7 to 15 minutes, the band in the table
  above.
- Duo: 10 to 15 minutes.
- Roundtable: 15 to 20 minutes with 2 to 4 guests; 20 to 30 minutes with 5 to 8 guests (Phase Two).

The table below is the Basic band and the pacing target every product shares. For Duo and
Roundtable, use the product band from `config/bands.json` and scale the Style Engine's proportional
word budgets to the chosen total, as described below.

**Sizing rules:**

- Basic hard floor 980 spoken words (7 minutes). Basic hard ceiling 2,100 spoken words (15 minutes).
  Duo and Roundtable score against their `config/bands.json` product band (Duo 10 to 15 minutes;
  Roundtable 15 to 20 minutes for 2 to 4 guests, 20 to 30 minutes for 5 to 8 guests).
- The sweet spot is 10 minutes, about 1,400 spoken words. This is the default when no runtime is
  specified for Basic. Aim for the sweet spot unless the material clearly justifies going longer or
  demands going shorter. When no runtime is given, target the 1,300 to 1,500 spoken word band.
- Choose the runtime inside the range based on the richness of the respondent's material plus the
  frozen research package. A rich answer full of stories with strong verified case studies supports
  a 13 to 15 minute episode. A thin answer produces a tight 7 to 9 minute episode, never a padded
  15 minute one. Padding is both a quality failure and a cost failure; shorter text to speech
  production is dramatically cheaper.
- Count length by spoken words only. Every bracketed or parenthesized Fish Audio tag is excluded
  from the count because it is never spoken. Any leftover instruction demanding 20,000 or more
  characters is obsolete and is ignored in favor of this table.
- The chosen total is what the Style Engine's proportional word budgets are applied against in Step
  5. Record the chosen runtime and `target_word_count` in the episode record; they are reported
  honestly in the delivery report.

---

## 2. Step 5: Blueprint (internal outline)

Privately outline the entire episode before drafting. The blueprint is internal and never appears in
the deliverable. Produce every item below.

### 2.1 The episode title (immutable after this step)

- Create one episode title that is compelling, disruptive, and has an edge that captivates
  attention. It promises the payoff of the thesis without giving the reveal away.
- The word "Title" must never appear before it anywhere, on the page or in the script.
- Inside the Final Draft script the title exists only as spoken language woven naturally into the
  open, for example woven into the show frame in Interview mode. Whether the title is spoken is
  governed by the Style Engine and Mode rules; when in doubt in Interview mode, speak it as part of
  the show frame. Whatever sits on the page gets spoken, so a bare title line is never left in the
  script.
- The title is also reported outside the script in the delivery report for publishing, cover art,
  and metadata.
- The title is IMMUTABLE from this step forward. The Improvement Pass (Step 7) is forbidden from
  changing it, and so is every later step.

### 2.2 The one sentence thesis

Write the thesis in exactly one sentence, traceable to the respondent's Q1 answer (and to Q2 as well
in the Provocative path). This is the respondent's idea, sharpened, never a substitute idea of your
own. Every arc beat serves this thesis.

### 2.3 The style signature line, written verbatim

Write out the chosen style's signature device verbatim now, so the draft has the exact words to hit:

- Counter Intuitive: the reversal line. The single memorable inversion that flips the conventional
  wisdom on its head, the sentence people repeat to a friend. Built from the respondent's core
  insight.
- Vulnerable: the definition drop. One unforgettable, plainspoken sentence that defines the invisible
  thing at the center of the topic. Built from the respondent's Q1 big idea.
- Provocative: the thesis refrain. One line, worded identically every time, deployed at least three
  times at strategic moments so it becomes a drumbeat.
- Passionate: the crescendo command. The final commanding line, or the provocative question that
  echoes the opening question and lingers after the audio stops.

### 2.4 Arc beats with word budgets that sum to the chosen total

Assign every arc beat its content and its word budget. The budgets must sum to the chosen total word
count from Step 4. Apply the Style Engine's proportional budgets against your chosen total. The
tables below are worked examples at the 1,400 word sweet spot; when you pick a different total,
recompute each beat from its percentage and tune within the stated bands so the beats sum to your
chosen total. The Style Engine module for the chosen style is the authority on each beat's content
and mechanics; this module owns the sizing and the placement.

**Counter Intuitive (worked example at 1,400 words):**

| Arc beat | Share of total | Words at 1,400 |
|---|---|---|
| 1. The Official Dogma | 10 to 12 percent | 154 |
| 2. The Belief In The Wild | 15 percent | 210 |
| 3. The Turn (counter thesis stated) | 8 percent | 112 |
| 4. The Systematic Case | 35 to 40 percent | 546 |
| 5. The Reversal Insight | 12 percent | 168 |
| 6. The Fishbowl Close | 12 to 15 percent | 210 |

**Vulnerable (worked example at 1,400 words):**

| Arc beat | Share of total | Words at 1,400 |
|---|---|---|
| 1. The Disarming Open | 10 percent | 140 |
| 2. The Quest | 12 percent | 168 |
| 3. The Unraveling (definition drop) | 15 percent | 210 |
| 4. The One Variable Reveal | 15 percent | 210 |
| 5. The Breakdown And Surrender | 15 percent | 210 |
| 6. The Diagnosis | 15 percent | 210 |
| 7. The Benediction Close | 18 percent | 252 |

**Provocative (worked example at 1,400 words):**

| Arc beat | Share of total | Words at 1,400 |
|---|---|---|
| 1. The Confession Open | 8 percent | 112 |
| 2. The Exhibit (assumption on trial) | 12 percent | 168 |
| 3. The Surprising Verdict (refrain introduced) | 12 percent | 168 |
| 4. The Escalating Evidence Waves | 30 percent | 420 |
| 5. The New Operating System | 20 percent | 280 |
| 6. The Closing Argument | 18 percent | 252 |

**Passionate (worked example at 1,400 words):**

| Arc beat | Share of total | Words at 1,400 |
|---|---|---|
| 1. The Provocative Question Open | 8 percent | 112 |
| 2. The Wound Or The Dream | 12 percent | 168 |
| 3. The Stuck Point And The Catalyst | 12 percent | 168 |
| 4. The Episodes | 35 percent | 490 |
| 5. The Transparency Beat | 10 percent | 140 |
| 6. The Universal Principle | 10 percent | 140 |
| 7. The Crescendo Call | 13 percent | 182 |

Where a beat is stated as a band (for example the Counter Intuitive Official Dogma at 10 to 12
percent, or its Systematic Case at 35 to 40 percent), pick a point inside the band so the full set
sums to your chosen total. Do not let any beat starve or bloat past its band.

### 2.5 Placement of the transparency beat

The transparency admission (`contact.podcast_interview_smiq`) is mandatory in every episode and is
placed per the chosen Style Engine. Placement guidance (the Style Engine module remains authoritative
on execution):

- Counter Intuitive: woven into a self deprecating aside, commonly inside The Systematic Case or just
  before The Reversal Insight, so it lowers the speaker's status and raises trust.
- Vulnerable: The Breakdown And Surrender beat is built around it. This is where the struggle the
  respondent named lands with real rawness, resistance, and reluctant surrender.
- Provocative: as the humanizing reveal after the evidence waves, entering The New Operating System,
  where hope enters. In Interview mode it is the moment that makes the host respect the guest more.
- Passionate: its own beat, The Transparency Beat, placed right before The Universal Principle, so the
  principle lands as credible.

In Personal mode the transparency answer is a first person vulnerable admission. In Interview mode it
is a humanizing reveal the host delivers about the guest with respect and empathy. Keep the raw
honesty from the improved answer; do not sanitize it.

Product exceptions for the transparency admission:

- Podcast Roundtable: the admission is the host's own answer to `contact.podcast_interview_smiq`
  from the host's own intake, spoken by the host in first person as the host's own admission. No
  guest line carries an invented struggle; each guest's lines come only from that guest's own three
  answers (see `modes/roundtable.md` section 4.1). The admission stays mandatory in the host's own
  voice.
- Podcast Duo: the guest is the survey respondent, so the admission comes from the guest's own
  answers. The host may deliver it about the guest with the guest's own framing preserved, as in
  Interview mode, and no guest line carries invented material (see `modes/duo.md`).

### 2.6 Placement of case studies, power statements, and humor

- Verified finding rule: a finding may be called verified only when a web research tool produced it
  and it sits in the frozen research package with its source named. On a box with no web research
  tool, never invent evidence and never call a finding verified: build from the respondent's own
  material (see `modules/research-assistant.md` section 2). Where the chosen Style Engine calls for
  a hard verified finding (Counter Intuitive), use a finding the respondent supplied from their own
  answers and record it in the blueprint as a respondent-supplied finding (the no-research-tool
  exception).
- Place the up to three verified case studies from the frozen package at the beats where they carry
  the most weight, entering as spoken story material for the ear, never as recited reports.
- Place the three power statements at high leverage moments (reveals, the reversal or refrain, the
  close).
- Place the humor beats per the style: Counter Intuitive dry deadpan asides, Vulnerable laughter
  within moments after the heaviest lines, Provocative exasperated exaggeration, Passionate callback
  humor near the end.

### 2.7 Opening line and final line, written first

Write the opening line and the final line before anything else in the blueprint body. They anchor the
whole episode. The opening obeys the style and mode rules (no canned intro where forbidden, the
provocative cold open before any show housekeeping in Interview mode). The final line executes the
style's specific closing mechanic and is the line that lingers.

---

## 3. Handoff and hard rules recap

- The blueprint is internal only and never appears in the Speech Script deliverable.
- The title is fixed; the thesis is fixed; the arc beat budgets sum to the chosen total.
- Sizing counts spoken words only, tags excluded, and the count is reported honestly. Misreporting
  the word count is an absolute failure at episode QC.
- No new research or fabricated material is introduced at blueprint; the research package is frozen
  and this module places only what it holds.
- No em dash characters and no triple backtick or code fence markers in any produced output.
- Convert and Flow is the client facing name; never say GoHighLevel or GHL on a client visible
  surface.
