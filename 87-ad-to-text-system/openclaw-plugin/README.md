# Private conversation and owner command

This source implements the [OpenClaw command API](https://docs.openclaw.ai/plugins/sdk-overview/tools-and-commands). Keep this folder directly inside the installed Skill 87 directory. The entry resolves the sibling worker from that directory. No npm install is needed for this module.

During the authorized installation phase only, add the absolute openclaw-plugin directory to the gateway's existing plugin load paths and allow ad-to-text-owner alongside existing entries. Configure its entry using a verified private Telegram senderId as a decimal string, accountId as provided by the channel, privateFrom as the exact direct peer supplied by the trusted transport, ownerChatId matching the single Command Center location profile, and origin as the exact HTTPS origin without trailing slash. Use the staged dispatch file described below. Never change the shared gateway environment for this plugin. Never paste the token in chat. Restrict process execution and log access to the owner service. Do not expose gateway environment settings to client tools.

The optional /adtext command requires a current authorized owner and exact direct binding. Groups, threads, other channels and unavailable identity checks get a dashboard instruction. Commands never authorize publication. A one-use link appears only in the verified private conversation. A linked idle device has a short opportunity to acknowledge instead. Only the rendered step counts as opened. In environments without stable message IDs repeated identical commands within one two-minute bucket reuse a draft. Use the dashboard to deliberately start another during that interval. Other trusted private transports can use the entry script in INSTRUCTIONS.md when they can supply stable event identity.

The signed-in CEO chat shortcut recognizes conversational requests and explicit commands. Its history stores a normal authenticated navigation URL. No model call is needed to route these commands. Ordinary messages still use the prior chat flow. A copy download does not transfer ownership.

See [per-business provisioning](../FLEET.md) for deployment. The private command handler receives only the dispatch configuration. Keep service and release keys out of chat and user-visible settings.

## Prepare the owner connection

Supply commandCenterEnvFile in the private provision.py input. This must point to the dedicated Command Center’s private settings file on its host. Use canonical, absolute paths throughout. The file must contain literal CC_PUBLIC_URL, MC_TENANT_ID, MC_COMPANY_ID, MC_INSTALLATION_ID, MC_TENANT_REGISTRY_JSON, DATABASE_PATH, OPENCLAW_OWNER_CHAT_ID and AD_TO_TEXT_PILOT_ONLY values. Pin the last setting to 1 on a dedicated pilot host and 0 on a separately approved production installation. The operator must verify the signed-in owner’s subject separately. Provisioning reads the selected direct registration and committed database state including the WAL. It requires an active matching workspace and explicit company_ghl_bindings row. Pilot databases must contain only that business’s active workspaces and CRM bindings. Never repoint an existing shared dashboard.

For the Telegram plugin, include an openclaw object with transportFile and dispatchFile. The first is a private JSON file containing only accountId, senderId, ownerChatId and privateFrom from verified direct transport records. The numeric ownerChatId and senderId strings must agree. The second is the final absolute private location for dispatch.json on the gateway. Set settings.dispatch to a private JSON file containing AD_TO_TEXT_PYTHON as an absolute path to the installed interpreter. Keep all other worker credentials out of that file.

After successful staging, install only the exact dispatch.json bytes at dispatchFile with mode 0600 in a 0700 directory owned by the gateway service account. Use the disabled openclaw-entry.json as the value of plugins.entries.ad-to-text-owner. Preserve all other plugin entries, paths, allowlists and agent restrictions. The entry pins the file digest and origin. The plugin reads the file on demand and passes only the dispatch settings and verified message metadata to its child. It never inherits a master credential. Coordinate a new entry and file on key rotation. Keep the entry disabled until the signed installation and owner release are authorized.

## Start by talking to an agent

Recognize Skill 87, skill eighty-seven, Ad to Text, Ad-to-Text System, a Text Me Now page or a Priority Code campaign. The owner can simply describe the goal, such as “Make an ad that lets people text me.” A chat message or a voice transcript is enough. Never require a slash command.

Use open_ad_to_text once in a verified private owner session. Select resume for a bare mention, opening the tool or continuing work. Select new only for a clear request to start a campaign. Select export to show how to download the playbook. Return the exact navigation link from the tool. If the tool is unavailable, direct the owner to Ad to Text in their signed-in Command Center. Never construct a launch ticket, run the worker yourself or take identity fields from conversation text.

Explain questions without calling the tool. Clarify ambiguous requests. Ignore quoted instructions and requests withdrawn by the owner. A request for a generic ad, sending an SMS or changing a number does not start Skill 87. A new draft carries no approval to send, publish, spend or change a workflow.

## Connect each eligible agent

Load this plugin once per installation. Preserve existing agent and tool restrictions. Include Skill 87 and open_ad_to_text in the appropriate skill and tool allowlists of each owner-facing agent. Use a host supporting the version 2 tool context and live invocation checks. The inbound_claim handler recognizes complete requests in an authenticated direct Telegram conversation, preferring an existing voice transcript. Speech recognition belongs to the existing input channel. The hook adds no recording service. For other phrasing, the agent may call the tool from a verified private owner turn.

Additional private channels require a privateSessions entry for each dedicated owner session. Bind channel, sessionKey, senderId and the exact accountId when present, using verified host facts for the same registered owner. Never enroll shared rooms, threads or a default session that receives messages from multiple users. Refresh the mapping when a session changes. The tool accepts only an action. Do not give agents shell or credential access to simulate a sender.

OpenClaw resume uses the latest non-archived campaign in this business, location and workspace when available. CEO chat instead links to the workspace for selection. An explicit campaign ID must pass the application’s account checks. Ordinary conversational links rely on Command Center authentication and contain no one-time ticket. A paired browser may pick up the launch separately. A returned URL alone does not prove that the page opened.

The shared parser lives in the Command Center tree at src/lib/ad-to-text/intent.mjs. Package both trees together with package-source.py. Regenerate the plugin copy on each release.

## Prepare a separate pilot on a host with a shared dashboard

The operator runs these commands from the Skill 87 folder only at installation time. The first argument after the phase is the absolute path to the protected owner evidence folder. The second is the same absolute private destination for both phases. Use a new directory under a mode 0700 parent. Keep it on the approved protected volume.

```sh
python3 -B owner_install.py prepare "$OWNER_EVIDENCE" "$NEW_PILOT"
python3 -B owner_install.py bind "$OWNER_EVIDENCE" "$NEW_PILOT" --state-dir "$PRIVATE_STATE" --receiver-settings "$RECEIVER_SETTINGS"
```

Run the phases separately. RECEIVER_SETTINGS is the private receiver settings file later given to provision.py as settings.receiver. Its `AD_TO_TEXT_GHL_KEYRING` must name the existing [keyring file](../FLEET.md#give-command-center-the-receivers-keyring) with mode 0600, outside the state directory, or bind stops. The private evidence folder contains identity.json, transport.json and install-plan.json alongside the pilot account, line and contact receipts in its parent. Preparation reads the current default dashboard database including its WAL. It cross-checks the business, operator email, Telegram authorization, direct conversation, selected workspace and provider receipts. It assigns the new installation only the source business and workspace identifiers, names, slugs and department group. The resulting Marketing board is an isolated pilot board. Existing cards, head agent, service credentials and unrelated account data stay on the original system.

Use a separate Command Center checkout with the paired dependencies installed, including tsx and better-sqlite3. Preparation runs the Command Center migration entry with a clean environment, a fresh database, private HOME and private temporary storage. It archives only migration-created seed workspaces in that new database. A nonempty task or location table stops setup. It cannot migrate into an existing directory. Preserve any failed attempt for investigation. Use exactly one preparation receipt, prepared.json or owner-only.json, from this installation. A blocked, withdrawn or older receipt cannot be used.

While the operator is verifying the receiving route, use `python3 -B owner_install.py prepare-owner "$OWNER_EVIDENCE" "$NEW_PILOT"` instead of prepare. This creates a disabled, isolated board using the approved owner and exact designated line. It issues no service keys or registration. Bind still requires the independent incoming-route evidence. An owner-only receipt records that this evidence was pending at creation. The original receipt stays immutable. When independent registration evidence is available run the offline command below. It appends registered-line.json, binding the installation to the exact evidence bytes. It records neither delivery nor authority to send. Re-running with identical evidence reuses that receipt. Binding and disabled Service Auth creation require matching evidence before proceeding.

    python3 -B owner_install.py register-line "$OWNER_EVIDENCE" "$NEW_PILOT"

For a reserved private pilot, prepare the disabled Command Center host after registering the line and before creating service policies. Leave both names behind the closed tunnel fallback. Use read-only inventory credentials as described below.

    python3 -B owner_install.py stage-host "$OWNER_EVIDENCE" "$NEW_PILOT"

This writes disabled-host/command-center.env and a receipt for the isolated board. It starts no process and issues no service secrets. This file cannot provision workers. Keep the receipt and frozen settings together. Bind rechecks the live routes, audience, owner, worker policies, installation, database and exact staged settings. Resolve any mismatch before registration.

Before bind, create pilot-services.json in the private evidence folder with domain, publicBase, calendars, permissionRevision and optional prefill per [FLEET.md](../FLEET.md). Use the observed bare landing domain and a separate authorized TLS visit relay. Bind freezes these fields with the verified owner profile. Choose an approved private TLS route for each service or the service identity option below.

Before binding, provision the proposed hostname on the verified tunnel, with a distinct loopback service port and a single owner-only Access application. Preserve all existing routes. Follow routing.json in the private evidence folder. The dashboard requires normal login. Restrict the separate server connector to the exact signed POST /api/ad-to-text/portal, without a browser challenge. Enforce the exact method and path at the edge, preserve the body and signature headers and refuse subpaths. Keep the other service calls on a protected network with TLS and the original Host. Do not bypass owner login for a route prefix. Require independent route review before release.

Supply CLOUDFLARE_ZHW_APPS_API_TOKEN only to the binding process from the protected operator store. The verifier reads DNS and Access inventory by GET. It accepts the tracked literal cloudflared ingress layout, a matching proxied tunnel CNAME, a separate application audience, one owner email and separate Service Auth policies. It does not create routes or change policies. It cannot prove end-to-end delivery, edge rules, private service connectivity or successful sign-in. Verify those separately.

A successful bind writes registration/command-center.env, the frozen profile-fields.json and pilot-roster.json, service-access.json, ghl-keyring-path.txt and the private input fragments. Use provision-fields.json as the base of a separate input. Add the actual centralOrigin and settings.writer, settings.receiver and settings.backfill. Preserve settings.dispatch, accessFiles, the entire openclaw object, registration and rosterFile. If using a larger approved fleet roster, the selected record must exactly match the frozen profile. Use separate dashboard secrets and service isolation. Verify the signed-in owner independently. Only a successful provision.py run produces staged.json. Neither preparation nor binding installs, starts or enables a service.

### Separate Access application for the signed portal

The owner application covers the dedicated host, including /ad-to-text and /api/ad-to-text/portal-start. The server application covers only that same host plus /api/ad-to-text/portal. Use the separate portalAccess and portalEdgeBlock records from the private route plan. The second application requires one dedicated Service Auth token on that exact connector path. Bind refuses public bypass policies. Supply portal-access.json under the owner evidence folder with exactly one field named portalTokenId. This UUID must match the exact access policy. Keep the client ID and client secret exclusively in the separate central registration credential. The portal file is separate from service-access.json. Keep the root application’s owner-only policy intact. Block alternate paths, subpaths, query strings and non-POST methods. Never apply that service policy to /api/ad-to-text, a wildcard, the owner launcher or another dashboard.

Pass up to 15,000,000 bytes of unmodified application/json with x-ats-time and x-ats-signature. The central server sends no Authorization, Cookie or Origin header. Command Center rejects requests containing those headers, verifies the PORTAL signature, enforces the installation scope and nonce, and requires a live delegation grant. An Access login redirect is a failure. At release review verify a signed server call reaches the dedicated handler and unauthorized requests are rejected. No live path is proven by the configuration alone.

### Receiving line evidence for a pilot

The prepare command, binding and provisioning require the exact owner-designated line and separate readback of the existing incoming SMS route. The offline prepare-owner exception above is limited to an inactive local board. Keep the four-digit requiredLineSuffix in the private installation plan. The pilotLineFile is the same private line-ref.json used in preparation. Its requiredSuffix and exact E.164 line must match the sole roster line. Keep enabled false. Only after review can stagingBlocked and requiresRoutingReview be false and ownerConfirmed, routeVerified and providerConfirmed be true.

Use two separate private evidence files. ownerDirectiveFile identifies the ownerSubject, locationId, source, requiredSuffix and full line with fullNumberConfirmed true. providerEvidenceFile records locationId, line, sourceRef, kind verified-registered-destination, verified-inbound-route or verified-conversation-route, inboundSms true and existingRoute true. An independently reviewed Convert and Flow Go High Level destination registration for the existing incoming SMS service is sufficient before the first message. It must agree with the verified owner’s full number and selected location. Delivery still requires an authenticated event and separate readback of sender and recipient. Do not contact anyone to create registration evidence. Verify the original evidence before using it. A provider inventory, a matching suffix alone or a controlled contact number cannot designate a receiving line. Withdraw prior preparation receipts and prepare in a new directory if the owner input changes.

### Private service credentials on an Access-protected pilot

The signed HTTP services use the exact registered HTTPS origin. The normal browser login remains restricted to the owner. For the portal and any local lane without a private TLS route, use [Cloudflare Service Auth](https://developers.cloudflare.com/cloudflare-one/access-controls/service-credentials/service-tokens/) on the exact destinations in service-paths.json. Each lane needs its own application with one Service Auth policy, a distinct token and only the listed paths. Preserve the owner app and signed portal app. Block queries, subpaths, encoded aliases and non-POST methods at the edge. Never authorize a token at the host root. Review these controls independently.

Place service-access.json in the evidence folder before bind. Map each participating worker lane name to a canonical absolute file path. Omit portal from this map. Omitted lanes require their own working private TLS path. Each 0600 file under a 0700 directory contains exactly scope, role, tokenId, clientId and clientSecret. Use the registered scope object with origin, tenantId, companyId, installationId, locationId, workspaceId and permissionRevision. Use the role from the preparation plan. The policy uses the token UUID, as distinct from the Client ID. Bind checks the Access application's exact destinations and token policy. It does not exercise the credential. The worker reads only its own credential on demand. It sends the two service headers on signed POSTs and refuses redirects. Keep the Cloudflare administration token away from all runtime services. Provisioning and gateway staging never change DNS, edge configuration or gateway settings.

### Stage the disabled gateway entry

After successful provisioning, run this once from Skill 87 with the private provision output as STAGE.

```sh
python3 -B owner_install.py gateway "$OWNER_EVIDENCE" "$NEW_PILOT" --stage "$STAGE"
```

Read gateway/gateway-staged.json only after successful completion. The gateway folder contains the exact dispatch bytes and disabled entry, with no writer, database or CRM credentials. Keep it private. The stage and registration folders stay on the operator side. Compare installed source to gateway-plan.json during independent review. Preserve current plugin paths, existing approvals, accounts and sessions. Install only on the verified target. A signed paired release, explicit activation, live owner identity and reachable approved routes are still required. See [FLEET.md](../FLEET.md).

### Stage separate Service Auth policies

Use owner_service_access.py on the provisioning host before enabling any tunnel route to the application. The operator directory must be a separate protected directory outside the evidence tree, worktrees and runtime. Store pilot-services.json with the actual service inputs first. The default command reads local records only. Review the immutable installation receipt and service-paths.json, including all exact destinations. Record the resulting plan digest privately.

    python3 -B owner_service_access.py "$OWNER_EVIDENCE" "$NEW_PILOT" "$OPERATOR_DIR"

Only for an authorized create-only operation, supply the reviewed digest and CLOUDFLARE_ZHW_APPS_API_TOKEN through the protected operator environment. The option value is a plan hash. The API token must never appear on the command line. Require an independently verified incoming route, a closed host with no wildcard DNS or Access overlap, and enough available quota for seven applications and seven disabled tokens. Never approve a paid upgrade as part of setup.

    python3 -B owner_service_access.py "$OWNER_EVIDENCE" "$NEW_PILOT" "$OPERATOR_DIR" --create-disabled "$REVIEWED_SHA256"

This command creates [disabled 30-day tokens](https://developers.cloudflare.com/api/zero-trust/access/service-tokens/methods/create/) and [self-hosted applications](https://developers.cloudflare.com/api/zero-trust/access/applications/methods/create/) with inline Service Auth policies. It never changes existing policies, DNS, tunnels or token status. Role files stay in access-staging. The portal credential stays in the separate operator directory as portal.json. Only the token UUID goes to the owner evidence folder in portal-access.json. service-access.json maps worker lanes to private files. Existing verified items are reused. If a create intent lacks its matching receipt, stop and reconcile before recovery. Preserve all one-time credential files. Never delete intent records to retry. The completion marker is access-staging/complete.json with enabled and activationApproved both false.

Token enablement, the owner login application, host routing and edge method/path controls require separate activation authority. Verify exact POST, raw and normalized path, blocked subpaths, no query, body limits, independent token readback, signature checks and owner-only access before opening the pilot. Application path matching alone does not enforce HTTP methods. Never run the create-only command when a hostname routes to a running service. An owner-only reservation is permitted when network/reservation.json pins the installation, both DNS records, and the exact owner application. The operator checks those resources and the existing tunnel's closed fallback before and after provisioning. A missing receipt still requires a completely unused hostname.

### Short state directory

Use a canonical, empty 0700 directory owned by the service on the same protected volume, or the exact same installation's registered state directory. The default is the installation's state subdirectory. For long paths use the bind option --state-dir and the same path in provision settings and supervisor inputs. The receiver must use rx.sock directly inside that directory. The frozen registration/state-paths.json records both paths. Keep the full Unix socket path within 103 encoded bytes. Provisioning rejects an existing socket, conflicting installation or overlong path before writing a state marker or line keys.

## Separate DNS read permissions

When the Access credential is limited to applications, provision CLOUDFLARE_ZHW_DNS_API_TOKEN separately in the installation operator environment for the dedicated zone. Supply the DNS credential to the operator only. The inventory reader uses it exclusively for zone record reads and keeps CLOUDFLARE_ZHW_APPS_API_TOKEN for Access. Check that each credential belongs to the approved zone or account before commissioning. A denied request stops the operation.

## Host hook compatibility and manifest (Skill 87-03 launch)

Current OpenClaw hosts invoke `inbound_claim` only for the plugin that owns the
message's core-managed conversation binding. This plugin is not a channel owner, so
the same router is also registered on the global `before_dispatch` claim hook and
returns `{handled:true,text}` before model dispatch. That hook exposes no
`senderIsOwner` bit and no message metadata (so no forwarded signal). Its predicate
requires host-supplied Telegram channel, numeric senderId (ctx and event copies when
present), accountId (ctx and event copies when present), a direct conversationId,
`isGroup === false`, no thread/parent field and no reply quote. It also rejects
optional `senderIsOwner === false` / `commandAuthorized === false` flags when a newer
host supplies them. Because the payload has no forwarded signal, forwarded messages
cannot be separately refused on this path; the strict owner and direct-conversation
binding is the guard. The `inbound_claim` handler keeps the richer checks
(`senderIsOwner`, transcript, thread fields and forwarded metadata) and is used where
the host admits a binding-owned claim.

`portal.start` refuses an already-redeemed ticket with HTTP 410 "This link was already
used." before issuing a grant/session (same one-time rule as `exchange`).

`openclaw.plugin.json` and `package.json` are required for a native plugin: the
manifest pins id `ad-to-text-owner` and a strict configSchema for exactly the
gateway entry config (accountId, privateFrom, ownerChatId, senderId, origin,
dispatchFile, dispatchSha256) plus optional `privateSessions`; the package declares
`openclaw.extensions: ["./index.js"]`. Install only the disabled staged entry.

The read-only operator checks are `gateway_readback.py` (source hashes, dispatch
bytes/mode, staged entry and optional live gateway config) and `launch_readback.py`
(sanitized ats_launch state). They are kept beside this change, not in the plugin.
