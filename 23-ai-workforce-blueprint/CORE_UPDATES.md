# CORE_UPDATES.md - AI Workforce Blueprint Skill

## Rule: Reference Only - No Full Docs in Core Files
Add concise summaries and file paths only. Never paste full documentation into core files.

---

## AGENTS.md

**Where:** Add a new section at the bottom of AGENTS.md titled `## AI Workforce Blueprint (Installed)`

**Exact text to add:**
```
## AI Workforce Blueprint (Installed)
Builds the folder and file system that turns your AI into a trained workforce.
Skill: ~/.openclaw/skills/23-ai-workforce-blueprint/
Full document: ai-workforce-blueprint-full.md (66,819 chars)

Department folder rules:
- All dept folders use bare slug names (sales/, marketing/, ops/, etc.) — NO -dept suffix
- Every dept workspace gets: SOUL.md (unique), MEMORY.md (empty), HEARTBEAT.md (dept priorities), memory/ folder, plus TOOLS.md, AGENTS.md, USER.md (inherited from CEO workspace)
- Every role folder requires: 00-START-HERE.md, numbered task files (01-, 02-...), good-examples.md, bad-examples.md, tools.md
- Every workspace requires: universal-sops/00-ROUTING.md
- When routing a task: read universal-sops/00-ROUTING.md first, then go to the matching dept/role folder

Agent management:
- Every department has a permanent director (agents.list entry in openclaw.json)
- Specialists are classified as permanent (daily work, gets agents.list entry) or on-call (template only)
- Config must be backed up before ANY openclaw.json edit

Persona integration:
- Each department gets governing-personas.md as a REFERENCE GUIDE (not a static assignment)
- Every department's IDENTITY.md includes the Persona Operating Protocol (Dynamic Selection Engine). It names the department, so it lives in that department's own IDENTITY.md (a per-agent file the roll never overwrites), never in the shared AGENTS.md, which is one master copy for the whole box
- Dynamic selection (v11.4.0+): every dept director calls `persona-selector-v2.py --department X --task "..." --format json` for every task. This is the CANONICAL selector. It runs a four-stage funnel: (A) governing-personas.md pool, (B) DEPT_DOMAIN_TAGS keyword filter, (C) Gemini semantic search via gemini-search.py, (D) 5-layer alignment scoring on funnel survivors. Output JSON includes "funnel" counts for QC observability. `select-persona-for-task.py` is a deprecated shim that delegates to v2; update any callers. The director does NOT separately invoke gemini-search.py.
- 5-layer scoring: Owner Values (25%), Company Mission (25%), Business KPIs (20%), Dept KPIs (15%), Task Fit (15%)
- Fallback: if Gemini unavailable, selector falls back to keyword + 5-layer only (exits 2 instead of 0, but still returns a winner). NEVER returns "no persona selected".
- Reason log: AUTO-LOGGED by the selector to ~/clawd/zero-human-company/[slug]/departments/[dept]/memory/[date].md. The director does NOT log again.
- persona-matching-protocol.md documents the full runtime matching process
- Dev Devil's Advocate (DA) auto-created per department using Act As If Protocol
- Persona diversity tracked in agent performance metrics

To build new dept: use build-workforce.py create_department_workspace()
To audit existing structure: trigger "Audit my AI workforce at [path]"

This skill is SEPARATE from the book-to-persona / Coaching Personas system.
Personas govern HOW an agent thinks. This blueprint governs WHERE it works and WHAT it does.
Workspace location: [fill in after build]

### Governing Personas — Update Protocol

When a new book is added to the persona library:
1. Run `python3 ~/.openclaw/scripts/gemini-indexer.py` to re-index the coaching-personas collection
2. Review `governing-personas.md` in each department folder for relevant departments (the new persona may be a better fit for some tasks)
3. Update persona assignments in `governing-personas.md` if the new persona is a better fit for Primary or Secondary slots
4. Update `~/.openclaw/workspace/ORG-CHART.md` if specialist roles or department structure changes as a result
5. Update `~/.openclaw/workspace/persona-matrix.md` to include the new persona in the company pool

This ensures the workforce stays current as the persona library grows.
```

