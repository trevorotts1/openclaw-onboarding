# FLEET-ALARM: One alarm for every client (F47)

F47 ships one importable n8n workflow, one restricted box-side check-in script and this document.
The workflow ships with `"active": false`. Nothing was imported, scheduled, executed, or sent to
build it, and no live workflow, account or client box was changed.

G14 is answered: one n8n schedule every five minutes, and independent alerts to Trevor from n8n.
The alarm ships off. Private routing is configured only at authorized activation.

## Files

| File | What it is |
| --- | --- |
| `58-podcast-production-engine/config/n8n/podcast-fleet-alarm.workflow.json` | The inactive n8n export. One five-minute trigger for every enrolled box. |
| `58-podcast-production-engine/scripts/podcast-monitor-checkin.py` | The restricted, authenticated, non-agent command each enrolled box runs for one tick. |
| `58-podcast-production-engine/FLEET-ALARM.md` | This document: import, enrollment, credentials by reference, proof of coverage, activation and undo. |

The alarm reuses F46 (`scripts/podcast_monitor.py`, `config/monitor-tasks.json`) and F43
(`config/journey-deadlines.json`). It does not reimplement monitor task logic and it adds no
second schedule on any box. The one daily box schedule is unchanged.

## How one run works

One run of the workflow, traced node by node:

1. `Schedule - every five minutes` (`n8n-nodes-base.scheduleTrigger`, every 5 minutes). This is
   the only trigger. It replaces nothing and adds no box schedule.
2. `Config - read alarm settings` reads every row of the private `podcast_fleet_alarm_config`
   table: `every_minutes`, `warn_after_missed_checkins`, `escalate_after_missed_checkins`,
   `expected_boxes`, `operator_chat_id`.
3. `Roster - read every page` reads every row of the private `podcast_fleet_roster` table
   (`returnAll: true` reads all pages). `State - read per-box state` reads
   `podcast_fleet_alarm_state`. `Outbox - read ledger` reads `podcast_fleet_alarm_outbox`.
4. `Alarm - plan box checks` validates the config, roster and state, then emits one item per
   enrolled box plus one run summary item. It settles identity, dedupe and coverage before any
   box is contacted:
    - Stable identity is `client_key` + `box_key`. Both must match `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`.
    - An exact duplicate row collapses to one box. Two rows for one `box_key` with different
      `client_key` or `transport_alias` are a conflict: that box is held out and reported.
    - A roster row with an invalid shape is reported; it is never silently dropped.
    - Known boxes are the `box_key` rows in the state table (the reserved `_coverage` row is not
      a box). A known box missing from the roster is listed in the coverage report, never
      dropped, and its state row is left untouched that run.
    - Coverage state is one of: `roster_unreadable`, `roster_empty`, `roster_partial:<parts>`
      (invalid rows, conflicting duplicates, missing known boxes, short of `expected_boxes`,
      more rows than `expected_boxes`, or more valid boxes than the serial capacity) or `ok`.
      A non-ok state is reported to the operator once per distinct state, and recovery is
      reported once.
    - For each valid box it builds the one fixed, bounded command below and the interval tick
      id `<box_key>:<interval_id>`, where `interval_id = floor(now_ms / (every_minutes * 60000))`.
5. `IF - box check item` sends box items to `Check-in - invoke fixed command`
   (`n8n-nodes-base.executeCommand`, `executeOnce: false`) and passes the run summary straight
   to `Merge - results and summary`.
6. `Alarm - evaluate` applies the per-box state machine (below) and writes nothing itself; it
   emits `state` items (per box and the reserved `_coverage` row) and `outbox` items (new and
   pending messages).
7. `IF - state row` routes state items to `State - save box rows` (upsert by `box_key`) and
   outbox items to `Outbox - save messages` (upsert by `out_id`).
8. `Alerts - list messages to send` builds one message item per pending outbox row.
   `Alerts - send to operator route` sends each message (Telegram `sendMessage` on the
   separately configured operator route). `Alerts - record send result` and
   `Outbox - record attempts` mark a confirmed send `sent` and count the attempt. A send is
   confirmed only when the operator route returned a message id; a failed send or a reply with
   no message id stays `pending`, is re-emitted and is retried on the next run until it is
   confirmed.
