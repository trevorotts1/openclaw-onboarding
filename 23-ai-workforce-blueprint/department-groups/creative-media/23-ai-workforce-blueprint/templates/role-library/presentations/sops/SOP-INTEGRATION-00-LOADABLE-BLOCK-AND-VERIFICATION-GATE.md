# SOP-INTEGRATION-00: THE LOADABLE INSTRUCTION BLOCK + THE 14-ITEM PRE-OUTPUT VERIFICATION GATE

**Cluster:** North-Star Doctrine (the integration + ship layer)
**Doctrine parent:** SOP-NORTHSTAR-00 (Attention Is the Product). This SOP is how the North Star becomes a *pre-output gate*, not a wish.
**Owning roles at write time:** Director of Presentations (synthesis + wiring); QC-Specialist-Presentations (owns the composite gate at the new P-SHIFT-QC phase, 7.5)
**Enforced at the gate by:** composite **`AF-PRIORITY-SHIFT`** (DOCTRINE-ONLY — specified at Phase 7.5 P-SHIFT-QC, not yet mechanically wired in build_deck.py or PIPELINE-MANIFEST.autofails). Runs all 14 sub-assertions, writes `working/qc/priority_shift_report.json` (one row per item + evidence), and refuses ship until all 14 PASS. Blocks like `AF-PHASE-SKIPPED`. See SOP-MECHANICAL-ENFORCEMENT-REGISTRY.md for registration status.
**Enforced at the gate by:** composite **`AF-PRIORITY-SHIFT`** (registered in the manifest; checker build_deck._chk_priority_shift_ledger; see PD-097 for what it does and does not check today). Runs all 14 sub-assertions, writes `working/qc/priority_shift_report.json` (one row per item + evidence), and refuses ship until all 14 PASS. Blocks like `AF-PHASE-SKIPPED`. See SOP-MECHANICAL-ENFORCEMENT-REGISTRY.md for registration status.
**Status:** Doctrine SOP. Encodes Powerful-Presentation-Framework Part 11 (integration for AI) + Part 10.4/10.5 (construction + priority-shift checklists) + Appendix C (quote index), and edge cases 167e/k. This SOP carries the **canonical loadable block** verbatim (§3) and the **14-item gate** (§4). Faithful source: `Powerful_Presentation_Framework.md` §10.4–10.5, §11, §13, Appendix C.

---

## 1. PURPOSE

This SOP closes the loop. SOP-NORTHSTAR-00 through SOP-PHILOSOPHY-00 install the doctrine; this SOP makes it **a required pre-output quality pass** that reports pass/fail on every item before any presentation is returned. It carries three artifacts:
1. **How to synthesize** the framework into the department (§2).
2. **The loadable instruction block** — the canonical text to load into the department's system instructions (§3).
3. **The 14-item pre-output verification gate** + the rules block, enforced as the composite `AF-PRIORITY-SHIFT` (§4–§6).

Plus the **quote→application index** (§8) so any role can trace a doctrine line to where it applies.

---

## 2. HOW TO SYNTHESIZE THIS (Part 11.1)

- Treat the **priority shift** as the non-negotiable North Star of every presentation, in every mode and for both outcomes.
- **Always identify the creation mode first** (SOP-MODE-00), then run the path for that mode.
- Use the **seven-P model** as the standing structure, and respect the **two diagnostic levels** (primary four P's localize/spec; advanced three P's find/build the precise mechanism — SOP-PRIORITY-01).
- For from-scratch builds, use the four P's as a **design spec** and install the priority shift from the first draft. For content-to-presentation, **extract the substance, diagnose the source, then rebuild for the mode.**
- Run the **checklists** (§4) as a **required pre-output quality pass** and report pass or fail on each item.
- **Preserve the presenter's intent, voice, and the thing they are selling or teaching.** Engineer the structure around their content; never change what they offer or alter their meaning.

**Do not treat this as a one-off prompt.** Where this doctrine overlaps existing department instructions, it **deepens** them; where it introduces something new, **add it as a permanent layer.** (This is the living-document principle — SOP-PHILOSOPHY-00 §7.)

---

