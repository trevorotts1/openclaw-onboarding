# SOP-PODCAST-02: PODCAST CLIENT ONBOARDING (per-client setup and go-live)

**Cluster:** Podcast-Craft Rules (`universal-sops/podcast-craft/`)
**Master authority:** `project-prds/podcast-engine/PRD.md` Sections 3, 5 (Step 0), 14, 15 + `design/webhook-design.md` Section 8 + `design/cloudflare-design.md` Section 5 + `design/ghl-design.md` Sections 2, 3, 5
**Owning role:** Operator. Every step here is operator-driven and runs on the client's OWN box against the client's OWN credentials. The client is never messaged by this SOP; the one welcome message carrying the dashboard link is sent by the standard Convert and Flow onboarding workflow, not by the engine.
**Enforcement pointer (binding):** `58-podcast-production-engine/scripts/provision-podcast-client.sh` and its pass gate (Cloudflare 302-to-Access check, a signed test POST accepted on the hook, the smoke-test cron fired once); `58-podcast-production-engine/scripts/verify-t1-t9.sh`, the T1 to T9 onboarding verification executable, which must be EXECUTED and OBSERVED (through the real public URL for T9), never asserted; and `58-podcast-production-engine/scripts/ghl_credential_gate.py` in full mode, whose exit codes (0 pass, 2 credential missing, 3 isolation violation, 4 required custom fields missing, 5 rate floor not met) gate whether the client may go live. The state schema is created by `58-podcast-production-engine/scripts/podcast_state.py init`. No pass, no go-live. Section 2.9 (Facebook-ads workflow activation, timing-deferred per client) is enforced by `58-podcast-production-engine/scripts/activate-podcast-fb-workflows.py` plus its repo QC gate `58-podcast-production-engine/scripts/guard-runbook-fb-activation-checklist.py`, which fails closed if this checklist item ever drifts out of this SOP.
**Stage:** Runs once per client, after the AI Workforce Interview gate and as part of podcast engine enablement.

---

## 0. WHY THIS SOP EXISTS, AND THE GATES

Onboarding is where isolation, funding, and reachability are proven BEFORE any episode depends on them. A false "onboarded" produces a client whose first real submission dies mid-publish or, worse, writes into the wrong tenant. Every checkpoint below has a script and an exit code, so onboarding is observed, not claimed. Independent verification rule: onboarding is not done until the T1 to T9 table has actually been executed and observed, end to end, on that client's box, with results noted in the setup record.

All credentials are documented by LABEL and LOCATION only; verification is always SET or NOT SET plus a behavior probe. No value is ever printed, echoed, grepped into a report, or pasted into chat. All credentials are the NAMED CLIENT'S OWN accounts; no operator, shared, agency, or other-client credential ever substitutes. Config writes run as the correct runtime user (the node user on Docker boxes), never root, because a root-owned config freezes the gateway.

## 1. PRECONDITIONS

1. The AI Workforce Interview gate is complete for this client (Command Center provisioning is downstream of that interview by design).
2. The podcast department already exists on the universal floor (id `podcast`); onboarding WIRES this client's box into it and never creates a duplicate.
3. A per-client slug is chosen (lowercase, dash-separated, stable for the life of the client), used everywhere below as `<slug>`. The repo is fleet-wide: no real client name, hostname, or identifier is ever written into any repo file; `<slug>` is a provision-time placeholder resolved on the box.

## 2. THE ONBOARDING SEQUENCE

### 2.1 Credential gate, full mode (before anything else touches Convert and Flow)

