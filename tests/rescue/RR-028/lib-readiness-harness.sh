#!/usr/bin/env bash
# tests/rescue/RR-028/lib-readiness-harness.sh
#
# Shared harness for the RR-028 batteries. Builds a HERMETIC synthetic box
# (temp dirs only), a persistent mock `openclaw` CLI backed by a JSON job store
# plus a real sqlite `cron_jobs` store, and a loopback receiver stub. Nothing
# here touches a live gateway, a live receiver, a real credential or the repo
# tree.
#
# THE one rule every case follows: a state is asserted from the JSON the tool
# PRINTS plus the rc it returns, and every "the tool refused" assertion is
# paired with a control proving the observer could have seen the opposite
# (a recorded argv, a stored job, a written receipt).
#
# Sourced, never executed. Expects the battery to set PASS/FAIL and to define
# ok()/bad().

RR028_REPO="${RR028_REPO:?RR028_REPO must point at the repo root}"

rr028_require_files() {
  _miss=""
  for _f in "$RR028_REPO/65-rescue-receiver/wire.sh" \
            "$RR028_REPO/65-rescue-receiver/rr-readiness.sh" \
            "$RR028_REPO/shared-utils/rr-readiness.sh" \
            "$RR028_REPO/shared-utils/rescue-env.sh" \
            "$RR028_REPO/shared-utils/oc-env-descriptor.sh"; do
    [ -f "$_f" ] || _miss="$_miss $_f"
  done
  if [ -n "$_miss" ]; then echo "FATAL: missing RR-028 file(s):$_miss"; exit 2; fi
  command -v python3 >/dev/null 2>&1 || { echo "FATAL: no python3"; exit 2; }
  command -v curl >/dev/null 2>&1 || { echo "FATAL: no curl"; exit 2; }
}

# ---------------------------------------------------------------------------
# rr028_make_box <box-dir> [store-lines-file]
#   Creates <box>/.openclaw with the installed skill layout (skills dir +
#   secrets + state + bin) and copies the REAL scripts under test. The store
#   defaults to an enrolled synthetic box.
# ---------------------------------------------------------------------------
rr028_make_box() {
  _box="$1"; _store="${2:-}"
  mkdir -p "$_box/.openclaw/skills/65-rescue-receiver" \
           "$_box/.openclaw/skills/shared-utils" \
           "$_box/.openclaw/secrets" \
           "$_box/.openclaw/state/rr-receiver" \
           "$_box/.openclaw/workspace" \
           "$_box/bin"
  # DEC6 RR-E15d deleted the pick-up script from the repository; wire.sh and the
  # readiness engine still name its installed path until RR-E15a lands. The fixture
  # carries a one-line placeholder at that path so the wiring gate still sees "a file".
  if [ -f "$RR028_REPO/65-rescue-receiver/rescue-poll.sh" ]; then
    cp "$RR028_REPO/65-rescue-receiver/rescue-poll.sh" "$_box/.openclaw/skills/65-rescue-receiver/"
  else
    printf '#!/bin/sh\n# rr028 fixture placeholder: the pick-up script was removed (DEC6 RR-E15d)\nexit 0\n' \
      > "$_box/.openclaw/skills/65-rescue-receiver/rescue-poll.sh"
  fi
  cp "$RR028_REPO/65-rescue-receiver/wire.sh"        "$_box/.openclaw/skills/65-rescue-receiver/"
  cp "$RR028_REPO/65-rescue-receiver/rr-readiness.sh" "$_box/.openclaw/skills/65-rescue-receiver/"
  cp "$RR028_REPO/shared-utils/rescue-env.sh"        "$_box/.openclaw/skills/shared-utils/"
  cp "$RR028_REPO/shared-utils/rr-readiness.sh"      "$_box/.openclaw/skills/shared-utils/"
  cp "$RR028_REPO/shared-utils/oc-env-descriptor.sh" "$_box/.openclaw/skills/shared-utils/"
  # RRX-019h: the fixture carries the FULL file set the installer's own claim
  # checks (rr_install_verify.py --include-added), so a case can never fail --
  # or pass -- for a file this basket never installed. The four files other
  # lanes add get a one-line valid Python placeholder when the repository does
  # not have them yet; the placeholder carries no fixture token, so the
  # credential-leak case (test_safe_probe.sh) stays honest.
  mkdir -p "$_box/.openclaw/skills/65-rescue-receiver/contracts"
  for _rr028_rel in \
      65-rescue-receiver/rescue-notification.py \
      65-rescue-receiver/rr-intake-auth-check.sh \
      65-rescue-receiver/rr_install_verify.py \
      65-rescue-receiver/rr_escalate.py \
      65-rescue-receiver/rr_journal_check.py \
      65-rescue-receiver/rr_owner_message.py \
      65-rescue-receiver/rr_intake_classify.py \
      65-rescue-receiver/contracts/result-v3.schema.json \
      shared-utils/rescue-supervise.py; do
    _rr028_dst="$_box/.openclaw/skills/$_rr028_rel"
    if [ -f "$RR028_REPO/$_rr028_rel" ]; then
      cp "$RR028_REPO/$_rr028_rel" "$_rr028_dst"
    else
      case "$_rr028_rel" in
        *.py) printf 'pass  # rr028 fixture placeholder for a file another lane adds\n' > "$_rr028_dst" ;;
      esac
    fi
  done
  if [ -n "$_store" ] && [ -f "$_store" ]; then
    cp "$_store" "$_box/.openclaw/secrets/.env"
  else
    printf 'RR_RECEIVER_URL=http://127.0.0.1:1/rr\nRR_BOX_TOKEN="tok-synthetic-rr028"\nRR_BOX_SLUG=box-synthetic\n' \
      > "$_box/.openclaw/secrets/.env"
  fi
  chmod 600 "$_box/.openclaw/secrets/.env"
  printf '{"jobs":[]}' > "$_box/jobs.json"
  : > "$_box/calls.log"
  : > "$_box/argv.log"
  rr028_mock_openclaw "$_box"
}

