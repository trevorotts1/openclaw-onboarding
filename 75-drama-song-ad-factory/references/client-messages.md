# Client messages for every stop - reason code to plain English

Status: reference table, both distributions (Skill 75 / 999 twin).
Source files for every code: `scripts/core/kie_dispatch/kie_dispatch.py`,
`scripts/core/intake_preflight/preflight.py`,
`scripts/core/retake_manager/retake_manager.py`.

**The client's word is final.** When the client says "approved", "yes", "keep
it", "number 2" or "that one", in any words, that answer is recorded and the
work goes on. A failed check is shown to the client once, in plain words, and
never blocks them. Only a spending limit, a missing balance or a missing file
can truly stop the work. The agent works for the client. It is never in the
way and it never adds an extra step.

## MEDIA IN THE CHAT (binding)

Every time the skill asks the client to approve anything, the thing being
approved goes in the SAME chat message, in whatever channel the client talks to
the agent (Telegram, WhatsApp, Slack, iMessage, web chat):

| What is being approved | How it goes in the chat message |
|---|---|
| Pictures (characters, storyboard, a still) | Attached as images, right in the chat. Never only a link and never a file path. |
| A video | A link the client can tap and watch right there. |
| Songs (audio) | Attached as audio files. |
| A script or a PDF | Attached as a file, with the words in the message too. |

An approval ask with nothing attached is a defect. So is one that points to the
Command Center, the studio page or a file path. The studio page and the Command
Center are optional mirrors. Every approval works in the chat. The code refuses
to send an ask without its item (`scripts/core/approval_ask.py`).

| Approval | What rides in the same message | Words to the client |
|---|---|---|
| Script | the script file, words also in the message | "Here is your script (attached). Say approve, or tell me what to change." |
| Songs | all three songs as audio | "Here are your 3 songs (attached). Which one do you want?" |
| Characters | every picture of every character | "Meet your characters (pictures attached). Say approve if they look right." |
| Storyboard | every shot picture | "Here are your pictures (attached). Say GO if you like them." |
| Final check before the big spend | the picked song and the storyboard pictures, plus the cost in plain words | "This will cost about $X. Say go and I start." |
| Finished video | a tap-to-watch link, checked first | "Your video is done! Tap here to watch it: (link)" |
| A reminder | the same item again | "Just a reminder (attached again)." |

**Rule:** always show the client the sentence below, never the code. The code
is for logs and receipts only. X means the actual number of credits the account is short, from the
envelope (it is credits, never dollars); fill it in before sending. When the work STOPS, send the full
message from "Every stop explained" further down (the one-sentence table
stays as the short form). Write for a fifth grader: short words, short
sentences, no code names, no file names, no jargon.

