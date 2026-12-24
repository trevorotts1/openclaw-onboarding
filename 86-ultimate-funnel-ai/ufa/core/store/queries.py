"""Every SQL statement the store runs, written one way: `?` parameters, lower-case names, plain SQL both
databases accept (SQL-RULES.md). A test reads each statement and fails on a forbidden word.
The few lines that differ by database live in dialect.py."""

# ---- the store's stamp ---------------------------------------------------------------------------------
GET_META = "SELECT meta_value FROM store_meta WHERE meta_key = ?"
PUT_META_FIRST = "INSERT INTO store_meta (meta_key, meta_value) VALUES (?, ?) ON CONFLICT (meta_key) DO NOTHING"
PUT_META = "INSERT INTO store_meta (meta_key, meta_value) VALUES (?, ?) ON CONFLICT (meta_key) DO UPDATE SET meta_value = excluded.meta_value"

# ---- stored records ------------------------------------------------------------------------------------
NEXT_RECORD_SEQ = "SELECT COALESCE(MAX(seq), 0) + 1 FROM records WHERE client_id = ?"
RECORD_REVS = "SELECT revision, seq, text FROM records WHERE client_id = ? AND kind = ? AND record_id = ? ORDER BY revision"
RECORD_LATEST = "SELECT text FROM records WHERE client_id = ? AND kind = ? AND record_id = ? ORDER BY revision DESC LIMIT 1"
RECORD_AT = "SELECT text FROM records WHERE client_id = ? AND kind = ? AND record_id = ? AND revision = ?"
RECORD_LATEST_ALL = (
    "SELECT r.text FROM records r WHERE r.client_id = ? AND r.kind = ? AND r.revision = "
    "(SELECT MAX(m.revision) FROM records m WHERE m.client_id = r.client_id AND m.kind = r.kind "
    "AND m.record_id = r.record_id) ORDER BY r.seq")
INSERT_RECORD = "INSERT INTO records (client_id, kind, record_id, revision, seq, run_id, text) VALUES (?, ?, ?, ?, ?, ?, ?)"

# ---- the command log -----------------------------------------------------------------------------------
NEXT_COMMAND_SEQ = "SELECT COALESCE(MAX(seq), 0) + 1 FROM commands WHERE client_id = ?"
COMMAND_BY_KEY = ("SELECT digest, command_text, result_state, result_text FROM commands "
                  "WHERE client_id = ? AND request_key = ?")
INSERT_COMMAND = ("INSERT INTO commands (client_id, request_key, seq, run_id, digest, command_text, result_state, result_text) "
                  "VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)")
SET_COMMAND_RESULT = "UPDATE commands SET result_state = ?, result_text = ? WHERE client_id = ? AND request_key = ?"
COMMAND_RESULT = "SELECT result_text FROM commands WHERE client_id = ? AND request_key = ?"
OPEN_COMMANDS = "SELECT command_text, result_state, result_text FROM commands WHERE client_id = ? AND run_id = ? ORDER BY seq"

# ---- events and the outbound queue ---------------------------------------------------------------------
NEXT_EVENT_SEQ = "SELECT COALESCE(MAX(seq), 0) + 1 FROM events WHERE client_id = ?"
EVENT_BY_ID = "SELECT given_text, kind, text FROM events WHERE client_id = ? AND event_id = ?"
INSERT_EVENT = "INSERT INTO events (client_id, event_id, run_id, kind, seq, given_text, text) VALUES (?, ?, ?, ?, ?, ?, ?)"
INSERT_OUTBOX = "INSERT INTO outbox (client_id, seq, event_id, run_id, sent_at) VALUES (?, ?, ?, ?, NULL)"
EVENTS_FOR_RUN = "SELECT event_id, kind, text FROM events WHERE client_id = ? AND run_id = ? ORDER BY seq"
UNSENT_OUTBOX = ("SELECT o.seq, e.kind, e.text FROM outbox o JOIN events e ON e.client_id = o.client_id AND e.seq = o.seq "
                 "WHERE o.client_id = ? AND o.sent_at IS NULL ORDER BY o.seq")
MARK_SENT = "UPDATE outbox SET sent_at = ? WHERE client_id = ? AND seq = ? AND sent_at IS NULL"
COUNT_UNSENT = "SELECT COUNT(*) FROM outbox WHERE client_id = ? AND sent_at IS NULL"

# ---- the job queue -------------------------------------------------------------------------------------
NEXT_JOB_SEQ = "SELECT COALESCE(MAX(seq), 0) + 1 FROM jobs WHERE client_id = ?"
JOB_BY_KEY = "SELECT text FROM jobs WHERE client_id = ? AND request_key = ?"
JOB_BY_ID = "SELECT text FROM jobs WHERE client_id = ? AND job_id = ?"
INSERT_JOB = ("INSERT INTO jobs (client_id, job_id, request_key, run_id, doer, state, runner, claimed_until, seq, text) "
              "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
EXPIRED_JOBS = "SELECT job_id, text FROM jobs WHERE client_id = ? AND state = 'running' AND claimed_until <= ?"
CLAIMABLE_JOB = ("SELECT text FROM jobs WHERE client_id = ? AND state = 'queued' "
                 "AND (? IS NULL OR run_id = ?) AND (? IS NULL OR doer = ?) AND (? IS NULL OR job_id = ?) ORDER BY seq LIMIT 1")
UPDATE_JOB = "UPDATE jobs SET state = ?, runner = ?, claimed_until = ?, text = ? WHERE client_id = ? AND job_id = ?"
STOPPABLE_JOBS = ("SELECT job_id, text FROM jobs WHERE client_id = ? AND run_id = ? AND state IN ('queued', 'waiting') "
                  "AND (? IS NULL OR doer = ?) ORDER BY seq")
JOBS_FOR_RUN = "SELECT text FROM jobs WHERE client_id = ? AND run_id = ? ORDER BY seq"

# ---- leases --------------------------------------------------------------------------------------------
LEASE_GET = "SELECT holder, epoch, until FROM leases WHERE client_id = ? AND name = ?"
LEASE_PUT = ("INSERT INTO leases (client_id, name, holder, epoch, until) VALUES (?, ?, ?, ?, ?) "
             "ON CONFLICT (client_id, name) DO UPDATE SET holder = excluded.holder, epoch = excluded.epoch, "
             "until = excluded.until")
LEASE_EXPIRE = "UPDATE leases SET until = ? WHERE client_id = ? AND name = ?"