---

## TOOLS.md

**Where:** Add a new section under skills or automation titled `## AI Workforce Blueprint - Scaffold Script`

**Exact text to add:**
```
## AI Workforce Blueprint - Scaffold Script
Script: ~/.openclaw/skills/23-ai-workforce-blueprint/scripts/build-workforce.py
Run: python3 ~/.openclaw/skills/23-ai-workforce-blueprint/scripts/build-workforce.py

Key functions:
- create_department_workspace(): builds ~/.openclaw/workspace/departments/[name]/ with inherited core files
- create_governing_personas_md(): maps persona-categories.json to department domain tags
- determine_specialists(): classifies roles as permanent (daily) or on-call (template)
- add_agent_to_config(): backs up config, then adds agents.list entry
- generate_org_chart(): creates ~/.openclaw/workspace/ORG-CHART.md
- generate_departments_json(): creates departments.json for Command Center (written to ~/Downloads/openclaw-master-files/company-discovery/departments.json)
- generate_soul_md(): creates unique SOUL.md from interview answers
- log_fallback(): tracks when clients hesitate during interview

Options:
- Option A (Full Interview): 15 required steps from interview/questions.v2.json, then builds everything
- Option B (Quick Setup): uses existing workspace context + industry best practices
- Option C (Audit/Resume): scans existing folders, fills gaps, does not overwrite

Full reference: ~/.openclaw/skills/23-ai-workforce-blueprint/ai-workforce-blueprint-full.md
```

---

## MEMORY.md

**Where:** Add a new entry under installed skills or at the bottom titled `## AI Workforce Blueprint (Installed)`

**Exact text to add:**

```
## AI Workforce Blueprint (Installed [DATE])
- Skill: ~/.openclaw/skills/23-ai-workforce-blueprint/
- Workspace built at: [fill in path after build]
- Departments: [fill in after build]
- Build script: ~/.openclaw/skills/23-ai-workforce-blueprint/scripts/build-workforce.py
- Source: Available at your onboarding package repo.
- Routing file: [workspace]/universal-sops/00-ROUTING.md
- Persona matrix: [workspace]/persona-matrix.md
- Org chart: [workspace]/ORG-CHART.md
- Command Center config: ~/Downloads/openclaw-master-files/company-discovery/departments.json
- Full blueprint: ~/.openclaw/skills/23-ai-workforce-blueprint/ai-workforce-blueprint-full.md
```

---

## MEMORY.md — AI Workforce Build (v9.6.0)

**Where:** Add a new section at the bottom of MEMORY.md titled `## AI Workforce Build`. This is the single place a future agent looks to find every workforce artifact for this company.

**Exact text to add (filled in after interview + build complete):**
```
## AI Workforce Build

Company: [COMPANY_NAME]
Company slug: [company-slug]
Built: [DATE]
Status: COMPLETE | IN_PROGRESS | NOT_STARTED

Zero Human Company folder (everything for this company lives here):
- ~/clawd/zero-human-company/[company-slug]/

Per-company artifacts:
- Pre-interview research: ~/clawd/zero-human-company/[company-slug]/pre-interview-research.md
- Interview answers (permanent record): ~/clawd/zero-human-company/[company-slug]/workforce-interview-answers.md
- Interview handoff (progress / resume): ~/clawd/zero-human-company/[company-slug]/interview-handoff.md
- ORG-CHART: ~/clawd/zero-human-company/[company-slug]/ORG-CHART.md
- Persona matrix: ~/clawd/zero-human-company/[company-slug]/persona-matrix.md
- Departments JSON (Command Center): ~/clawd/zero-human-company/[company-slug]/departments.json
- SOP research manifest (parallel sub-agent job queue): ~/clawd/zero-human-company/[company-slug]/sop-research-manifest.json
- Department workspaces: ~/clawd/zero-human-company/[company-slug]/departments/[dept-id]/

Discovery order if an agent is looking for an older / legacy install:
1. ~/clawd/zero-human-company/[slug]/        — v9.6.0+ canonical
2. ~/clawd/zhc/[slug]/                       — short alias
3. ~/clawd/departments/                       — pre-v9.6.0 legacy (still readable)

Multi-company: if the owner has more than one company, each gets its own
slug folder under ~/clawd/zero-human-company/. Don't mix departments
across companies. ORG-CHART, persona matrix, and departments.json are
per-company files, not shared.
```

