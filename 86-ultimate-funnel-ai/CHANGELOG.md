# Changelog - ultimate-funnel-ai

All notable changes to this skill are documented here.

## [v1.0.9] - December 24, 2026

### Fixed
- One misread code word no longer ends a page's look. Skill 71 1.3.51 starts the second reviewer of a round itself, on a new packet with a new word, so page.build and page.check ask for the look once. The look of a step page does the same. A second misread word ends it as before.
- A page the look sent back is no longer lost in the rewrite over something that is not the writer's to choose. The first button was still named the main one from the page before, so Skill 71's copy check asked for a button to a form, the writer obeyed, and the page's builder refused it. After every draft the desk sets again what the intake and the page's plan decide: the kind and the address of the buttons, the offer's and the business's name, the form of the page, its list of sections, and what the font map says of itself. Every check stays as it was.

## [v1.0.8] - December 24, 2026

### Fixed
- The page stands dimmed behind the open form. A doubled percent sign made that color invalid, and the browser left it out.
- The page's writer is no longer asked what follows the form or the checkout. The owner is never asked that, and the lines held promises nobody gave.

## [v1.0.7] - December 24, 2026

### Fixed
- A page the look keeps refusing always ends with an answer in the app. A job that reaches its time limit goes on in a new computer, and the two rewrites are now counted across all of them.
- A rewrite that was cut off goes on with what the look had named, instead of looking at the same words again.
- A look that is cut off three times ends the job and the owner is told so, instead of beginning again without end.

## [v1.0.6] - December 24, 2026

### Fixed
- The page's writer is told, before the writing, every line the finished page is graded on that its words decide, such as a different answer to a doubt under each button.
- The owner is asked for at least nine different pictures, and hears before the writing starts how many more the chosen layout needs. No picture stands on a page twice while another one is free.
- A refused look sends what it named back to the page's writer. The copy's checks, the layout and a new look follow, at most twice. When only the owner can help, the page stops and says what is needed.
- The reason for a refused look is given in whole sentences.
- No text of a page leaves one short word alone on its last line.
- Version B's writer is told that the new promise stands on the page once.
- The letter's large paragraphs and the line under a button are kept to the length a phone can show, before the page is laid out.
- A look whose reviewer stopped without a score is asked for once more, and the reviewer's own reason reaches the owner.
- The words set aside for version B come back once, never over the words of a newer page.

## [v1.0.5] - December 24, 2026

### Fixed
- A picture under the media library's new address is looked up in the account's own library.
- A picture that is too heavy for a page gets a light copy in the same library before the writing starts. If that cannot be done, the owner is told then.
- The owner is asked for at least five things the buyer gets, and the page leaves out what was not given.
- Version B goes onto its own page, and an install after a failed look uses the same draft page.
- A Command Center token never follows a redirect.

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