# ---------------------------------------------------------------------------
# The mock openclaw CLI. Persistent JSON store + a REAL sqlite cron_jobs store
# so the engine's two readback views can both be exercised. Every invocation is
# recorded as a NUL-safe, one-argv-element-per-line block so an assertion can
# prove an argument was NOT word-split.
# ---------------------------------------------------------------------------
rr028_mock_openclaw() {
  _box="$1"
  cat > "$_box/bin/openclaw" <<'MOCKEOF'
#!/usr/bin/env python3
"""RR-028 mock `openclaw` CLI. Store: $RR028_JOBS. Call log: $RR028_CALLLOG."""
import json, os, sqlite3, sys

JOBS = os.environ.get("RR028_JOBS", "")
LOG = os.environ.get("RR028_CALLLOG", "")
DB = os.environ.get("RR028_DB", "")
argv = sys.argv[1:]
if LOG:
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write("CALL %d\n" % len(argv))
        for a in argv:
            fh.write("ARG " + a.replace("\n", "\\n") + "\n")

# RRX-019h: the two DAILY jobs wire.sh registers (the intake auth check and the
# outbox flush) are NOT the poll job. They live in their own file so every
# assertion about the poll job -- jobs_len, job_field, "no cron.add was issued"
# -- keeps meaning what it says. A missing aux file is an EMPTY list: most
# fixtures never run wire.sh and never create it. `rm` / `edit` / `enable` /
# `disable` act on jobs.json only, on purpose.
AUX = (JOBS + ".aux") if JOBS else ""
AUX_NAMES = ("rr-intake-auth-check", "rr-escalate-flush")

def load_aux():
    try:
        with open(AUX, encoding="utf-8") as fh:
            d = json.load(fh)
    except Exception:
        d = {"jobs": []}
    if not isinstance(d, dict):
        d = {"jobs": []}
    d.setdefault("jobs", [])
    return d

def save_aux(d):
    tmp = AUX + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(d, fh)
    os.replace(tmp, AUX)

def load():
    try:
        with open(JOBS, encoding="utf-8") as fh:
            d = json.load(fh)
    except Exception:
        d = {"jobs": []}
    if not isinstance(d, dict):
        d = {"jobs": []}
    d.setdefault("jobs", [])
    return d

# THE REAL FIELD FORM. Measured on a live box across all 117 jobs:
# `payload.command` is populated for 0 of them, `payload.argv` for 16, and the
# CLI defines `--command <shell>` as "Command payload run as sh -lc <shell> on
# the Gateway". This double used to write `payload.command`, a field the real
# CLI never produces -- so the engine and its own double agreed with each other
# while BOTH disagreed with the real system, which is exactly how the RR-028
# argv readback defect survived every review. The double now mirrors the real
# field FORM, not just the export names.
#
# RR028_MOCK_JOB_SHAPE=command restores the OLD, non-real form for the one case
# that must keep covering it (a build that exposes payload.command instead).
def job_payload(cmd):
    if os.environ.get("RR028_MOCK_JOB_SHAPE") == "command":
        return {"kind": "command", "command": cmd}
    return {"kind": "command", "argv": ["sh", "-lc", cmd]}

def set_job_command(job, cmd):
    p = job.setdefault("payload", {})
    p["kind"] = "command"
    # Drop the stale field so the store never carries BOTH forms: this double
    # models ONE real shape at a time.
    p.pop("command", None)
    p.pop("argv", None)
    p.update(job_payload(cmd))

def save(d):
    tmp = JOBS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(d, fh)
    os.replace(tmp, JOBS)
    if DB:
        try:
            con = sqlite3.connect(DB)
            con.execute("create table if not exists cron_jobs (job_id text primary key, job_json text)")
            con.execute("delete from cron_jobs")
            for j in d.get("jobs", []):
                con.execute("insert or replace into cron_jobs (job_id, job_json) values (?, ?)",
                            (str(j.get("id", "")), json.dumps(j)))
            con.commit(); con.close()
        except Exception:
            pass

def flag(name):
    return name in argv

def val(name, default=""):
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv):
            return argv[i + 1]
    return default