---

## AGENTS.md - Interview Resume Protocol

**Where:** Add at the bottom of AGENTS.md, after the AI Workforce Blueprint section

**Exact text to add:**
```
## 🔴 Skill 23 Interview Resume Protocol (Added with v6.1.2; updated v9.6.0 for ZHC paths)
At the START of every session, check the per-company handoff file:
- Path: <workspace>/company-discovery/interview-handoff.md (written by scripts/interview_gate.py)
- To see where the owner is: python3 ~/.openclaw/skills/23-ai-workforce-blueprint/scripts/interview_gate.py status

- If it exists and status is "in_progress": resume the interview from the next unanswered question. Do NOT start over.
- If interview-handoff.md is missing but workforce-interview-answers.md exists: reconstruct progress from the answers file, rebuild the handoff, and resume.
- If MEMORY.md "## AI Workforce Build" section says IN_PROGRESS but no files exist: ask the client if they want to start fresh or tell you where they left off.
- If everything says COMPLETE: do NOT re-interview. Proceed to Skill 32.

Resume triggers: "continue", "resume", "pick up where I left off", or any message during an active interview.

Save-on-break protocol: ANY time the client says they want to stop, are overwhelmed, or need a break, immediately:
1. Append current answer to workforce-interview-answers.md
2. Update interview-handoff.md with last_question_number and next_question_number
3. Update MEMORY.md "## AI Workforce Build" section status to IN_PROGRESS
4. Reply: "Everything is saved. When you come back, just say: 'Resume my AI workforce setup' and I will pick up exactly where you left off."
```

---

## SOUL.md

No update required. This skill governs workspace structure, not agent personality or voice.

---

## USER.md

No update required. This skill is about workspace structure, not user preferences.

---

## IDENTITY.md

No update required.

---

---

## What NOT to Add to Core Files
- Do NOT paste the full ai-workforce-blueprint-full.md into any core file
- Do NOT paste the scaffold script into core files
- Do NOT add department-specific SOPs to core files (they live in the dept folders)
- Core files get: what it is, what it does, where to find details. That is all.

---

## AGENTS.md - Pending Skill Setup Rule

**Where:** Add at the bottom of AGENTS.md

**Exact text to add:**
```
## Pending Skill Setup - Check and Remind
File: ~/.openclaw/skills/.pending-setup.md
If this file exists with entries marked Status: PENDING, proactively remind the user.
When relevant to what they are working on, say: "You have a pending skill setup for [key] - want to add that now?"
When user provides the key: save it to ~/.openclaw/workspace/secrets/.env and mark the entry Status: COMPLETE.
Never nag - bring it up once per session max, only when relevant.
```

---

## Release One — AI Workforce Consolidation (Ten Departments)

**What changed in release one:** the workforce is grouped into ten departments over the
thirty kept specialties. A department is a grouping, never an alias: the posted
identifier for routing, tickets, and SOPs stays the specialty. No workspace path
changes in release one; client-created identities stay `custom`.

**Registry (generated — never hand-edit):** `23-ai-workforce-blueprint/department-groups.json`
is built from the ten fragments in `23-ai-workforce-blueprint/department-groups.d/`.
- Regenerate: `python3 23-ai-workforce-blueprint/scripts/department_groups.py --regen`
- Verify: `python3 23-ai-workforce-blueprint/scripts/department_groups.py --check`

**Core files:** AGENTS.md gains rule N39 (departments are a grouping, never an alias;
specialties stay the posted identifier). The specialty floor stays 30
(`python3 23-ai-workforce-blueprint/scripts/list-canonical-departments.py --json`).
The interview lists the ten departments once as cards and names specialties only when
the owner asks or removes one.