Run `ghl_credential_gate.py --client <slug> --expected-location-id <id> --state-dir <dir> --mode full --check-fields --json`. It resolves the Location Private Integration Token (prefix `pit-`) through the full alias set and the ENV-CHECK-BEFORE-FAIL sequence (live gateway process environment first, then every env-store file, then `openclaw.json` both `env.vars.<KEY>` and root `env.<KEY>`, then `auth-profiles.json`, then a filename-only `grep -ril 'pit-'` sweep), proves the token pairs against the Location with a live `GET /locations/{id}`, computes and checks the anti-commingling fingerprint, runs the custom-field smoke test (every REQUIRED key present, exact match, including the double underscore in `podcast_survey__additional_info`), and checks the rate floor. Exit handling: 0 proceed; 2 the credential is genuinely missing everywhere (fix the env store, never guess); 3 isolation violation (pairing mismatch or commingling: HARD ABORT plus founder alert, never proceed); 4 required custom fields missing (route the client to support to install the snapshot; never create the standardized fields silently); 5 rate floor not met (queue and retry). Confirm the client's OWN Fish Audio key and `reference_id`, Kie.ai key, and Ollama Cloud or OpenRouter key are SET in the same run's scope, and confirm the client's Podbean Channel ID (podcast_id) is captured plus the n8n Podbean broker is reachable (or, on the operator's own box, the shared Podbean app is present) - the Podbean OAuth app client_id/client_secret are BlackCEO's single shared app and are NEVER asked from the client (labels and locations recorded, values never printed).

### 2.2 Webhook route and secret

Generate the route secret with `openssl rand -hex 32`; write it to the client's env store as `PODCAST_INTAKE_HOOK_SECRET` (verify SET in the LIVE process environment, not just in a file), or to `~/.openclaw/secrets/podcast-intake.secret` mode 0600 owned by the runtime user. Then run, as the runtime user and never as root:

    58-podcast-production-engine/scripts/register-podcast-hook.sh --client-slug <slug>

It writes BOTH surfaces of the intake contract in one idempotent pass, and it is the only supported way to write them:

