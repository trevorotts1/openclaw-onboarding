# Ultimate Funnel AI - Real Examples

Each example shows what the owner says, how Skill 86 routes it, and what the owner
gets back. Examples use placeholder client and campaign names only.

## Example 1: "Match my ads to my pages and show me which ads brought people who booked"

- **Skill:** 86 `ultimate-funnel-ai`, home department Marketing and Growth, primary
  role `funnel-strategist`.
- **Existing campaign first:** Skill 86 looks for a matching run by client, offer,
  destination and request ID and resumes it when one exists. It creates one campaign
  record only when none matches.
- **Work it asks other skills to do:** Skill 48 writes the ads, Skill 71 builds each
  audience page, Skill 6 installs and publishes only on the owner's yes, Skill 44
  reads records and wires follow-up, and Skill 44 or Skill 50 hands on follow-up
  emails. Skill 86 owns the campaign record, the page plan, the split tests, the
  outcome counts and the report.
- **Expected answer:** the campaign starts with one record. The board shows one main
  card and at most five stage cards. The owner is told which skill owns each piece
  and is asked for a yes before anything is published or spent.

## Example 2: "Let me drive"

- **Campaign in hand:** the owner means the current campaign, so Skill 86 resolves it
  first.
- **Action:** one call to F09's mode command, `campaign.set_mode`, with
  `working_mode: "drive_it_myself"` on that campaign.
- **Command:** from the skill folder `86-ultimate-funnel-ai/`:

  ```bash
  python3 -m ufa.campaign.commands.run --client client-a --run run-a --action campaign.set_mode --inputs-file set-mode.json
  ```

  Inputs: `working_mode`.
  `set-mode.json` holds `{"working_mode": "drive_it_myself"}`. Exit `0` prints the Result as one
  JSON line; `3` refused; `4` failed.
- **Never:** this phrase never starts a new campaign and never creates a card for a
  second one.
- **Expected answer:** the campaign record now says `drive_it_myself`. The engine does
  the one step the owner asks for, stops, and says what can be done next.

## Example 3: "You do it" or "do it for me"

- **Action:** one call to F09's mode command, `campaign.set_mode`, with
  `working_mode: "do_it_for_me"` on the campaign in hand.
- **Command:** from the skill folder `86-ultimate-funnel-ai/`:

  ```bash
  python3 -m ufa.campaign.commands.run --client client-a --run run-a --action campaign.set_mode --inputs-file set-mode.json
  ```

  Inputs: `working_mode`.
  `set-mode.json` holds `{"working_mode": "do_it_for_me"}`.
- **Expected answer:** the run goes on step by step until an approval is needed. Its
  schedules, alerts and reports carry on.

## Example 4: "The app is not turned on for this client"

- **Fact:** F02's capability report says the app is not turned on for this client.
- **Exact sentence to say:** "The app is not turned on for you yet. I can do it here."
- **Expected answer:** Skill 86 says that sentence and carries on in chat one step at
  a time. It does not tell the owner the app is not installed and does not stop the
  campaign.

## Example 5: "Build me a landing page"

- **Route:** a focused single page goes to Skill 71 `blackceo-signature-page`.
- **Simple page-only rule:** a simple page-only request cannot start advertising.
  No ad is proposed, drafted or launched for this request, and no ads stage card is
  made.
- **Expected answer:** the owner is told Skill 71 owns the page. If the owner later
  asks for ads matched to that page's promise, Skill 86 may attach to the verified
  existing page without rebuilding the whole funnel.

## Example 6: "Get my Black Friday sale ready"

- **Route:** a seasonal sale launch stays with Skill 83 `black-friday-launcher`. The
  request stays with Skill 83.
- **Expected answer:** Skill 86 does not create a SOP-07 parent epic and does not
  start a campaign for it. The Skill 83 exception in SOP-07 Step 1 is preserved.

## Example 7: Fixed work-order text

When a "do it for me" stage belongs to an agent and the door is chat or schedule and
the mode is `do_it_for_me`, the engine posts one work order for that stage. Its text
is the fixed block in `INSTRUCTIONS.md` section 6, filled only from stored fields,
with no clock time and no requester address. Its key is the run plus the stage, so a
repeat returns the same card. When Command Center cannot be reached the job stays in
the store and the engine says "Say go and I will do the next step."

## Example 8: A message from the app

- **Header line:** `origin=studio:chat_demo_1 | campaign=run_demo_1 | mode=drive_it_myself | Use Skill 86 for this campaign.`
- **What Skill 86 does:** reads that first line before anything else, passes its origin
  `{"door": "app", "ref": "studio:chat_demo_1"}` unchanged on every command, and works on campaign `run_demo_1`
  in the stored mode.
- **First campaign:** when the header line says `campaign=no campaign yet`, Skill 86 starts the campaign with
  phase one's own commands first, passing the same origin on every command.
- **A section:** written only when the owner asks for one.