if not argv or argv[0] != "cron":
    sys.exit(0)
action = argv[1] if len(argv) > 1 else ""
rest = argv[2:]

def next_id(d):
    n = 0
    for j in d["jobs"]:
        try:
            n = max(n, int(str(j.get("id", "0"))))
        except Exception:
            n += 1
    return str(n + 1)

if action == "list" and "--help" in rest:
    # A build that HIDES disabled jobs from `cron list --json` must not advertise
    # a full-status listing flag: the engine's fail-closed rule is driven by what
    # the CLI's own help PROMISES, and a fixture that both hides a disabled job
    # and claims `--all` support would be modelling a CLI that lies about itself.
    # RR028_MOCK_NO_ALL=1 therefore makes the help text consistent with the list
    # behaviour: no flag is offered, so the engine cannot tell "absent" from
    # "present but disabled" and must refuse to mutate.
    # RR028_MOCK_LIE_ALL=1 models precisely the LYING build the docs call a
    # documented residual: it ADVERTISES --all in --help (so the engine asks for
    # it and trusts the listing) and then hides a disabled job anyway.
    if os.environ.get("RR028_MOCK_NO_ALL") == "1" and os.environ.get("RR028_MOCK_LIE_ALL") != "1":
        print("usage: openclaw cron list [--json]")
        print("  --json")
    else:
        print("usage: openclaw cron list [--json] [--all]")
        print("  --json")
        print("  --all")
    sys.exit(0)

if action == "list":
    if os.environ.get("RR028_MOCK_LIST_MODE") == "unreadable":
        # NOTE the wording: this is a DIFFERENT failure class from gateway_down
        # below, so the message deliberately does NOT contain "not reachable"
        # -- the engine classifies on stderr text, and a fixture whose words
        # collide would silently move this case into the other class.
        sys.stderr.write("mock: cron store unreadable\n")
        sys.exit(1)
    if os.environ.get("RR028_MOCK_LIST_MODE") == "garbage":
        # THE MEASURED LIVE SHAPE (2026-09-14): the CLI prints something that is NOT
        # the documented envelope -- here non-JSON -- and exits 0 with EMPTY stderr.
        # This is what `openclaw cron list --json --all` did twice in 40 stress runs
        # on this box, and the engine read it as "the gateway has no jobs" because
        # `rrr_json_rows` treats an unparseable document as an empty job list.
        sys.stdout.write(os.environ.get("RR028_MOCK_LIST_GARBAGE", "not json at all") + "\n")
        sys.exit(0)
    if os.environ.get("RR028_MOCK_LIST_MODE") == "empty_object":
        # A dict with neither `jobs` nor `job`: parses, but is not a listing.
        sys.stdout.write('{"ok":true}\n')
        sys.exit(0)
    if os.environ.get("RR028_MOCK_LIST_MODE") == "gateway_down":
        # THE REAL FAILURE FORM, measured live on this operator box:
        #   $ openclaw cron list
        #   Gateway not reachable at ws://127.0.0.1:18789 (ECONNREFUSED).
        #   ... exit 0, stdout EMPTY
        # `--help` still works (it reads no gateway state), which is why the
        # engine's visibility probe has already succeeded by the time this
        # fires. That combination is what produced the false
        # `cli_hides_enabled_row` contradiction this case pins.
        sys.stderr.write("Gateway not reachable at ws://127.0.0.1:18789 (ECONNREFUSED).\n")
        # RR028_MOCK_LIST_EXIT=1 models the OTHER observed shape of the same
        # failure: a non-zero exit. Both shapes must be treated as a FAILED
        # command, never as an empty answer.
        sys.exit(int(os.environ.get("RR028_MOCK_LIST_EXIT", "0")))
    d = load()
    show_all = flag("--all") and os.environ.get("RR028_MOCK_NO_ALL") != "1"
    # RRX-019h: a listing is the union of both files. `_cron_count` reads this
    # answer to decide "already present", so the daily jobs must be visible here
    # even though they are kept out of jobs.json.
    jobs = d["jobs"] + (load_aux()["jobs"] if AUX else [])
    if os.environ.get("RR028_MOCK_LIST_ALL_DEFAULT") != "1" and not show_all:
        # A build whose DEFAULT `cron list --json` lists EVERY job (disabled
        # ones included) is modelled by RR028_MOCK_LIST_ALL_DEFAULT=1, which
        # skips this filter. Each row still carries its own `enabled` value (or
        # omits it), so the engine can refuse to touch a disabled row — but the
        # historical legacy-cleanup `cron list --json | grep` + `cron rm` path
        # saw the disabled row, resolved its id and DELETED it (AD-6).
        jobs = [j for j in jobs if j.get("enabled", True)]
    print(json.dumps({"jobs": jobs}))
    sys.exit(0)