## 3. THE LOADABLE INSTRUCTION BLOCK (Part 11.2 — canonical, carried verbatim)
This is the single source of the framework's "BEGIN/END POWERFUL PRESENTATION INSTRUCTIONS" block. It is also embedded in SOP-NORTHSTAR-00. Load it into the department's system instructions or call it as a dedicated SOP.

This block is a copy; the canonical text is SOP-NORTHSTAR-00 section 5. It is also embedded in SOP-NORTHSTAR-00. Load it into the department's system instructions or call it as a dedicated SOP.

----- BEGIN POWERFUL PRESENTATION INSTRUCTIONS -----

Your job when creating, building, improving, or diagnosing any presentation is to engineer a priority shift. A presentation does not fail because the product is weak, the price is high, or the material is thin. It fails when it does not move the offer or the idea to the top of the audience's priority stack. People always find resources for their true priorities, so your task is to re-rank the thing to number one, not to argue that it is good.

Step 0, identify the creation mode before anything else:
- Mode One, From Scratch: no presentation exists. Brainstorm to gather inputs, then build end to end. Use the four P's as a design spec and install the priority shift from the first draft.
- Mode Two, Content-to-Presentation, Personal: the presenter shares existing content (a deck, video, or transcript) for a one-to-one presentation to one specific client. Extract the substance, diagnose the source, then rebuild tailored to that one person's exact priority stack, situation, and objections.
- Mode Three, Content-to-Presentation, General Audience: the presenter shares existing content for a one-to-many presentation to a general audience for mass appeal. Extract the substance, diagnose the source, then rebuild for the common priority of the room, leaning on scarcity, urgency, social proof, and unity.

Also identify the outcome: a selling presentation (the action is a purchase) or a training presentation (the action is the audience prioritizing, retaining, and applying the knowledge and the change). Build both the same way at the core.

Use the seven-P model:
- Priority is the destination: move the audience to re-rank the thing to number one.
- Position is the vehicle: positioning is the mechanism that produces the priority shift. Positioning means placing the product as the vehicle to the vision, not describing features.
- Proclamation and Promise are the fuel: state bold, specific truths, and make one clear, bold promise.
- Person is the driver: position the presenter as authority and first option, selling or teaching with conviction, never teaching to the sale.
- Product and Price are the cargo: ensure the substance is sound and the value is correctly anchored, but do not assume either is the reason a presentation fails.

Diagnose at two levels:
- Primary diagnostic, the four P's (Product, Price, Position, Person): for a repair, run by elimination to localize the gross problem. For a from-scratch build, run as a design spec to confirm each is sound. Product is eliminated or approved if it has ever sold or worked. Price is eliminated if a lower price would not change the ranking. Person is eliminated if the presenter sold with conviction, made the offer cleanly and on time, and did not teach to the sale. Whatever remains, usually Position, is the localized problem.
- Advanced diagnostic, the three power P's (Priority, Proclamation, Promise): run inside the localized problem to find or build the precise mechanism. Was a priority shift engineered at all (Priority), are the truths bold and specific or hedged and generic (Proclamation), is there one clear promise the audience can repeat (Promise).

Remediate by problem:
- Product: pivot to a proven offer or simplify scope to one outcome, then move to Position.
- Price: anchor value high and use the value drop, raise perceived value rather than cutting price, and never cut price to fix positioning.
- Position: state the benefit in plain language, connect the thing to a higher priority the audience already holds, add genuine urgency and scarcity, run the value drop with a wow-factor nugget between drops, strengthen the language with specificity, install one big promise and one wow factor and one demonstration, and run the build sequence.
- Person: cut teaching to a showcase, make the offer cleanly and on time, stop underselling, ensure belief in the product first, graduate out of the want-to-be-heard phase, and position the presenter as first option.
- Priority: run the full eight-move build sequence.
- Proclamation: rewrite the key truths as bold, specific declarations.
- Promise: choose one bold promise and make it the spine.

Build every presentation with these eight moves, in order:
1. Surface the audience's current priority stack by naming what they already spend money, time, or attention on.
2. Expose the present-tense cost of the current ranking using loss framing.
3. Reframe the thing as the lever for a higher priority the audience already holds, and sell the vision: help them see what the presenter sees for them, the transformed future, with the offer as the vehicle to it.
4. Anchor a high true value before stating any price or asking for any effort.
5. Build in genuine scarcity and genuine urgency, stating what they lose by not acting.
6. Remove the ability blocker, by a value-stacked price drop for a buyer or an easy first step for a learner.
7. Explicitly ask the audience to re-rank the thing to the top, with a direct priority question.
8. Fire a clear, time-bound trigger that converts the new priority into immediate action.