1. **The TaskFlow control surface** (the Webhooks plugin route): id `podcast-intake-<slug>`, bound sessionKey `podcast:intake:<slug>` (owned by this client's podcast department agent), SecretRef `source: env` pointing at `PODCAST_INTAKE_HOOK_SECRET`, at `plugins.entries.webhooks.config.routes`. This route is driven from INSIDE the podcast agent's own turn and accepts only a `{"action":"create_flow", ...}` envelope. The upstream survey sender must never post here.
2. **The gateway hook mapping** (the trigger the upstream sender actually posts to): `hooks.mappings[]` id `podcast-intake-<slug>`, `match.path` `podcast-intake-<slug>`, `action: agent`, `agentId` the podcast department agent, `sessionKey` `podcast:intake:<slug>`, `sessionMode: persistent`, `wakeMode: now`, `deliver: false`, `allowUnsafeExternalContent: false`, plus a deterministic `messageTemplate`. Without this mapping a submission lands, the ledger records `received`, and nothing ever advances.

The same run enables the gateway hooks ingress and, when the box has no `hooks.token` yet, points it at the SAME env label as the route SecretRef (`${PODCAST_INTAKE_HOOK_SECRET}`), so onboarding manages ONE secret for both surfaces. When `hooks.token` is ALREADY set by another integration it is NEVER overwritten; the registrar says so in its output, and the upstream sender must then carry that existing box token instead. Recorded trade-off: the hooks token is box-wide, bounded by `hooks.allowedAgentIds` and `hooks.allowedSessionKeyPrefixes`, which the registrar keeps as tight as the box's other integrations allow.

Prove the write with `register-podcast-hook.sh --verify --client-slug <slug>` (read-only, exit 0 PASS / 2 FAIL); it is the same read-back `provision-podcast-client.sh` gates activation on. The registrar also runs `openclaw config validate` and restores its own backup if the merged config is rejected. Apply per the box's restart doctrine (Mac: the kickstart-then-stop sequence; VPS: compose recreate so env changes load), then confirm the gateway is healthy. The plaintext secret transits no chat, no document, no repo, no log.

### 2.3 Cloudflare provisioning

Run `provision-podcast-client.sh <slug> <client-email(s)> <timezone>`. It discovers the client's ONE existing named tunnel and its config mode via the Cloudflare API (never guesses), adds ingress for the dashboard (loopback `127.0.0.1:4010`) and for hooks (loopback `127.0.0.1:18789`, reusing an existing hooks hostname when one is already routed), creates the DNS CNAME(s) to `<tunnel-id>.cfargotunnel.com` proxied in zone `zerohumanworkforce.com` (zone id resolved by name or hardcoded; NEVER trust the `CLOUDFLARE_ZONE_ID` environment variable, which points at the wrong zone), and creates the Access app "Podcast Dashboard - <slug>" whose allow-list is exactly the client's own email(s) plus `trevelynotts@gmail.com` plus `trevor@blackceo.com`. It generates `PODCAST_INTAKE_HOOK_SECRET` and `PODCAST_DASHBOARD_TOKEN` into the env stores (confirm SET), deploys the read-only dashboard service on `127.0.0.1:4010`, and creates the daily credit smoke-test cron at about 06:00 in the CLIENT'S timezone with the no-deliver flag (the default announce mode spams the client chat; verify the delivery mode on the CREATED job, not just the flag). Gate: `curl -I https://<slug>-podcast.zerohumanworkforce.com` must return HTTP 302 to the Access team domain; a signed test POST is accepted on the hook; the smoke-test cron fires once. No pass, no done.

### 2.4 Skill 44 workflow discovery (never guessed, never auto-built)

Via Skill 44 `caf` workflow listing, resolve both workflow names to IDs and record each workflow's ACTUAL trigger mechanism (direct add, tag-triggered plus which tag, or field-triggered plus which field) into the per-client state file: `06-Podcast_Episode_Is_Ready` and `04-Podcast is Completed` (documented as field-change triggered by the Podcast Survey Episode URL; verify per account). If either workflow is missing by name, STOP setup for this client and surface it to the founder; building a workflow is a Skill 44 build operation requiring the separate Firebase refresh token and an operator decision, never an autonomous runtime act.

### 2.5 Podbean channel capture (TWO shows per client, both provisioned)

Every podcast client has TWO shows under BlackCEO's single Podbean host account: the PERSONAL show (solo episodes, Skill 58 modes/personal.md) and the INTERVIEW show (guest system, modes/interview.md). Capture BOTH Channel IDs at onboarding into the per-client state and env store. These Channel IDs are the ONLY Podbean values the client supplies - each selects one of their shows under the single host account and is NOT a secret. The canonical payload REQUIRES the active `podcast_id` and the mapper refuses to guess it; Step 15 cannot select the channel without it.

(1) Collect both Channel IDs from the host account's channel list (never from memory or another client's record): the personal-show Channel ID, which becomes the default `podcast_id`, and the interview-show Channel ID. Record which is which in the per-client state; if the client only has one show live at onboarding, record the single known Channel ID and schedule the second capture before the first episode of the other show type.

(2) Create ONE `podcast_publish_roster` row PER SHOW in the n8n data table (id `UWjpksxU2b6TjKow`), via the n8n API: `POST /api/v1/data-tables/UWjpksxU2b6TjKow/rows` with header `X-N8N-API-KEY: <key>` and body `{"data":[row]}`. Both rows carry the SAME identity (`email`, `last_name`) and `good_standing: "YES"`, with DISTINCT `podbean_channel_id` values:

    POST https://main.blackceoautomations.com/api/v1/data-tables/UWjpksxU2b6TjKow/rows
    Header: X-N8N-API-KEY: <key>
    Body: {"data":[{"last_name":"<last name>","email":"<client email>","good_standing":"YES","podbean_channel_id":"<personal show channel id>"}]}

Repeat with a second `{"data":[...]}` call carrying the interview-show `podbean_channel_id`. One row per show; never merge both Channel IDs into one row and never reuse another client's row.

(3) Set the channel env vars on the client box: `PODBEAN_PODCAST_ID` defaults to the PERSONAL show Channel ID, and `PODBEAN_PODCAST_ID_<SHOW_SLUG>` carries the interview-show Channel ID, where `<SHOW_SLUG>` is the uppercase, underscore-separated slug of the interview show. Confirm both SET in the LIVE process environment per the box's restart doctrine.

