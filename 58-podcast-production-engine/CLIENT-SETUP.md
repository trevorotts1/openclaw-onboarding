# CLIENT SETUP KIT (Skill 58, F59)

One blank sheet, one setup path around the existing installers, and one
publisher-side channel guard. Set up any client from a blank sheet without
rebuilding the provisioner or borrowing another client's settings.

This is the kit for a later authorized install. Nothing in it runs during the
build, and no client account receives anything from it. First trial install:
Trevor's own Mac, never a client box. No push to any account happens until a
later authorized setup with the checked master and the alarm present.

The engine never messages a guest. Every guest message is sent by Convert and
Flow. This kit never restarts the OpenClaw gateway by hand and never prints a
secret. The preview prints no client email, no location id and no channel; the
provision command is shown with placeholders such as `<client-email>`,
`<location-id>` and `<SHOW_SLUG>:<CHANNEL_ID>`.

## 1. Files

| Path | What it is |
| --- | --- |
| `config/client-setup.blank.json` | The one blank values sheet. Filled copies stay private and outside Git. |
| `scripts/setup-podcast-client.py` | The one setup path. Validates the sheet, previews the ordered steps, and with `--apply` and a separate target authority runs the steps through the existing helpers. |
| `config/n8n/publish-channel-guard.js` | The publisher-side channel guard for the one live publisher `ZpaoEQrHYtDM49y0` ("Podcast: Publish Episode (Skill 58)"). Paste into a Code node. |
| `CLIENT-SETUP.md` | This runbook: fields, steps, checks, read-backs, the guard insertion and reversal, and undo. |

Existing helpers the path calls (no second implementation of any of them):

| Helper | Used for |
| --- | --- |
| `scripts/provision-podcast-client.sh` | Cloudflare edge, secrets, channel capture, roster rows, delegated wiring, activation, pass gate, snapshot request. |
| `scripts/install-podcast-department.sh` | Podcast department agent, with `--prime-session` and `--verify`. |
| `scripts/register-podcast-hook.sh` | Intake route and gateway hook mapping, with `--verify`. |
| `scripts/guard-activation-health.py` | All four activation layers, `--client-slug <slug> --json`. |
| `scripts/set-podcast-models.py` | The client's writing model and judge model, with `--check`. |
| `scripts/activate-podcast-fb-workflows.py` | Read-only Facebook workflow report for the explicit location with the sheet ad account, audience and pixel (no `--execute`, no token). |
| `scripts/journey.py sweep` | Journey record and cases. |
| `scripts/podcast_monitor.py run` | The monitor tasks and `monitor-status.json`. |
| `scripts/rollout_record.py` | `rollout-record.json` beside the job database. |
| `scripts/caf/field_layer/resolver.py` | Location token resolution for the invite hook custom values and the share field check (same rail as `guest_invite.py`). |
| `scripts/caf/field_layer/transport.py` | Contact field list for the share kit field check (`CafRestDataPlane`, the same field layer as `share_kit.py`). |
| `44-convert-and-flow-operator/tools/engine` public adapter (`PublicGhlAdapter`, `capability.py`) | The one real read each of `surveys.list` and `surveys.submissions.list`, and the record loader that admits them (same rail `intake_reconcile.py` reads through). |
| `scripts/revoke-podcast-client.sh` | Undo of the client's created bindings. |
| `config/podcast-snapshot-registry.json` | The recorded current master version and snapshot id. |
| `shared-utils/cc_paths.py` | Finds the Command Center checkout whose `.env.local` gets `PODCAST_GUEST_HELP_PHONE`. |

## 2. Gates and rules that stay in force

A gate holds only the step it names. Never guess a value a gate owns.

| Gate | What it holds | How the kit honors it |
| --- | --- | --- |
| G2 | The client chooses the two production models | The sheet names both; the kit refuses blank and refuses the same model twice. Never changes another account. |
| G6 | Brand images, legal name, help phone, sign-off | The sheet names them; placeholder copy and gray boxes are refused at the survey fill read-back. |
| G7 | Lawyer review of the voice permission and terms | F28 and voice paths stay off. The kit never turns them on. |
| G8 | Permission to refresh the master only | The kit never edits the master or the snapshot registry; it reads the checked master from the registry. Its one snapshot action is the existing provisioner's STEP 0 request sent to the one client location named in the sheet (step 4), never to another account. |
| G9 | Facebook page, ad account and connected lead form | The sheet names them. Ads stay off, traffic held, triggers selected by hand. |
| G10 | Permission to switch links for the named installation | The survey link switch is the last step and refuses until every other step is OK. |
| G13 | Private recording folder and access | The sheet holds references only (folder and account); never a value in the repo. |
| G14 | One five-minute schedule and independent alerts | The alarm enrollment step reads F47; it never adds a second schedule. |

Rules the kit enforces:

- Never store a client value or a secret in the kit or in Git. The blank sheet
  ships in Git; each filled sheet lives privately outside both repositories,
  file mode 600. The validator refuses secret-looking values (a JWT, an
  `sk-` key, a bearer token, a private key block) and refuses secret-like
  field names.
- Never run as root. The script refuses root before it reads anything.
- No client value, channel or model is ever printed by a helper; outputs go to
  private receipts (mode 600).
- The invite hook addresses come from this client's own workflows 07, 09 and 10
  after the snapshot is installed. A product the client uses with a missing,
  invalid or `SET-AT-PROVISIONING` address is refused before anything changes.
  A product the client does not use is reported off, never a failure.
- No ads, no voice activation, no link switch outside its gate step.
- The first trial install runs on Trevor's own Mac, never on a client box.

## 3. The blank sheet

Copy `config/client-setup.blank.json` to a private file outside Git, mode 600,
and fill one sheet per client. Do not add fields. Do not put a secret in any
field: `credential_references` holds names and references only.

### Client

| Field | What to enter | Checked as |
| --- | --- | --- |
| `client.slug` | The client slug used by `podcast-intake-<slug>` | lowercase `[a-z0-9-]`, 2 to 41 chars, starts alphanumeric |
| `client.email` | One client email for the roster | lowercased; must be an email address |
| `client.last_name` | Client last name for the roster identity pair | nonblank; the pair is never email alone; passed to the provisioner as `PODCAST_CLIENT_LAST_NAME` so the roster row carries it |
| `client.time_zone` | IANA time zone, for example `America/New_York` | must resolve |
| `client.box_slug` | The box key for the fleet alarm | same slug rule |
| `client.location_id` | The Convert and Flow location that receives this client | 10 to 64 chars `[A-Za-z0-9_-]`; never an ambient default |