9. Nothing in this workflow reads the Command Center page or its API, and nothing depends on a
   box being up. With the dashboard closed and every box down, the schedule still runs and the
   operator route still receives the alerts.

## The numbers and where they come from

The timing numbers live in one place for the whole project:
`58-podcast-production-engine/config/journey-deadlines.json`, `podcast_engine.journey_deadlines.monitor`:

    every_minutes                       5
    warn_after_missed_checkins          2
    escalate_after_missed_checkins      3

The n8n export cannot read that file at runtime, so the numbers are mirrored in the private
`podcast_fleet_alarm_config` rows at enrollment (copy them from the config file; do not type a
new value). Two guards keep the mirror honest:

- Every check-in reply carries the box's own `config` block, read from the box's
  `config/journey-deadlines.json`. If any of the three numbers differs from the alarm config
  rows, the box is treated as an unhealthy read (`config drift: <names>`) and the operator is
  told.
- `podcast-monitor-checkin.py` reads the same three numbers from the same config file and
  refuses a config where the values are missing or the thresholds are out of order.

The schedule trigger itself is every 5 minutes; it mirrors `monitor.every_minutes`.

The per-box wait bound is derived, not typed into the roster. Let `boxes` be the number of
valid roster boxes after dedupe. The `timeout -k 2 <wait_seconds + 3>s` wrapper can take
`wait_seconds + 5` seconds per box (TERM at `wait_seconds + 3`, KILL 2 seconds later), and 30
seconds are reserved for the rest of the run, so the plan allows
`boxes * (wait_seconds + 5) <= every_minutes * 60 - 30`:

    wait_seconds = min(floor(every_minutes * 60 / 4),
                       floor((every_minutes * 60 - 30) / boxes) - 5)

At 5 minutes and 25 boxes that is `min(75, floor(270 / 25) - 5) = 5` seconds per box, and the
serial worst case is `25 * (5 + 5) = 250` seconds, inside the 300-second interval. The command
sets `ConnectTimeout=min(wait_seconds, 8)` and passes `--budget-seconds <wait_seconds>` so the
box script answers inside the same bound. A dead box costs at most its bound and the run moves
on. The serial model has a hard enrollment cap: `wait_seconds` must be at least 5 seconds, so
one five-minute run can check at most `floor((5 * 60 - 30) / (5 + 5)) = 27` boxes. When the
valid roster has more boxes than the cap, the plan checks no box and reports
`roster_partial:over_capacity=<boxes>_of_<cap>`; move check-ins to parallel lanes before
enrolling more boxes.

## Private Data Tables (outside the boxes)

Create these four n8n Data Tables (exact names and columns). They are private: no row is in the
export, and no address, credential value or client data is in the export.

`podcast_fleet_alarm_config` (`key`, `value`):

    every_minutes                    5
    warn_after_missed_checkins       2
    escalate_after_missed_checkins   3
    expected_boxes                   <number of enrolled boxes>
    operator_chat_id                 <private operator Telegram chat id, at activation only>

`podcast_fleet_roster` (`box_key`, `client_key`, `transport_alias`):

    box_key          stable per box, unique
    client_key       stable per client
    transport_alias  the private per-box SSH host alias on the n8n host (never an address here)

`podcast_fleet_alarm_state` (`box_key`, `client_key`, `last_interval`, `consecutive_misses`,
`last_good_reads_at`, `last_run_seen`, `alert_stage`, `reads_state`, `recovery_pending`, `updated_at`).
The reserved row `box_key = _coverage` (`client_key = _alarm_`) holds roster coverage state;
it cannot collide with a box because box keys start with a letter or digit.

`podcast_fleet_alarm_outbox` (`out_id`, `msg_kind`, `box_key`, `text`, `status`, `attempts`,
`created_at`, `sent_at`, `updated_at`).