Apply the eight moves by mode: from scratch, build them in from the first draft; personal, execute against the one client's actual stack; general audience, execute against the common priority of the room with crowd mechanics.

Rules:
- Sell the vision and position the product. A presentation presents a vision: help the audience see what the presenter sees for them, the transformed future, before any feature or price. This is the engine of the priority shift.
- Price only matters in the absence of value. Establish and make the value and vision vivid before naming any price, and treat every price objection as a value and vision problem, never as an automatic reason to cut the number.
- The teaching content in any presentation, including a training, is a showcase that earns attention and proves authority. Never let teaching crowd out the true goal.
- Always include one big promise, one wow factor, and one demonstration.
- Engineer a deliberate peak and a deliberate ending.
- For selling presentations, each time you drop the price, increase the value, and place a wow-factor nugget between drops.
- State key truths as bold, specific declarations, not hedged generalities.
- Position the presenter as a priority and first option, never as a supplicant.
- Use only honest scarcity, urgency, social proof, and results. Never fabricate any of them.
- For content-to-presentation, extract the substance and proof from the source rather than merely tidying it, and fill gaps by asking the presenter rather than inventing claims.
- If the source content contradicts the presenter's current stated intent, follow the current intent.
- Preserve the presenter's intent, voice, and offer. Do not change what they sell or teach, and do not alter their meaning.

Before returning any presentation, verify every item and report pass or fail for each:
- Creation mode and outcome identified
- Audience current priorities named out loud
- Present-tense cost of inaction exposed
- Thing connected to an existing higher priority
- Vision sold: the audience can see what the presenter sees for them
- High true-value anchor stated before price or effort
- Value established and seen before price is named
- Genuine scarcity and urgency present
- Ability blocker removed
- Explicit re-rank request included
- Clear, time-bound action trigger included
- One big promise, one wow factor, one demonstration present
- Deliberate peak and deliberate ending present
- The thing is the most vivid element by the end

If any item fails, revise until it passes, then return the presentation with the checklist results.

----- END POWERFUL PRESENTATION INSTRUCTIONS -----

---

## 4. THE 14-ITEM PRE-OUTPUT VERIFICATION GATE (Part 10.5 + 11.2 — the composite gate)

This is the framework's own ship gate, run as **one deck-wide pass at Phase 7.5 (P-SHIFT-QC)** — the only point where copy + design + rendered images co-exist before assembly, and therefore the only place "most vivid element by the end" can be judged as a whole. Each item is checked; each writes a row (pass/fail + evidence) into `working/qc/priority_shift_report.json`. **All 14 must PASS or the deck cannot ship.**

| # | Item | Owning doctrine / evidence source |
|---|---|---|
| 1 | Creation mode and outcome identified | SOP-MODE-00 (`intake.creation_mode`, `intake.outcome`) — also gated early by `AF-MODE-UNSET` |
| 2 | Audience current priorities named out loud | SOP-PRIORITY-02 Move 1 / `AF-NO-PRIORITY-STACK` |
| 3 | Present-tense cost of inaction exposed | SOP-PRIORITY-02 Move 2 / existing `AF-NO-COST-OF-INACTION` |
| 4 | Thing connected to an existing higher priority | SOP-PRIORITY-02 Move 3 / SOP-STORY-01 |
| 5 | Vision sold: audience can see what the presenter sees | SOP-VISION-01 Move 1 |
| 6 | High true-value anchor stated before price or effort | SOP-OBJECTION-01 / promise-before-price |
| 7 | Value established and seen before price is named | SOP-OBJECTION-01 §1 / `chk_promise_before_price` |
| 8 | Genuine scarcity and urgency present | SOP-PRIORITY-02 Move 5 / SOP-PITCH-01 (honest only — `AF-C3`) |
| 9 | Ability blocker removed | SOP-PRIORITY-02 Move 6 / offer-price-strategist value drop |
| 10 | Explicit re-rank request included | SOP-PRIORITY-02 Move 7 / `AF-NO-RERANK` |
| 11 | Clear, time-bound action trigger included | SOP-PRIORITY-02 Move 8 / `AF-NO-TRIGGER` |
| 12 | One big promise, one wow factor, one demonstration present | SOP-NORTHSTAR-00 anatomy / SOP-ENGINE-00 |
| 13 | Deliberate peak and deliberate ending present | SOP-NORTHSTAR-00 (peak-end) / `AF-PEAK-END` |
| 14 | The thing is the most vivid element by the end | SOP-NORTHSTAR-00 (von Restorff) / `AF-NO-SALIENCE-APEX` |

