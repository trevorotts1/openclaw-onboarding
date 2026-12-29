## [v1.0.25] - December 29, 2026

### Changed
- The F42 shared-file test pins `ghl_builder.py` to the bytes Skill 6 ships after #5117. Tests only: this skill's behaviour is unchanged.

## [v1.0.24] - December 28, 2026

### Changed
- The Skill 6 read-back now sends the location id, so Skill 6's verify can read the saved page back and refuse a shape the page editor cannot open.

## [v1.0.23] - December 28, 2026

### Changed
- The shared picture question (`ufa/adapters/skill71/writing.py` `picture_question`) now tells the owner before the yes that the look refuses a page whose pictures hold writing too small to read on a phone, and asks for pictures whose writing reads on a phone or pictures without writing. The rule itself is unchanged.

## [v1.0.22] - December 28, 2026

### Fixed
- `INSTRUCTIONS.md` (section 7) and `SKILL.md`: if an answer is refused, tell the owner plainly what was not saved and why, and never say it was saved; a pending yes is not a refusal, so show its exact words and ask for the yes. Version bump 1.0.21 -> 1.0.22: `skill-version.txt`, `SKILL.md` frontmatter, `INSTALL.md`, `QC.md`, `CORE_UPDATES.md`.

## [v1.0.21] - December 26, 2026

### Changed
- `tests/PAGEWRITER/test_writing.py` adds a plan-trial test that refuses the four "Opens checkout" lines under a button and passes the eight repaired lines; the line-under-a-button rule it holds was already in `shared-utils/signature_launch/design/conversion/conversion_plan.py`. Tests only: this skill's behaviour is unchanged.

## [v1.0.20] - December 26, 2026

### Fixed
- The OpenClaw host (`ufa/adapters/access/host.py`) sets `writes_pages` when its worker is ready (the box has `openclaw.json` and the `openclaw` program), so Skill 71's adapter writes the page in the run instead of falling to the old answered-intake path. Its children `swarm_runner.py` and `visual_repair.py` get Skill 71's OpenClaw worker and reviewer commands (`SKILL71_RUNTIME`, `SKILL71_WORKER_CMD`, `SKILL71_REVIEWER_CMD`).

## [v1.0.19] - December 25, 2026

### Fixed
- The vision review helper (`ufa/adapters/media/media_review.py`) and Skill 6's child helper (`ufa/adapters/skill06/bridge.py`) find `shared-utils/safe_http.py` only in their own parent folders, so the engine names no home folder or settings file outside the host (F60 a7).

## [v1.0.18] - December 25, 2026

### Changed
- `tests/PAGEWRITER/test_writing.py` gives the owner's `form_reassurance` answer in the test of a sign-up page whose look needs ten pictures, as PR 4921 made that answer required for a sign-up page; the test's picture questions, counts and limits are unchanged. Tests only: this skill's behaviour is unchanged.
- `tests/F24/test_write_gate.py`, `tests/F26/test_skill44_real_gate.py` and `tests/F32/test_write_gate.py` patch the Skill 44 safety gate's opener (`safety_gate._open_keyed`, and `approval_record._open_keyed` in F26, as Skill 44's own tests already do) in their real-gate stand-ins; the gate reads the approval record through that opener since PR 4919. Tests only: this skill's behaviour is unchanged.
- Version 1.0.17 is on main (PR 4936); 1.0.18 is this branch's number.

## [v1.0.17] - December 25, 2026

### Fixed
- The short texts rule the desk gives the writer and the reviewer is read from Skill 71's `references/short-texts-rule.md`, one file shared with Skill 71's own copy review, so the rule text has one copy. No mark, threshold or check changes.


## [v1.0.13] - December 25, 2026