## The per-box check-in command

The fixed command on an enrolled box, run as the normal user over that box's verified per-box
transport:

    python3 ~/.openclaw/skills/58-podcast-production-engine/scripts/podcast-monitor-checkin.py tick --box-key <box_key> --tick <tick_id> --budget-seconds <n>

The alarm's `transport_alias` resolves to that command through the private ssh config on the n8n
host; the remote shell snippet also tries `/data/.openclaw/skills/...` when the home path is
absent. The `timeout` bound is on the n8n host side.

What the script does for one tick:

- Refuses root (exit 3). Runs as the normal user only.
- Accepts only `tick` (and the read-only `verify`) and only the three arguments above. It takes
  no command argument and never executes anything from its caller. The only child process it
  runs is `<skill>/scripts/podcast_monitor.py run`, plus the monitor's own configured tasks.
- Reads the private enrollment file `fleet-alarm-enrollment.json` beside the job database
  (`~/.openclaw/podcast-engine/`, or the directory of `$PODCAST_DB_PATH`). It must be a regular
  file owned by the running user with no group or other permissions (mode 0600):
  `{"box_key": "...", "client_key": "...", "enrolled_at": "..."}`. A missing, open or
  mismatched enrollment, or a `--box-key` that does not match it, answers
  `status: wrong_identity` and runs nothing.
- Rejects a tick id already handled (`status: replayed`) and a tick that arrives while another
  tick holds the lock (`status: overlapping`, `fcntl.flock` non-blocking on
  `monitor-checkin.lock`). Both run nothing.
- Runs `podcast_monitor.py run` at most once per monitor interval. The interval id is
  `floor(now / (every_minutes * 60))`; the state file `monitor-checkin-state.json` records the
  interval and a bounded tick ledger (64 ids), mode 0600. A new tick in an interval that already
  ran does not run the monitor again; it reports the current status.
- Runs the monitor with a child budget of `max(2, budget - 1)` seconds so the answer leaves the
  box before the transport timeout. When `--budget-seconds` is omitted the budget is the whole
  monitor allowance: the sum of the configured task `timeout_seconds` plus the daily sweep
  timeout plus the in-code roundtable start check (120 seconds) plus the alert allowance
  (30 seconds) plus one second. For the shipped nine 120-second tasks that is
  `9 * 120 + 120 + 120 + 30 + 1 = 1351` seconds, so the child timeout (`1350` seconds) covers
  the tasks, the roundtable check, the daily sweep and alert processing without killing a task
  mid-run.
- Reads `monitor-status.json` and `alert-undelivered.json` beside the job database. It decides
  health from `monitor-status.json`, not from the monitor's exit code: `last_run` must parse and
  be at or after the start of the current interval (fresh), every task in `config/monitor-tasks.json`
  must be present with `ok: true`, every other task the monitor reports (its roundtable start
  check) must also be `ok: true`, the daily sweep (when reported) must be `ok: true`, and no task
  may be failed (`ok: false`) or skipped (`ok: null`).
  A timely answer that fails this is `status: unhealthy`, `ok: false`, never a healthy check.
- Answers one JSON object with only: `schema`, `status`, `ok`, `tick`, `box_key`, `ran_monitor`,
  `run_note`, `monitor_exit`, `last_run`, `fresh`, `last_good_run`, `tasks` (per task `ok`,
  `last_success`, safe `reason`), `missing_tasks`, `failed_tasks`, `config` (the three monitor
  numbers), `pending_alerts` (the newest 50 sanitized from `alert-undelivered.json`, each with a
  stable `id`), `pending_alerts_total` (how many are waiting), `checked_at`.
- Sanitizes every reason and message text: bearer and token shapes, hex runs of 32 or more,
  email addresses and phone numbers are replaced with `[redacted]`, text is truncated, and only
  the fields listed above leave the box. No credential, path, hostname or guest detail is
  returned.

Rejections still print a JSON answer (`status` says `wrong_identity`, `replayed`, `overlapping`,
`blocked_model_path`, `config_invalid`, `invalid_request` or `error`) and exit 0; the alarm reads
status and `ok`, never the exit code. Exit 2 is argparse usage, exit 3 root refusal.