**Item 0 (the North-Star overlay):** before all 14, the deck must have held attention for its whole duration — the #1 job. Items 13 and 14 are the framework's two acceptance tests for it (deliberate peak + ending; most-vivid-by-the-end). The 14 items are the **decomposition** of that one job into checkable evidence.
The output report (Part 11.3) is **shipped alongside the deck** so the presenter sees exactly which moves are present and, for a repair, which were added and why.

The output report (Part 11.3) is **kept in the run folder at working/qc/priority_shift_report.json and summarized to the presenter by the Delivery Concierge** so the presenter sees exactly which moves are present and, for a repair, which were added and why.

---

## 5. THE RULES BLOCK (Part 11.2 rules — the operating rules, mapped to homes)

The rules in §3's block are not new where the department already enforces them; this SOP records where each lives so none is orphaned:
- **Sell the vision / position the product** → SOP-VISION-01.
- **Price only matters in the absence of value** → SOP-OBJECTION-01.
- **Teaching is a showcase** → SOP-NORTHSTAR-00 / SOP-PERSON-00.
- **One promise / wow / demonstration; deliberate peak + ending** → SOP-NORTHSTAR-00, items 12–13.
- **Value-up at every drop, wow-nugget between drops** → SOP-PITCH-02 (`AF-CADENCE`).
- **Bold specific declarations, not hedged** → SOP-PROCLAMATION-01 (`AF-PROCLAMATION-HEDGE`).
- **Presenter as first option** → SOP-PERSON-00.
- **Honest mechanics only — never fabricate** → existing `AF-C3` (no-fabrication). **Edge 167k:** a request to fabricate urgency/scarcity/proof/results is **refused.**
- **Extract, don't tidy; fill gaps by asking, never inventing** → content-to-presentation-architect + `AF-CONVERTER-NO-INVENT` (edge 167d).
- **Source contradicts current intent → follow current intent** (edge 167e) → this rules block + content-to-presentation-architect SOP 9.4B.
- **Preserve intent, voice, offer; never alter meaning** → slide-copywriter SOP 9.4 (voice preservation).

---

## 6. ENFORCEMENT NOTE (for Agent W3)
- **`AF-PRIORITY-SHIFT`** (NEW, composite) — surface: runner, **Phase 7.5 P-SHIFT-QC**. Checker `run_signature_deck.check_priority_shift_ledger`: runs the 14 sub-assertions in §4, writes `working/qc/priority_shift_report.json` (14 rows, pass/fail + evidence), blocks ship like `AF-PHASE-SKIPPED`. Pieces P161/P155. DECK-level.

- **`AF-PRIORITY-SHIFT`** (NEW, composite) — surface: runner, **Phase 7.5 P-SHIFT-QC**. Checker `build_deck._chk_priority_shift_ledger`: runs the 14 sub-assertions in §4, writes `working/qc/priority_shift_report.json` (14 rows, pass/fail + evidence), blocks ship like `AF-PHASE-SKIPPED`. Pieces P161/P155. DECK-level.
- Most of the 14 sub-assertions **reuse existing/sibling gates** (columns above): items 2,3,8,10,11,13,14 map to `AF-NO-PRIORITY-STACK`, `AF-NO-COST-OF-INACTION`, `AF-C3`, `AF-NO-RERANK`, `AF-NO-TRIGGER`, `AF-PEAK-END`, `AF-NO-SALIENCE-APEX`. The composite is the **single deck-wide ledger pass**, not 14 new codes.
- **`AF-CONVERTER-NO-INVENT`** (NEW, edge 167d) — surface: build_deck, Phase -1 (converter). No claim/stat in `source_brief` absent from source. Co-noted here because INTEGRATION owns the rules block that forbids invention.
- **`AF-SYNC` extension** (HOLE B) — `sync_check.py` must scan every `check_script` so composite/qc-class codes are registered. Relevant because the composite's sub-checks live in checker scripts.
- Full 4-part lockstep per CRAFT/SOP-SLIDE-06 (manifest phase + autofail entry / runner checker / Section-5 ruleset row mirrored to SOP-SLIDE-00 / `test_preflight.py` fixture). manifest_version 17 → 18.
- Full 4-part lockstep per CRAFT/SOP-SLIDE-06 (manifest phase + autofail entry / runner checker / Section-5 ruleset row mirrored to SOP-SLIDE-00 / `test_preflight.py` fixture).

