# SOP-UFA-04: Forms, fields, tags and workflows

**Cluster:** Funnel-Optimization (`universal-sops/funnel-optimization/`)
**Owner role:** `crm` / `automation-workflow-specialist` (one owner)
**Hands in from:** UFA-03 (the published page the form sits on)
**Hands to:** UFA-05 (counting the results the form produces)

---

## 1. Owner, record and stop

- **Owner:** the automation-workflow specialist owns this handoff. Skill 44 reads and writes the
  records, Skill 6 places the form step, and this owner proves the path end to end.
- **Required record:** the form's field list (each field with its tag), the workflow id the
  submission starts, the follow-up draft, and the yes that covers each write and each turn-on.
- **Stopping rule:** stop before any write when no current yes covers that exact write, stop
  before turning a follow-up on when its yes is missing or expired, and stop the handoff when a
  test submission cannot be read back on the correct contact in the correct location.

## 2. Procedure

1. Set up the fields and tags the offer needs (Skill 44's records job), and build the form
   (Skill 6's form step through the form builder) asking only for what the offer needs.
2. Wire the workflow the submission starts, and write the follow-up as a draft first. A draft is
   not sent to anyone and proves nothing live.
3. Turn the follow-up on only on its own current yes, asked again at the moment of action. The
   yes for writing the draft and the yes for turning it on are different actions; neither covers
   the other by assumption.
4. Submit the form once on the test path and read the result back: one contact, the right tags,
   the right workflow run, in the client's own location. Send the same submission again only to
   prove it still counts once.
5. Hand the verified path to UFA-05 with the ids it needs to count: form, fields, tags, workflow
   and the result's own key.

## 3. Evidence

- The field and tag list as read back from the records, not as intended.
- The workflow id and the draft's id, each in the client's location.
- The one verified test submission: contact reference, tags applied, workflow started.
- The yes covering the write and the separate yes covering the turn-on.

## 4. Failing example

The follow-up words are approved and the draft is written, so the specialist turns it on under
that approval. **Stop.** Approval to write a draft is not approval to switch sending on. The
workflow stays a draft, the owner is asked for the turn-on yes for this exact workflow, and
nothing is sent until it lands.

## 5. Links

- Records, fields, tags and workflows: Skill 44 (`44-convert-and-flow-operator/`), governed by
  `universal-sops/funnel-automation-build-quality-rubric.md`. Linked, never edited here.
- The follow-up words themselves: Skill 50 (`50-email-engine/`), handed on as a draft per the
  which-skill table in `86-ultimate-funnel-ai/INSTRUCTIONS.md`.
- The form step on the page: Skill 6 (`06-ghl-install-pages/`), through UFA-03.
