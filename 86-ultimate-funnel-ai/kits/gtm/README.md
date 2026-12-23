# Google Tag Manager kit (F33)

A separate, sanitized GTM container template and its event dictionary. This kit plans and checks; it
does not call Google, publish a container version, overwrite a default, or import anything live.

## Files

- `gtm-template.json` — `ufa.gtm.container_template` version 1.0. Seven parameter placeholders, no
  client, account, container, property or ad-account ID; no raw personal detail; no token. Consent
  defaults are denied and fire first; every destination tag ships paused and requires consent.
  Automatic page views are suppressed so `ufa_page_view` fires once.
- `event-dictionary.json` — the ten proposed internal events, their proof and policy, the sender list
  and default sender for each, the GTM tag names that belong to each on-page event, and the small
  opaque data layer field set. Test traffic carries `environment`; an interface signal can never
  trigger the confirmed-lead metric.

## Placeholders

Bind these in the new workspace only, never in this template:

| Placeholder | Form |
| --- | --- |
| `UFA_GTM_ACCOUNT_ID` | whole digits |
| `UFA_GTM_CONTAINER_ID` | `GTM-...` |
| `UFA_GA4_MEASUREMENT_ID` | `G-...` |
| `UFA_GOOGLE_ADS_ID` | `AW-...` |
| `UFA_GOOGLE_ADS_REGISTRATION_LABEL` | opaque label |
| `UFA_GOOGLE_ADS_PURCHASE_LABEL` | opaque label |
| `UFA_ENVIRONMENT` | `preview` or `live` only |

## Review order

1. `inspect_artifact(template, dictionary)` lists every variable, trigger and destination with its own
   findings.
2. `validate_artifact` / `validate_dictionary` refuse client IDs, raw PII, tokens, active tags,
   publishing flags, overwrite flags, missing consent order and unknown objects.
3. `plan_new_workspace` plans backup, a new workspace, reviewed import, bound parameters, consent
   defaults, then independent script review. The owner publishes separately.
4. `review_merge` compares an existing container with the template: conflicts are renamed for review,
   conflicting tags stay paused, and existing objects are never overwritten.
5. `plan_install` allows one funnel-wide container in the funnel head and body slots and lists every
   page override; a duplicate container is refused. Every page override needs independent script
   review.
6. `plan_restore` backs up the current version and plans a restore to a known prior version; the
   default version is never overwritten and the owner publishes separately.
7. `require_independent_script_review` refuses a clone whose reviewer is its author or whose scripts
   are not all covered by the review.

## Engine use

`ufa.measurement.gtm.TrackingPlan(store).tags(client_id, run_id, page_key)` reads the latest
stored record of kind `tracking_plan` (`record_id` `<run_id>:<page_key>`) and returns its
`tracking_tags` body. `page_tracking_tags` and `plan_record` build that record for a page.

Run the tests from the skill folder:
`python3 -m unittest discover -s tests/F33 -p 'test_*.py' -v`