if action == "add" and "--help" in rest:
    print("usage: openclaw cron add --name N --cron E --command C [--no-deliver]")
    if os.environ.get("RR028_MOCK_NO_DELIVER") == "1":
        print("  (this build has no --no-deliver)")
    sys.exit(0)

if action == "edit" and "--help" in rest:
    if os.environ.get("RR028_MOCK_NO_EDIT_FLAGS") == "1":
        # A build whose `cron edit` advertises NO editable field: the
        # reconciler must fall back to replace (rm + add), not claim success.
        print("usage: openclaw cron edit ID")
        sys.exit(0)
    print("usage: openclaw cron edit ID [--cron E] [--command C] [--no-deliver]")
    if os.environ.get("RR028_MOCK_NO_DELIVER") == "1":
        print("  (this build has no --no-deliver)")
    sys.exit(0)

if action == "add":
    if os.environ.get("RR028_MOCK_ADD_MODE") == "reject":
        sys.stderr.write("mock: cron add rejected\n"); sys.exit(1)
    if os.environ.get("RR028_MOCK_ADD_MODE") == "silent":
        sys.exit(0)   # exit 0 and store NOTHING: the failing-readback plant
    d = load()
    job = {
        "id": next_id(d),
        "name": val("--name"),
        "enabled": True,
        "schedule": {"kind": "cron", "expr": val("--cron")},
        "payload": job_payload(val("--command")),
        "delivery": {"mode": "none" if flag("--no-deliver") else "announce"},
    }
    if AUX and job["name"] in AUX_NAMES:
        # RRX-019h: a DAILY job goes to its own file, never to jobs.json, so the
        # poll job's assertions cannot see it. Its id is namespaced so it can
        # never collide with a jobs.json id in the merged listing.
        a = load_aux()
        job["id"] = "aux-%d" % (len(a["jobs"]) + 1)
        a["jobs"].append(job)
        save_aux(a)
        sys.exit(0)
    d["jobs"].append(job)
    save(d)
    sys.exit(0)

if action == "edit":
    if os.environ.get("RR028_MOCK_EDIT_MODE") == "reject":
        sys.stderr.write("mock: cron edit rejected\n"); sys.exit(1)
    d = load()
    jid = rest[0] if rest else ""
    for j in d["jobs"]:
        if str(j.get("id")) == str(jid):
            if flag("--cron"):
                j.setdefault("schedule", {})["expr"] = val("--cron")
                j["schedule"]["kind"] = "cron"
            if flag("--command"):
                set_job_command(j, val("--command"))
            if flag("--no-deliver"):
                j.setdefault("delivery", {})["mode"] = "none"
            break
    save(d)
    sys.exit(0)

if action in ("rm", "remove", "delete"):
    if os.environ.get("RR028_MOCK_RM_MODE") == "reject":
        sys.stderr.write("mock: cron rm rejected\n"); sys.exit(1)
    d = load()
    jid = rest[0] if rest else ""
    d["jobs"] = [j for j in d["jobs"] if str(j.get("id")) != str(jid)]
    save(d)
    sys.exit(0)