### Master

| Field | What to enter | Checked as |
| --- | --- | --- |
| `master.checked_version` | The checked master registry version, for example `v2` | must equal `current` in `config/podcast-snapshot-registry.json` |
| `master.checked_snapshot_id` | The snapshot id for that version | must equal the registry's recorded id for that version |

### Shows

One or two entries. Two shows must be one personal and one interview show,
with different slugs and different channels.

    {
      "mode": "personal_podcast_style",
      "slug": "<SHOW_SLUG>",
      "expected_channel": "<Podbean channel id>",
      "host_voice_reference": "<the show's saved Fish Audio voice reference>"
    }

| Field | What to enter | Checked as |
| --- | --- | --- |
| `shows[].mode` | `personal_podcast_style` or `interview_style_podcast` | fixed values only |
| `shows[].slug` | Uppercase show slug used by `PODBEAN_PODCAST_ID_<SHOW_SLUG>` | `[A-Z][A-Z0-9_]{0,30}` |
| `shows[].expected_channel` | The show's expected Podbean channel | 6 to 64 chars `[A-Za-z0-9_-]`; never shared |
| `shows[].host_voice_reference` | The show's saved host voice reference | nonblank; never printed |

### Intake surveys

The client's own two intake surveys, one entry per show mode the client uses
(`personal_podcast_style` and `interview_style_podcast`; only the modes named in
`shows` are required). The lost-survey check (`intake_reconcile.py`, F06) reads
these from `intake-surveys.json` beside the job database and pairs each
submission only with a job of the same show.

| Field | What to enter | Checked as |
| --- | --- | --- |
| `intake_surveys.personal_podcast_style.name` | Name of the personal show's intake survey | nonblank when the personal show is in `shows`; not shared with the other survey |
| `intake_surveys.personal_podcast_style.survey_id` | Convert and Flow survey id of the personal show's intake survey | nonblank when the personal show is in `shows`; not shared |
| `intake_surveys.interview_style_podcast.name` | Name of the interview show's intake survey | nonblank when the interview show is in `shows`; not shared |
| `intake_surveys.interview_style_podcast.survey_id` | Convert and Flow survey id of the interview show's intake survey | nonblank when the interview show is in `shows`; not shared |

The plain labels above name the values in a blank-field stop, for example
"Enter the personal show intake survey name. Nothing changed."

### Products and invite hooks

Product fixed values are `basic`, `duo` and `roundtable`. Set `used` true only
for the products this client offers. The invite hook addresses are the inbound
webhook addresses of this client's own workflows, read from that client's
account after the snapshot is installed; put them only in the private sheet,
never in Git.

| Field | What to enter | Checked as |
| --- | --- | --- |
| `products.duo.used` | `true` when the client uses Podcast Duo | true or false; false reports duo as off, never a failure |
| `products.duo.podcast_guest_invite_hook_url` | Inbound webhook address of this client's workflow 07 (07-Guest Interview Invite) | required when `products.duo.used` is true: https, nonblank, not `SET-AT-PROVISIONING` |
| `products.roundtable.used` | `true` when the client uses Podcast Roundtable | true or false; false reports roundtable as off, never a failure |
| `products.roundtable.podcast_roundtable_invite_hook_url` | Inbound webhook address of this client's workflow 09 (09-Roundtable Invite) | required when `products.roundtable.used` is true: https, nonblank, not `SET-AT-PROVISIONING` |
| `products.roundtable.podcast_roundtable_reminder_hook_url` | Inbound webhook address of this client's workflow 10 (10-Roundtable Reminder) | required when `products.roundtable.used` is true: https, nonblank, not `SET-AT-PROVISIONING` |

When a product's `used` is false its addresses are not required, and the
`invite_hooks` step reports that product as off. Every used address must come
from a different workflow. A missing, blank, placeholder (`SET-AT-PROVISIONING`)
or non-https address for a used product is refused before anything changes.

The `invite_hooks` step sets each used custom value in this client's Convert and
Flow location and reads it back (section 4, step 5). Custom value names are
exact: `podcast_guest_invite_hook_url` is read by `guest_invite.py` for every
non-roundtable invitation (workflow 07); `podcast_roundtable_invite_hook_url` is
read by `guest_invite.py` for a roundtable invitation (workflow 09); and
`podcast_roundtable_reminder_hook_url` holds workflow 10's inbound webhook
address for Roundtable reminders.

### Public routes and private recording folder

| Field | What to enter | Checked as |
| --- | --- | --- |
| `public_routes.dashboard_url` | Podcast dashboard address | https; all three different |
| `public_routes.hooks_url` | Hooks address | https |
| `public_routes.guest_base_url` | Command Center public address (the guest pages live at `/guest/connect` and `/guest/<token>`) | https |
| `private_recording_folder.folder_reference` | Private recording folder reference (G13); written as box setting `PODCAST_GUEST_SAMPLE_FOLDER_ID` and read back | nonblank reference; never a shared default |
| `private_recording_folder.account_reference` | The account reference that reaches it; written as box setting `PODCAST_GUEST_SAMPLE_ACCOUNT` and read back | nonblank reference |

### Models, brand, sender, Facebook

| Field | What to enter | Checked as |
| --- | --- | --- |
| `models.writing` | The client's writing model, provider-qualified | `openrouter/...`, `ollama/...` or `gemini/...` |
| `models.judge` | The client's judge model | must differ from the writing model |
| `brand.legal_name` | Legal name for the surveys | nonblank |
| `brand.help_phone` | Help phone for the surveys and the guest receipt page | at least 7 digits; digits, spaces, hyphens, leading plus |
| `brand.images[]` | One image per survey step: `slot`, `file`, `alt_text` | `slot` in `welcome`, `style_choice`, `story_step`, `cover_picture`, `finish`, `background`, every one of the six slots present; real JPG or PNG contents (not only the file name); 1800 by 720 pixels; under 500 KB; alt text nonblank |
| `sender.sender_name` | Approved sender for workflows 04 and 06 | nonblank |
| `sender.sign_off` | Approved sign-off for workflows 04 and 06 | nonblank |
| `facebook.page` | Facebook page | nonblank |
| `facebook.ad_account` | Ad account | nonblank |
| `facebook.lead_form` | Connected lead form | nonblank |
| `facebook.audience` | Required audience | nonblank |
| `facebook.pixel` | Required pixel | nonblank |
| `facebook.be_featured_link` | The survey link the Facebook reminder texts send (`be_featured_link` custom value) | https address; nonblank; not a placeholder |

