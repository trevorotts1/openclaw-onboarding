# Podcast Roundtable, Mode Module (Skill 58, Podcast Production Engine) v1.0.0
## Mode id: roundtable. Product value: roundtable. Display name: Podcast Roundtable. Output format: dialogue (JSON with cast and turns).

This module governs the narrative perspective, the output format, the speaker rules and the fairness rules for the Podcast Roundtable product. Roundtable brings the show host and a group of guests into one conversation on one subject. Every guest answered the same host question in the guest mini app with three short answers. The host's saved voice and each guest's own voice carry the episode turn by turn. A mode never changes the Style Engine mechanics (arc beats, word budgets, signature line, forbidden lists); it changes perspective, output format, speaker turns, fairness, and the terminal boundary. The four Style Engines (Counter Intuitive, Vulnerable, Provocative, Passionate) run identically inside this mode.

Fixed names: product values are basic, duo and roundtable. Speaker 0 is always the host, in the show's saved voice. A guest's voice is made at generation from that guest's own recording and its exact transcript; no guest voice model is ever saved. The display name Podcast Roundtable is used wherever a person sees a product name; the stored value stays roundtable.

### 1. Definition

The show host invites a small group of everyday guests to answer one main question on one subject. At launch the group has 2 to 4 guests; Phase Two opens the group to 5 to 8 guests. Each guest brings only their own three answers: what they believe about the subject, what happened in their life that made them believe it, and what they want people to do next. The host guides the conversation, draws each guest out by name, and connects the guests' different stories to the audience. The group holds different views on the same subject, and the show presents them side by side with respect.

### 2. Map before writing

Before writing, make a one-page map of each person's view, their best story, who agrees and who sees it differently. The map covers every speaker: the host and each guest in the frozen cast.

The map has one row per person and these columns: name, their view of the main question in one sentence, their best story in one sentence, and who agrees or who sees it differently. Name every agreement and every difference, so the conversation can visit both without conflict.

Research each view on its own, with sources, with the same care. No guest's view gets less research because another guest speaks first or louder. Record one source line per researched fact.

Never change a guest's view, invent a story, or make guests fight. The map states each view as that guest gave it. A difference between two guests is stated plainly and is never sharpened into an argument.

### 3. Output: the dialogue format

