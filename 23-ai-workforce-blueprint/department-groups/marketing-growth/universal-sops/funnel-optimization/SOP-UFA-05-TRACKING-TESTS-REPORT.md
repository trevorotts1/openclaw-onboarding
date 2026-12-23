# SOP-UFA-05: Tracking, counting, tests and the weekly report

**Cluster:** Funnel-Optimization (`universal-sops/funnel-optimization/`)
**Owner role:** `marketing` / `marketing-analytics-specialist` (one owner)
**Hands in from:** UFA-02 delivery, UFA-03 published pages, UFA-04 verified submissions
**Hands to:** UFA-06 when the numbers say something is broken, and the owner with the report

---

## 1. Owner, record and stop

- **Owner:** the marketing-analytics specialist owns this handoff, including the moment a test
  is allowed to be decided.
- **Required record:** the tracking plan for each page (which tag fires which event, and who
  sends it), the outcome ledger lines, the reconciliation for the period, the registered
  experiment before any test traffic, the decision record, and the period report.
- **Stopping rule:** stop every decision when the period's reconciliation is untrusted (a source
  missing, stale or unexplained), stop a test decision when its outcome window has not matured,
  and stop the report's send when its recipient or channel was never approved. Words alone never
  decide anything.

## 2. Procedure

1. Put the tracking plan on each page before traffic: every tag named, the event it sends and
   the sender of that event, checked on the page as installed.
2. Count each result once in the outcome ledger: the distinct visitor or contact, the arm they
   were assigned to, the business result, and the provider's own key and the result's own key so
   one delivery and one result each count exactly once. A repeated callback changes nothing.
3. Reconcile the period across the sources that report it (delivery, page events and CRM
   results). Record gaps, unmatched records and corrections plainly. A missing source stays
   missing; it is never filled with a guess.
4. Run tests only as registered: one page, two stored versions, the outcome and quality rules
   and stopping rule fixed before the first visitor. Read the two arms' counts, let the
   arithmetic say what it says, and write the decision record from the numbers.
5. Compose the one report for the client's fixed period: figures with their denominators and
   sources, freshness per source, the counts that are missing named as missing, the cutoff and
   timezone, and the one next recommendation. Send it once, to its approved recipient, on its
   approved channel, and record whether it was sent. Sent is not read, and neither is claimed
   as the other.

## 3. Evidence

- Figures where a null reads "not counted", never nought, each with what it was divided by.
- The reconciliation: sources fresh, stale or missing, gaps named, `trusted` true or false.
- The experiment record fixed before traffic, and the decision record with its calculated
  verdict, cutoff and evidence reference.
- The report record: period, cutoff, timezone, recipient reference, delivery key and provider
  status.

## 4. Failing example

The two arms look close and the owner asks which version won, but one source for the period
never arrived and the reconciliation is untrusted. **Stop; give no winner.** The decision is
`repair`, the missing source is named to the owner, and the test stays undecided until the
numbers can be trusted. A confident answer from untrusted numbers is worse than no answer.

## 5. Links

- The split itself: UFA-03 and Skill 6's own split step. Linked, never edited here.
- Version B and what the decision teaches next: UFA-07 part 3
  (`universal-sops/signature-page-craft/SOP-UFA-07C-VERSION-B-AND-LEARNING.md`).
- Engine actions and approvals: `86-ultimate-funnel-ai/INSTRUCTIONS.md`.
