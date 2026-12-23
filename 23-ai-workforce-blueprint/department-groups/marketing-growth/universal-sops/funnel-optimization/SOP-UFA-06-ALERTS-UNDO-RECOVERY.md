# SOP-UFA-06: Alerts, undo and recovery

**Cluster:** Funnel-Optimization (`universal-sops/funnel-optimization/`)
**Owner role:** `funnels` / `funnel-qa-conversion-verification-specialist` (one owner)
**Hands in from:** UFA-05 (the checks and numbers that say something is wrong), and any live fault
**Hands to:** the owner, with the alert and the verified result of putting things back

---

## 1. Owner, record and stop

- **Owner:** the funnel QA and conversion-verification specialist owns this handoff. The
  specialist who built the broken thing repairs it; this owner proves the repair or the undo.
- **Required record:** the alert record (kind, page, state, first and last seen, one plain
  line), the release record with what was there before, the earlier page revision being put
  back, and the verified result after the undo.
- **Stopping rule:** stop and reconcile first whenever an outcome is unknown — something was
  sent and the answer never came back. Never send it again before reading the provider, never
  hide a pending result, and never call an undo done until the earlier revision is read back
  live at the same address.

## 2. Procedure

1. Run the health checks on the live pages: page errors, tracking still firing, page speed, and
   the ad account and integrations still connected. Open one alert per lasting fault, keep a
   repeat of the same fault from opening a second one, and acknowledge or recover it in the
   open when it clears.
2. For a fault in a published page, choose the undo point: the earlier stored revision this one
   was made from. Put that revision back through Skill 6 on its publish yes, asked again at the
   moment of action.
3. Verify the restored page at the same address: the earlier revision's words, pictures and
   form, working. Record the release as restored, with the before and after references.
4. For a test gone wrong, restore the prior route the same way and record the recovery status.
   A test that cannot be restored is reported unresolved, never quietly dropped.
5. Close the alert only with the verified result attached. An alert with no verified result
   stays open and keeps being reported.

## 3. Evidence

- The alert record(s): kind, state transitions, first and last seen times, the plain line.
- The release record: before and after references, expected and observed versions, restore
  reference, state.
- The read-back of the restored revision at the same address, and the test's recovery status.

## 4. Failing example

A publish was sent and the answer never came back, so the specialist sends it again "to be
sure". **Stop.** The first publish may have landed; sending again risks two live versions
fighting at one address. Read the provider first, reconcile what is actually live, and only
then act. Unknown means read first, always.

## 5. Links

- Undo points and earlier revisions: the history job in `86-ultimate-funnel-ai/INSTRUCTIONS.md`
  (which-skill row for page history) and UFA-03's page revisions.
- Putting a revision back: Skill 6 (`06-ghl-install-pages/`), through the publish action.
- The numbers that opened the alert: UFA-05.