if action in ("disable", "enable"):
    d = load()
    jid = rest[0] if rest else ""
    for j in d["jobs"]:
        if str(j.get("id")) == str(jid):
            j["enabled"] = (action == "enable")
    save(d)
    sys.exit(0)

sys.exit(0)
MOCKEOF
  chmod +x "$_box/bin/openclaw"
}

# rr028_job <box> <json-object>  — append one job to the store (python3).
rr028_job() {
  _box="$1"; _job="$2"
  RR028_JOBS="$_box/jobs.json" RR028_DB="${3:-}" RR028_JOB="$_job" python3 - <<'PY'
import json, os, sqlite3
p = os.environ["RR028_JOBS"]
d = json.load(open(p, encoding="utf-8"))
d.setdefault("jobs", []).append(json.loads(os.environ["RR028_JOB"]))
json.dump(d, open(p, "w", encoding="utf-8"))
db = os.environ.get("RR028_DB", "")
if db:
    con = sqlite3.connect(db)
    con.execute("create table if not exists cron_jobs (job_id text primary key, job_json text)")
    con.execute("delete from cron_jobs")
    for j in d["jobs"]:
        con.execute("insert or replace into cron_jobs (job_id, job_json) values (?,?)",
                    (str(j.get("id", "")), json.dumps(j)))
    con.commit(); con.close()
PY
}

# rr028_make_db <box> — a real state DB holding the current store.
rr028_make_db() {
  _box="$1"
  [ -n "$(command -v sqlite3 || true)" ] || return 1
  RR028_JOBS="$_box/jobs.json" RR028_DB="$_box/.openclaw/state/openclaw.sqlite" python3 - <<'PY'
import json, os, sqlite3
d = json.load(open(os.environ["RR028_JOBS"], encoding="utf-8"))
con = sqlite3.connect(os.environ["RR028_DB"])
con.execute("create table if not exists cron_jobs (job_id text primary key, job_json text)")
con.execute("delete from cron_jobs")
for j in d.get("jobs", []):
    con.execute("insert or replace into cron_jobs (job_id, job_json) values (?,?)",
                (str(j.get("id", "")), json.dumps(j)))
con.commit(); con.close()
PY
}

# ---------------------------------------------------------------------------
# rr028_make_state_db <box> — a state DB that a REAL gateway could have written
# even before any cron exists (schema present, cron_jobs empty, readable by
# sqlite3). The descriptor's `ocd_state_db` ACCEPTS a DB only when it has at
# least one table, so an empty file is not a valid fixture for "the gateway
# store resolves and holds no cron". Cases that need a successful ADD use this;
# cases about the CLI-only blind spot deliberately do not.
# ---------------------------------------------------------------------------
rr028_make_state_db() {
  _box="$1"
  [ -n "$(command -v sqlite3 || true)" ] || return 1
  RR028_DB="$_box/.openclaw/state/openclaw.sqlite" python3 - <<'PY'
import os, sqlite3
con = sqlite3.connect(os.environ["RR028_DB"])
con.execute("create table if not exists cron_jobs (job_id text primary key, job_json text)")
con.commit(); con.close()
PY
}

# ---------------------------------------------------------------------------
# rr028_run <box> <tool> [args...] — run the REAL tool in the synthetic box.
# Env knobs travel through RR028_ENV_* so callers stay readable.
# Sets: RR028_OUT (stdout), RR028_ERRC (stderr path), RR028_RC.
# ---------------------------------------------------------------------------
rr028_run() {
  _box="$1"; shift
  _tool="$1"; shift
  # RR028_STDERR (optional): APPEND every run's stderr here, so a caller can
  # assert on the stderr of an EARLIER run after running the tool again (the
  # default per-box file is overwritten by each run).
  _err_target="$_box/stderr.txt"; _err_mode=">"
  if [ -n "${RR028_STDERR:-}" ]; then _err_target="$RR028_STDERR"; _err_mode=">>"; fi
  if [ "$_err_mode" = ">" ]; then : > "$_err_target" 2>/dev/null || true; fi
  RR028_OUT="$(env \
      RR_ROOT="$_box/.openclaw" \
      OC_CONFIG_ROOT="$_box/.openclaw" \
      RR028_JOBS="$_box/jobs.json" \
      RR028_CALLLOG="$_box/calls.log" \
      RR028_DB="${RR028_DB_FILE:-}" \
      OC_PLATFORM="${RR028_PLATFORM:-mac}" \
      OC_TARGET_MODE="${RR028_TARGET_MODE:-launchd}" \
      OC_TARGET_ID="${RR028_TARGET_ID:-ai.openclaw.gateway}" \
      OC_SERVICE_LABEL="${RR028_TARGET_ID:-ai.openclaw.gateway}" \
      OC_SKIP_CLI_PROBE=1 \
      HOME="$_box" \
      PATH="$_box/bin:$PATH" \
      ${RR028_EXTRA_ENV:-} \
      bash "$_tool" "$@" 2>>"$_err_target")"
  RR028_RC=$?
  RR028_ERRC="$_box/stderr.txt"
  return "$RR028_RC"
}

