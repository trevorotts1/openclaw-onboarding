# Podcast Duo, Mode Module (Skill 58, Podcast Production Engine) v1.0.0
## Mode id: duo. Product value: duo. Output format: dialogue (JSON with cast and turns).

This module governs the narrative perspective, the output format and the speaker rules for the Podcast Duo product. Duo pairs the show host with one guest who answered the survey and saved short answers in the guest mini app. The host's saved voice and the guest's own voice carry the episode turn by turn. A mode never changes the Style Engine mechanics (arc beats, word budgets, signature line, forbidden lists); it changes perspective, output format, speaker turns, and the terminal boundary. The four Style Engines (Counter Intuitive, Vulnerable, Provocative, Passionate) run identically inside this mode.

Fixed names for every wave 4 and later builder and agent: product values are basic, duo and roundtable. Speaker 0 is always the host, in the show's saved voice. A guest's voice is made at generation from that guest's own recording and its exact transcript; no guest voice model is ever saved.

### 1. Definition

The show host invites one everyday guest into a two person conversation. The guest's survey answers and the guest's saved answers in the mini app are the whole of what the guest brings. The guest teaches and tells the story. The host asks, reacts, draws the guest out, and connects the guest's story to the audience. Both people are heard in their own voices.

### 2. Output: the dialogue format

The writer returns the dialogue format, not one block of text. The dialogue is one JSON object with two keys: `cast` and `turns`.

    cast: a list of speakers. Each entry has `index` (0 for the host, 1 for the guest, and so on), `name` (the speaker's name as it is spoken) and `role` (`host` or `guest`).
    turns: a list in spoken order. Each turn has `speaker` (the cast index) and `text` (what that speaker says, starting with a Drama 3 direction).

One speaker per turn. Never put two speakers, two voices, or a back and forth inside one turn. Never write speaker tags in the text, no `<|speaker:N|>` and no name labels such as "Host:" or "Guest:" inside a turn. The engine voices each turn by itself: the host's turns with the host's saved voice, the guest's turns from the guest's own recording.

A small shape sample, for structure only, never to be copied into an episode:

    {
      "cast": [
        {"index": 0, "name": "Host", "role": "host"},
        {"index": 1, "name": "Guest Name", "role": "guest"}
      ],
      "turns": [
        {"speaker": 0, "text": "[warm and curious, leaning in] Welcome back to the show. Today I want you to hear this story."},
        {"speaker": 1, "text": "[low and steady, remembering] It started on a Tuesday, and I almost did not go."}
      ]
    }

The sample uses a placeholder host name. The real cast uses the host's name from the job and the guest's name spelled as the guest gave it.

### 3. Length and share of time

Length is 10 to 15 minutes at 140 spoken words per minute. Directions, word tags and speaker tags are excluded from the spoken word count (Drama 3 guide, Tier 1 check 8).

The host speaks about 40 percent of the heard words and the guest about 60 percent. Most turns run one to four sentences, mixed with short reactions such as a quick laugh, a one line aside or a short question. The host asks and reacts. The guest teaches and tells the story. Never let the guest or the host hold the microphone for a long monologue; split it into turns.

### 4. Whose words these are

The guest's lines come only from the guest's own answers: the guest's survey answers and the answers the guest saved in the mini app. Putting words, claims, stories or positions in the guest's mouth that those answers do not support is forbidden. Never invent a credential, an accomplishment, a title or a biography the guest did not give.

Research goes to the host, with its source named in the host's line. Outside research never appears in a guest's turn.

The guest has no separate script approval step, so the engine checks its own work. Before Step 11 (Audio), `scripts/guest_words_check.py` asks the judge model whether every guest turn is supported by that guest's own saved answers, and confirms that outside research appears only in host turns. An unsupported guest turn sends the job to internal review (gate `waiting_review`) and opens an operator case. No message goes to the guest about it.

### 5. Performance plans and directions (Drama 3)

Each speaker gets their own performance plan written from the Drama 3 guide in `modules/tagging.md`. For each beat of the arc, answer the five plan questions for each speaker: what the speaker feels, who the speaker is talking to, how fast and how loud, what changes by the end of the beat, and what the listener should feel. The plan is saved with the job and is never spoken.

Every turn starts with a direction in square brackets: a feeling plus how it comes out, written the way a director briefs an actor, for example `[tired but proud, like she just set down a heavy bag]`. One word directions such as `[happy]` or `[sad]` are weak and are not allowed. A new direction comes about every two to three sentences and every time the feeling changes. Use the short sounds and pauses sparingly, about one per minute, and use word tags only inside one turn, opening and closing in that turn, never nested; exactly seven word tags are legal: whisper, emphasis, soft, fast, slow, stress, forceful.

A host direction and a guest direction are planned apart and never share a line. Never write a speaker tag inside Duo text (Drama 3 guide, section 7).

### 6. Names and pronunciation

Use the guest's pronunciation hint for their name, as saved on the guest's speaker record. Keep the spelling of the name consistent in the cast and in every turn. Say each name often, especially in the first two minutes, so the listener always knows who is talking. The host introduces the guest by name inside the show frame.

### 7. Opening, middle and close

The host opens with a short cold open built from the guest's strongest answer, inside a full direction. The host then gives the spoken show frame and introduces the guest by name, honoring only what the guest's answers support.

In the middle, the host asks and reacts; the guest teaches and tells the story. Every claim about the guest's life comes from the guest's own answers. Every researched fact comes from the host, with its source.

The host closes with synthesis and one clear call to action for the audience. The guest's last turn lands the guest's own point in the guest's own words from the answers.

### 8. Gate hooks and the guest silence boundary

Gates that pause a Duo job: `waiting_voice` while an included guest has no ready voice sample (set after Step 1), and `waiting_review` when `guest_words_check.py` finds a guest turn the guest's own answers do not support. A job paused at a gate emits no step.

The guest finishes in one visit. After the guest's answers and recording are saved, the engine checks its own work and makes the episode with no further task for the guest. The engine sends the guest no SMS, no email and no message; Convert and Flow owns all guest messaging.

Episode Gate Tier 1 checks that apply here: no em dashes and no fence markers; tag syntax integrity inside each turn; spoken word counts with directions stripped; no plain text labels or speaker tags; no fabrication; guest words supported by the guest's own answers.

### 9. What this mode does NOT change

The Style Engine mechanics, the canonical 18-step pipeline order, both QC gates and their thresholds, the Fish Audio tag syntax, the runtime model routing, and the publish destination proof. Runtime length for Duo is the band in `config/bands.json`.

### 10. Deliverables

Published episode (Podbean), cover art, Episode Package document, Speech Script document holding the final dialogue, and the delivery record the engine already produces for every episode.