### Fixed
- The review of a page's words marks every first-person claim, habit, feeling and promise against the owner's own words (`owner_words`, a criterion scored every time). The founder criterion asks only for what the owner told, and the desk refuses a founder letter that claims a length of time, a clock time, a weekday or month, or "every ..." the owner never told, and any first-person claim when no founder story was given.
- The review compares the page's promises with the owner's offer and with one another (`promises_agree`) and places every time or duration promise with the thing it promises (`time_promises`). A line that contradicts another, makes what the owner gives everyone conditional, promises more than the offer, or a line under a button about another thing makes the review fail.
- A sign-up page asks its owner what the form tells people about their email and phone and how what they asked for arrives (`form_reassurance`, required for an opt-in page). The sign-up popup's heading and one line live in the copy manifest's `parts.popup` and in the public copy; the desk refuses a sign-up page without them, and the copy manifest check requires the words in the public copy. The look's remark on the form (`form_short_safe`) now goes to the popup's heading and line, never to the lines under the buttons.
- A headline or a step line that is two scraps joined by a semicolon, a colon or a dash goes back to the writer, as a line under a button already does; body text is never checked.

# Changelog - ultimate-funnel-ai

All notable changes to this skill are documented here.

## [v1.0.14] - December 25, 2026

### Fixed
- The owner's new words with unusual spaces (two spaces, a non-breaking space, a tab) are taken as the card shows them: the words sent are folded the same way as the card's words, and the folded words go on to the page. Before, one needless refusal named single-spaced words, and an agent keeping the owner's own spacing was refused again.
- A split test reads the domain of the page's own funnel through Skill 6 (`Skill6Bridge.funnel`) before any write, and refuses with the set-up step when that funnel has none; the account-wide answer stays for the plan, and the set-up words now say a new funnel starts without a domain. A funnel read that cannot tell is never a yes.
- Read-back markers of a changed block prefer words the earlier page did not have, so a changed revision (same headline, new price) is read back by its new words; a colour- or link-only change keeps today's choice, and an unreadable earlier code keeps it too.
- A long reviewer note on the page card ends at its last whole sentence, "..." only when it has none (the 300 limit stays); a stopped reviewer is told with its last words and the missing look, never "stopped twice" or a score it never gave; a refused look names its safe recorded reasons and mentions a retry only when one is recorded.
- A sign-up page in look A whose art direction needs ten pictures asks for ten in the chat before the owner's yes, instead of accepting nine and stopping later; no limit moves.
- "none" clears an optional answer out of the offer (single or batch, one versioned save), and the owner's approval names the exact clear; "none" for a needed answer is refused and stays required; form-field wording is checked the same way for the owner's own command; a cleared form preference leaves the account's own form and reads its fields with the email rule.
- Tests: `tests/F42` fake Skill 6 answers its funnel's domain; `tests/F60` seed_split sets it true for its connected account.
- Versions 1.0.11 and 1.0.12 are on main (XMAS-APPROVAL-CALLERS) and 1.0.13 belongs to XMAS-PAGE-WORDS; 1.0.14 is this branch's number.

## [v1.0.10] - December 25, 2026

### Fixed
- The owner's new words with a double quote inside are taken whole: a card such as 'Get "fit" now.' is compared with the words the build sends up to the last closing quote, and words with straight or curly inner quotes pass whole. Where a quote leaves open where the owner's words end, the card is refused with a plain sentence and its build too, and no cut-off piece is named as the words to send. Before, the check stopped at the first inner quote, refused the full words and named "Get", and a build with "Get" went on.
- A finished split test's decision reaches the learning ledger on the app's next computer. The ledger file in a client's own folder can be empty there, so `Learning` also adds each stored decision of a finished test (`ledger_written` true) from the shared store before it picks the next idea; an idea that was tried is not offered again. A client's own ledger file stays as it is.
- Version 1.0.9 belongs to the open branch PAGE-REPAIRS-4; 1.0.10 is this branch's number.

## [v1.0.9] - December 25, 2026

### Changed
- The F53 kinds contract test now expects the two reads after an approved chat answer, in order: the request, then the yes. Tests only: this skill's behaviour is unchanged.