`podcast-monitor-checkin.py verify` is a read-only operator check of enrollment, config, the
deterministic task allowlist and the monitor script. It prints one JSON object and is used in
the proof below.

### No agent and no model path

- The check-in never uses an OpenClaw hook, the intake hook, or any hook mapping, and never wakes
  an agent. It is not a gateway call and spends no model tokens.
- The monitor path is deterministic: `podcast_monitor.py` runs the tasks in
  `config/monitor-tasks.json`. The check-in refuses to run when any configured task script is
  outside the deterministic allowlist: `intake_reconcile.py`, `journey.py`, `job_events.py`,
  `delivery_tracker.py`, `board_sync.py`, `delete_guest_samples.py`, `guest_sample_store.py`,
  `podcast_state.py`, `ledger.py`.
  Any other script answers `status: blocked_model_path` with the task and script named, runs
  nothing, and the alarm sends a `PODCAST FLEET ALARM BLOCKED` message; activation stops.
- `alert-dedup.py` inside the monitor may call the gateway CLI `openclaw message send` for the
  F46 local alerts; that is a message send, not an agent turn. No code on this path calls a
  model router or an agent.

## Per-box state machine (what the alarm counts)

State per box lives only in `podcast_fleet_alarm_state`, never on the boxes. An interval is
evaluated once: if `last_interval` already equals the run's interval id, that box is skipped
for the run, so a duplicate run or a re-delivered tick cannot count twice.

A **timely answer** is a reply whose `tick` and `box_key` match the box asked, with `status` of
`ok` or `unhealthy`. A **fresh answer** is a timely answer whose `last_run` is present and at or
after the start of the current interval (`fresh: true`). Only a fresh answer resets silence.

- Healthy answer (fresh, `status: ok`, `ok: true`, every task `ok: true`, no missing task, no
  config drift): `consecutive_misses = 0`, `alert_stage = none`, `reads_state = ok`,
  `last_good_reads_at` and `last_run_seen` become the fresh `last_run`. If the box had any alert
  or reads problem outstanding, one `PODCAST FLEET ALARM RECOVERED` message is sent.
- Fresh but unhealthy answer (a timely reply whose fresh `last_run` has a failed or skipped
  task, a missing task, or config drift): this is a separate unhealthy state, never a healthy
  check. `consecutive_misses = 0` (silence resets on the fresh response), `alert_stage = none`,
  and the box enters the reads unhealthy state. One `PODCAST FLEET ALARM WARN ... reads are not
  healthy` message is sent per distinct failing signature (status, failed or skipped task
  reasons, missing tasks, config drift). The signature repeating is quiet. The box stays not
  healthy until a healthy answer, which sends the one RECOVERED message.
- No timely fresh answer: `consecutive_misses` increases by 1. This covers a timeout, ssh or
  transport error, non-JSON answer, tick or box key mismatch, `wrong_identity`, `replayed`,
  `overlapping`, `blocked_model_path`, `config_invalid`, and a stale reply (a timely answer
  whose `last_run` is not fresh).
    - At exactly `warn_after_missed_checkins` (2) with `alert_stage = none`: one
      `PODCAST FLEET ALARM WARN ... missed N check-ins` message; `alert_stage = warned`.
    - At `escalate_after_missed_checkins` (3) or more when not escalated: one
      `PODCAST FLEET ALARM ESCALATED ... missed N check-ins` message; `alert_stage = escalated`.
    - Further misses keep counting `consecutive_misses` but send nothing until a fresh answer.
  Each missed interval is counted once and carries the reply status or transport reason.

Roster coverage state is reported once per distinct state (`PODCAST FLEET ALARM ROSTER ...`),
once on recovery (`... ROSTER RECOVERED`), and a known box missing from the roster is named in
the report. When the roster is unreadable or empty, no box is evaluated and no per-box miss is
counted that run.

## Alerts, relay and the operator route