Brand images follow F13 sizes: 1800 by 720 pixels, 2.5 to 1, under 500 KB,
faces and words in the middle 60 percent, one image per step, alt text on each.
The six slots are `welcome`, `style_choice`, `story_step`, `cover_picture`,
`finish` and `background` (the survey page background). The sheet validator
opens each file listed in `brand.images[]` and checks its own header: real JPG
or PNG contents matching the file name, 1800 by 720 pixels and under 500 KB.
A wrong size, a wrong type, an unreadable file or a missing slot is refused
before anything changes and the message names the slot.

### References, alarm and survey links

| Field | What to enter | Checked as |
| --- | --- | --- |
| `credential_references[]` | `name` and `reference` for each private credential store | at least one; both nonblank; references only, never a value |
| `alarm.enrollment` | The box enrollment reference for the fleet alarm (F47) | nonblank |
| `survey_links.no_old_links_inventory` | For a fresh install with no old links: `verified: true`, `verified_by`, `verified_at` | when `verified` is true, pairs may be empty |
| `survey_links.pairs[]` | `source`, `where`, `old_link`, `new_link`, `undo` | one verified pair per survey reference; `source` in `funnel`, `site`, `message`, `workflow`, `ad`, `profile`; both links https and different; `undo` nonblank |

Example pair:

    {
      "source": "funnel",
      "where": "<page or step name>",
      "old_link": "https://<old survey link>",
      "new_link": "https://<new survey link>",
      "undo": "Point the button back at the old link."
    }

A fresh install with no old links sets the verified inventory:

    "no_old_links_inventory": {"verified": true, "verified_by": "<who checked>", "verified_at": "<when, 12-hour Eastern>"}

### Blank-field stops

Nothing is written until every required field is present and valid. A stop
names the field and says nothing changed, for example:

    Enter the help phone. Nothing changed.

Other stops read the same way: "Enter the client slug. Nothing changed.",
"Enter the show mode for show 1. Nothing changed.", "Fix the expected
channels: two shows must never share a channel. Nothing changed.", "Fix the
models: the writing model and the judge model must be different. Nothing
changed.", "Fix the checked master version: ... Nothing changed." A guessed
placeholder such as TBD, na or unknown is refused the same way: "Enter the
<label>: a placeholder is not a value. Nothing changed."

## 4. The one setup path

    python3 58-podcast-production-engine/scripts/setup-podcast-client.py --values <private-file>

    python3 58-podcast-production-engine/scripts/setup-podcast-client.py --values <private-file> --apply --authorize-target <slug>:<location_id>

    python3 58-podcast-production-engine/scripts/setup-podcast-client.py --values <private-file> --apply --authorize-target <slug>:<location_id> --confirm <step-id> --note "<short note>"

| Exit | Meaning |
| --- | --- |
| 0 | Every required step is OK (or the preview printed; nothing changed). |
| 2 | Usage error. |
| 3 | Refused. Nothing was changed. |
| 4 | Incomplete: a required step is PENDING or FAIL. |

Without `--apply` the script validates the sheet locally, prints every step in
order with its read-back and undo, and changes nothing. It makes no network
call in preview. The preview prints no client email, location id or channel:
the provision command is shown with placeholders, so the output can be pasted
into a ticket or log without carrying those identifiers.

`--apply` requires a separate target authority, `--authorize-target
<slug>:<location_id>`. It must equal the sheet's `client.slug` and
`client.location_id`. The box's own identity is also checked: when
`PODCAST_CLIENT_SLUG` or a single registered `podcast-intake-<slug>` route
exists it must match the sheet slug, and when a box location alias resolves it
must match the location. A mismatch refuses with "Nothing changed."

Refused before any write: root; a missing, blank, invalid, guessed or
conflicting value; a secret-looking value or secret-like field name; a master
version or snapshot id that is not the recorded current one; the same model for
both tiers; two shows sharing a channel, slug or mode; a partial roster; a
channel already claimed by another client or twice in the roster.

### Private receipts and safe resume

Receipts live outside Git under `$PODCAST_SETUP_RECEIPTS_DIR` (default
`~/.openclaw/podcast-engine/setup-receipts`), in a folder named for the client
slug, mode 700, files mode 600. Each step writes `<step-id>.json` and, for
auto steps, `<step-id>.output.txt`. Nothing is printed that a helper did not
already keep private.

- Every receipt records one hash of the validated setup sheet, master version
  included (`sheet_fingerprint`). A stored receipt is used again only when that
  hash matches the sheet in hand; a receipt from a different sheet or master is
  ignored and shown as NOT RUN in the preview, so it can never carry an old OK
  over a changed sheet or master.
- Auto steps compare actual state first and skip an already-done step:
  `--verify` for the department and the hook, the roster read-back for the
  provision, `--check` for the models.
- A provision writes a `provision.started` receipt BEFORE the provisioner
  runs, keyed to the sheet hash and to the push identity (slug, sheet location
  and checked master). If a run stops after that point, a retry never runs the
  provisioner again (so it never sends a second snapshot push); the step stays
  PENDING. The safe way forward is `--apply --authorize-target
  <slug>:<location_id> --confirm provision --note "<what you checked>"`: the
  operator checks whether the snapshot request was accepted and what the roster
  holds, then records that check in the private receipt. The provision step is
  then OK for this sheet and master and the path continues without a second
  push; never delete receipts by hand.
- A manual step stays PENDING until the operator confirms it after its
  read-back with `--confirm <step-id>`. `--confirm` refuses while any earlier
  step is not OK. `--confirm provision` is the one non-manual step it accepts,
  and only while a current `provision.started` receipt exists.
- A helper exit 0 is not enough when its verify fails: the step is FAIL and the
  setup stays incomplete. Failed or pending required steps are incomplete even
  when a helper exited zero.