### Fixed
- The GoHighLevel media upload (WebP/JPEG) and the optional vision reviewer call now use shared-utils/safe_http.py `open_keyed`, so their bearer header stays on the first address when a service redirects.
- A form's field that Convert & Flow marks in no way we knew, such as a file a visitor has to send, is counted by its own name. Before, a form that also asks for a file read as "first name and email", and the page promised less than the form asks for.
- A page whose reader wrote a report that could not be used, also when it was asked once more, is refused in a plain sentence that says so and what to do. Before, the owner read "the look is refused at round 1 of 3".
- A page whose file is not there is called not built, and the next step is to build it again. Before, the owner read the file's folder path. The other refusals of Skill 71 show no folder path either; what the script said stands whole in `details.full_text`.
- A Stop that worked is told as one. Work that was sent and has not answered stands under "Stopped", as told to stop and not started again, and only a step that really goes on stands under "Could not stop". The card says each kind of work once and in words. Before, an owner whose page build had stopped read three times "Could not stop work; already sent and the answer is not known", with the command's number. The numbers stay in the result's details.
- An owner reads the name of the sign-up form and never its number: 'Your sign-up form "Join the class" has no fields yet'. The name is read from the form's own public page; where that shows none, the message says "your sign-up form". Before, it said the form's number, which the owner had never seen.
- The reason of a page that was not made begins with the reason itself. "The page's preparation refused:" and the names of our other steps stand in `details.full_text` only. A page whose words were not finished says that, or the writer's own reason; before, it showed the runner's note to the next writer.
## [v1.0.11] - December 25, 2026

### Fixed
- Skill 44's real gate refuses follow-up answers typed inside the approval text; the test now requires that refusal. The owner approval helper's chat test expects both read-backs, the request and the yes itself. Tests only: this skill's approval rules and behavior are unchanged.

## [v1.0.8] - December 25, 2026

### Changed
- The kinds contract test knows the new shared approval kind `copy` (Skill 6, the owner's yes to a page's words). Tests only: this skill's own seven approval kinds and its behaviour are unchanged.

## [v1.0.7] - December 25, 2026

### Fixed
- An owner who chose what the sign-up form asks for can build that page with a form of the account again. The form's public page was asked for under the name of Python itself, which Convert & Flow refuses (403, error code 1010), so the owner read "could not be read (HTTPError)" whatever the form asked. The request now carries our own name, as every other read of a public page does.
- A form with no field at all is called that: "has no fields yet, so nobody can fill it in", with the fields to add. Before, it read like a form that asks for something else.
- When Convert & Flow does not show the form, the owner reads what it answered and what to do next. A form that is not there (400 or 404) is told apart from one that could not be shown.
- The three files of a page's words are compared before the review reads them. A sentence that the manifest has and the manuscript or the public copy has not, or a seventh step where the page shows six, goes back to the writer within its own tries. A manifest that cannot be read or has another shape goes back to the writer too. Before, the review found it, and spent on it the one return that is meant for the words. No review, mark or number of tries changed.
- An owner whose page the review of its words refused reads that no page was made, the reviewer's own sentences, and that asking again starts from them. A sentence that quotes the page is never cut inside the quotation. Before, the reason was our own log line, cut off in the middle. The full text stays in the record (`details.full_text`).
- The owner's promise has a question of its own (`promise`) and stands on the page in the owner's words: the desk sends a page without it back to its writer. A card for `page.build` that says the page holds the promise is refused while no promise is saved. Before, both cards said so, and neither page had it.
- The review of the words scores every check of the copy guide by its name each time: the nine of the guide's table, the sections' own writing tests and `finished_words`. Before, the reviewer chose, and what ended one try was not asked in the next. The marks did not change.
- The form comes first: a sign-up page with a form of the account always reads that form before a word is written, and its words name what that form asks for, its own fields too. A form with no field, or one that asks for no email address, stops the page in plain words. Before, a form was read only when the owner had said what it should ask for, so words were written, and paid for, for a form with nothing in it.
- A picture that holds words never stands behind the page's own. The picture's order says it: quoted words, the offer's name, or a thing that is there to be read, like a cover, a sign or a logo. The writer hears which pictures those are, and the desk sends a page that shows one there back with the others named. When too few others are left, none is refused.
- The steps of "what happens next" stand in the order in which they happen, and each says what the visitor does; a line under a button never has our checkout page or the next page as its whole message; the letter is signed with the founder's own name (`founder_name`, a new question that holds nothing back), or with the business's when none was given. The writer is told all three, and the review scores each by name every time: `steps_in_order`, `line_under_button`, `letter_signature`. The desk itself refuses such a line, and a letter without the name the owner gave. The marks did not change.

