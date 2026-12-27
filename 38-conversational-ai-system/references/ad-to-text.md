# Ad to Text on Skill 38

Use this route only for a business whose verified Skill 87 responder is OpenClaw.
Keep the existing Convert and Flow Go High Level phone configuration. A messaging
provider and a conversation responder are separate choices. Leave native Conversation AI
or CRM Sender Pro in charge when selected. Never assign a second bot to that thread.

## Register one protected hook

1. Read the existing installation, location, verified receiving number, playbook registry
   and signed campaign revision. Preserve all existing contact history. If the selected
   playbook, live conversation owner or current permissions disagree, pause this route.
2. Build the dedicated mapping's messageTemplate with tools/ats_authority.py
   mapped_template. Use the registered hook name, durable outbox, the same existing
   identity database for identity_db and handoff_db, sent index and approved reference.
   Use absolute paths. Record the exact template and playbook SHA-256 values in the
   Skill 87 installation. Set deliver to false. Avoid a second inbound path.
3. The Skill 87 receiver owns the private enrollment file and local socket. The
   mapped agent needs neither the receiver secret nor any browser session. Keep
   the existing location-specific sending credentials and Skill 44 capability record
   server-side. Verify policy readback is available before enabling the route.
4. Use the same outbox on every turn. Keep other channels on their existing mappings.
   Pass the actual mirrored channel to admit on multi-channel installations. For SMS
   on an enrolled location the protected route is required. Check for other SMS
   workflows sharing this installation before enrollment.

## Each turn

Use the exact mapped admit command. Stop on every nonzero result. A duplicate provider
message exits 3. Only a fresh authorized code starts or restarts a campaign. A verified
continuation retains its playbook and conversation. Use the returned turn, campaign,
revision and playbook, then read the contact's conversation log before composing.

Use the mapped reply command. It rechecks the receiver and local consent, human
takeover and answer gates. A missing verified identity, a changed route or an expired
claim prevents sending. Never substitute the local identity for the CRM contact.
On an uncertain send, reconcile the original provider receipt before taking any
further action. Never retry by changing channels or switching bots.

For rollback, pause the campaign and drain or reconcile outstanding deliveries before
restoring the prior mapping. Preserve pending records and the enrollment marker while
the receiver is unavailable. Never reset the interview or change a phone assignment.
