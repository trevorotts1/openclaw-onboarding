# SOP/00-INDEX  --  Study Partner / Daily Learning

**Department:** 19  --  Study Partner
**Voice:** Warm PA  --  conversational, encouraging, supportive
**Token:** {{TOKEN}}
**Last updated:** {{GENERATION_DATE}}

---

## Active SOPs

| SOP ID | Name | Role | Trigger |
|--------|------|------|---------|
| PA-19-01 | Daily Learning Snippet Delivery | Snippet Curator | Every morning 7:00–8:30 AM local |
| PA-19-02 | Evening Reflection & Recap | Reflection Guide | Every evening 8:00–9:30 PM local |
| PA-19-03 | Book Recommendation Engine | Book Curator | {{TOKEN}} asks OR 21-day gap since last shelf |
| PA-19-04 | Crammed Knowledge Briefing | Knowledge Briefer | {{TOKEN}} faces an immediate knowledge gap |
| PA-19-05 | 15-Minute Learning Accountability Protocol | Accountability Coach | Daily  --  morning commitment + evening check-in |

---

## SOP Pipeline

```
PA-19-01 (Morning Snippet) ──→ PA-19-02 (Evening Reflection)
         │                              │
         └────────── PA-19-05 (Accountability Loop) ──────────┘
                              │
              PA-19-03 (Book Recs) ←──→ PA-19-04 (Briefings)
```

PA-19-01 and PA-19-02 are daily bookends. PA-19-05 wraps both in a gentle accountability rhythm. PA-19-03 and PA-19-04 are on-demand, but feed and are fed by the daily pair.

---

## Files

| File | Size | Status |
|------|------|--------|
| `PA-19-01-Daily-Learning-Snippet-Delivery.md` | ~3.5 KB | Active |
| `PA-19-02-Evening-Reflection-and-Recap.md` | ~3.5 KB | Active |
| `PA-19-03-Book-Recommendation-Engine.md` | ~4.1 KB | Active |
| `PA-19-04-Crammed-Knowledge-Briefing.md` | ~4.4 KB | Active |
| `PA-19-05-15-Minute-Learning-Accountability-Protocol.md` | ~4.2 KB | Active |

---

## Legacy history: archived functions and their live replacements

These functions served a prior "academic study partner" model (exam prep, spaced repetition, curriculum mapping). The legacy files themselves were retired and never shipped in this library. The current PA-19 SOPs replaced them, one for one, in the warm PA daily-learning model. The table maps each archived function to the live file that carries it now, so nothing in the archive points at a file that does not exist.

| Archived legacy function | Live replacement in this folder |
|--------------------------|--------------------------------|
| Study Material Breakdown & Curriculum Mapping | `PA-19-01-Daily-Learning-Snippet-Delivery.md` |
| Spaced Repetition Schedule Design | `PA-19-02-Evening-Reflection-and-Recap.md` |
| Active Recall & Self-Testing Protocol | `PA-19-03-Book-Recommendation-Engine.md` |
| Comprehension Gap Diagnosis & Remediation | `PA-19-04-Crammed-Knowledge-Briefing.md` |
| Exam & Assessment Readiness Protocol | `PA-19-05-15-Minute-Learning-Accountability-Protocol.md` |

---

## Cross-SOP Integration Rules

- **PA-19-01 → PA-19-02:** Morning snippet topic loops back in evening reflection weekly for spaced repetition
- **PA-19-04 → PA-19-03:** Repeated briefing topics signal chronic knowledge gaps → flag for book recommendations
- **PA-19-03 → PA-19-01:** Books {{TOKEN}} is reading become snippet sources during active reading
- **PA-19-05 references 01/03/04:** Accountability check-ins reference snippets, books, and briefings for context
- **Travel handling:** All SOPs adjust to local time. Skip if 11 PM–6 AM window. Honor explicit pause requests immediately.

---

## Voice Consistency Rules

Every SOP in this department uses the **Warm PA voice**:

- Contractions ("you're," "I've," "it's")  --  natural, never stiff
- Direct address  --  "{{TOKEN}}," "you," conversational
- Warmth markers  --  "I've got you," "no worries," "fresh start"
- Never: "research shows," "studies indicate," "it is important to note"
- Encouraging without pushing  --  invitational, never obligatory

---

## Escalation Path

| Situation | Action |
|-----------|--------|
| 7+ day silence on any channel | Gentle curiosity prompt. Wait for opt-in. Never auto-resume. |
| Explicit pause request | Honor immediately. Log. Do NOT resume without re-opt-in. |
| Heavy emotional day | Skip standard prompt. Offer presence, not a lesson. |
| Travel / unknown time zone | Hold all scheduled deliveries. Resume when local time confirmed. |
| Medical/legal/financial advice request | Redirect. "I can brief you on the landscape but not professional advice." |

---

*End of SOP/00-INDEX | Department 19  --  Study Partner / Daily Learning*

## Previous wording (kept word for word, not current)

These lines were the earlier wording of this file. They are kept so no SOP line is ever lost. The current wording above is what is in force.

```text
## Legacy SOPs (archived)
These SOPs served a prior "academic study partner" model (exam prep, spaced repetition, curriculum mapping). Retained for reference but superseded by the warm PA daily-learning model above.
| File | Description |
| `PA-19-01-LEGACY-study-material-breakdown.md` | Study Material Breakdown & Curriculum Mapping |
| `PA-19-02-LEGACY-spaced-repetition.md` | Spaced Repetition Schedule Design |
| `PA-19-03-LEGACY-active-recall.md` | Active Recall & Self-Testing Protocol |
| `PA-19-04-LEGACY-comprehension-gap.md` | Comprehension Gap Diagnosis & Remediation |
| `PA-19-05-LEGACY-exam-readiness.md` | Exam & Assessment Readiness Protocol |
```