### Ordered steps

| # | Step id | Kind | What it does |
| --- | --- | --- | --- |
| 1 | `releases` | manual | Update the box and Command Center to the checked releases by their normal updaters; record existing versions and private settings. |
| 2 | `guest_help_phone` | auto | Write `brand.help_phone` to `PODCAST_GUEST_HELP_PHONE` in the Command Center `.env.local` and read it back. |
| 3 | `preflight_roster` | auto | Read the complete roster and check the proposed channel assignments before provisioning. |
| 4 | `provision` | auto | Run the existing provisioner with explicit values, then read the roster back. |
| 5 | `snapshot_readback` | manual | Confirm the actual snapshot import, settings, workflow states, template contact fields and duplicates. |
| 6 | `invite_hooks` | auto | Set and read back the invite hook custom values for the products the client uses and `be_featured_link` for the Facebook reminder texts; unused products reported off. |
| 7 | `share_fields` | auto | Check the three share kit contact fields exist: `podcast_share_square`, `podcast_share_story`, `podcast_share_caption`; stop with a clear message if not. |
| 8 | `survey_reads` | auto | Verify `surveys.list` and `surveys.submissions.list` for this location through Skill 44's public adapter, then write the box capability record; fail when a read is not verified. |
| 9 | `intake_surveys` | auto | Write the sheet intake survey name and id per show mode to `intake-surveys.json` beside the job database for the lost-survey check and read it back. |
| 10 | `department` | auto | Materialize the podcast department agent and verify it. |
| 11 | `hook` | auto | Register the intake route and gateway hook mapping and verify it. |
| 12 | `activation_health` | auto | Check all four activation layers. |
| 13 | `trial_receipt` | manual | Prove route, custom value, authentication and one matching intake receipt in the authorized trial. |
| 14 | `models` | auto | Set the client's writing model and judge model and confirm both SET and different. |
| 15 | `survey_fill` | manual | Fill both surveys and workflows 04 and 06 for this client; verify messages, holds and receipts. |
| 16 | `fb_inspect` | auto | Read-only Facebook workflow report with the sheet ad account, audience and pixel (no write flags, no token). |
| 17 | `facebook_triggers` | manual | Select the connected page and form on 02, 02a and 03; check 01a. |
| 18 | `survey_reminders` | manual | Add the partial-survey entry trigger on the reminder workflows 02 and 02a so a half-done survey starts the reminder; keep them Draft and off until activation. |
| 19 | `journey_sweep` | auto | `journey.py sweep`. |
| 20 | `monitor_run` | auto | `podcast_monitor.py run`, then check `monitor-status.json`. |
| 21 | `rollout_record` | auto | `rollout_record.py`, output saved privately. |
| 22 | `alarm_enrollment` | manual | Enroll in the fleet alarm (F47) and confirm one independent check-in. |
| 23 | `guest_sample_settings` | auto | Write `PODCAST_GUEST_SAMPLE_FOLDER_ID` and `PODCAST_GUEST_SAMPLE_ACCOUNT` into the box `openclaw.json` `env.vars` from the sheet private recording folder references and read both back. |
| 24 | `survey_links` | manual | Switch the survey links last, after G10. |

### 1. releases (manual)