- The operator route is the `Alerts - send to operator route` node (`n8n-nodes-base.telegram`,
  `sendMessage`). It sends straight from n8n to the chat id in the private config row through a
  separately configured n8n Telegram credential. It does not depend on any box, on the box's
  OpenClaw gateway, or on the Command Center. The credential and the chat id are configured only
  at authorized activation (G14) and are never in the export.
- Every message passes through `podcast_fleet_alarm_outbox` before it is sent. `out_id` is the
  stable identifier: `miss|<box_key>|<interval>|warned|escalated`,
  `reads|<box_key>|<sig>|<interval>`, `recover|<box_key>|<interval>`,
  `blocked|<box_key>|<hash>|<last_good_reads_at>`, `coverage|<hash>|<interval>`,
  `coverage|recovered|<interval>`, `relay|<box_key>|<alert id>`,
  `relay-backlog|<box_key>|<hash>`, `config|<hash>|<day>`,
  `state|unreadable|<day>`. The reads `<sig>` covers the status, failed or skipped tasks,
  missing tasks and config drift, not `last_run`, so an unchanged failing state re-evaluated on
  the next cycle is quiet; a transition that recurs after a recovery gets a new interval suffix
  and warns again. The blocked warning is keyed by its reason and the box's last good read, so
  it is sent once while the same block lasts and again only after a later recovery. A config or
  state read failure is reported once per day while it lasts.
- A message is retained as `pending` until a send is confirmed by a returned message id
  (`message_id` or `messageId`, direct or under `result`). A failed send, a missing result or a
  reply without a message id stays pending, is re-emitted on every run and retried, and is
  never lost and never silently re-created: an `out_id` already in the outbox (pending or
  sent) is not duplicated.
- Undelivered local alerts: the check-in returns the newest `pending_alerts` (up to 50, the
  limit `MAX_PENDING_ALERTS`) from the box's `alert-undelivered.json`, each with a stable `id`
  (sha256 of its identifying fields), and reports how many are waiting in
  `pending_alerts_total`. The alarm relays each listed alert once by `relay|<box_key>|<alert id>`
  from any valid matching reply (healthy, unhealthy or stale), appends the alert id to the
  message, and never edits or clears the box file. When `pending_alerts_total` is larger than
  the list the alarm was given, it says so once per distinct total
  (`relay-backlog|<box_key>|<hash>`): `PODCAST FLEET ALARM UNDELIVERED ALERTS WAITING` names how
  many are waiting. An already-queued id is not queued again; a pending one is retried until
  confirmed.
- The alarm sends no guest message, no survey, no episode, no publish or production workflow.

## Import (offline; do only as part of an authorized activation)

1. Confirm the file parses and passes the repository validator:

       python3 58-podcast-production-engine/scripts/validate_n8n_workflow.py 58-podcast-production-engine/config/n8n/podcast-fleet-alarm.workflow.json

2. In n8n (`https://main.blackceoautomations.com`, top level of the Personal project; there is
   no podcast folder), use Import from File (or `n8n import:workflow`) with the export.
3. Confirm the workflow is named `Podcast: fleet alarm (Skill 58)`, has `active: false`, one
   Schedule Trigger at every 5 minutes, and the nodes listed above.
4. Create the four private Data Tables and fill the config rows and roster rows only as
   described below. The import itself carries no rows.
5. Attach the operator Telegram credential to `Alerts - send to operator route` (the only node
   credential; the export has none). Save. Leave the workflow off.

## Private roster enrollment

Per box, as an authorized operator (never in the build):

1. On the box, as the normal user, create the private enrollment file beside the job database:
   `fleet-alarm-enrollment.json`, mode 0600, owned by that user, with `box_key`, `client_key`
   and `enrolled_at`. Choose stable `client_key` and `box_key` values and never reuse or rename
   them (they are the state, outbox and relay keys).
2. On the n8n host, create the private per-box ssh transport named by `transport_alias`: a host
   alias with the box's user, key and verified host key (for example an ssh config entry with
   `HostName`, `User`, `IdentityFile` and `StrictHostKeyChecking=yes`). The alias is the only
   value the roster row carries; the address and key never enter the repo or the export.
