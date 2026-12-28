# Private pilot setup scope

Use this operator command after the isolated board, registered destination and disabled host reservation have been prepared. It records the owner's direction to prepare one account, one existing line, one controlled contact and one connected landing domain. It grants no CRM operations. It does not start a service, connect to the provider, publish, send, change phone settings or authorize release.

## Required observations

Keep the private evidence tree outside application files and Git. Use canonical absolute paths, private directories with mode 0700 and files with mode 0600. The operator must already have checked both the owner's instruction and the current location's connected domain record. A branded link, DNS reservation, relative URL or domain ID alone cannot establish this connection.

Supply the location observation as a private JSON object. Include the exact locationId, domain as a lowercase bare hostname, connected set to the JSON boolean true, evidenceRef pointing to the retained observation, and observedAt as an ISO 8601 timestamp with a time zone. Keep tokens and contact contents out of the evidence and references. Preserve the entire original record. Optional fields are included in the observation digest.

Run from the installed Skill 87 directory. OWNER is the protected owner folder containing identity.json, install-plan.json and isolated-owner. Its parent contains account.json, contact-ref.json, line-ref.json and service-inputs/provision.partial.json. Use the owner's specific instruction reference as DECISION_REF. References must be printable nonempty text of up to 512 characters.

```sh
python3 -B pilot_scope.py "$OWNER" --domain "$DOMAIN" \
  --observation "$OBSERVATION" --owner-decision-ref "$DECISION_REF"
```

The command rechecks local owner, account, board, contact, destination and host evidence. It checks the domain against the operator's observation. The operator remains responsible for the authenticity and currency of the underlying evidence. The command writes pilot-scope.json first, then pilot-services.json. The latter holds domain, publicBase, calendars as an empty list and permissionRevision. This pilot has no booking path. Keep both files private.

The revision is `setup-` followed by the SHA-256 digest of the receipt excluding permissionRevision, using recursively sorted JSON keys, UTF-8, literal Unicode and compact separators. Identical evidence produces the same pair. A missing services file can be completed from an identical receipt. Conflicting or orphaned files stop setup. A digest identifies the record and confers no authority to execute anything. A setup revision cannot be released. The owner decision covers private preparation only. Recheck consent separately before any live contact.

## Prepare the isolated visitor route

Use the same protected OWNER folder and original OBSERVATION file used above. Complete this step while the pilot host is disabled and before binding live worker roles.

```sh
python3 -B pilot_edge.py "$OWNER" "$OWNER/isolated-owner/visitor-edge" --observation "$OBSERVATION"
```

The command rebuilds the scoped receipt from local evidence, checks the exact disabled host configuration and compares the planned loopback ports and hosts with the reserved ingress fragment. It requires a new private destination. It reads no service credential, makes no provider call and starts nothing. A changed observation, grant, reservation, host or port requires reconciliation.

Retain visitor-edge.json as the final planning receipt. The two supporting files are ingress.yaml.disabled, the visitor-only fragment already represented in the combined reservation, and visit-settings.disabled.json, a credential-free reference for comparison with later provisioned settings. Do not append a duplicate route or supply this reference as a service environment. Leave all files disabled. Use [SERVICES.md](SERVICES.md) for the separate operator review and approved configuration after a real grant replaces the setup revision.

## Replacing the setup scope

