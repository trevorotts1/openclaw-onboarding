# Supervised deployment

Generate definitions with supervisor.py only on the authorized client. The tool starts nothing. Supply a JSON object on standard input with python (absolute interpreter), stateDir (private state root), destination (new private directory), installationKey (unique non-secret label) and envFiles mapping writer, visits, receiver and backfill to four absolute private environment paths. Use an isolated supervisor for this installation. Do not place credentials in the generated process definition or inherited supervisor environment.

Use [FLEET.md](FLEET.md) to produce separate JSON objects of string values. The launcher drops inherited settings. The service scope covers CC_PUBLIC_URL, AD_TO_TEXT_TENANT_ID, AD_TO_TEXT_COMPANY_ID, AD_TO_TEXT_LOCATION_ID, AD_TO_TEXT_WORKSPACE_ID, AD_TO_TEXT_INSTALLATION_ID and AD_TO_TEXT_CRM_PERMISSION_REVISION. Every signed request binds the action, timestamp, fresh nonce, scope and exact body. Keep clocks synchronized. Command Center alone holds AD_TO_TEXT_SERVICE_KEYS and the internal launch signing key. Keep the Command Center master token out of every Skill 87 process. Command Center also needs the path of the receiver's verification keyring, `AD_TO_TEXT_GHL_KEYRING`. See [FLEET.md](FLEET.md#give-command-center-the-receivers-keyring).

| Process | Exclusive signing key | Access |
|---|---|---|
| writer | AD_TO_TEXT_WRITER_SECRET | Lease, progress, approvals already granted, page evidence, approved art, deployment and internal notices |
| visits | AD_TO_TEXT_VISIT_SECRET | Exact landing origin and visit endpoint only |
| receiver | AD_TO_TEXT_EVENT_SECRET | Verified live SMS and confirmed outcomes |
| backfill | AD_TO_TEXT_HISTORY_SECRET | Historical records and sync cursor only |
| dispatch | AD_TO_TEXT_DISPATCH_SECRET | Owner launch and acknowledgment lookup in OpenClaw |
| review | AD_TO_TEXT_REVIEW_SECRET | Independent certification and returned transfer review |

Use only the first four under this supervisor. Give OpenClaw only dispatch.json and the installed interpreter path for this feature. Give review.json only to the independent reviewer. Keep the release signing key offline. Put protected role files outside app-readable and public directories. Use dedicated operating-system service identities or isolation where local processes are mutually untrusted. File mode alone cannot isolate processes sharing a system user.

The writer needs the existing Skill 6 environment including AD_TO_TEXT_CHROME_PROFILE, GHL_MANAGED_CDP_URL, GHL_BROWSER_LOCK_DIR, LAUNCH_APPROVAL_STORE, AD_TO_TEXT_CRM_CAPTURE_REGISTRY and AD_TO_TEXT_GUARD_URL ending in /v1/guard. See crm/README.md. Give the workflow its credential through a managed connection. Never give the writer the receiver's guard secret. Configure dedicated private temporary storage and the exact allowed location in the worker environment.

Keep the visit relay on loopback with its own restricted service. Terminate TLS at the edge. Allow only the exact public POST route with origin, rate, body and timeout limits. The relay must reach the registered Command Center origin over HTTPS. For Access-protected hosts route only signed service POSTs via a trusted private network to that same origin. Preserve the original Host, strip public credentials and keep all owner routes behind the usual sign-in. No browser cookie, Authorization header or Origin header belongs on service calls.

Use [EVENTS.md](EVENTS.md) for the receiver socket, signed source, guard, retention and independent reader. Monitor the four service identities, private status counts, daily cursor freshness and durable write receipts. On interruption close intake, reconnect the state volume and reconcile previous writes before restarting the affected worker. Never clear a journal to restart a stalled action. The receiver still stores a signed STOP when its route is switched off, past expiresAt or not observed for 24 hours, and hands it to Command Center to observe only; no other text uses such a route. Keep the entry in the route file: a STOP for a line that no entry names is not handed on, and if the post to Command Center fails or is refused with an error the row stays `stop` and is retried.

## Keep a route answering