3. Confirm from the n8n runtime, as the user n8n runs as, that the fixed command answers for
   that alias and box key (use the read-only `verify` subcommand first), and that the box's
   `podcast-monitor-checkin.py verify` reports `"ok": true`.
4. Add the roster row (`box_key`, `client_key`, `transport_alias`), raise `expected_boxes` to the
   number of enrolled boxes, and confirm every other known box is still in the roster.

Credential references only: this document, the export, the roster rows and the box scripts name
credentials and transports; they never hold a credential value, address or client name.

## Proof of coverage (at activation, with a test recipient; not run in this build)

Static checks on the export and the script (already part of review):

- The export parses, `active` is false, the validator passes, and no address, credential value
  or client data is in the file.
- Static trace: one schedule -> config -> roster (all pages) -> state -> outbox -> plan -> one
  fixed command per box -> evaluate -> state save -> outbox save -> send -> record. Both
  thresholds (2 and 3), read failures, recovery and the independent delivery path appear once.

Activation-time proof, first on Trevor's own Mac and never a client box:

1. Import, fill the tables with one enrollment row for the Mac and the five config rows
   (including `operator_chat_id`), attach the operator credential. Run the workflow manually
   once and read the execution: the Mac's `verify` answers ok; the check-in answer shows
   `ran_monitor: true`, fresh `last_run`, all tasks ok; the state row shows
   `consecutive_misses 0`, `reads_state ok`; no alert is sent.
2. Run manually again inside the same five-minute interval: the state row's `last_interval`
   matches, the monitor does not run twice, and no miss is counted.
3. Replay the last tick id by hand on the Mac: answer `status: replayed`, no monitor run.
4. Make one interval miss (for example point `transport_alias` at an unreachable alias for two
   intervals): after the second miss exactly one WARN arrives; after the third one ESCALATE
   arrives; the next healthy interval sends one RECOVERED. Restore the alias.
5. Force one failed required read (for example a task that exits nonzero): the timely reply is
   `ok: false`, one reads WARN arrives, silence does not advance, and the next healthy run sends
   one RECOVERED.
6. Remove a known box row while `expected_boxes` stays at the enrolled count: one ROSTER message
   names the missing box; restore the row and one ROSTER RECOVERED arrives.
7. Put one test entry (no guest data) in `alert-undelivered.json` on the Mac: exactly one
   UNDELIVERED ALERT message with its alert id arrives, and a second run does not repeat it.
8. Stop the Mac's transport and let the schedule run: WARN then ESCALATE still arrive on the
   operator route while the box is down.
9. Clear the test rows from the state and outbox tables (keep the config and roster rows only
   for real enrollments) before activating on any further box.

## Activation

Only after G14 routing is configured and the proof above passes, with authorization:

1. Confirm the operator credential is attached and `operator_chat_id` is filled.
2. Confirm the roster is complete against `expected_boxes` and every alias answers `verify`.
3. Switch the workflow Active on. This is the single five-minute schedule. Do not add a cron or
   any second schedule on any box; the one daily box schedule stays as it is.
4. Record the workflow id, the activation time in 12-hour Eastern, and the roster count.

## Undo

- Repo: revert this feature through the batch merger.
- After an authorized deployment: switch only this workflow's Active off. That disables the
  five-minute schedule and nothing else; prior schedules on every box stay as they are.
- Remove the new check-in access: delete the per-box transport aliases and keys created for this
  alarm from the n8n host and remove the per-box `fleet-alarm-enrollment.json` files.
- Keep the Data Tables rows (state, outbox) and the boxes' `monitor-status.json`,
  `alert-undelivered.json` and `monitor-checkin-state.json` as they are, so history and
  undelivered alerts are preserved.

## What was not done in this build

- No import, no execution, no n8n change, no live workflow or schedule touched.
- No box was opened, no transport created, no message sent, no test run.
- No new test file was written and no product test was run.