(4) Verify with ONE standing-check probe PER SHOW: POST to the operator's `/webhook/podcast-standing-check` with the client's identity plus the show's own `podcast_id`, and observe `good_standing:true` for BOTH probes before go-live. The n8n gates are multi-row aware as of 2026-08-03 (channel-preferred selection with legacy fallback), so a two-row client resolves the correct show row per probe and the legacy single-row behavior is preserved exactly.

Publishing is delegated to the operator's n8n account (https://main.blackceoautomations.com). The Podbean OAuth app client_id/client_secret live ONLY in n8n's credential vault -- never in this repo, this skill, or a client box. Client boxes hold only the publish-proxy webhook token and the client's non-secret Channel IDs.

### 2.6 Running spreadsheet creation (Personal mode)

For a client on the Personal Podcast preset, create the running episode spreadsheet at setup (create-at-setup logic, not per episode). Step 17 for Personal mode appends one row per episode and touches no workflows and sends no messages. Record the spreadsheet location in the per-client state; Interview-only clients skip this.

### 2.7 book_teaser field reminder

The `book_teaser` custom field (Interview mode) may not exist in the client's account. The credential gate reports it as `present` or `ABSENT`. If absent, surface a founder reminder to create a custom field named `book_teaser`, note the absence in the delivery report, and NEVER silently create it and NEVER fail an episode over it. This is a founder reminder, not a build blocker.

### 2.8 Upstream sender and sample payload

Configure the ONE upstream sender the client actually uses (a Convert and Flow workflow webhook action, Make.com, or n8n):

- **Method:** POST.
- **URL:** `https://<client-hooks-host>/hooks/podcast-intake-<slug>`. The `-<slug>` suffix is REQUIRED: it is the gateway hook mapping's `match.path`. Do NOT point the sender at `/plugins/webhooks/podcast-intake-<slug>`; that surface accepts only `{"action":"create_flow", ...}` and answers a flat survey body with HTTP 400 `action: Invalid discriminator value. Expected 'create_flow'`.
- **Header:** `Authorization: Bearer <the box hooks token>` (value pasted from the credential store, never from chat). The gateway reads the token from `Authorization: Bearer` or `x-openclaw-token` and from NOWHERE ELSE, so a secret carried as a payload field or a query parameter is rejected. If a client's sender cannot set a header, that client's intake must be sent by one that can, and the substitution goes in the setup notes.
- **Body:** a FLAT JSON object carrying the survey fields plus `contact_id`, `location_id`, `podcast_id`, mode, and style. No `action` wrapper.

In the Convert and Flow snapshot this is custom value 4 (`podcast_intake_webhook_url`, the full per-slug `/hooks/` URL) and custom value 5 (`podcast_intake_hook_secret`, sent as the Bearer header), per `58-podcast-production-engine/PODCAST-SNAPSHOT-BUILD-MANIFEST.md` Section B.

Capture one real sample payload and add it to the mapper's test fixtures so the deterministic mapper stays covered for this pipeline family. Record route id, hook mapping id, sessionKey, secret LOCATION (env var name or file path, never the value), upstream pipeline type, sample payload fixture path, and date in the setup notes.

### 2.9 Facebook-ads workflow activation (per-client, once the client connects Facebook)

The podcast snapshot ships four Facebook-ad workflows (01a Update FB audience,
02 Fb Podcast Lead That DID NOT COMPLETE, 02a 2nd Fb Podcast Interview, 03
Podcast LeadForm Fb Ad) structurally correct but DRAFT, with their Facebook
account/audience/pixel/token fields blank, because the Facebook connection is
inherently per-client and nothing about it can be fabricated in a fleet
template. This step is NOT a go-live blocker (Section 5 does not gate on it):
it runs whenever the client is ready to advertise, and it is recorded here so
the fill-and-publish step is never tribal knowledge.