rr028_wire()  { rr028_run "$1" "$1/.openclaw/skills/65-rescue-receiver/wire.sh" "${@:2}"; }
rr028_readiness() { rr028_run "$1" "$1/.openclaw/skills/65-rescue-receiver/rr-readiness.sh" "${@:2}"; }

# rr028_field <json> <dotted.path> — read one field out of the --json report.
rr028_field() {
  printf '%s' "$1" | RR028_F="$2" python3 -c '
import json, os, sys
try:
    d = json.load(sys.stdin)
except Exception:
    print(""); raise SystemExit(0)
o = d
for k in os.environ["RR028_F"].split("."):
    if isinstance(o, dict) and k in o:
        o = o[k]
    else:
        print(""); raise SystemExit(0)
print(o if isinstance(o, str) else json.dumps(o))
'
}

# rr028_argv_blocks <box> — print the recorded argv vectors, one per line,
# elements joined with \x1f so a split argument is visible.
#
# RRX-019h: a recorded `cron add` for one of the two DAILY jobs (the intake auth
# check, the outbox flush) is EXCLUDED here, and only here, so every existing
# "no cron.add was issued" assertion keeps meaning what it says about the POLL
# job. rr028_aux_argv prints those two and nothing else.
RR028_AUX_JOB_NAMES="rr-intake-auth-check rr-escalate-flush"
rr028_argv_blocks() {
  python3 - "$1/calls.log" "${RR028_AUX_JOB_NAMES}" <<'PY'
import sys
names = tuple(sys.argv[2].split())
try:
    lines = open(sys.argv[1], encoding="utf-8").read().splitlines()
except Exception:
    sys.exit(0)
blocks, cur = [], []
for ln in lines:
    if ln.startswith("CALL "):
        if cur: blocks.append(cur)
        cur = []
    elif ln.startswith("ARG "):
        cur.append(ln[4:])
if cur: blocks.append(cur)
for b in blocks:
    if len(b) >= 2 and b[0] == "cron" and b[1] == "add" \
       and any(n in x for x in b for n in names):
        continue
    print("\x1f".join(b))
PY
}

# rr028_aux_argv <box> — print ONLY the recorded `cron add` vectors for the two
# DAILY jobs. Same one-line-per-vector, \x1f-joined form as rr028_argv_blocks.
rr028_aux_argv() {
  python3 - "$1/calls.log" "${RR028_AUX_JOB_NAMES}" <<'PY'
import sys
names = tuple(sys.argv[2].split())
try:
    lines = open(sys.argv[1], encoding="utf-8").read().splitlines()
except Exception:
    sys.exit(0)
cur = []
def emit(b):
    if len(b) >= 2 and b[0] == "cron" and b[1] == "add" \
       and any(n in x for x in b for n in names):
        print("\x1f".join(b))
for ln in lines:
    if ln.startswith("CALL "):
        if cur: emit(cur)
        cur = []
    elif ln.startswith("ARG "):
        cur.append(ln[4:])
if cur: emit(cur)
PY
}

# rr028_calls_with <box> <substring> — argv blocks containing a token.
rr028_calls_with() {
  rr028_argv_blocks "$1" | grep -F -- "$2" || true
}

