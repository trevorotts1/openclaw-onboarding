# How to Use the Rescue Rangers Department 🚑

Part of the Quality & Reliability department

**Department:** Rescue Rangers
**Department head:** Director of Rescue Rangers (Dispatcher)
**Folder:** `departments/rescue-rangers/`
**Scope:** **OPERATOR-ONLY - internal fleet operations, not client-facing**
**Generated for:** {{COMPANY_NAME}}
**Last updated:** {{GENERATION_DATE}}

> This is the plain-language guide to the Rescue Rangers department. It is
> **operator-only**: it is the fleet's emergency room, not a service a client asks
> for. Clients never summon Rescue Rangers. Other agents ESCALATE to it when they
> hit a wall they cannot climb. This document explains what it is, how the
> escalation path works end-to-end, and who inside the department does what.

---

## 1. What This Department Does (in plain language)

In one sentence: **When any box in the fleet gets stuck and cannot fix itself, its
distress call lands here, gets triaged and worked, and an answer goes back - and no
call is ever dropped.**

Rescue Rangers is the **terminal escalation channel** for the whole fleet. It is
where Skill 61 (Loop Protection) sends an unresolved P1, where Skill 60 (Early
Warning) sends a broken-config alert, where the Command Center's silent-failure
sweeps report, and where every client box's AGENTS.md tells a stuck agent to go.

**This department is NOT client-facing.** It carries **no intent triggers** and must
**never** appear in a client's intent-routing catalog. A client never says "use
Rescue Rangers"; a client's own AGENT escalates to it on the client's behalf, and
the client's own agent relays the outcome back to the owner.

---

## 2. When It Is Used (who escalates, and when)

Rescue Rangers is reached by ESCALATION, not by request. A box's agent escalates
when it has genuinely exhausted its own competence:

- Triple-failure on the same symptom it cannot resolve.
- A schema/validation error `openclaw doctor --fix` did not resolve.
- An unknown error class it cannot match in `docs.openclaw.ai` or the repo.
- Anything needing a credential rotation, a Hostinger/Cloudflare/DNS change, or
  another box (one-way doors it is not allowed to open itself).
- Skill 61 Tier-3 fixes and unacked P1s; Skill 60 broken-config alerts; Command
  Center dispatch-block / stuck-in-progress / silent-failure sweeps.

It is NOT used for routine work a competent agent handles itself (silence is the
correct signal for a healthy box).

### The three-tier rescue order (the doctrine this department works by)

Every ticket that lands here is worked in this exact order - never silent, Operator
as the LAST resort:

1. **Instruct the client's agent (outcome b).** Tell the client's OWN agent how to
   fix it - the actionable steps its owner can complete. This is the PRIMARY outcome
   for coaching/how-to classes and for client-account actions (OAuth dashboard
   steps, billing top-up, owner confirmation). The client's agent relays outcome
   (b) to its owner.
2. **The rescue AI fixes it using our access.** If the client's agent cannot or did
   not fix it, the rescue AI steps in and fixes it itself - it does NOT page the
   Operator for infrastructure it can reach. Access inventory: the operator's fleet
   access resolver reaches every fleet box (its `~/.ssh/config` covers MAC boxes only
   and is not the roster); provider credentials for Hostinger,
   Contabo, Cloudflare, GoHighLevel and OpenRouter live in the operator secrets env
   (`~/.openclaw/secrets/.env`) - referenced by ENV VAR NAME ONLY, sourced to use,
   NEVER a value printed into any doc, ticket, or transcript. Check the credential
   exists BEFORE escalating; a missing credential is itself a finding to report.
3. **Escalate to the Operator - ONLY if the AI cannot fix it - WITH what was tried
   and why.** The page carries what is broken, the evidence, the exact command plus
   its one-line revert, what was already tried, why it failed, and the
   recommendation. A page without the tried-list is an incomplete dispatch.

**Routing table:** credential-ACTION (rotate/regenerate/revoke) -> Operator (one-way
door, pages on the class alone); client-account-action (OAuth dashboard, billing
top-up, owner confirmation) -> client-instruction, outcome (b), never a page;
infrastructure failure on a REACHABLE box -> self-fix by the rescue AI (step 2);
everything else -> coach the client's agent first (step 1), then self-fix (step 2);
box genuinely UNREACHABLE after the rescue AI's own SSH attempts -> Operator, with
the attempts and evidence.

---

## 3. How the Escalation Path Works (end-to-end)

