# Conversation Workflow: Inbound Conversation Entry

**Created:** 2026-12-22
**Trigger:** A real inbound Messenger or Instagram message that is not an echo, delivery notice or open.
**Goal:** Answer the person's explicit request once and offer the approved next step.
**Customer profile:** Inbound lead or existing customer who wrote to the business first.
**Desired customer outcome:** The person gets the approved resource or the approved next step.
model-tier: realtime-standard

declares
tools-used: reference_documents, update_contact, update_tags, escalate_to_human
exits-used: already-served, talk-to-human
fields-used: contact.email
tags-used: ZHC-ai-handoff (applies), ZHC-served (applies)
calendars: default: CAL_ID_A
pipeline: PIPELINE_ID
stage-map: win: Served, exit talk-to-human: Needs Human

Operator requirement: replace CAL_ID_A and PIPELINE_ID with the client's real ids before registering.

## When to invoke this workflow

- A real inbound Messenger or Instagram message from the person, never an echo, delivery notice or simple open.
- The person asks for the approved resource or an approved next step.

## What the agent does

### Phase 1 - Answer the explicit request

tools: reference_documents, update_contact
max-attempts: 2
gate-if-not-met: no explicit request, closing: Ask one short qualifying question.
- Answer only from the approved offer facts for this campaign.
- Offer the approved next step once.
example: "Happy to help. I can send that to you right now."

### Phase 2 - Offer the approved next action

tools: reference_documents, update_tags
max-attempts: 2
gate-if-not-met: next step not approved, closing: Say the next step is not available yet.
- Offer the one approved next action for this campaign and nothing else.
example: "Would you like me to send the approved resource?"

### Phase 3 - Close or hand off

tools: update_tags, escalate_to_human
max-attempts: 1
gate-if-not-met: person asks for a human, closing: Hand the conversation to a person.
- Hand the conversation to a person when the operator asks for a handoff.
example: "I will bring in a person to help you with this."

## Objection library

| Objection as the customer says it | Approved response | Never say |
|---|---|---|
| Is this really free? | "Yes. The approved offer facts explain what is included." | "Nothing is ever free." |
| I need to think about it | "Of course. I can send the approved details so you can decide." | "You must decide right now." |
| Can I talk to someone? | "Yes. I will hand this conversation to a person." | "There is nobody here." |
| How do I get it? | "I can offer the approved next step for this campaign." | "Click the link that does not exist." |
| Why did you message me? | "You wrote to us, so I am answering your message once." | "You were auto-subscribed." |

## Turn discipline

- One reply per real inbound message, never per echo, delivery notice or open.
- One qualifying question per reply.
- A human or approved AI responder answers, never both.

## Stall recovery

- Touch 1 - Day 1: offer the approved next step once.
- Stop after opt-out, handoff or a closed exit.

## Golden transcript

> Customer: Can you send me the free chapter?
> Agent: Yes. I can send the approved resource now and offer the next step.
> Customer: Great, thank you.
> Agent: You are all set. The approved next step is on its way.

## Conversational KPIs

- One reply per real inbound message: 100%.
- Escalation rate ceiling: 15% of qualified conversations.
- Median reply at most 320 characters.
- Two responder launches: 0.

## Never say

- "Just checking in"
- "Limited time only"
- "Trust me, you will love it"

## On success

Offer the approved next step for this campaign.

## On escalation

Notify the operator with the contact reference, the workflow name and the reason for the handoff.

## Exit rules
exit-when-tag: already-served, action: end, closing: You are all set.
exit-when-tag: talk-to-human, action: handoff

## Tone

Warm, concise and practical. Never invent a fact, a link or a price.
