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
4. Follow [FLEET.md](FLEET.md) for a fresh verified bind, staging, independent review and signed release. Register or rotate the exact new packet. If a step fails, keep intake closed, retain the incomplete attempt separately and restore the prior disabled pair and matching configuration only after reconciliation. The prior setup receipt cannot authorize a live rollback.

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