| reason_code | Client sentence |
|---|---|
| `preflight-shortfall` | Your video account needs about X more credits to finish this. Add credits at kie.ai, then tell me go. |
| `REPAIR_CAP_EXHAUSTED` | One shot did not work out twice. I paused the ad so you are not charged more. |
| `approval-missing` | I need your OK before I start. Say yes, or tell me what to change. |
| `preflight-pass` | Everything checked out, so I am starting your video now. |
| `KIE_DISPATCH_OK` | Good news! Your video is done. Tap the link below to watch it. |
| `MODEL_REQUIRED` | I need to know which video style to use. Please pick one from the card. |
| `UNKNOWN_PRICE` | I do not know the price yet, so I stopped before spending. Tell me to go on once it is set. |
| `adapter-not-found` | I hit a small snag on my side. I am fixing it. You do not need to do anything. |
| `adapter-health-unreadable` | The video service is not answering. I will wait a minute and try again. |
| `adapter-mode-unknown` | I hit a small snag on my side. I am fixing it. You do not need to do anything. |
| `generation-not-switched-on` | Video making is not turned on for your account yet. Nothing was made or charged. |
| `preflight-unreadable` | I could not read your balance, so I stopped. Nothing was charged. |
| `preflight-failed` | A check on your account did not work, so I stopped. Nothing was charged. |
| `prompt-budget-unreadable` | I could not read the length of the words for this clip, so I stopped. Nothing was charged. |
| `prompt-over-max` | The words for this clip are too long, so I stopped. I will shorten them and show you. |
| `prompt-below-floor` | The words for this clip are too short, so I stopped before spending. |
| `prompt-budget-failed` | The words for this clip are the wrong length. I will fix them and show you. |
| `generation-skipped-not-generated` | The video service skipped this job. Nothing was made and nothing was charged. |
| `kie-submit-failed` | The video service turned this job away. Nothing was made and nothing was charged. |
| `kie-run-failed` | The video service stopped partway. I paused so you are not charged more. |
| `unknown-outcome-no-retry` | The video service stopped answering. I paused and I am checking what happened. |
| `ledger-settle-failed` | Your video finished, but I could not write down the cost yet. I am checking that nothing is charged twice. |
| `dispatch-internal-error` | I hit a small snag on my side. I am fixing it. Nothing was charged. |
| `schema-untrusted` | I do not know how this request is written, so I stopped. I will write it again. |
| `delivery-profile-unknown` | The video shape or length you picked is not one I offer. Please pick from the list. |
| `reference-outside-approved-storage` | Some pictures are saved in the wrong place. I will move them. |
| `reference-missing-or-truncated` | Some pictures are missing or broken. Please send them again. |
| `tool-unavailable` | I hit a small snag on my side. I am fixing it. You do not need to do anything. |
| `module-unavailable` | I hit a small snag on my side. I am fixing it. You do not need to do anything. |
| `storage-not-writable` | I hit a small snag saving your files. I am fixing it. You do not need to do anything. |
| `disk-limit` | Your computer is low on space, so I paused. Please free up some space and say go. |
| `credential-missing` | I am missing a sign-in, so I paused. Please add it and say go. |
| `approval-expired` | Your OK is too old to use. Please say yes again and I will start. |
| `approval-out-of-scope` | Your OK was for a different video. Please say yes to this one and I will start. |
| `ACCEPTED_ARTIFACT` | You already said yes to this shot, so I did not redo it. |
| `INVALID_REQUEST` | I hit a small snag on my side. I am fixing it. You do not need to do anything. |
| `PROFILE_UNAVAILABLE` | I hit a small snag on my side. I am fixing it. You do not need to do anything. |
| `UNKNOWN_ARTIFACT` | That shot name does not match a real shot. Please check the shot list. |

## Every stop explained

