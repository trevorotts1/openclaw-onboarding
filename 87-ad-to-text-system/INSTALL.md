# Install Skill 87

## Teach Yourself Protocol check

Read the installed Teach Yourself Protocol before making changes. Confirm the account owner, current skill location and registered company. Preserve local settings, existing memory, provider choices and aliases. Install the newer Command Center through Skill 32 before enabling this feature. Never replace an older installation with an unissued tag. An older client can keep its draft until the upgrade is available.

## Operator setup

1. Copy this full directory as 87-ad-to-text-system through the numbered onboarding installer. Register ad-to-text-system with the same entry as the Skill 6 funnel registry. Use the existing Python 3.11 or later client environment with the Skill 6 Playwright dependencies. Prepare requirements.txt in a private environment. Keep an absolute worker interpreter path in AD_TO_TEXT_PYTHON. Keep write access restricted to the service account.
2. Follow [FLEET.md](FLEET.md) for a dedicated direct host, signed activation, per-role keys and staged rollout. Keep the usual Command Center identity and CSRF settings. Command Center also needs `AD_TO_TEXT_GHL_KEYRING`, as described in [FLEET.md](FLEET.md#give-command-center-the-receivers-keyring), or it rejects every incoming text. Never distribute its master token.
3. Supply one approved profile per installation and a separate public relay host. A pilot requires an isolated account registration, owner-designated existing receiving line, restricted native route and explicit controlled contact IDs. Each business has a separate database, encrypted state and permission revision.
4. Set AD_TO_TEXT_LOCATION_ID and GOHIGHLEVEL_LOCATION_ID to the same authorized client account. Use the existing subaccount GOHIGHLEVEL_API_KEY via the client's secret store. Supply AD_TO_TEXT_CRM_STATE_DIR as an existing private absolute directory shared by the workers for that account. It holds durable locks, provider journals and paid task receipts. Do not purge it on upgrade.
5. Read crm/README.md. Use AD_TO_TEXT_CRM_CAPTURE_REGISTRY and AD_TO_TEXT_CRM_PERMISSION_REVISION as described in crm/INPUTS.md. AD_TO_TEXT_CRM_PROFILE remains available for a single scoped profile. Each profile must be bound to the observed location, campaign, revision and permission set. Refresh stale captures before use. Supply approved Skill 6 and Skill 44 roots when they are not siblings. Use the authenticated, dedicated headless Skill 6 browser. Never attach to the owner's interactive browser. Use v3 where available. Unsupported operations stay closed.
6. Run worker.py serve under the client's supervisor with private server credentials. Restart on exit with backoff. The lock allows one writer per state directory. A stopped job retains its intent. The worker sends lease updates and stops on lost authority. Reconcile receipts before restarting an uncertain operation. Keep the review key out of the worker process.
7. Serve relay.py only on loopback. The edge exposes exactly POST /api/ad-to-text/visits at publicBase ending in /api/ad-to-text. Use the single HTTPS landing origin and dedicated relay hostname derived by provision.py in AD_TO_TEXT_PAGE_ORIGINS and AD_TO_TEXT_RELAY_HOST. Apply edge rate and size limits. Do not forward cookies, Authorization, inbound messages or private dashboard endpoints through that route. Bind the existing private receiver through ghl_ingress.py and EVENTS.md. Keep independent provider snapshots and outcome handling private.
8. Use the private command plugin in openclaw-plugin/README.md or bind authorized OpenClaw private dispatch to ad-to-text-entry.sh. The transport supplies trusted OPENCLAW_EVENT_ID, OPENCLAW_CHAT_ID and OPENCLAW_CHAT_KIND. The owner's Link this device option permits a visible idle campaign tab to receive a short-lived request. A fallback button always requires the owner session.
9. Use guides/README.md for offline media preparation and central/docs/media.md in the Command Center repo for the one shared private library. The owner can supply and approve four distinct images in the mini app at zero generation cost. For the operator-managed path configure AD_TO_TEXT_CREATIVE_APPROVALS with exact campaign identity and approved files, or authorized prompts and pricing for the installed Skill 74 adapter. Leave paid generation off by default. A generation grant covers the approved assets only.
10. For a separately approved rollout install only the signed packet for the exact pair and host. Keep intake closed through cutover. Use AD_TO_TEXT_STOP_BUILDS=1 to stop accepting new builds while preserving active conversations. Never leave a live workflow without its private claim route.

## Review an existing nonpilot managed session

For a nonpilot installation using the Skill 44 managed workflow driver, prepare a fresh independent current-user and location observation as described in [crm/INPUTS.md](crm/INPUTS.md). Keep the observation private and leave credentials out. From the installed Skill 87 directory, run:

```sh
python3 -B -m crm.session_request /absolute/private/registration /absolute/private/session-observation.json
```

This checks the registered owner and scope, then prints seven request fields. It does not contact Command Center or approve anything. In the existing authorized operator process, with its Command Center connection already configured, use the exact returned values with the owner approval helper. Replace each quoted placeholder below with its corresponding field value:

```sh
python3 ~/.openclaw/skills/shared-utils/owner_approval/owner_approval.py request \
  --kind "<kind>" --location-id "<location_id>" --action "<action>" \
  --object-key "<object_key>" --plan-sha256 "<plan_sha256>" \
  --title "<title>" --summary "<summary>" --skill 87 --message
```

The helper registers a pending request and prints the owner message; it does not make the decision. Follow the existing owner approval process and record the actual approval ID as the private capture's `approvalRef`. The current session verifier accepts a matching Command Center board decision; other decision channels need separate verification support. The approved session does not authorize workflow changes or sending. A missing, expired, revoked or mismatched decision keeps the managed session blocked.

Use the exact observation scope and the returned `plan_sha256` as `nonpilotSessionScope` and `nonpilotSessionSha256` in the private provisioning input, with the capture registry configured for the writer. The worker must be able to read the registered Command Center board to recheck decisions; that access exposes the board database to the worker and must be evaluated before installation. See [crm/INPUTS.md](crm/INPUTS.md) for evidence, freshness and renewal requirements. Pilot installations continue to use their separate reviewed pilot grant.

## Upgrade or restore

Save a consistent encrypted snapshot of the existing database, durable worker state, release IDs and configuration references before an authorized update. Keep credentials in their existing store. Stop intake, let active writes settle, then reconcile each saved intent. Keep the previous app, its compatible skill and routing records together. Preserve campaign and contact history through rollback. Do not restore stale lead state over newer events. Reopen only a reconciled deployment with one eligible route. If the account is uncertain, keep new enrollment closed and alert the named owner.

## Related operator records

Read [EVENTS.md](EVENTS.md) for authenticated source input and [SERVICES.md](SERVICES.md) for process isolation. For paid images the owner manifest must supply approvedModel, scope ad-assets and usdCentsPerCredit matching AD_TO_TEXT_USD_CENTS_PER_CREDIT exactly. Do not estimate this rate. Use an approved operator quote. An unavailable rate holds paid work. A pre-approved file set can proceed without any provider payment.

Isolate all pilot traffic. Use a dedicated installation and controlled route even when the business already has a live CRM. Never enable a broad live-account trigger. The signed source, native workflow and restricted contacts must agree. Keep production traffic outside the pilot.