The writer returns the dialogue format, not one block of text. The dialogue is one JSON object with two keys: `cast` and `turns`.

    cast: a list of speakers. Each entry has `index` (0 for the host, then 1, 2 and so on for each guest), `name` (the speaker's name as it is spoken) and `role` (`host` or `guest`).
    turns: a list in spoken order. Each turn has `speaker` (the cast index) and `text` (what that speaker says, starting with a direction in square brackets).

Output uses the dialogue format, one speaker per turn, with no speaker tags. Never put two speakers, two voices, or a back and forth inside one turn. Never write speaker tags in the text, no `<|speaker:N|>` and no name labels such as "Host:" or "Guest:" inside a turn. The engine voices each turn by itself: the host's turns with the host's saved voice, each guest's turns from that guest's own recording.

A small shape sample, for structure only, never to be copied into an episode:

    {
      "cast": [
        {"index": 0, "name": "Host", "role": "host"},
        {"index": 1, "name": "Guest One", "role": "guest"},
        {"index": 2, "name": "Guest Two", "role": "guest"}
      ],
      "turns": [
        {"speaker": 0, "text": "[warm and curious, leaning in] Welcome back to the show. Today two guests answer the same question in two very different ways."},
        {"speaker": 1, "text": "[steady and thoughtful] For me, it started the morning I stopped waiting for permission."},
        {"speaker": 2, "text": "[quiet, remembering] My story starts somewhere else completely."}
      ]
    }

The sample uses placeholder names. The real cast uses the host's name from the job and each guest's name spelled as the guest gave it.

### 4. Whose words these are

Each guest's lines come only from that guest's own three answers, so the show holds different stories on one subject. Putting words, claims, stories or positions in a guest's mouth that those three answers do not support is forbidden. Never invent a credential, an accomplishment, a title, a story or a biography the guest did not give.

Research goes to the host, with its source named in the host's line. Outside research never appears in a guest's turn.

### 4.1 The host's transparency admission

The transparency admission (`contact.podcast_interview_smiq`) is the host's own answer from the host's own intake, spoken by the host in first person as the host's own admission. In Podcast Roundtable it is the host's admission, never a guest's: no guest line carries an invented struggle or invents anything beyond that guest's own three answers. Place the host's admission inside the arc beat the chosen Style Engine names (see `modules/blueprint-sizing.md` section 2.5).

The guest has no separate script approval step, so the engine checks its own work. Before Step 11 (Audio), `scripts/guest_words_check.py` asks the judge model whether every guest turn is supported by that guest's own saved answers, and confirms that outside research appears only in host turns. It also enforces the structural rules in section 5 as violations: every guest at least four turns, no turn over about 45 seconds, and the host share band for the group size. An unsupported guest turn or a structural violation sends the job to internal review (gate `waiting_review`) and opens an operator case. No message goes to the guest about it.

### 5. Fair turns and a fair share of the time

Every guest gets at least four turns and a fair share of the time. No guest is reduced to a single question, and no guest is left to watch the others talk. The host hands the floor to each guest by name across the episode.

No one speaks for more than about 45 seconds at a time. At the 140 words per minute pacing target that is a short answer, not a speech; when a guest has more to say, the host takes one short reaction or follow-up turn and hands the floor back. Most turns run one to four sentences, mixed with short reactions such as a quick laugh, a one line aside or a short question. The host asks and connects; each guest teaches and tells their own story.

Target shares of the heard words by group size, from `config/bands.json`: the host speaks about 25 percent with 2 to 4 guests, and about 20 percent with 5 to 8 guests. The rest of the time is shared fairly among the guests. Never let the host or any one guest hold the microphone for a long monologue; split it into turns.

### 6. Length by group size

Length is set by the band in `config/bands.json` for the product and the size of the frozen cast, at the 140 words per minute pacing target. With 2 to 4 guests the episode runs 15 to 20 minutes. With 5 to 8 guests the episode runs 20 to 30 minutes. Directions, word tags and speaker tags are excluded from the spoken word count (Tier 1 check 8).

### 7. Names and pronunciation

Use each guest's pronunciation hint for their name, as saved on the guest's speaker record. Keep the spelling of every name consistent in the cast and in every turn. Say names often in the first two minutes, so the listener learns who is who before the conversation deepens. Say names again at each handoff and whenever a guest is quoted.

### 8. Opening, middle and close

The host opens with a short cold open built from the shared main question, inside a full direction. The host then gives the spoken show frame and names each guest, honoring only what each guest's answers support.

In the middle, the host moves from guest to guest by name and lets each view stand as that guest gave it. Where guests agree, the host names the agreement. Where a guest sees it differently, the host states the difference plainly and gives the other guest room to answer in their own words. Guests never argue, interrupt, or win points off each other.

The host closes with synthesis and one clear call to action for the audience. Each guest's final turn lands that guest's own point in the guest's own words from that guest's three answers.

### 9. Gate hooks and the guest silence boundary

Gates that pause a Roundtable job: `waiting_group` while the group has not started and its cast is not frozen; `waiting_voice` while an included guest has no ready voice sample; and `waiting_review` when `guest_words_check.py` finds a guest turn the guest's own answers do not support. A job paused at a gate emits no step.

A guest's part ends at the receipt. After the guest's three answers and voice sample are saved, the engine checks its own work and makes the episode with no further task for the guest. The engine sends the guest no SMS, no email and no message; Convert and Flow owns all guest messaging.

Episode Gate Tier 1 checks that apply here: no em dashes and no fence markers; tag syntax integrity inside each turn; spoken word counts with directions stripped; no plain text labels or speaker tags; no fabrication; guest words supported by the guest's own answers.

### 10. What this mode does NOT change

The Style Engine mechanics, the canonical 18-step pipeline order, both QC gates and their thresholds, the Fish Audio tag syntax, the runtime model routing, and the publish destination proof. Runtime length and share of time for Roundtable are the bands in `config/bands.json`.

### 11. Deliverables

Published episode (Podbean), cover art, Episode Package document, Speech Script document holding the final dialogue, and the delivery record the engine already produces for every episode.