Once the client has connected their Facebook Business account in Convert and
Flow (Settings -> Integrations -> Facebook -> Connect) and supplied the
ad-account id (act_...), the Custom Audience id(s), and the Pixel id plus
Conversions API access token, run
`58-podcast-production-engine/scripts/activate-podcast-fb-workflows.py` with
no `--fb-*` flags first for a dry report (nothing written), then execute the
real fill-and-publish with the client's real ids:

    python3 58-podcast-production-engine/scripts/activate-podcast-fb-workflows.py --location <location-id> --execute --fb-account act_XXXX --fb-audience <audience-id> --fb-pixel <pixel-id> --fb-token <capi-token>

The script fills the blank Facebook fields on all four workflows and publishes
them; it prints its own per-client Facebook-ads connect checklist on every
run. The Facebook Lead Form TRIGGER on workflows 02, 02a, and 03 still requires
one manual step in the workflow builder (it must bind to the client's live
connected Lead Form and cannot be scripted). Re-run
`58-podcast-production-engine/scripts/verify-podcast-ghl-workflows.py`
afterward and confirm the required 4 still PASS. Record the activation date
and the Facebook ad-account id (never the token) in the per-client setup
notes.

### 2.10 Document delivery (Step 12): Google Drive, then Notion

Step 12 renders the Episode Package and the Speech Script and then DELIVERS them
through a two-tier chain, so the episode documents reach the client wherever the box
is provisioned. Whichever tier delivers records its ids and links in the documents
plan, so Step 16 writes real links into Convert and Flow instead of placeholders.

**Tier 1, Google Drive.** Prerequisite: Skill 14 (`14-google-workspace-integration`)
installed on this box with the client's OWN service account. Each document is
uploaded as a Google Doc and shared anyone-with-the-link-can-edit.

| Setting | Env | Notes |
|---|---|---|
| Service-account key | `GOOGLE_APPLICATION_CREDENTIALS` or `GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE` | Falls back to the Skill 14 default location `~/clawd/secrets/gcp-service-account.json`. |
| Impersonated user | `GCP_IMPERSONATE_USER` or `GWS_ACCOUNT` | The Workspace user the service account acts as through domain-wide delegation. |
| Destination folder | `PODCAST_DRIVE_ROOT_FOLDER_ID` | OPTIONAL. Unset, the documents land in the impersonated user's own Drive root. |

Delivery speaks the Drive REST API directly and never invokes the `gws` binary,
because a bare headless `gws` call wipes the box's credential store.

**Tier 2, Notion.** Tried when Skill 14 is not configured on this box or the Drive
call delivered nothing. Nearly every client box already has Notion connected.
Prerequisite: the client's own integration token and an EXPLICIT client-owned parent
page, the same contract `37-zhc-closeout` uses.

| Setting | Env | Notes |
|---|---|---|
| Integration token | `NOTION_API_TOKEN` (also `NOTION_API_KEY`, `NOTION_TOKEN`) | The CLIENT's own token. The agency token named by `ZHC_AGENCY_NOTION_TOKEN` is refused. |
| Parent page | `NOTION_PODCAST_PARENT`, else `NOTION_PARENT_PAGE_ID`, else `NOTION_WORKSPACE_ROOT_ID` | Must be explicit. Ownership is never inferred from a workspace-wide search, and the agency parent named by `ZHC_AGENCY_NOTION_PARENT_PAGE_ID` is refused. |
| API version | `NOTION_API_VERSION` | OPTIONAL. Defaults to `2022-06-28`. |

The integration must be shared with that parent page. Step 12 creates one
`Podcast Episodes` page under it, once, then one page per episode beneath that.
Re-running Step 12 for the same episode REPLACES that page's content; it never
creates a duplicate. The page carries an episode properties block (title, date,
style, mode, runtime) and the rendered content as Notion blocks. The Notion API
cannot upload a file, so the published audio from Step 15 is LINKED, never uploaded.

**Tier 3, neither configured.** Step 12 keeps the intent-only record and logs ONE
line naming both prerequisites. The episode still completes and the rendered files
on disk remain the deliverables.