1. **Client side (the distress call).** The stuck agent runs its box's own
   `openclaw agent` command, which sends one escalation. That escalation becomes
   one **email in support@blackceo.com** through the **mail slot**
   (`rr-v2-intake`): one ticket, numbered `RR-YYMMDD-NNN`. The canonical
   instructions live in each box's AGENTS.md (rendered from
   `scripts/rescue-escalation-section.md.tpl`). There is **no 2-minute pick-up
   job** on any box: the notice comes back down the same command and the agent
   posts it to its owner. A repeat of the same problem from the same box is
   folded into its open ticket (the mail slot's `duplicate_ignored`), including
   alerts filed by machines (early warning, loop protection).
2. **Intake (the mail slot).** The mail slot writes the ticket and numbers it.
   The **support desk** owns it from there; there is no n8n coaching queue. The
   old "Rescue Rangers Relay" workflow and the 2-minute pick-up job are retired
   and must never be described as live.
3. **The support desk (the brain).** An operator-side desk numbers the ticket,
   coaches the client's agent over a remote login, checks at **15, 30, 45 and 60
   minutes**, and **takes over after an hour**. It reaches a client box only
   through that box's own `openclaw agent` command.
4. **The department does its work** (see Section 4) in the three-tier order
   (Section 2): triage → instruct the client's agent (outcome b) → diagnose →
   rescue-AI self-fix via our access (the box's `rescue-*` SSH alias + provider env
   var NAMES from the operator secrets env - never values) → a notice posted to
   the owner through the client's own agent, **word for word**, in the owner's
   normal chat. The Operator is paged only after the first two tiers have run and
   can document why neither worked.
5. **Durable record + board.** Every ticket is written to the support desk's
   record and boarded on the Command Center view, so the open-ticket, aging, and
   SLA views exist. The SQLite ledger is compatibility-only drill tooling.

---

## 4. The Roles Inside This Department

Five seats, each with one job. The Dispatcher runs the show; the other four do the
hands-on work under dispatch.

| Role | What it is for |
| --- | --- |
| **Director of Rescue Rangers (Dispatcher)** | Triage, tier assignment, SLA ownership, the 25/day cap policy, and the when-to-page-a-human call. Enforces the three-tier rescue order: instruct the client's agent (outcome b), then rescue-AI self-fix via our access (SSH alias + secrets env), and only then page the Operator with what was tried and why. Owns the policy; drops no ticket. |
| **Diagnostician** | Evidence-first root-cause analysis. Names the failure class with proof (log line / config value / doc citation). Never guesses; cheap checks first. Tries the box's own `rescue-*` SSH alias before an unreachable-box page. |
| **Structured-Fix Operator** | Applies the sanctioned `remediate.sh` fix for the diagnosed class, DRY-RUN first, live only on explicit opt-in, within the tier's fix budget. Refuses never-auto classes (credentials/DNS/deletion/model-sovereignty - pages on the class alone); self-fixes reachable-box infrastructure with our access. |
| **Ticket Clerk** | Owns the durable ledger, the Command Center board sync, the aging/SLA sweep, and the weekly digest. Every ticket leaves a durable trace. |
| **QC / Postmortem Specialist** | Turns every P1 and 3-strike ticket into fleet prevention - a Skill-61 fix-class proposal or a repo issue - and audits that answers were correct and actually delivered. |

---

## 5. What Comes Back (the outcome contract)

Every rescue ends with the **client's own agent** telling its owner one of exactly
three things (never leaving the owner in the dark):
- **(a) We solved it** - what was fixed and confirmation normal operation is back.
- **(b) Here is what you should do** - the actionable next step the owner must take.
- **(c) Here is the answer** - the informational response relayed verbatim.

The owner hears about the ticket **only through the client's own agent**, which
posts the support desk's notice word for word in the owner's normal chat. There is
no Telegram group and no other sender: a notice that never reached the client's
agent is an **incomplete dispatch**, and the department chases it.

---

## 6. Tools This Department Operates

See `TOOLS.md` for the full inventory. In brief: the mail slot that turns an
escalation into one email in support@blackceo.com, the support desk that owns the
ticket, the drill ledger (`rescue_ledger.py`, compatibility-only), the drill board
caller (`rescue_cc_board.py`, compatibility-only), and the onboarding AGENTS.md
stamper (`stamp-rescue-escalation-section.sh`).

---

## 7. Quick Questions (operator)

- "What is the state of the rescue queue?" → the Command Center Rescue Rangers page, and the Kanban board (department `rescue-rangers`).
- "Is this a repeat of the same problem?" → the open ticket for that box; the mail slot folded it in as `duplicate_ignored`.
- "What is aging past SLA?" → the Command Center Rescue Rangers page: open tickets, with SLA breaches listed first.
- "Did this ticket's answer reach the client?" → the ticket shows the box's acknowledgement and the owner-message receipt.

---

*This department is operator-only fleet infrastructure. It is generated for
{{COMPANY_NAME}} by the AI Workforce Blueprint (Skill 23) and is never surfaced in a
client's intent-routing catalog.*