## [v1.0.6] - December 24, 2026

### Fixed
- A page whose install broke off is counted too: the domain clicks of another page in its funnel are held back, and name it, until it is deleted. Before, that yes would have made it public.
- An owner without a public address is told the second half too: a connected domain must also be chosen in the funnel's own Settings. A new funnel has none, so a published page showed nowhere and a split test never started, however often the domain was connected.
- The look of a page with a pop-up form is accepted with each open form shown to the reviewer as its first screen; the picture it was cut from is still the one the desk made.
- Nothing we install is public before the owner's yes. Convert & Flow shows a page to everyone as soon as its funnel has a domain, although nobody pressed Publish, so "installed as a draft" was untrue there. `page.install` and `page.put_back` read the funnel's own domain first and refuse before any write; they go on in a new funnel, or with a yes that says exactly that. A version B goes in on the yes to its own test, a restore on the yes to the restore. When the domain cannot be read, nothing is written.
- The same holds from the moment a publish yes is given in a funnel, because the owner then holds the click that chooses its domain: a second page, or a change of the first, is refused before any write until the owner says yes to exactly that. The domain is always read for the funnel the page is in: another funnel's id beside a page, a page that Convert & Flow does not list in its funnel, or a funnel name that is not the one of the id is refused.
- Choosing the domain is part of the publish step the owner says yes to, and it comes only when every page of ours in that funnel has a publish yes, because it opens them all. The clicks say so.
- The words "as a draft" and "goes back to a draft" are gone where they promised privacy. The owner reads whether the page has a public address, and that whoever has the preview link can open it.
- A winner that has no yes yet says which yes it needs: `split.finish` on that test. Asked for under its own name, `finish.promote`, the yes never counted.
- Notes on the building of a page are no longer printed on it. "No form; opens the checkout page." stood under two buttons because the writer was told "this page has no form" for that very line. The writer now hears what the visitor does next, and that what the owner says about the page itself is an order and never copy; the page's plan refuses a line under a button that says how the page is built or works.
- Broken short sentences ("Missed it; recording yours.") are refused under a button, and the writer is told the rule before it writes: finished English about one thing, no word left out to save room. The reviewer reads every short text in a list of its own (writing/small-texts.md) and scores them in one criterion, finished_words.
- A section that shows a list, like who the page is for, always has a headline above it.
- An owner who ends a split test reads before the press that the other version's page leaves the step, where it goes, and which button does it: "Declare this as Winner". The words said only "keep version B".
- A page on a domain with a bot check can be recorded as live, put back and kept as a winner. Such a domain shows "Performing security verification" to every program, so the engine never saw the page and gave the owner the same clicks again without end. The check is told apart from a missing or wrong page and is never gone round: the owner opens the address and confirms one sentence, the account must hold the page in a funnel with a domain, and the record says "seen by the owner", not "read by us". A missing page, another page or no answer stays refused as before.
- The watch over live pages no longer takes a bot check for a broken page. It sent a false alert and stopped every decision about a winner.
- One page asked for is one page built. After a yes to one sales page the agent sent `pages.plan`, which builds a page for every group in two versions and a main page. Both commands now say what they build, the card for `pages.plan` must say in fixed words how many pages it builds, and a yes to one page, or to another number of pages, is refused there.
- Version B of a page is built from that page's own words. All pages of a campaign share one set of words files, and only a version B kept its own beside its revision, so once a second page was begun, version B of the first failed or took the other page's words. Every built version A keeps its own set now. A page built before this has none: build it again before its version B when another page was written since.
- Words the copy review refused can be written again. Asked for once more, the page was given new words, but the old review stood as done, so the page ended in a minute with the old marks and the writer never heard what was wrong. Now the new words are reviewed anew and the writer reads the review's points. The review and its marks stay as they were.
- A page for sign-ups without its form is refused in the chat, with the same sentence, and no longer only in a cloud computer. So is one with fewer pictures than any layout of the owner's look shows (9, or 12 for looks B and C), and it says how many are missing. The page then gets a layout with room for the pictures that were sent, so 12 pictures no longer end in a cloud computer because the layout has 14 places.
- The groups of people an offer is for are asked with the first questions, as an optional one. They used to be asked only when the pages were planned, which cost one more question, one more card and several commands.
- One misread code word no longer ends a page's look. Skill 71 starts the second reviewer of a round itself, on a new packet with a new word, so page.build and page.check ask for the look once. The look of a step page does the same. A second misread word ends it as before.
- A page the look sent back is no longer lost in the rewrite over something that is not the writer's to choose. The first button was still named the main one from the page before, so Skill 71's copy check asked for a button to a form, the writer obeyed, and the page's builder refused it. After every draft the desk sets again what the intake and the page's plan decide: the kind and the address of the buttons, the offer's and the business's name, the form of the page, its list of sections, and what the font map says of itself. Every check stays as it was.
- The page stands dimmed behind the open form. A doubled percent sign made that color invalid, and the browser left it out.
- The page's writer is no longer asked what follows the form or the checkout. The owner is never asked that, and the lines held promises nobody gave.
- A page the look keeps refusing always ends with an answer in the app. A job that reaches its time limit goes on in a new computer, and the two rewrites are now counted across all of them.
- A rewrite that was cut off goes on with what the look had named, instead of looking at the same words again.
- A look that is cut off three times ends the job and the owner is told so, instead of beginning again without end.
- A page that exists is opened in Convert & Flow's editor at the editor's own address. At the address with `/v2` the editor never opened, so no change of an installed page went through, and the owner was sent there to press Publish.
- An owner who answers "none yet" to the question about proof has given no proof. The finished page was refused because those words were not on it.
- Version B is built as the idea the owner said yes to. The agent now reads in plain words what each code B0 to B8 changes, the card must say it in the same words ("Version B changes only ..."), and a build of another idea than the card named is refused before anything starts.
- The owner's own new words reach version B. The card shows them in quotes, `page.build_version_b` carries them in its new optional input `words`, and they stand on the page exactly so; the reviewer still scores them.
- After the owner's yes to a page the agent no longer looks for a "promise id". It reads that no promise record exists, that the page key is the name to send, and that the build is sent again at once.
- Pictures sent in two answers are all kept. A second answer with fewer than nine pictures used to take the place of the first without a word. Now it is added, nine or more take the earlier ones' place, and the owner reads which of the two before saying yes.
- "None." with a full stop, and "none yet", say that an offer has no terms. They used to be kept as a term, and the page was then asked to show that word.
- `move --look` says how many campaigns, pages and quizzes this box holds and whether they are already in the app. It changes nothing. Command Center uses it so the owner moves the campaigns with a press in Settings and types no command.
- The pop-up form of an opt-in page now delivers. The visitor's entries go into the owner's own Convert and Flow form, which opens inside the pop-up already filled in; the visitor presses its button once more, and that form makes the contact and shows the owner's thank-you. Before, the entries went nowhere while the page said they were received.
- A page is no longer installed or published while its pop-up form reaches nobody. Convert and Flow must show the page's form, and in this account. A page built before this version must be built again first.
- On the client's own box, that check and every read-back of a live page now name their sender. Convert and Flow answers a request under the name of Python itself with a refusal, so no opt-in page could have been installed there.
- The page's writer is told, before the writing, every line the finished page is graded on that its words decide, such as a different answer to a doubt under each button.
- The owner is asked for at least nine different pictures, and hears before the writing starts how many more the chosen layout needs. No picture stands on a page twice while another one is free.
- A refused look sends what it named back to the page's writer. The copy's checks, the layout and a new look follow, at most twice. When only the owner can help, the page stops and says what is needed.
- The reason for a refused look is given in whole sentences.
- No text of a page leaves one short word alone on its last line.
- Version B's writer is told that the new promise stands on the page once.
- The letter's large paragraphs and the line under a button are kept to the length a phone can show, before the page is laid out.
- A look whose reviewer stopped without a score is asked for once more, and the reviewer's own reason reaches the owner.
- The words set aside for version B come back once, never over the words of a newer page.
- A picture under the media library's new address is looked up in the account's own library.
- A picture that is too heavy for a page gets a light copy in the same library before the writing starts. If that cannot be done, the owner is told then.
- The owner is asked for at least five things the buyer gets, and the page leaves out what was not given.
- Version B goes onto its own page, and an install after a failed look uses the same draft page.
- A Command Center token never follows a redirect.
- The sign-up form asks for what the owner said, and nothing else. It always asked for first name, last name, email and phone, whatever the owner had said yes to. The answer `form_fields` now holds the owner's choice, the card before the yes names the fields and the sentence of consent, and the page's form, the page's own words and the form made in Convert & Flow follow it. A form the owner names that asks for something else is said before any word is written. With no answer it asks for all four, as before. A lead without a phone number is stored like any other: every later step finds it by its contact id.
- A page is no longer refused for lines a hair too short on a phone. The browser's own margin took 16 pixels of every line, which the desk had not counted, and an icon beside its words took 64 more. The page has no margin now, and on a phone the icon stands above its words. On a wide screen the parts of the offer, the steps, the light story and the letter beside a portrait are set to fit too. The limits of 30 to 45 and 45 to 75 letters stay.
- A picture whose middle is as light as the page is kept out of the round places before the page is built, and the writer is told which others fit there. The page check, which refuses such a picture, stays as it is.