Never an operator or agency credential on either tier: each box points at its own
client's Workspace and its own client's Notion. Confirm readiness with
`python3 58-podcast-production-engine/scripts/render_documents.py detect`, which
prints a `tier 1 drive delivery:` line and a `tier 2 notion delivery:` line
reporting SET or NOT SET by label and never a value. An API error on either tier is
recorded on the plan and never fails the episode.

---

### 2.11 Writing model and judge model (required before go-live)

The engine ships with no model chosen. Ask the client for two models: one to write and a different one to judge. Run, as the runtime user and never as root:

    python3 58-podcast-production-engine/scripts/set-podcast-models.py --content <provider/model> --judge <provider/model>

A model id is provider-qualified (`openrouter/<vendor>/<model>`, `ollama/<model>:cloud`, or `gemini/<model>`). The tool writes the client's own models file beside the podcast job database and refuses the same model for both tiers. Prove it with `set-podcast-models.py --check`: both lines must read SET and the exit code must be 0. The matching provider credential must also be SET in the same scope. While either tier is unset, no episode can be written, `provision-podcast-client.sh` records the step as PENDING, and the daily smoke test alerts the founder. Record the two model ids (never a key) in the per-client setup notes.

## 3. TEST-SUBMISSION VERIFICATION (T1 to T9; all must pass before go-live)

Execute `verify-t1-t9.sh` and observe every result. T1 through T8 exercise the loopback path; T9 re-runs the T4 case through the real public Cloudflare URL to prove the tunnel and edge, not just local wiring.

| # | Test | Expected |
|---|---|---|
| T1 | POST with no auth header | 401, nothing written |
| T2 | POST with wrong secret | 401, nothing written |
| T3 | POST with the secret in the query string only | rejected (the platform refuses query tokens), nothing written |
| T4 | POST a full synthetic payload with `_test: true` and the correct secret | 200 accepted; ledger record in state `test`; every canonical field extracted; the flow runs Step 0 and Step 1 dry checks only and stops; no research, no draft, no publish, no enrollment, no client message |
| T5 | Re-POST the identical T4 payload | 200 duplicate; delivery_count 2; no second record, no second flow |
| T6 | POST the T4 payload with one answer changed | 200 accepted; NEW job key and NEW record in state `test` (proves hash sensitivity) |
| T7 | POST a payload whose `location_id` is a different tenant | accepted-incomplete or quarantine; operator alert fired; nothing processed |
| T8 | POST a payload missing `style` | ACK; state `needs_input`; operator alert names the missing field |
| T9 | Run the T4 case through the real public URL | same result as T4 (proves tunnel plus edge) |

The `_test: true` flag is honored ONLY for payloads whose contact identifiers match the designated test contact recorded at onboarding; test records never touch Podbean, never write custom fields, never enroll workflows. Delete the `test` ledger records after verification.

## 4. SILENCE, SECRECY, ISOLATION

Zero client-facing messages from any onboarding step. Never print a secret value; report SET or NOT SET only. Never commingle clients; the named client's own keys only. Config writes as the runtime user, never root. Operator-verbose: every provision writes a ledger entry and posts a full step-by-step report to the operator, including API call results and the independent verification outputs.

## 5. DEFINITION OF DONE FOR ONBOARDING

Onboarding is done only when: the credential gate passed full mode (exit 0) with the field smoke test and pairing proof; the webhook route and secret are in place and a signed test returns 200 while unsigned returns 401; the provision gate passed (302 to Access, signed hook POST accepted, smoke-test cron fired once with no-deliver confirmed on the created job); both workflows are discovered by name with their real triggers recorded (or setup was stopped and surfaced); BOTH Podbean Channel IDs are captured, BOTH roster rows exist (one per show, same identity, distinct `podbean_channel_id`, `good_standing: "YES"`), and BOTH standing-check probes returned `good_standing:true`; the running spreadsheet exists for Personal mode; the `book_teaser` reminder is resolved or noted; and T1 through T9 were executed and observed, including T9 through the real public URL. The setup record carries every LOCATION and every observed result. Anything less is not onboarded.