1. Keep the pilot disabled and intake closed. Preserve a private, read-only copy of the exact scope and services pair, domain evidence, reference to the owner decision, board and reservation receipts and any staged registration, Access or role files. Record the old revision and archive path. Retain credentials only in the protected operator store. Preserve journal and state volumes in place.
2. Obtain the reviewed operation grant for the same verified installation, business, location, destination and contact. Check the actual connection, method, schema and evidence for every operation under [crm/README.md](crm/README.md). Require the precise new revision, consent and separate release decision. Never strip the setup prefix, reuse the setup digest, infer booking URLs or promote a denied operation.
3. In a fresh protected staging area prepare the new services input from that grant. Preserve the prior pair together before replacing either file in the disabled owner folder. Keep an audit record linking old and new revisions. Stop on an identity mismatch or existing pending writes. Reconcile all existing bindings and disabled Access resources before creating replacements. A changed permission revision invalidates prior service scopes, captures and keys. Reissue those credentials through the authorized operator process and preserve each old receipt. Never edit the revision in an existing credential.
4. Bind needs `--receiver-settings` with the private receiver settings so the launcher can give Command Center the [verification keyring](FLEET.md#give-command-center-the-receivers-keyring). Follow [FLEET.md](FLEET.md) for a fresh verified bind, staging, independent review and signed release. Register or rotate the exact new packet. If a step fails, keep intake closed, retain the incomplete attempt separately and restore the prior disabled pair and matching configuration only after reconciliation. The prior setup receipt cannot authorize a live rollback.

## Repeat entry for one test contact

When the operation grant explicitly permits a fresh start on each new matching text, put `"pilotEveryMessage": true` in the new reviewed services input for the single-contact pilot. Keep the original owner identity and setup receipts unchanged. Both service planning and owner binding check the same profile. The campaign must also select `pilot-every-message`. Repeated delivery of the same message remains ineligible. This option grants no permission to publish, send or change an existing phone configuration.

## Offline reviewed-input compiler

`pilot_grant.py` prepares a **candidate only** in a new protected directory. It never replaces the setup pair, calls a provider, creates credentials, authorizes a release or sends a message. The single-contact restart commissioning paths revalidate the reviewed grant, its evidence bindings and expiry before disabled Access issuance, bind and provisioning. Generation-time checks alone are insufficient; the operator must keep evidence current and independently verify it. Operator-supplied `approved` or `permitted` flags and evidence references are assertions, not proof; an authorized reviewer must independently establish their authenticity.

With real, separately retained inputs in private mode-0600 files and a new destination under a mode-0700 directory outside the owner folder, run:

```sh
python3 -B pilot_grant.py "$OWNER" "$DOMAIN_OBSERVATION" "$PERMISSIONS" "$ROUTES" "$DECISION" "$NEW_REVIEW_DIRECTORY"
```

The command rechecks the frozen owner preparation, line receipt, setup pair, disabled host and observed domain, and requires the exact campaign ID and revision to be an existing draft in the isolated board. It uses the actual `pilot_permissions.reconcile` account-permission evidence and the connector's `supported_routes` contract. It fails closed unless every required operation has a matching method, permission, real evidence and schema references and fresh timestamps. Observations expire no more than 24 hours after their observation; the independent managed-user observation is limited to 30 minutes, and the grant expiry is capped accordingly. No setup revision is promoted.

The permission input uses schema `ats.pilot-permissions-input.v1` and contains `evidenceRef`, Unix-second integer `observedAt` and `expiresAt`, and the independently observed `location`, `principal`, `user`, `independent` and controlled `pilot` objects consumed by `pilot_permissions.reconcile`. It contains no API credential or messages. The routes evidence uses `ats.pilot-routes-evidence.v1`, `reviewed: true`, `evidenceRef`, `observedAt`, `expiresAt`, and `routes`. Its routes object uses the connector contract's exact campaign scope, installation ID, permission revision, connection reference, methods and operations; each of the 15 operations also supplies its own `observedAt` and `expiresAt`. Unknown or unavailable operations cannot be marked permitted.

The `ats.pilot-owner-decision.v1` record binds the exact tenant, installation, company, workspace, location, owner, campaign ID and revision, one controlled `contactId`, existing `receivingNumber`, and the same `permissionRevision`. It carries `approved`, `pilotOnly`, `consentConfirmed` and `restartEveryMatchingText` as true, independently retained `decisionRef` and `consentRef`, fresh integer `observedAt` and `expiresAt`, and `routeEvidenceSha256` computed with `pilot_scope.digest` over the exact routes evidence. The separate source evidence must establish each assertion; the command does not contact the owner or verify consent on its own. This decision grants neither publishing nor message sending.

On success `grant.json` retains evidence digests, the shortest expiry, exact scope and disabled/release-false/sending-false flags; `pilot-services.json` is the corresponding candidate. The directory also holds the exact private permissions, routes and decision inputs so consumers can recompute them. Retain the original evidence privately. If output is partial, preserve and reconcile it; do not adopt a partial directory. Existing setup files and live settings remain unchanged. Campaign approval, provider readback, service authentication, independent review and a separate release remain required.


For this reviewed single-contact restart path, after independent review and preservation of the setup pair, provide a private `pilot-grant-path.json` in the owner evidence folder containing exactly `{"directory":"/absolute/private/review-directory"}` and use the identical reviewed `pilot-services.json` under the documented controlled setup replacement procedure. Do not copy an expired candidate. The Access plan digest binds the grant digest; a changed grant requires a new plan review. Binding pins the grant directory, board directory and digest in `provision-fields.json`. Provisioning repeats validation, requires the frozen digest and rechecks the draft revision. A candidate expires no later than 30 minutes after the independent managed-user observation; refresh evidence rather than changing timestamps. These commissioning checks do not themselves expire a running service or replace provider-side authorization, recipient consent checks, approvals, or a separate release decision.

## Operator evidence assembler and exact owner decision request

`pilot_evidence.py` is the offline operator command that assembles the reviewed inputs so the
operator does not have to hand-write the 15 operation records or the decision. It does not
approve anything: it validates operator-supplied observations through the original
`pilot_permissions.reconcile`, `crm.routes.supported_routes` and `pilot_grant.compile_grant`
checks. An operator assertion is still an assertion, not proof of authenticity.

Three capture files are the only operator inputs:

* **Permission** (`permissions.json`) — schema `ats.pilot-permissions-input.v1` as described
  above: `evidenceRef`, integer `observedAt`/`expiresAt`, and the independently observed
  `location`, `principal`, `user`, `independent` and controlled `pilot` objects. The assembler
  derives the permission revision from `pilot_permissions.reconcile`, not from input.
* **Route/schema capture** (`routes-capture.json`) — schema `ats.pilot-routes-capture.v1` with
  `schema`, `reviewed`, `evidenceRef`, integer `observedAt`/`expiresAt`, a non-secret
  `connectionRef`, `methods` for `agentApi`, `agentActionsApi` and `workflowApi` (each exactly
  `v3` or `managed`; optional `workflowDriver: skill44-draft` only with `workflowApi: managed`),
  and `operations` holding **exactly the 15 scoped operation records** from `crm.routes.ROUTES`
  (`agentApi.search` … `workflowApi.status`). Each record holds `evidenceRef`, `schemaRef`,
  `permitted`, `observedAt` and `expiresAt`; the record method is written from its family
  `methods` value. `reviewed: true` and each `permitted: true` must come from the actual
  independent review and current provider entitlement. The assembler writes the exact
  `ats.pilot-routes-evidence.v1` object with `scope`, `permissionRevision` and `installationId`
  derived from the frozen owner context and the one existing Draft campaign. Extra operations,
  an unreviewed capture and a non-permitted operation are refused by name.
* **Owner decision capture** (`decision-capture.json`) — schema
  `ats.pilot-owner-decision-capture.v1` with the owner's own explicit JSON `true` values for
  `approved`, `consentConfirmed` and `restartEveryMatchingText`, the separately retained
  `decisionRef` and `consentRef`, and integer `observedAt`/`expiresAt`. The bound fields
  (tenant, installation, scope, contact, receiving number, `permissionRevision`,
  `routeEvidenceSha256`, `campaignRevision`) are filled by the assembler and **must be echoed
  in the capture**: copy all 12 from `decisionRequest.bound` /
  `decisionCaptureTemplate`. Each required echo (`ownerSubject`, `installationId`,
  `tenantId`, `companyId`, `workspaceId`, `locationId`, `contactId`, `receivingNumber`,
  `campaignId`, `campaignRevision`, `permissionRevision`, `routeEvidenceSha256`) must be
  present and equal; an omitted or different echo is refused by field name, so a bare or
  stale capture is never auto-bound to the current scope. Missing or non-true booleans
  block. The assembler never records an owner decision on its own.

Run from the installed Skill 87 `onb` directory, with `python3 -B`:

```sh
python3 -B pilot_evidence.py request "$OWNER" --domain-observation "$OBSERVATION" \
  --out "$PRIVATE/pilot-evidence-request.json"

python3 -B pilot_evidence.py status "$OWNER" --domain-observation "$OBSERVATION" \
  --permissions "$PERMISSIONS" --routes "$ROUTES" --decision "$DECISION"

python3 -B pilot_evidence.py assemble "$OWNER" --domain-observation "$OBSERVATION" \
  --permissions "$PERMISSIONS" --routes "$ROUTES" --decision "$DECISION" \
  --out-dir "$NEW_INPUT_DIR" [--stage "$NEW_REVIEW_DIRECTORY"] [--campaign-id "$CAMPAIGN_ID"]
```

`request` reads only the frozen owner context and the isolated board and prints the complete
operator capture request: exact scope, required scopes and flags, the nested permission
`requiredFieldTree` / `requiredFieldPaths` (including `independent.matchedSessionUser`,
`independent.locationInRoles` and `user.roles.locationIds`), the required independent
booleans and arrays, all 15 operation keys, freshness limits and bound decision fields.
`status` classifies each missing or unusable item separately as `absent`, `expired`,
`invalid` or `blocked` `{field, detail}` objects (expired detail names the age limit or
boundary); once permission and route evidence
are current it also emits `decisionRequest`, the exact bound
`ats.pilot-owner-decision-request.v1` and a decision-capture template whose owner fields are
`null`. `assemble` writes `permissions.json`, `routes.json` and `decision.json` into a new
private directory after `compile_grant` accepts them; with `--stage` it then calls the unchanged
`pilot_grant.stage` into a new review directory. It exits 2 with the diagnostics when evidence
is not ready. A missing Draft campaign, or more than one Draft campaign without `--campaign-id`,
is refused rather than guessed.

Absent and expired are different: absent fields or records must be captured; expired fields must
be freshly observed rather than have timestamps edited. The independent managed-user observation
is limited to 30 minutes, and all other evidence to 24 hours at assembly time. The 15-operation
inventory is now exact: `crm.routes.supported_routes` requires all 15 records and rejects
unknown extras, and `compile_grant` refuses a grant whose shortest expiry already arrived.
Evidence authenticity still belongs to the operator and the independent reviewer; these
commands make no provider call.

The operator CLI has no clock override: `request`, `status` and `assemble` always use
the current wall-clock time (`--now` is rejected). Deterministic self-tests call the
functions directly with `now=` instead.
