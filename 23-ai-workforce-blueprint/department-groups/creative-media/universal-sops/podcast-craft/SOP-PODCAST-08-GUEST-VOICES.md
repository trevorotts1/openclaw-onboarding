# SOP-PODCAST-08: GUEST VOICES (the voice rules, the timing table and a removal request)

**Cluster:** Podcast-Craft Rules (`universal-sops/podcast-craft/`)
**Skill:** 58-podcast-production-engine (the Podcast Production Engine)
**Owning role:** director-of-podcast owns the run; the operator acknowledges the cases.
**Stage:** every Duo and Roundtable episode, from intake to delivery, plus the guest recording clean-up.
**Produces:** the checked guest sample with its permission record, the multi-voice audio, the guest words report, and the deletion proof.
**Enforcement pointer (binding):** `58-podcast-production-engine/scripts/podcast_state.py` is the sole writer of the permission, sample, speaker and gate rows; `58-podcast-production-engine/scripts/voice_sound_check.py` checks the sound and the spoken permission of a guest clip; `58-podcast-production-engine/scripts/guest_sample_store.py` stores and deletes the recording; `58-podcast-production-engine/scripts/multi_voice_tts.py` (run by `generate_podcast_audio_multi.sh`) sends the saved host voice and a guest voice made at the moment of generation; `58-podcast-production-engine/scripts/guest_words_check.py` checks every guest turn against that guest's own answers; `58-podcast-production-engine/scripts/delete_guest_samples.py` deletes on the deadline and on a removal request; `58-podcast-production-engine/scripts/job_events.py` handles the guest events once each.

---

## 0. WHY THIS SOP EXISTS

A guest records one short clip and lends their voice to one show. That is a promise with dates and limits on it. This SOP is the single copy of the voice rules for every episode and the timing table every number comes from. `58-podcast-production-engine/SKILL.md` Sections "Products: Basic, Duo, Roundtable" and "Voices" carry the same rules for the model; the numbers live in code in `58-podcast-production-engine/config/voice-rules.json` and are never typed a second time.

The one law of SOP-PODCAST-01 binds unchanged here: every state change passes through `podcast_state.py`. No script and no person hand-edits a permission, a sample or a gate.

## 1. THE VOICE RULES FOR EVERY EPISODE

- The host keeps one saved Fish Audio voice across all episodes. Only the host has a saved voice.
- A guest's voice is made only at the moment of generation, from that guest's recording and its exact transcript. No saved voice model is ever created for a guest, not for a repeat visit and not for a retry.
- Basic uses the host's saved voice alone. Duo pairs it with one guest voice. Roundtable pairs it with one voice for each guest who is in the recording.
- The right speaker, natural back-and-forth and steady sound come before speed.
- No voice use without a clear yes: a checked box, plus the spoken statement in the same recording. Guests must be 18 or older.
- One permission covers up to 7 different episodes of that one show. At 7, it stops.
- The guest's recording is kept in the client's own private cloud folder. OpenClaw keeps only the file reference and the permission record. It is deleted 14 days after first publication, or within 24 hours of a removal request, whichever comes first. The published episode stays on Podbean.
- A guest's voice only says what that guest told us. The engine checks this itself. The guest has no extra approval step.
- Recordings never go into the Convert and Flow media library, n8n logs or any automation log.
- The show notes say the voices were made with AI and with permission.

The statement the guest reads: "I'm [first name]. I'm 18 or older. I give [show name] permission to use my recording to generate my voice for up to seven episodes of this show." The guest then says one more sentence in a normal voice, in the same take.

## 2. TIMING AND LIMIT RULES

These numbers are the single source for the whole project. In code they live in two files: `58-podcast-production-engine/config/voice-rules.json` and `58-podcast-production-engine/config/journey-deadlines.json`. Screens, scheduled checks, messages and help text all read from there. Nobody types a second copy.

| Rule | Value |
| --- | --- |
| Guest voice permission | Up to 7 different episodes of one show |
| Guest recording kept | Until 14 days after the first episode that uses it is published. That date is never moved later. |
| Guest recording never published | Deleted 14 days after upload |
| Removal request | Deleted within 24 hours, or by the existing deadline if that is sooner |
| Private guest link | Good for 7 days. A new link keeps the guest's progress. |
| Guest session | 2 hours |
| Roundtable deadline | 72 hours after the invites |
| Roundtable size | 2 to 4 guests at launch. 8 guests in Phase Two. |
| Reminders | At 24 and 48 hours, never less than 20 hours apart, and never after the guest has finished |
| Voice sample | Goal of 20 to 30 seconds. At least 10 seconds of usable speech. 8 MB at most. |
| Spoken answer | 2 minutes at most |
| Survey to job | 5 minutes |
| Live episode link to delivery | 10 minutes |
| Monitor | Every 5 minutes. Warn after 2 missed check-ins. Escalate after 3. |
| Case nobody acknowledged | Alert again after 30 minutes |
| Voice requests at once | Set by the Fish Audio plan: Pay as you go 5, Starter 10, Growth 15, Scale 50. Use the team's real limit. |
| Voice price | Drama 3 at 50 dollars per million UTF-8 bytes, list price |
| Local temp space for uploads | 200 MB at most |

Every script reads the numbers from `config/voice-rules.json`. No script holds its own copy of any of them.

## 3. WHEN A GUEST ASKS FOR DELETION

When a guest asks for their recording to be deleted, run this right away:

    delete_guest_samples.py --request --contact-id <id>

The script is `58-podcast-production-engine/scripts/delete_guest_samples.py`. A guest can also press **Delete my voice** on the receipt and progress page, which sends the `voice_delete_requested` event; `job_events.py` handles that event by running the same command.

What the command does at once:

1. Revokes the permission, so new uses and retries are refused.
2. Sets `delete_due_at` to 24 hours from now, or to the existing deadline if that comes first.
3. Holds any queued job that was going to use the sample and releases its reservation.
4. Throws away any voice take that comes back after the request.

The command prints the receipt, with the due time. Confirm the receipt to the guest with that due time: deletion is due within 24 hours, or by the existing deadline if that is sooner. When the delete is finished, the script saves a completion note that the guest's progress page can show ("Deleted on <date>").

The same script runs on the monitor schedule as `delete_guest_samples.py --due`, beside `guest_sample_store.py sweep-temp`; both are the last tasks in `config/monitor-tasks.json`. A sample that was never published expires 14 days after upload. The host's saved voice is never touched, and a published episode on Podbean is never touched.