On the authorized target (first trial: Trevor's own Mac, never a client box),
record the existing Skill 58 version, the Command Center version and the
private settings. Run the normal updaters: the repo-root `update-skills.sh`
for the box, and `32-command-center-setup/scripts/run-full-install.sh
--update-only` for the Command Center.

Read-back: the installed Skill 58 version and the Command Center version equal
the checked releases, and the recorded private settings match.

Undo: restore the versions from the private pre-update record.

### 2. guest_help_phone (auto)

Writes the sheet `brand.help_phone` as `PODCAST_GUEST_HELP_PHONE` in the Command
Center `.env.local` (the Command Center checkout comes from `CC_APP_DIR`, then
`shared-utils/cc_paths.py`), keeping every other line, and reads it back. The
guest receipt page reads that setting for its Get help contact.

Read-back: the `.env.local` line `PODCAST_GUEST_HELP_PHONE` equals the sheet
`brand.help_phone`. An equal existing value is read back and not rewritten. A
missing Command Center checkout or `.env.local`, or a value that does not read
back, fails the step and the setup stays incomplete.

The running Command Center loads `.env.local` at its next normal start; never
restart it by hand.

Undo: restore the prior `PODCAST_GUEST_HELP_PHONE` line in the Command Center
`.env.local`, or remove the line.

### 3. preflight_roster (auto, read only)

Reads every row of `podcast_publish_roster` (all pages). A non-200, a page
without a data list, a row that is not an object, a malformed or repeated
paging cursor, or an empty roster is an error, never an empty or cut-short
list that could pass. Per the n8n rows contract a null or absent `nextCursor`
marks the last page. Refuses before provisioning when:

- the roster is partial: any row is missing its email, last name or channel;
- an expected channel is claimed by more than one row;
- an expected channel is claimed by another client identity;
- this client already has a row that is not in good standing;
- this client already has a row naming a channel that is not in the sheet.

### 4. provision (auto)

Exact command the script runs:

    bash 58-podcast-production-engine/scripts/provision-podcast-client.sh <slug> <client-email> <time-zone> --location-id <location-id> --show <SHOW_SLUG>:<CHANNEL_ID> [--show <SHOW_SLUG>:<CHANNEL_ID>]

Run with `PODCAST_CLIENT_LAST_NAME=<client.last_name>` in its environment.
Without it the provisioner derives the roster last name from the email prefix
and the roster read-back fails against the sheet `client.last_name`. Every
`PODCAST_FB_*` variable is removed from that environment first, so a Facebook
switch left in the operator shell can never make the provisioner publish the
Facebook workflows before the `facebook_triggers` step.

The provisioner's STEP 0 requests the automated snapshot push into the
explicit location, only when `--location-id` is given; the explicit value is
never inferred from the environment and this kit always passes it. That request
goes to the one client Convert and Flow location in the sheet
(`client.location_id`) and no other account; it is the only snapshot action the
kit causes. Before the run, compare the approved
master and destination; protect branding, sender, links, custom values, routes,
credentials and channels; if the import would overwrite them, stop.

After the run the script reads the roster back: one good-standing row per show
for this client identity, exactly one claim on every channel across all rows,
and the client's row count equal to the number of shows. Exit 0 from the
provisioner without a clean read-back is FAIL.

If a run stopped after `provision.started` and the roster still does not match,
the step stays PENDING. Check the snapshot request and the roster, then record
the check with `--confirm provision --note "<what you verified>"`; the step is
OK for this sheet and master and the path continues with no second push.

Undo: `scripts/revoke-podcast-client.sh` for this client. A snapshot push has
no automatic recall.

### 5. snapshot_readback (manual)

A snapshot request is not completion. Confirm the actual import: the imported
revision in the destination location matches the checked master (the sheet's
`master.checked_version` and `master.checked_snapshot_id`), settings match the
approved list, workflow states match (07-Guest Interview Invite,
08-Roundtable Start and 09 through 11 in Draft; 01, 01a, 02, 02a, 03, 04 and 06
as in the checked master), the template contact fields include
`podcast_guest_choice`, `podcast_share_square`, `podcast_share_story` and
`podcast_share_caption`, and no duplicates exist.

`podcast_guest_choice` is the interview product choice with options `The host
tells my story` (Basic) and `Join the host in my own voice` (Duo); workflow 01
sends it as `podcast_product`. The question stays hidden while Duo is off and a
missing answer means Basic. Duo and Roundtable ship off, so those workflows stay
in Draft while the product is off. A missing contact field or workflow is
reported by name.

If the provisioner ledger shows the snapshot step PENDING, a manual import is
needed: first verify that no request is pending, then import once, and never
push twice. The script prints the provisioner's snapshot step status from its
ledger (`$PODCAST_LEDGER_DIR`, default `/tmp/podcast-provision`, file
`<slug>.json`).

Read-only helpers for the evidence: `python3
58-podcast-production-engine/scripts/rollout_record.py` lists the podcast
workflows by status, `python3
58-podcast-production-engine/scripts/verify-podcast-ghl-workflows.py` reads
them without writing (add `--roundtable on` or `--duo on` when the client uses
that product; both default off and expect Draft), and `python3
58-podcast-production-engine/scripts/confirm-podcast-snapshot.py --inventory
<private-inventory.json>` checks a saved inventory of workflows and contact
fields and names any missing field or workflow. Keep the evidence private.

Undo: restore the prior snapshot revision from the private record and verify
before releasing.

### 6. invite_hooks (auto)

After the snapshot is installed and confirmed, the script reads the invite hook
addresses from the sheet and, for each product the client uses, sets the Convert
and Flow custom value in the sheet's own location and reads it back:

| Product | Custom value | From the sheet or this client's workflow |
| --- | --- | --- |
| `duo` | `podcast_guest_invite_hook_url` | 07-Guest Interview Invite (workflow 07) |
| `roundtable` | `podcast_roundtable_invite_hook_url` | 09-Roundtable Invite (workflow 09) |
| `roundtable` | `podcast_roundtable_reminder_hook_url` | 10-Roundtable Reminder (workflow 10) |
| always | `be_featured_link` | the sheet `facebook.be_featured_link` |

`be_featured_link` is the survey link the two Facebook reminder ladders
(workflow 02 and 02a) put in their reminder emails (`{{custom_values.be_featured_link}}`).
It is set and read back on every setup so those texts never hold a blank link.

- A custom value that already equals the sheet address is read back and not
  written again.
- Otherwise the script updates the existing custom value, or creates it when the
  snapshot did not carry it, with the sheet address. It then lists the location's
  custom values again and requires each used value to read back exactly the sheet
  address.
- A used product whose custom value reads back missing, different or still
  holding `SET-AT-PROVISIONING` fails the step, and the setup stays incomplete.
  The same holds for `be_featured_link`: it reads back exactly the sheet
  `facebook.be_featured_link` or the step is FAIL.
- A product whose `used` is false is reported off and left alone; that is not a
  failure.
- The step uses the same Location token resolution as `guest_invite.py`
  (`caf.field_layer.resolver`), prints no address and writes nothing outside the
  sheet's own location.
- Undo: set each changed custom value back to the prior value recorded privately
  before this step, or clear it in Convert and Flow.

### 7. share_fields (auto)

Lists this location's contact fields through the same field layer `share_kit.py`
uses and requires the three fields the share kit writes:
`contact.podcast_share_square`, `contact.podcast_share_story` and
`contact.podcast_share_caption`.

Read-back: all three field keys resolve to a field id in this location. A
missing field fails the step and names the missing keys; the setup stays
incomplete and the client is not called ready, because `share_kit.py` stops
with exit 4 without them.

Undo: read only; nothing to undo.

### 8. survey_reads (auto)

The lost-survey check (`intake_reconcile.py`, F06) reads submitted surveys
through Skill 44's public adapter. That adapter admits a read only for a
capability record bound to the location (`GHL_PUBLIC_CAPABILITIES_FILE` or the
engine state file), and the checked-in record enables no survey read for a
client. This step reads `surveys.list` and `surveys.submissions.list` once each
for the sheet location through Skill 44's public adapter and its Location token
rail. Only when both reads answer HTTP 200 with JSON does it write the box
capability record for this location at `GHL_PUBLIC_CAPABILITIES_FILE` when set,
else `ghl-public-capabilities.json` beside the job database. The record enables
exactly those two reads and is bound to this one location; every other tenant
stays default-deny.

Read-back: Skill 44's own record loader admits `surveys.list` and
`surveys.submissions.list` for this location only. When either read is not
verified the step is FAIL, no record is written, the lost survey check reports
unknown, and the setup stays incomplete.

Undo: restore the prior capability record file if one existed, or delete it;
without the record the lost survey check reports unknown.

### 9. intake_surveys (auto)

Writes the sheet `intake_surveys` entries (one per show mode in `shows`: survey
name, survey id and show slug) to `intake-surveys.json` beside the job database
(mode 600, written through a temp file then renamed) and reads the file back.
`intake_reconcile.py` reads this record so the lost-survey check
looks only at this client's own intake surveys and pairs each submission with a
job of the same show. Without the record the check reports unknown, never zero.

Read-back: `intake-surveys.json` beside the job database holds one entry per
sheet show mode with its name, survey id and show slug and reads back equal.

Undo: delete `intake-surveys.json` or restore the prior one.

### 10. department (auto)

    bash 58-podcast-production-engine/scripts/install-podcast-department.sh --verify --client-slug <slug>
    bash 58-podcast-production-engine/scripts/install-podcast-department.sh --client-slug <slug> --prime-session
    bash 58-podcast-production-engine/scripts/install-podcast-department.sh --verify --client-slug <slug>

The first `--verify` is the resume check: exit 0 means already materialized and
the install is skipped. The install must exit 0 AND the second `--verify` must
exit 0.

### 11. hook (auto)

    bash 58-podcast-production-engine/scripts/register-podcast-hook.sh --verify --client-slug <slug>
    bash 58-podcast-production-engine/scripts/register-podcast-hook.sh --client-slug <slug>
    bash 58-podcast-production-engine/scripts/register-podcast-hook.sh --verify --client-slug <slug>

Same resume rule: an already-registered route passes the first `--verify` and
is skipped; otherwise the register must exit 0 AND the second `--verify` must
exit 0.

### 12. activation_health (auto)

    python3 58-podcast-production-engine/scripts/guard-activation-health.py --client-slug <slug> --json

Exit 0 means all four layers are present. The JSON goes to the private
receipts only.

### 13. trial_receipt (manual)

In the authorized trial (Trevor's own Mac first) confirm all four layers, that
the running gateway loaded the route, that the `podcast_intake_webhook_url`
custom value exactly matches the box route, that authentication is present on
both ends (an unsigned probe is refused), and that one matching intake receipt
exists. The provisioner can prime a session, send a probe and run a smoke
check; never run it in this build or on an unapproved target. Never print
secrets and never restart the gateway by hand.

### 14. models (auto)

    python3 58-podcast-production-engine/scripts/set-podcast-models.py --check
    python3 58-podcast-production-engine/scripts/set-podcast-models.py --content <writing> --judge <judge>
    python3 58-podcast-production-engine/scripts/set-podcast-models.py --check

The first `--check` is the resume check. Its two SET lines, `content: SET
(<provider>/<model>)` and `qc_judge: SET (<provider>/<model>)` (the `ollama`
choice prefix may print as the registry lane name `ollama-cloud`), must both
match the sheet's writing and judge choices; only then is the set skipped.
Exit 5, or exit 0 with different SET ids, means the script runs the set with
the sheet's writing and judge choices; any other exit is FAIL. After the set,
the second `--check` must exit 0 and its SET ids must echo the sheet choices
for both tiers.

Also confirm Drama 3 access, plan and voice capacity for the client's own
Fish Audio account, using the client's own private storage and credentials.

### 15. survey_fill (manual)

Fill both surveys with the brand images at F13 sizes, the legal name and the
help phone. Fill workflows 04 and 06 with the approved sender and sign-off.
Verify one ready message, delivery holds and receipts. Keep F28 and the voice
paths off until lawyer review (G7) and separate activation. Leave 07-Guest
Interview Invite, 08-Roundtable Start and 09 through 11 in Draft.

Read-back: each survey and workflow shows no gray placeholder and no raw token;
sender and sign-off match the sheet; one ready message only; the
`podcast_delivery_hold` check and the receipt steps are present; 07-Guest
Interview Invite, 08-Roundtable Start and 09 through 11 are still Draft; F28 and
the voice paths are off.

### 16. fb_inspect (auto, read only)

    python3 58-podcast-production-engine/scripts/activate-podcast-fb-workflows.py --location <location_id> --fb-account <ad_account> --fb-audience <audience> --fb-pixel <pixel>

The sheet `facebook.ad_account`, `facebook.audience` and `facebook.pixel` are
passed so the report matches this client's own values. No `--execute` and no
token are passed: this is the read-only report for the explicit location, and
any `PODCAST_FB_*` variable is removed from its environment. It does not add
lead triggers.

### 17. facebook_triggers (manual)

In the authorized workflow builder select the connected page named in the sheet
`facebook.page` and the live lead form named in `facebook.lead_form` on 02, 02a
and 03. The same sheet lists the ad account, audience and pixel the Facebook
workflows use (`facebook.ad_account`, `facebook.audience`, `facebook.pixel`).
Remove trigger placeholders only after confirmation. Check the survey trigger
on 01a. Confirm the required actions before any authorized activation of the
new copies. Keep old copies in Draft, ads off and traffic held.

### 18. survey_reminders (manual)

The two lead-did-not-complete reminder workflows, 02-Fb Podcast Lead That DID
NOT COMPLETE INTERVIEW (workflow 02) and 02a-2nd Fb Podcast Interview (Lead
That DID NOT COMPLETE INTERVIEW) (workflow 02a), are the reminder for a guest
who starts an intake survey and leaves it half done. In the authorized workflow
builder add the partial-survey entry trigger on both: the builder's survey
started or partial submission trigger (or the partial contact creation
trigger), pointed at the intake surveys picked from the builder's own survey
list. Record the exact trigger label.

Both workflows stay Draft and inactive: the trigger starts nothing until the
later authorized activation. Do not add a Facebook lead trigger here; that is
the `facebook_triggers` step.

Read-back: both workflows show the partial-survey entry trigger for the intake
survey, both still Draft and inactive, and no message was sent or tested.
`--confirm survey_reminders` refuses until every earlier step is OK.

Undo: restore the earlier workflow version from version history on both
workflows and leave them Draft.

### 19. journey_sweep (auto)

    python3 58-podcast-production-engine/scripts/journey.py sweep

### 20. monitor_run (auto)

    python3 58-podcast-production-engine/scripts/podcast_monitor.py run

Exit 0 AND `monitor-status.json` beside the job database with a `last_run`
fresh from this run, every task `ok` true (a skipped task with `ok` null does
not count) and the daily sweep `ok` true. A file that merely exists, a stale
`last_run` or any failed or skipped task is FAIL with the task names; a failed
read is never a healthy check.

### 21. rollout_record (auto)

    python3 58-podcast-production-engine/scripts/rollout_record.py

Writes `rollout-record.json` beside the job database and keeps a private copy
in the receipts.

### 22. alarm_enrollment (manual)

Enroll this box in the fleet alarm (F47) and confirm one independent check-in
returns this box's fresh monitor status. F47 is a separate follow-up build; if
its check-in script or alarm workflow is not on the target, this step stays
PENDING and the setup stays incomplete. The alarm reads `monitor-status.json`,
not exit status alone.

### 23. guest_sample_settings (auto)

Writes the sheet `private_recording_folder.folder_reference` as
`PODCAST_GUEST_SAMPLE_FOLDER_ID` and `private_recording_folder.account_reference`
as `PODCAST_GUEST_SAMPLE_ACCOUNT` in the box `openclaw.json` `env.vars` (the
file comes from `PODCAST_OPENCLAW_CONFIG`, else `~/.openclaw/openclaw.json`,
else `/data/.openclaw/openclaw.json`), the settings `guest_sample_store.py`
reads for gate G13. Every other setting is kept; neither value is printed.

Read-back: the box `openclaw.json` `env.vars` reads back
`PODCAST_GUEST_SAMPLE_FOLDER_ID` equal to the sheet `folder_reference` and
`PODCAST_GUEST_SAMPLE_ACCOUNT` equal to the sheet `account_reference`. An equal
existing value is read back and not rewritten. A missing or unreadable
`openclaw.json` or a value that does not read back fails the step and the setup
stays incomplete.

Undo: restore the prior two entries in the box `openclaw.json` `env.vars`, or
remove them.

### 24. survey_links (manual, last, after G10)

See section 7. `--confirm survey_links` refuses until every other step is OK.

## 5. Publisher-side channel guard (closes the F12 evidence gap)

F12 proved repeated-episode protection and distinct observed channels. It did
not prove automatic refusal when two shows share a channel. The guard in
`config/n8n/publish-channel-guard.js` adds that refusal at the publisher
before any publish attempt, not only at setup.

### What it enforces on every publish request

1. The payload `podcast_id` (the proposed channel) is nonblank.
2. The payload `client_email` and `client_last_name` are both nonblank.
   Identity is always the pair, never email alone.
3. The complete roster was readable: at least one row, no error items.
4. The roster is complete: every row has a nonblank email, last name and
   channel. One partial row rejects the whole check.
5. Exactly ONE roster row claims the proposed channel across ALL rows, across
   all clients and all shows. Two rows on one channel refuse even when the two
   rows carry different identities.
6. That one row belongs to the payload client (email and last name both match)
   and is in good standing (`good_standing` is `YES`).

It never falls back to the first matching row or to the raw payload channel.
It writes nothing.

| Verdict | Refusal reason |
| --- | --- |
| `pass` | `effective_channel_id` is that one verified channel. |
| `channel_missing` | The publish request carries no channel. |
| `identity_missing` | `client_email` or `client_last_name` is blank. |
| `roster_unavailable` | The complete roster could not be read or was empty. |
| `roster_partial` | A roster row is missing its email, last name or channel. |
| `channel_unbound` | No roster row binds this channel. |
| `channel_duplicate` | Two or more roster rows claim this channel (any identity). |
| `channel_mismatch` | The one row binding this channel belongs to another client. |
| `not_in_good_standing` | The client is not in good standing. |

Refusal holds only the one publish request in front of the guard. No other
row, show or client is changed, nothing is written, and the caller may retry
after the roster is corrected.

### Exact insertion into `ZpaoEQrHYtDM49y0`

Workflow: "Podcast: Publish Episode (Skill 58)", the one canonical live
publisher. Insert four nodes and rewire one output. Change no existing node.

| New node | Type | Settings |
| --- | --- | --- |
| `Channel Guard  --  Lookup All Roster Rows` | Data Table (`n8n-nodes-base.dataTable`) | resource row, operation get, dataTableId `UWjpksxU2b6TjKow`, matchType anyCondition, returnAll true, no filter. Same shape as `Fleet Gate  --  Lookup All Rows`, pointed at the publish roster table instead of the fleet_standing table. |
| `Channel Guard  --  Complete Roster Verdict` | Code (`n8n-nodes-base.code`) | mode Run Once for All Items; jsCode set to the exact contents of `58-podcast-production-engine/config/n8n/publish-channel-guard.js`. |
| `IF  --  Channel Guard Passed` | IF (`n8n-nodes-base.if`) | one boolean condition: `={{ $json.channel_guard_passed }}` is true. |
| `Respond  --  Channel Guard Refused` | Respond to Webhook (`n8n-nodes-base.respondToWebhook`) | respondWith json, responseCode 409, response body below. |

Response body for `Respond  --  Channel Guard Refused`:

    ={{ { ok: false, reason: $json.channel_guard_verdict, detail: $json.channel_guard_reason_detail, roster_rows_checked: $json.roster_rows_checked, message: 'Publishing is held for this show. The channel did not pass the complete roster check.' } }}

Steps:

1. Open workflow `ZpaoEQrHYtDM49y0` in the n8n editor (Skill 44 private route,
   or a person on the signed-in screen). Do not click Execute workflow and do
   not call the webhook.
2. Add the four nodes above.
3. On `IF  --  Entry Guard Passed`, change the TRUE output target from
   `Idempotency  --  Lookup By Key` to `Channel Guard  --  Lookup All Roster Rows`.
   Leave the FALSE output unchanged (Gmail refused notice plus `Respond  --
   Entry Guard Refused`).
4. Connect `Channel Guard  --  Lookup All Roster Rows` main output to
   `Channel Guard  --  Complete Roster Verdict`.
5. Connect `Channel Guard  --  Complete Roster Verdict` main output to
   `IF  --  Channel Guard Passed`.
6. Connect `IF  --  Channel Guard Passed` TRUE output to `Idempotency  --
   Lookup By Key` (its original target). Connect the FALSE output to
   `Respond  --  Channel Guard Refused`.
7. Save and publish the workflow version.
8. Read back the active version: the four nodes exist; the TRUE branch of
   `IF  --  Entry Guard Passed` enters the lookup node; the FALSE branch of
   `IF  --  Channel Guard Passed` reaches only the respond node; no Podbean
   node is reachable from a refused branch; `Idempotency  --  Upsert Row
   Received` (the first side effect) and every Podbean node are reachable only
   after the guard passes.

Why this point: it is after the entry guard and BEFORE the first side effect
(`Idempotency  --  Upsert Row Received`) and before every Podbean call in the
only surviving publish path. A refused request touches nothing.

### Exact reversal

1. Open workflow `ZpaoEQrHYtDM49y0`.
2. Preferred: restore the previous workflow version from n8n version history and verify. Otherwise, reverse the wiring:
3. Point `IF  --  Entry Guard Passed` TRUE output back to `Idempotency  --
   Lookup By Key`.
4. Connect `IF  --  Channel Guard Passed` TRUE target back out of the path and
   delete the four guard nodes.
5. Save and publish.
6. Read back the same way: no guard node remains, and the TRUE branch of
   `IF  --  Entry Guard Passed` enters `Idempotency  --  Lookup By Key`.

The guard itself never wrote to Podbean, so its removal has no Podbean side
effect. Keep publishing off until the F12 evidence is re-read as sufficient
again.

### Assignment checks around provisioning

- Before provisioning: `preflight_roster` reads the complete roster and
  refuses a missing, partial, duplicated or other-client claim on any expected
  channel (see step 2).
- After provisioning: the `provision` step reads the roster back: one
  good-standing row per show for this client identity and exactly one claim on
  every channel across all rows (see step 3).
- At every publish: the guard read-back above.

### Go-live block

Do not start an installation unless all three proofs exist:

1. The active version of `ZpaoEQrHYtDM49y0` shows the guard in the path from
   the entry guard to every Podbean node (insertion read-back).
2. Every other Podbean-capable workflow is proven unable to complete a publish
   in production (F12 evidence preserved at `live/F12-work-order.md`).
3. The roster read-back is clean.

If any proof is missing, publishing stays off and the installation is held.

## 6. Read-backs at the end of the path

After `journey_sweep`, `monitor_run` and `rollout_record`:

- `monitor-status.json` is fresh beside the job database; each task shows `ok`,
  `last_success` and a short reason; a failed read is never healthy.
- The podcast page shows its three clocks ("Dashboard refreshed", "Sources
  checked", "Last episode activity") and Needs attention is honest about
  Unknown versus zero.
- One fresh check-in exists for this box in the fleet alarm (F47).
- The Command Center `.env.local` holds `PODCAST_GUEST_HELP_PHONE` equal to the
  sheet help phone, so the guest receipt page shows the show's help contact.
- The box `openclaw.json` `env.vars` holds `PODCAST_GUEST_SAMPLE_FOLDER_ID` and
  `PODCAST_GUEST_SAMPLE_ACCOUNT` equal to the sheet private recording folder
  references, so the guest sample storage has its folder and account (G13).
- All three share kit contact fields (`podcast_share_square`,
  `podcast_share_story`, `podcast_share_caption`) exist in the client location.
- The box capability record is loaded by Skill 44 and admits `surveys.list` and
  `surveys.submissions.list` for this location only, so the lost-survey check
  runs instead of reporting unknown.
- `intake-surveys.json` beside the job database names each show's intake survey
  (name, survey id, show slug) and reads back equal to the sheet, so the
  lost-survey check watches this client's own surveys and pairs each submission
  with its own show.
- The reminder workflows 02 and 02a carry the partial-survey entry trigger for
  the intake survey and stay Draft and inactive until activation.
- `rollout-record.json` is written beside the job database and a private copy
  is saved.
- No survey link has been switched yet. That is the last step. No switch runs
  on a failed or unknown check.

## 7. The survey link switch (last, after G10)

Only after G10. Record live separately from merge and testing: the switch log
is its own record. Show every survey reference side by side before switching:

| source | where | old link | new link | undo |
| --- | --- | --- | --- | --- |
| funnel, site, message, workflow, ad or profile | the page, step, message or workflow name | the old survey link | the new survey link | how to restore the old link |

Rules:

- Switch only verified pairs. Read each one back.
- Keep the old answers and the old links for undo.
- Add safe forwarding where approved.
- Log the switch time in 12-hour Eastern time.
- Track intake for the first day.
- A fresh install with no old links uses the verified no-old-links inventory
  instead of pairs; never invent a pair.

Undo: reverse each switched pair from the list back to its old link.

## 8. Reversal and undo of a whole install

For a later authorized install, hold traffic, reverse changed links from the
side-by-side list, restore prior workflow versions, settings, models and
releases from the private receipts, and undo only newly created bindings.
Preserve old answers, existing data and credentials. A snapshot push has no
automatic recall: restore protected settings from the private record and
verify. Keep publishing off if destination safety cannot be proved.

Per-step undo is in the steps table and each step above.

## 9. What stays manual

| Step | Who does it |
| --- | --- |
| `releases` | Operator on the authorized target (first trial: Trevor's own Mac). |
| `snapshot_readback` | Operator, reading the destination location; a person imports once if manual import is needed. |
| `trial_receipt` | Operator in the authorized trial. |
| `survey_fill` | Person or authorized Skill 6 browser control for the client's surveys and workflows. |
| `facebook_triggers` | Authorized workflow builder: connected page and form selected by hand. |
| `survey_reminders` | Authorized workflow builder: partial-survey entry trigger added on 02 and 02a by hand; both stay Draft and inactive. |
| `alarm_enrollment` | Operator, through F47 once F47 is present. |
| `survey_links` | Operator after G10, last. |

## 10. What this kit never does

- No guest message. Convert and Flow sends every message.
- No publish, no Podbean call, no episode upload.
- No snapshot push of its own. The one exception is the provisioner's STEP 0
  automated snapshot request, delegated by step 4 to the one client location
  named in the sheet (`client.location_id`) and to no other account. No other
  account push, no link switch.
- No custom value outside `podcast_guest_invite_hook_url`,
  `podcast_roundtable_invite_hook_url`, `podcast_roundtable_reminder_hook_url`
  and `be_featured_link`, and only in the sheet's own Convert and Flow location.
- No contact field created, changed or deleted; the share field check only
  reads the list.
- No capability admission beyond the two survey reads of the lost-survey check,
  and only in the record bound to the sheet location.
- No Command Center change beyond the one `PODCAST_GUEST_HELP_PHONE` line in
  its `.env.local`.
- No second five-minute schedule and no gateway restart by hand.
- No secret, token, key or client value in Git; no secret printed.
- No root run.
- No workflow activated; the reminder workflows 02 and 02a stay Draft and off
  until the later authorized activation.
- No ads on, no voice path on, no F28 on until G7 and separate activation.