# ---------------------------------------------------------------------------
# rr028_mutating_argv <box> — the recorded argv vectors that would MUTATE cron
# state: add / rm / remove / delete / edit / disable / enable, EXCLUDING the
# read-only `--help` capability probes the ladder runs before a mutation.
#
# A "nothing was mutated" assertion must use THIS, not a `cron.edit` substring
# match: `cron edit --help` is a probe, and it is issued on paths that
# deliberately mutate nothing. Prints one argv vector per line (elements joined
# with \x1f, as rr028_argv_blocks does).
# ---------------------------------------------------------------------------
rr028_mutating_argv() {
  rr028_argv_blocks "$1" | python3 -c '
import sys
verbs = {"add", "rm", "remove", "delete", "edit", "disable", "enable"}
for line in sys.stdin:
    b = line.rstrip("\n").split("\x1f")
    if len(b) >= 2 and b[0] == "cron" and b[1] in verbs and "--help" not in b:
        sys.stdout.write(line)
'
}

# ---------------------------------------------------------------------------
# rr028_stored_command <jobs-json-file> [index]
#   The command a STORED job carries, read in the SAME order the engine's
#   readback uses: payload.command first, then the documented argv wrapper
#   payload.argv[2] (the real CLI form), then the top-level `command`.
#
#   Tests must inspect the box this way rather than reaching for
#   `payload.command` directly: that field is populated for 0 of the 117 jobs
#   on a real box, so a test that reads it proves nothing about the real
#   system. Keeping the readback order here -- in ONE place -- is what stops
#   the double and the engine drifting apart again.
# ---------------------------------------------------------------------------
rr028_stored_command() {
  RR028_SC_JOBS="$1" RR028_SC_IDX="${2:-0}" python3 -c '
import json, os
try:
    d = json.load(open(os.environ["RR028_SC_JOBS"], encoding="utf-8"))
    j = (d.get("jobs") or [])[int(os.environ["RR028_SC_IDX"])]
except Exception:
    j = {}
p = j.get("payload") if isinstance(j.get("payload"), dict) else {}
cmd = p.get("command")
if not (isinstance(cmd, str) and cmd):
    a = p.get("argv")
    if isinstance(a, list) and len(a) == 3 and all(isinstance(x, str) for x in a) \
       and a[1] in ("-lc", "-c"):
        cmd = a[2]
if not (isinstance(cmd, str) and cmd):
    cmd = j.get("command") if isinstance(j.get("command"), str) else ""
print(cmd or "")'
}

# ---------------------------------------------------------------------------
# The loopback receiver stub. Modes:
#   no_work       2xx structured {"status":"empty"}      (the ONLY pass)
#   instruction   2xx structured {"status":"instruction",...}
#   unstructured  2xx text/html
#   unauthorized  401
#   redirect      302
# It records every request line + body to <box>/receiver.log so an assertion
# can prove the probe sent no ack and the box slug rode the BODY (never argv).
# ---------------------------------------------------------------------------
rr028_start_receiver() {  # rr028_start_receiver <box> <port> <mode>
  _box="$1"; _port="$2"; _mode="$3"
  cat > "$_box/receiver.py" <<PYEOF
import http.server, json, sys

MODE = "$_mode"
LOG = "$_box/receiver.log"

class H(http.server.BaseHTTPRequestHandler):
    def _log(self, body):
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write("REQ %s %s\n" % (self.command, self.path))
            fh.write("BODY %s\n" % body.decode("utf-8", "replace"))
            fh.write("HDR X-RR-Box-Token %s\n" % ("present" if self.headers.get("X-RR-Box-Token") else "absent"))
    def do_POST(self):
        ln = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(ln)
        self._log(body)
        if MODE == "unauthorized":
            self.send_response(401); self.end_headers(); return
        if MODE == "redirect":
            self.send_response(302); self.send_header("Location", "/login"); self.end_headers(); return
        if MODE == "unstructured":
            out = b"<html>login</html>"
            self.send_response(200); self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out); return
        if MODE == "instruction":
            resp = {"status": "instruction", "instruction_id": "ins-probe", "idempotency_key": "K-probe",
                    "ticket_id": "T-probe", "agent_id": "main", "session_key": "s-probe",
                    "payload_b64": "bm9wZQ==", "mode": "dry_run"}
        else:
            resp = {"status": "empty"}
        out = json.dumps(resp).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
    def log_message(self, *a): pass

http.server.HTTPServer(("127.0.0.1", $_port), H).serve_forever()
PYEOF
  python3 "$_box/receiver.py" >/dev/null 2>&1 &
  RR028_RECEIVER_PID=$!
  rr028_register_pid "$_box" "$RR028_RECEIVER_PID"
  _i=0
  while [ "$_i" -lt 40 ]; do
    if python3 -c "
import socket,sys
s=socket.socket()
try:
    s.connect(('127.0.0.1',$_port)); s.close()