**Binding (owner order 2026-11-20, updated for the client's final word).** When
the work stops, refuses, holds or waits, the client gets plain, fifth-grade
words, never a dead stop: **what happened** (with the real numbers), **what
this means for you**, **what will fix it**, and **2-4 choices**, one of which is
always the agent doing the work. If the client says go ahead, keep it or
approved, record that and continue: a failed check is shown once and never
blocks them. Build the message with
`loud_failure.explain_stop(reason_code, facts, envelope)` (it reads this
table) and send its `message` field; never type the code, a file path or an
error trace to the client. A message the client gets is held to a reading
level: short sentences (15 words or fewer on average), no word over four
syllables, and none of the words the jargon list names. `{name}` is filled from
the stop's own facts and `{name:words}` falls back to the words after the
colon. A new client-facing stop ships with its row here:
`scripts/core/test_stop_explanations_s75.py` fails otherwise. Choices are
split with `<br>`.

| code | what happened | what this means for you | what will fix it | choices |
|---|---|---|---|---|
| `LYRICS_REJECTED/words_over_budget` | Your song has {total} words. A {length:song of this} song has room for about {budget}. | The singer would have to rush. It might sound crammed. | {+fit_length}I can make the song longer, because a {fit_length} song fits your words and opening.{/fit_length}{+no_fit_length}I can shorten the spoken opening, because no offered length fits it.{/no_fit_length} Or I can trim the words to about {budget}. | {+fit_length}I make the song longer, a {fit_length} song, so your words fit.{/fit_length}{+no_fit_length}I shorten the spoken opening and show you first.{/no_fit_length}<br>I trim the words to about {budget} and show you first.<br>Use my words just as they are. |
| `LYRICS_REJECTED/opener_over_cap` | Your spoken opening has {opener_words} words. At this length it works best with about {opener_max} spoken words. | A long talk before the music can make people scroll away. | I can keep about {opener_max} words up front and move the rest later in the song. | I move the rest of the opening later in the song and show you.<br>I shorten the opening to about {opener_max} words and show you.<br>Use my words just as they are. |
| `LYRICS_REJECTED/line_under_no_voice_cue` | Some words sit in a music-only part. The line is "{line:a line in that part}". | The singer would sing those words out loud, right where you wanted only music. | I can move that line to a sung part, or take it out. | Move the line next to a sung part and show me.<br>Take the line out and show me.<br>Use my words just as they are. |
| `LYRICS_REJECTED` | Your words have a small problem for the singer, so I stopped before making the song. Nothing new was charged. | You never pay for a song that will not sound right. | I fix the small problem and show you the new words first. | Fix it and show me the new words.<br>Tell me what the problem is first.<br>Use my words just as they are. |
| `MISSING_AUTH_REF` | You asked for a new version of something that came out fine. Nothing new was charged. | A new version costs money. You told me you want it, so your word is enough. | A new version costs about {price:a few dollars}. I start as soon as you say yes. | Yes, make the new version.<br>Keep the version I have.<br>Let me say what to change first. |
| `REPAIR_CAP` | This part was already redone {cap:the most} times. That is the limit, so redo number {attempt:another one} did not start. Nothing new was charged. | The limit stops one stuck part from running up your bill. | You pick what happens next. | Keep the best version so far.<br>Change the plan for this part and show me.<br>Show me every version so I can pick.<br>Wait here until I decide. |
| `CAST_REJECTED` | Some people in your story are not set up yet, so I stopped before making the song. Nothing new was charged. | Each person needs a name, a voice and some lines. Without them one voice tells the whole story. | I fill in what each person is missing and show you. | Fill them in and show me.<br>Make it a one-voice story and show me.<br>Use the cast as it is. |
| `VOICE_TAG_MISMATCH` | A line asks for a different voice than the person it belongs to. I stopped before making the song. Nothing new was charged. | The wrong voice would sing that person's line. | I match each line to the right voice. | Fix the voices and show me.<br>Use the voices as they are. |
| `STYLE_TOO_LONG` | I made the music description a bit shorter so the song maker can use it. Your song style did not change. | Nothing changes for you. Your songs are on the way. | I already did it. You do not need to do anything. | Go on with the songs.<br>Show me the shorter music description. |
| `UNTAGGED_LYRIC_LINES` | Some lines do not say if they are sung or spoken. I stopped before making the song. Nothing new was charged. | The singer needs to know which lines to sing and which to speak. | I mark each part as sung or spoken. | Mark each part and show me.<br>Use my words just as they are. |
| `EMPTY_TAKE_LIST` | The song maker sent back no song for one version. Nothing was saved for it. | An empty answer never counts as a song. | I check with the song maker and try that version again. | Try that version again.<br>Go on with the songs I have.<br>Wait here until I decide. |
| `SONG_SAVE_FAILED` | A song was made and paid for, but saving it did not work yet. | A paid song is never thrown away or made twice. | I save the same song again at no new cost. | Save it again now.<br>Wait here until I decide. |
| `REPAIR_CAP_EXHAUSTED` | One part did not work out {attempt:too many} times. The limit is {cap:2}. I paused the ad. | The limit stops one stuck part from running up your bill. | You pick what happens next. | Keep the best version so far.<br>Change the plan for this part and show me.<br>Show me every version so I can pick.<br>Wait here until I decide. |
| `SONG_FAILURE_AWAITING_CLIENT` | Here are your 3 songs (attached). I have a few notes, but you decide. | Any song you like can be your song. A new set costs money, so I only make one if you ask. | Listen, and tell me which one you want, or if you want new ones. | Keep one of these three (tell me which one).<br>Make three new songs.<br>Redo all of them.<br>Tell me my notes about each song. |
| `CARD_UNANSWERED` | The choice card still needs answers for: {missing:the style, music, length or video model}. Nothing new was charged. | Paid work starts after you choose, so you only pay for what you picked. | Answer the questions that are left. | Send me the card again with your best picks marked.<br>Fill in your best picks and show me.<br>Wait here until I am ready. |
| `SONG_PICK_MISSING` | You have not picked a song yet, so the pictures and video have not started. | The whole video is timed to the song you pick. | Tell me song 1, 2 or 3, in your own words. | Pick song 1, 2 or 3.<br>Send me the three songs again.<br>Make three new songs. |
| `SONG_APPROVAL_UNANSWERED` | I am waiting for your answer before I make any song. Nothing new was charged. | Making songs costs money, so I wait for your yes. | Tell me yes or no. | Yes, make the songs.<br>Send me the words to read first.<br>Wait here until I am ready. |
| `SONG_CONSTITUENT_EVIDENCE_MISSING` | You picked your song. I am using it now. | Your pick is final. A missing note on my side never holds up your song. | I keep going with the song you picked. | Keep going with my song.<br>Let me pick a different song. |
| `ACCEPTANCE_NOT_PROVEN` | You picked your song. I am using it now. | Your pick is final. My own notes never hold up your song. | I keep going with the song you picked. | Keep going with my song.<br>Let me pick a different song.<br>Make three new songs. |
| `ACCEPTANCE_RECORD_MISSING` | You picked your song. I am using it now. | Your pick is final. A missing note on my side never holds up your song. | I write the note myself and keep going. | Keep going with my song.<br>Let me pick a different song. |
| `MANUAL_RELABEL` | You picked your song. I am using it now. | Your pick is final. I never argue with it. | I keep going with the song you picked. | Keep going with my song.<br>Let me pick a different song. |
| `LOCAL_MODEL_LOAD_REFUSED` | Your songs are saved. My computer was too busy to run its own song check, so I skipped it. | You can still listen and pick the one you like. | Listen to your songs. Tell me which one you want. | Pick one of my songs.<br>Make three new songs.<br>Wait here until I decide. |
| `SCRIPT_NOT_APPROVED` | I still need your OK on the script I sent. It is attached again. | I wait for your yes so the song matches the words you like. | Say "approve", or tell me what to change. | Approve the script.<br>Change the script (tell me what to change).<br>Send me the script again. |
| `SCRIPT_PDF_NOT_APPROVED` | I still need your OK on the script file I sent. It is attached again. | I wait for your yes so the song matches the words you like. | Say "approve", or tell me what to change. | Approve the script.<br>Change the script (tell me what to change).<br>Send me the script again. |
| `studio-publish-failed` | I could not post a copy of this on your extra web page. That page is a bonus. You do not need it. | Everything works here in this chat. You can answer me right here. | I sent you the thing to look at in this chat. | Go on in this chat.<br>Try the extra web page again later. |
| `HEARTBEAT_STALLED` | Your video has been quiet for a while. I am looking into it. | Nothing is lost and nothing more is charged while I look. | I check what is stuck and start it again. | Start it again for me.<br>Tell me what you found.<br>Wait here until I decide. |
| `HEARTBEAT_EXPIRED` | Your video is taking longer than I planned. | Nothing is lost. Your work is saved. | I keep working and tell you when it moves. | Keep working on it.<br>Tell me what is slow.<br>Stop here for now. |
| `APPROVAL_MEDIA_MISSING` | I was about to ask you to approve something without showing it to you. I stopped that. | You should always see what you are saying yes to. | I send it again with the picture, song, file or link inside this chat. | Send it again with the item inside this chat.<br>Wait here until I am ready. |
| `SONG_LENGTH_NOT_SUPPORTED` | The ad asks for a {asked:longer}-second song. The song maker makes at most {max_s:a set number of} seconds at a time. Nothing new was charged. | A longer song would be cut short, and you would still pay. | I can pick a song length of {max_s:the limit} seconds or less. | Use the longest length that works and show me.<br>Pick a different length from the card.<br>Wait here until I decide. |
| `BUDGET_EXCEEDED` | The next step costs more than what is left of your spending limit. Nothing new was charged. | You set a limit so the video never costs more than you agreed. | You can raise the limit, or I can find a cheaper way. | Raise the limit, then keep going.<br>Find a cheaper way and show me the price.<br>Wait here until I decide. |
| `NO_CEILING` | I do not have a spending limit for this video yet. Nothing new was charged. | A limit means the video never costs more than you agreed. | Tell me the most you want to spend. | Here is my limit (tell me the amount).<br>Show me the prices first.<br>Wait here until I decide. |
| `UNKNOWN_PRICE` | I do not know the price of this step yet, so I stopped before spending. Nothing new was charged. | You never get a surprise charge. | I look up the price and show you. | Look up the price and show me.<br>Skip this step for now.<br>Wait here until I decide. |
| `RUN_PARKED` | Your video is paused, so nothing new is being paid for. | It stays paused until I know why, so nothing is paid for twice. | I find out why it paused and tell you. | Find out why and tell me.<br>Keep it paused for now. |
| `RECONCILE_FIRST` | A paid step did not say if it finished, so I stopped before trying again. | If I tried again, you could pay twice for the same thing. | I check what really happened first. | Check and tell me what you find.<br>Wait here until I decide. |
| `DUPLICATE_LOGICAL_JOB` | That step is still being made, so I did not start a second copy. | A second copy would cost you twice. | I wait for the first one to finish. | Wait and tell me when it is done.<br>Wait here until I decide. |
| `TESTIMONIAL_PERMISSION_MISSING` | This is a story about a real client. I do not have their OK yet, so paid work has not started. Nothing new was charged. | We never use a real person's story without a clear yes. | Get their yes and tell me. | Write a short note I can send them.<br>Change it to a story with no real client.<br>Wait here until I have their yes. |
| `SCRIPT_AWAITING_APPROVAL` | I sent you the story and the words (attached). I am waiting for your OK before I make the song. | You asked to read the words first, so I wait for your yes. | Say "approve", or tell me what to change. | Approve the script and make the song.<br>Change the script (tell me what to change).<br>Send me the script again. |
| `storyboard-approval-required` | I am waiting for your OK on the pictures (attached). Then I make the video clips. | Video clips cost money. You see the pictures first so you only pay for clips you like. | Say GO, or tell me which shot to change. | Say GO and make the video clips.<br>Change one shot (tell me which one).<br>Send me the pictures again. |
| `approval-missing` | I need your OK on the card before I start. Nothing new was charged. | Paid work starts only after you say yes. | Say yes, or tell me what to change. | Yes, start.<br>Let me change something first.<br>Send me the card again. |
| `approval-expired` | Your OK is too old to use, so I paused. Nothing new was charged. | An old yes is not used for new spending. | Say yes again. | Yes, start.<br>Show me the summary again first. |
| `approval-out-of-scope` | Your OK was for a different video, so I paused. Nothing new was charged. | A yes only counts for the video you saw. | Say yes to this video. | Yes, start this video.<br>Show me the summary of this video first. |
| `MODEL_REQUIRED` | I need to know which video style to use before I start. Nothing new was charged. | You pick the style and its price. | Pick one from the card. | Send me the choices with prices.<br>Use the one you recommend. |
| `VIDEO_MODEL_LOCK_MISSING` | No video style is picked yet, so the clips have not started. Nothing new was charged. | You pick the style and its price. | Pick one from the card. | Send me the choices with prices.<br>Use the one you recommend. |
| `VIDEO_MODEL_MISMATCH` | This clip asked for a different video style than the one you picked. I stopped. Nothing new was charged. | I never switch your style behind your back. | I can keep your style, or you can pick a new one. | Keep my style and go on.<br>Switch styles and show me the price first. |
| `VIDEO_MODEL_DOWN` | The video style you picked did not take the job, so nothing was made. | I never switch to a different paid style without your yes. | Pick the next style, or wait and try the same one later. | Show me the next style and its price.<br>Wait a while and try the same style.<br>Wait here until I decide. |
| `kie-rate-limited-not-submitted` | The video service was too busy and did not take the job. Nothing was made. | The job is not waiting in line. It has to be sent again. | I wait a moment and send it again. | Send it again in a moment.<br>Wait here until I decide. |
| `preflight-shortfall` | Your video account needs about {shortfall:a few} more credits to finish this. Nothing new was charged. | I check your balance first so you never pay for a stuck job. | Add credits at kie.ai, then tell me go. | I added credits. Go.<br>Find a cheaper way and show me the price.<br>Wait here until I decide. |
| `preflight-failed` | A check on your video account did not work, so I stopped. Nothing new was charged. | I look at your account before each paid step so no money is wasted. | I look at what the check said and fix it. | Look into it and tell me.<br>Wait here until I decide. |
| `preflight-unreadable` | Your account balance came back in a way I could not read, so I stopped. Nothing new was charged. | I only spend when I can read your balance. | I check your balance again. | Check again and tell me.<br>Wait here until I decide. |
| `adapter-not-found` | A tool that sends jobs to the video service is missing, so I stopped. Nothing new was charged. | This is a small snag on my side. You do not need to do anything. | I get the tool set up. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `adapter-health-unreadable` | The video service is not answering, so I stopped. Nothing new was charged. | This is a small snag. Waiting a minute often fixes it. | I wait a minute and try again. | Wait a minute and try again.<br>Wait here until I decide. |
| `adapter-mode-unknown` | The video service is set up in a way I do not know, so I stopped. Nothing new was charged. | This is a small snag on my side. You do not need to do anything. | I fix the setup. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `generation-not-switched-on` | Video making is not turned on for your account yet. Nothing was made. Nothing new was charged. | Paid jobs only run when making is turned on. | I turn it on, then start. | Turn it on and start.<br>Wait here until I decide. |
| `generation-skipped-not-generated` | The video service skipped this job, so nothing was made. Nothing new was charged. | A skipped job never counts as done. | I turn video making on and send the job again. | Send the job again.<br>Wait here until I decide. |
| `prompt-over-max` | The words that describe this clip are too long for the video service. I stopped. Nothing new was charged. | Words that are too long get cut off. | I make them shorter and show you first. | Make them shorter and show me.<br>Wait here until I decide. |
| `prompt-below-floor` | The words that describe this clip are too short to make a good clip. I stopped. Nothing new was charged. | Very short words make weak, random clips. | I add more detail and show you first. | Add detail and show me.<br>Wait here until I decide. |
| `prompt-budget-failed` | The words that describe this clip are the wrong length. I stopped. Nothing new was charged. | The wrong length makes weak or cut-off clips. | I fix them and show you first. | Fix them and show me.<br>Wait here until I decide. |
| `prompt-budget-unreadable` | I could not read the length of the words for this clip. I stopped. Nothing new was charged. | I only spend when every check reads clearly. | I check the length again. | Check again and tell me.<br>Wait here until I decide. |
| `kie-submit-failed` | The video service turned this job away before it started. Nothing was made. | A job that is turned away never counts as done. | I look at what the service said and fix the job. | Fix the job and send it again.<br>Tell me what the service said first.<br>Wait here until I decide. |
| `kie-run-failed` | The video service stopped partway through this job. I paused everything. | I check the bill before I try again so you never pay twice. | I check the charge, then try again. | Check the charge and try again when I say go.<br>Tell me what went wrong first.<br>Wait here until I decide. |
| `unknown-outcome-no-retry` | The video service stopped answering before it said if the job finished. I paused. | If I tried again without checking, you could pay twice. | I check what really happened first. | Check and tell me what you find.<br>Wait here until I decide. |
| `ledger-settle-failed` | Your job finished, but I could not write down the cost yet. I paused. | Every charge is written down so nothing is charged twice. | I check the cost again before I go on. | Check it and tell me.<br>Wait here until I decide. |
| `dispatch-internal-error` | I hit a small snag on my side, so I stopped. Nothing new was charged. | I stop instead of guessing, so nothing is spent by mistake. | I find the snag and fix it. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `schema-untrusted` | This video request is written in a way I do not know, so I stopped. Nothing new was charged. | I only run requests I understand. | I write the request again in the usual way and show you. | Write it again and show me.<br>Wait here until I decide. |
| `delivery-profile-unknown` | The video shape or length you picked is not one I offer. Nothing new was charged. | The offered shapes and lengths fit where you post. | Pick a shape and length from the list. | Send me the list.<br>Use the one you recommend. |
| `reference-outside-approved-storage` | Some pictures for this video are saved in the wrong place, so I paused. Nothing new was charged. | I only use files from your project, so nothing wrong gets in. | I move them where they belong. | Move them and go on.<br>Leave those out and go on. |
| `reference-missing-or-truncated` | Some pictures for this video are missing or broken, so I paused. Nothing new was charged. | A broken picture makes a broken video. | Please send those pictures again. | Tell me which pictures to send again.<br>Leave those out and go on. |
| `tool-unavailable` | A tool for your video is missing on this computer, so I paused. Nothing new was charged. | I check every tool before I spend, so a missing tool never costs you. | I get the tool set up. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `module-unavailable` | A piece of the video software is missing on this computer, so I paused. Nothing new was charged. | I check every piece before I spend, so a missing piece never costs you. | I get the missing piece set up. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `storage-not-writable` | Your project will not take new files right now, so I paused. Nothing new was charged. | A paid result has to be saved safely. | I fix it and tell you when it is ready. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `disk-limit` | Your computer is low on space, so I paused to protect your files. Nothing new was charged. | A paid result has to be saved safely. | Free up some space, then say go. | Show me what takes the most space.<br>Wait here until there is room. |
| `credential-missing` | I am missing a sign-in for {missing:this step}, so I paused. Nothing new was charged. | Paid services use your own sign-in, so the bill stays in your account. | Add the sign-in, then say go. | Tell me which sign-in to add and where.<br>Wait here until it is added. |
| `ACCEPTED_ARTIFACT` | You already said yes to this shot, so I did not redo it. | Work you liked is never remade. | Nothing needs fixing. | Keep this shot and go on.<br>Tell me what to change. I will redo it if you ask. |
| `INVALID_REQUEST` | I hit a small snag on my side with the steps for this part. I am fixing it. | You do not need to do anything. | I fix the steps and go on. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `PROFILE_UNAVAILABLE` | I hit a small snag on my side with my quality notes. I am fixing it. Nothing new was charged. | You do not need to do anything. | I put them back and go on. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `UNKNOWN_ARTIFACT` | The shot name in this request does not match a real shot, so I paused. | Only real shots from your list are made. | I match it to the right shot. | Match it and show me.<br>Send me the shot list. |
| `TARGET_IN_BAND` | This one is close enough, so I kept it. Nothing new was charged. | You pay for a redo only when it is worth it. | Nothing to do. I go on. | Keep it and go on.<br>Redo it anyway, and I say yes to the cost. |
| `CHOICE_REFUSED` | I hit a small snag on my side with the song step. I am fixing it. Nothing new was charged. | You do not need to do anything. | I fix it and go on. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `SONG_WORD_TIMINGS_MISSING` | I hit a small snag on my side timing the words of your song. I am fixing it. Nothing new was charged. | You do not need to do anything. Your song is safe. | I time the words again. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `SONG_WORD_TIMINGS_UNWRITABLE` | I hit a small snag on my side saving the timing of your song. I am fixing it. Nothing new was charged. | You do not need to do anything. Your song is safe. | I save it again at no new cost. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `CONFLICTING_RUN_ROOTS` | I hit a small snag on my side. I am fixing it. Nothing new was charged. | You do not need to do anything. | I pick the right place and go on. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `TRANSPORT_MISSING` | I hit a small snag on my side. I am fixing it. Nothing new was charged. | You do not need to do anything. | I start the step the usual way. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `HOOK_TEXT_MISSING` | Your song words do not repeat a main line yet. I stopped before making the song. Nothing new was charged. | A main line that repeats is what people remember. | I add the repeated main line and show you. | Add it and show me.<br>Use my words just as they are. |
| `SONG_FORK_UNREADABLE` | I could not read your last answer about the songs, so I stopped. Nothing new was charged. | I never guess about your choice, because a redo costs money. | Tell me again what you want. | I will tell you again.<br>Wait here until I decide. |
| `script-checks-failed` | Your story or words have a small problem, so I did not send the script yet. Nothing new was charged. | You only see words that are ready. | I fix the small problem and show you. | Fix it and show me.<br>Tell me what the problem is first.<br>Use my words just as they are. |
| `script-delivery-failed` | I could not send you the script. Nothing was lost. | I wait until you have the script before I go on. | I send it again. | Send it again.<br>Wait here until I decide. |
| `APPROVAL_STATE_UNKNOWN` | I lost track of your answer about the script. Nothing was spent. | I never guess about a yes. | Answer the one question again. | Approve the script.<br>Change the script (tell me what to change).<br>Wait here until I decide. |
| `PROVIDER_FRAME_STILL_MISSING` | I hit a small snag on my side finding a picture for a shot. I am fixing it. Nothing was made. | You do not need to do anything. | I find the right picture and try again. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `PROVIDER_FRAME_SHOT_MISMATCH` | I hit a small snag on my side matching a shot. I am fixing it. Nothing was made. | You do not need to do anything. | I match the right shot and try again. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `PROVIDER_FRAME_STAGE_MISMATCH` | I hit a small snag on my side sending a picture. I am fixing it. Nothing was made. | You do not need to do anything. | I send it the right way. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `PROVIDER_FRAME_UPLOAD_UNVERIFIED` | I hit a small snag on my side sending a picture. I am fixing it. Nothing was made. | You do not need to do anything. | I send the picture again. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `state-file-missing` | I hit a small snag on my side finding your video notes. I am fixing it. Nothing new was charged. | You do not need to do anything. | I find them and go on. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `music-run-id-ambiguous` | I hit a small snag on my side with your song job. I am fixing it. Nothing new was charged. | You do not need to do anything. | I sort it out and go on. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
| `LIP_TAKE_NOT_EYE_CHECKED` | I hit a small snag on my side. One talking clip still needs a look. Nothing new was charged. | You do not need to do anything. | I look at the clip and go on. | I fix it now. You do not need to do anything.<br>Tell me to wait, and I wait. |