## [v1.0.4] - December 24, 2026

### Added
- The engine pack the Funnel Studio app runs in the cloud, with the page editor, design import, history, map and quiz view.
- In the app a landing page is written after the owner's yes: Skill 71's own copy and font stages, version B's words, and one question list before any yes.
- `offer.answer` takes several answers with one yes.

### Fixed
- Every edit of a page also reaches the code Skill 6 installs.
- The owner's yes to publish carries the page Skill 6 installed.
- After the yes to publish, the owner is told that the page waits as a draft in Convert & Flow until they press Publish there.
- A quiz installs with search details Skill 6 takes, also with one question or a long title.
- A page or quiz with search keywords Skill 6 would refuse no longer leaves an empty page in the account.

## [v1.0.3] - December 24, 2026

### Fixed
- The page builder and the page reviewer start while the box's OpenClaw Gateway is running. An OpenClaw older than
  2026.8.1 keeps its own way, and one that can start neither says it must be updated.

## [v1.0.1] - December 23, 2026

### Fixed
- A page plan with an ad match brief, and a split test whose version B changes words, pass Skill 71's real checks.
- Every look names the session that built the page, so version B, page plans and quizzes no longer stop at the look.
- The owner can choose the ads, order a picture from the stored prompt, and see that picture on the ad.
- A page picture for another location than the box's own is refused before anything is sent.
- Calls to Command Center carry the box's own public address, so its yeses, cards and events are let in.
- Follow-up emails can be written, and an early "done" no longer locks a finished test.

## [v1.0.0] - December 23, 2026

### Added
- Initial release of Skill 86, Ultimate Funnel AI: one client's advertising-to-sale
  campaign as one campaign record.
- Skill documents: SKILL.md, INSTALL.md, INSTRUCTIONS.md, EXAMPLES.md,
  CORE_UPDATES.md, QC.md, PREREQS.json, skill-version.txt and the
  ultimate-funnel-ai.skill package.
- The frozen engine contracts under `ufa/core/contracts/` (from F01), including the
  which-skill data file printed row for row in INSTRUCTIONS.md.
- Registration in `23-ai-workforce-blueprint/skill-department-map.json` under
  Marketing and Growth with nine roles and four intent triggers.
- One routing row and one Step 2 line in SOP-00, the ad-to-result exception in
  SOP-07, the re-stamped Skill 83 SOP-07 read receipt, and one entry in the
  read-first guard manifest.
- The Skill 86 fast-guard pair in the `node-skills` suite: runs every test folder
  under `86-ultimate-funnel-ai/tests/`, the shared owner approval tests, the
  read-first guard tests and the F07 checks.
