# Ultimate Funnel Snapshot v1.0

Design only. No snapshot or container has been created or loaded, and no agency capture was run during this build.
This inventory and its manifest (`manifest.json`) describe the versioned allowlist for later capture in an isolated location.

- Snapshot: Ultimate Funnel Snapshot v1.0
- Status: planned_not_captured
- Capture mode: export only; isolated location required; captured: no; imported: no; agency capture: no
- Allowlist SHA-256: `3a1d247dd56676cb504bddc8764d0ff187135b0829b7c46f36257c959a426030`

## Included classes

| Class | State | Items | What |
| --- | --- | --- | --- |
| `funnel_layout` | disabled | `opt-in`, `event-registration`, `booking`, `thank-you`, `native-checkout`, `alternate-reference-layout` | Generic opt-in, event registration, booking, thank-you and native checkout layouts, plus one disabled alternate layout for reference. |
| `form_template` | disabled | `resource-form`, `event-form`, `appointment-form` | Blank forms for a resource, an event or an appointment; no submission, consent answer or personal detail. |
| `crm_pipeline` | disabled | `opportunity-pipeline` | One reusable opportunity pipeline; a skipped stage is supported. Stages: New, Registered, Qualified, Booked, Attended, Won, Lost. |
| `crm_field` | disabled | `latest-summary-fields` | Field definitions only; contact fields hold the latest summary and history stays outside the contact. |
| `crm_tag` | disabled | `ufa-page-version`, `ufa-payment-complete`, `ufa-followup-stop` | Neutral tag names only; no contact carries one until the destination binds it. |
| `custom_value` | disabled | `blank-custom-values` | Blank custom values only. |
| `workflow_skeleton` | disabled | `W01`, `W02`, `W03`, `W04`, `W05`, `W06`, `W07`, `W08` | Inactive workflow skeletons W01 to W08: neutral messages, blank custom values and stop branches; every trigger suppressed and nothing armed. |
| `tracking_dictionary` | disabled | `data-dictionary`, `logical-source-fields` | The data dictionary and blank logical source fields only; no client code, container or measurement ID. |
| `report_layout` | disabled | `internal-report-layout` | An optional internal report layout with no client numbers. |
| `event_hook` | disabled | `disabled-event-hooks` | Disabled event hooks only; no destination address and no sender. |

## Excluded classes

| Class | Why it is excluded |
| --- | --- |
| `ad_campaign` | Ad campaigns are excluded even when Convert & Flow offers them for export. |
| `purchase` | Real purchases and transactions never enter the template. |
| `lead` | Real leads never enter the template. |
| `contact` | Contacts and any real person never enter the template. |
| `appointment` | Real appointments never enter the template. |
| `conversation` | Real conversations and messages never enter the template. |
| `integration` | Connected integrations never enter the template. |
| `client_media` | Client media and assets never enter the template. |
| `claim` | Client claims and approved copy are bound in the destination only. |
| `url` | Real domains, paths and URLs are bound in the destination only. |
| `account_token` | Account tokens, keys and secrets never enter the template. |
| `client_data` | Any client-specific data is excluded. |
| `approval` | Owner approvals never enter the template. |
| `previous_result` | Previous results, reports and test history never enter the template. |
| `live_audience` | A live audience is never carried over. |
| `sender` | Real senders, phone numbers and email identities are bound in the destination only. |
| `client_code_or_id` | Client-specific code and real IDs are bound in the destination only. |

## Workflow definitions

| ID | Name | Source | SHA-256 | State | Armed | Trigger suppressed | Steps | Stops |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| W01 | Web capture | `workflows/W01-web-capture/workflow.json` | `9729dc4875188ca46f7b4dacaa95a91acb5ff53b7b283fedb87fddddbe2ed605` | disabled | no | yes | 1 | 2 |
| W02 | Native lead | `workflows/W02-native-lead/workflow.json` | `7c3af987e49657f52287f7e3194bc8bdc42597a55c6fc6f188b551ba38bdae97` | disabled | no | yes | 1 | 2 |
| W03 | Conversation entry | `workflows/W03-conversation/workflow.json` | `16f5857a0105b076c3f5a9735a6b853aa5c7c9a7e62c060ac6cbffe927571cbe` | disabled | no | yes | 1 | 4 |
| W04 | Registration | `workflows/W04-registration/workflow.json` | `03d2fb842b250a37d06cf00f6ae2bee3fa039ef1bead4abc04e16bd62eb0160a` | disabled | no | yes | 6 | 3 |
| W05 | Booking and attendance | `workflows/W05-booking-attendance/workflow.json` | `7fe5fbf6649e35b381b9812891ddaa6f200f46ddc3162b0ba039ef26ebbf4e7f` | disabled | no | yes | 7 | 3 |
| W06 | Payment and refund | `workflows/W06-payment-refund/workflow.json` | `82eb92ddabe436303f5ad01b3af433e021fd92dcb9dc89f4372c1b9c3c696999` | disabled | no | yes | 1 | 6 |
| W07 | Recovery and suppression | `workflows/W07-recovery-suppression/workflow.json` | `0d81b087aa3fff9e632cd24570f6f9a5130c907c7fb861da9b494c56a2a551e0` | disabled | no | yes | 1 | 4 |
| W08 | Results and errors | `workflows/W08-results-errors/workflow.json` | `592b92c759a96ae98e8e0daf9b0ff52eb91099147ca2e05569fa01a72688d622` | disabled | no | yes | 1 | 4 |

## Checks

- Trigger suppression: yes
- Active senders: none
- Paid ads: none
- Real IDs: none

## Bind only in the destination

- Real domain, stable paths, consent text, form IDs, calendar, available times, products, price, payment connection, assets and privacy links.
- Actual pipeline, field, user, calendar and event-key IDs; reuse a compatible existing pipeline first.
- Sender, approved copy, real triggers, opt-in, quiet hours, owner assignment, time zone, webhook and separate activation permissions.
- Actual Google Tag Manager container, GA4, Google Ads IDs and labels, Meta dataset, TikTok IDs, consent policy, secrets, n8n destinations and recipients.

## Capture rules for later use

- Capture only objects whose class is on the included list and that stay disabled and neutral.
- Suppress every workflow trigger; exclude any trigger or action that might become active upon import.
- Capture into an isolated location; never capture from a live client account.
- Record logical names, versions and dependencies on the manifest; compare the target inventory before loading.
- Read back activation state immediately after any later install; a repeat install must produce zero new duplicate objects.