A route entry stops being claimed 23 hours after it is stamped. `route_keep.py` stamps it again, one campaign per command, only while the entry is enabled and Command Center's own record still has that campaign live at the same revision with enrollment open. Pause, stop, archive and a new revision leave the file untouched, so the entry runs out. It never enables an entry and changes only `observedAt` and `expiresAt`.

Schedule it every hour with the host's scheduler, after the campaign is published, with absolute paths, under the receiver's service account:

```
17 * * * * /ABSOLUTE/python3 -B /ABSOLUTE/87-ad-to-text-system/route_keep.py /ABSOLUTE/receiver.json /ABSOLUTE/command-center.db CAMPAIGN_ID
```

The second path is the Command Center database (its `DATABASE_PATH`), opened read only, so this runs on the box that holds it. The command prints `renewed` and exits 0, or prints `disabled`, `not-live` or `changed` and exits 1 without writing; any other failure also writes nothing. Alert on repeated non-zero exits: a live campaign stops answering 23 hours after its last renewal. The box, Command Center, the receiver, its front door and the sending line must all stay up as well. A campaign on a private source also needs that source to keep answering.

After editing the routes file by hand, read it back: an hourly run that lands in the same instant as the save can replace it.

## Dedicated visitor relay

The public visitor hostname serves one business. Use an unused, proxied hostname separate from the landing page, Command Center, the central app and every other installation. The dedicated Cloudflare Tunnel hostname forwards to the visits process on **127.0.0.1 only**. Keep the machine and loopback namespace private to the trusted connector and service identities. The relay trusts the tunnel to supply the genuine client address and HTTPS indicator. Never publish its port or route other apps through it.

1. Use the approved profile's bare landing domain and HTTPS publicBase ending in `/api/ad-to-text`. Provisioning derives the exact public host and landing origin. To change the default loopback port 8763, use an optional private `settings.visits` file with `{"AD_TO_TEXT_RELAY_PORT":"18763"}` or another available port. Confirm the port is reserved for this installation and absent from all other ingress rules. Never set a host override in this file.
2. In the protected operator environment use the same complete provisioning input as [FLEET.md](FLEET.md). Run `python3 -B relay_edge.py INPUT NEW_PRIVATE_DIRECTORY --command-port PORT` with absolute paths and the actual Command Center port. This writes only `visitor-edge.json` and `ingress.yaml.disabled` in a fresh private folder. The second file is a two-line fragment for a locally managed tunnel. Neither file registers a hostname or enables a service. Keep the approved host, port and origin matched to the provisioned visits role. Rebuild the plan if any change.
3. At separately authorized cutover, review the dedicated hostname, DNS ownership, certificate, port, tunnel destination and existing routes first. Use the exact hostname fragment above the final deny rule. Preserve Host and the original request target. Require HTTPS at the public edge and authenticated tunnel transport. Block all requests except **POST /api/ad-to-text/visits** with no query, the exact approved Origin and at most 512 bytes. Disable path rewrites, caching and redirects for this host. Keep private role policies and the signed Command Center endpoint separate. No owner sign-in bypass or credentials belong on the public hostname.
4. Require the tunnel to supply one CF-Connecting-IP and one X-Forwarded-Proto set to https. The relay rejects credential headers, transfer encodings, missing or conflicting lengths and alternate paths. The page sends UTF-8 JSON as a simple text/plain POST with credentials omitted. Only visitScope, code, kind and eventId are accepted. The signed visit call includes the approved origin as data. It never forwards browser headers or addresses. Origin is a browser safeguard. Command Center still validates campaign attribution. Visitor events cannot activate an SMS workflow.
5. The relay permits 16 concurrent connections, a three-second request read deadline and a five-second upstream socket timeout. A rolling ten-second limit allows 12 requests per IPv4 address or IPv6 /64 and 120 per installation. Apply upstream traffic controls before the tunnel as well. Keep request bodies and headers out of logs. A failed measurement must never block the visitor from opening the text composer.

After complete assembly, run the deferred relay suite. During isolated review confirm a real phone's view and tap, the CORS response, TLS and tunnel metadata, invalid requests, limits and continued owner-route protection. Keep the public route closed until approved. To roll back, remove only this visitor hostname's exposure and stop its visits process. Preserve the registered Command Center and all unrelated routes.