except Exception: sys.exit(1)
" 2>/dev/null; then return 0; fi
    sleep 0.05; _i=$((_i + 1))
  done
  return 1
}

rr028_stop_receiver() {
  [ -n "${RR028_RECEIVER_PID:-}" ] && kill "$RR028_RECEIVER_PID" 2>/dev/null || true
  wait "$RR028_RECEIVER_PID" 2>/dev/null || true
  RR028_RECEIVER_PID=""
}
# ---------------------------------------------------------------------------
# Receiver bookkeeping (RR-028 review M-5).
#
# `rr028_stop_receiver` used to know only the LAST pid, so a battery killed
# mid-run (a CI timeout, a tool cap) leaked every receiver it had started;
# enough orphans and the batteries fail spuriously on port or load collisions.
# Every spawned pid is now recorded in a PIDFILE the battery sets (normally
# inside its own $WORK, so the file dies with the run), and `rr028_killall`
# reaps all of them from a single EXIT/INT/TERM trap.
# ---------------------------------------------------------------------------

# rr028_pidfile <box> — the registry path for this battery. RR028_PIDFILE, when
# the caller already exported one, wins: a reviewer can therefore point the
# registry at an unwritable path to prove the pgrep supplement reaps on its own
# (Z-5), and a killed-battery run can be reproduced without patching any code
# (see the Z-5 section of the probe battery).
rr028_pidfile() {
  [ -n "${RR028_PIDFILE:-}" ] && { printf '%s' "$RR028_PIDFILE"; return 0; }
  printf '%s/rr028-receivers.pid' "$1"
}

# rr028_register_pid <box> <pid>
rr028_register_pid() {
  _rp_file="$(rr028_pidfile "$1")"
  [ -n "$_rp_file" ] || return 0
  printf '%s\n' "$2" >> "$_rp_file" 2>/dev/null || true
}

# rr028_killall <box> — reap EVERY receiver this battery recorded. The registry
# is the primary source (it lists all of them, not just the last); a
# command-line match is a bounded SUPPLEMENT so a receiver started before the
# registry existed, or after it was removed, is still cleaned up. Never fails:
# a trap must not abort the exit path.
rr028_killall() {
  _rk_box="${1:-}"
  _rk_file=""
  [ -n "$_rk_box" ] && _rk_file="$(rr028_pidfile "$_rk_box")"
  if [ -n "$_rk_file" ] && [ -s "$_rk_file" ]; then
    while read -r _rk_pid; do
      case "$_rk_pid" in ''|*[!0-9]*) continue ;; esac
      kill "$_rk_pid" 2>/dev/null || true
    done < "$_rk_file"
  fi
  [ -n "${RR028_RECEIVER_PID:-}" ] && kill "$RR028_RECEIVER_PID" 2>/dev/null || true
  # Match this battery's OWN stub paths only, and never this shell or its parent.
  # Z-5 (re-review): the pattern used to be "$_rk_box/receiver.py", but every stub
  # actually lives at "$_rk_box/<box>/receiver.py" — so the supplement could never
  # match and M-5 rested on the pid registry alone. `$_rk_box` is a mktemp path
  # (no regex metacharacters beyond '.', which only over-matches within this
  # battery's own directory).
  if [ -n "$_rk_box" ] && command -v pgrep >/dev/null 2>&1; then
    for _rk_pid in $(pgrep -f "$_rk_box/.*receiver\.py" 2>/dev/null || true); do
      case "$_rk_pid" in ''|*[!0-9]*|"$$"|"$PPID") continue ;; esac
      kill "$_rk_pid" 2>/dev/null || true
    done
  fi
  RR028_RECEIVER_PID=""
  return 0
}

# The trap body every battery uses: reap receivers, then remove $WORK. The
# RR028_DONE flag (set at a clean finish) no longer decides WHETHER to reap —
# that gate is what leaked receivers when a battery was killed mid-run.
rr028_cleanup() {
  rr028_killall "${RR028_PIDFILE_BOX:-}"
  [ -n "${WORK:-}" ] && rm -rf "$WORK"
  return 0
}

# A port unique-ish per battery process AND per case index.
rr028_port() { echo $(( 24000 + ($$ % 3000) + ${1:-0} )); }

# A path-safe name holding shell metacharacters and spaces.
rr028_weird_root() { printf '%s/rr028 box;touch PWNED$(id -u) & <x>/' "${TMPDIR:-/tmp}"; }