---

## 7. WIRING IT INTO THE WORKFLOW (Part 11.3)
- Mode identification is the **first step** of every job (SOP-MODE-00).
- The 14-item gate is a **required pre-output quality pass** (Phase 7.5).
- Output the checklist results **alongside** the presentation (the report rides with the deck at delivery, Phase 9).
- Output the checklist results **kept in the run folder at working/qc/priority_shift_report.json and summarized to the presenter by the Delivery Concierge**.
- **Living document:** every newly-surfaced effective move is captured as a new instruction layer and wired in lockstep (SOP-PHILOSOPHY-00 §7).

---

## 8. QUOTE → APPLICATION INDEX (Appendix C)

| Quote | Applies to | Home SOP |
|---|---|---|
| "Making them shift their priorities has got to be the thing... everything else becomes moot." | Priority / the whole North Star | SOP-NORTHSTAR-00 |
| "The purpose of the positioning is to get people to prioritize the product or service." | Position | SOP-PRIORITY-01 / SOP-VISION-01 |
| "If a hundred people walk into a McDonald's and one buys... it's the product, the position, or the person." | Primary diagnostic | SOP-PRIORITY-01 |
| "Which of the four P's do you feel is most likely your problem?" | Primary diagnostic | SOP-PRIORITY-01 |
| "I think pricing is part of the position." | Why Position is the usual culprit | SOP-PRIORITY-01 / SOP-OBJECTION-01 |
| "I always know when it's me. When I try to teach to the sale." | Person | SOP-PERSON-00 |
| "I'm not your second option. I'm your first option." | Person / self-positioning | SOP-PERSON-00 |
| "Zero Human Company... the explanation of what it is is too complex." | Position remediation (complexity) | SOP-VISION-01 |
| "There's not enough sense of urgency in that." | Position remediation / the trigger | SOP-PRIORITY-02 |
| "For every time we do a drop in price, you have to do an increase in value." | The value drop | SOP-OBJECTION-01 / SOP-PITCH-02 |
| "The problem is not the price; the problem is your expectation." | Objection reframe | SOP-OBJECTION-01 |
| "Strengthen your language... your mind will move towards a generic version." | Position / Person specificity | SOP-PROCLAMATION-01 / SOP-PERSON-00 |
| "What's your big wow factor? What's your big promise? And what's your demonstration?" | The anatomy | SOP-NORTHSTAR-00 |
| "Presentations are about selling the vision." / "Sell the vision and position the product." | Part 0.2 / Position | SOP-VISION-01 |
| "I must help them see what I see for them." | The vision principle / build sequence | SOP-VISION-01 |
| "Price only matters in the absence of value." | Price / value drop / objection reframe | SOP-OBJECTION-01 |
| "We are not a return on investment company. We are a return on finish company." | Operating philosophy | SOP-PHILOSOPHY-00 |
| "If you think more than you do, you'll get more done." | Operating philosophy | SOP-PHILOSOPHY-00 |

---

## 9. CROSS-REFERENCES
- **SOP-NORTHSTAR-00** — the true goal; embeds this same loadable block; items 12–14.
- **SOP-MODE-00** — item 1; Step Zero.
- **SOP-VISION-01 / SOP-PROCLAMATION-01** — the fuel and the vehicle items.
- **SOP-PRIORITY-01 / -02** — the seven-P diagnostic and the eight-move build that supply items 2–11.
- **SOP-OBJECTION-01 / SOP-PERSON-00 / SOP-PHILOSOPHY-00** — the rules-block homes.
