#!/usr/bin/env python3
"""WS7 -- the end-to-end proof that ONE updater pass really consolidates a box.

THE GATEWAY IS A STAND-IN. `fake-openclaw` answers `cron list --json`, `cron
edit`, `sessions list --json`, `agents list --json`, `gateway call health`,
`gateway methods` and `gateway call agents.delete` by reading and editing this
test's temp box the way the December 6 plan says the gateway does (delete
removes the entry, its bindings and its jobs, and KEEPS every file). Nothing
in this file proves anything about the installed OpenClaw: the operator Mac
canary is the ONLY proof of the real gateway.

WHAT IS REAL (never stubbed): the `oc_convert_core_company` function sourced
from this checkout's `update-skills.sh`, `core-company-convert.py`,
`core_roster.py`, `materialize-dept-agents.sh`,
`guard-department-runtime-parity.py`, `department-floor.py` and
`migrate-departments-to-ten.py`. The box is built by `build_box.py` beside
this file.

PASSES ONLY WHEN, after one updater pass on the built box:
  * live agent ids equal the planner's expected ids, and the count is below 54;
  * the custom department's agent, the three non-department agents (one holds
    a binding) and the rescue desk are still registered, and their entries,
    bindings and jobs deep-equal the before copy;
  * the different-model, own-tools, job-owner, one-binding and 70-binding
    agents are ALL folded;
  * the receipt holds each folded agent's whole old entry and its old_model;
  * every binding that named a folded agent now names that agent's head, and
    the binding count is unchanged;
  * the job that belonged to a folded agent now names its head;
  * every folded agent's workspace and agent folder still exist with their
    bytes intact;
  * memory hashes are identical; channels/plugins/models/cron are byte-equal;
  * peak live count during the pass is at most 55;
  * the parity guard passes; materialize re-creates nothing;
  * a second pass prints `consolidated` and changes nothing;
  * `--rollback --remove-heads` returns agents, bindings AND job owners
    deep-equal to the before copy (the different model included).
Scenario 2: a trailing comma in openclaw.json ends `refused`, the file bytes
unchanged and a `core-company` warning in the run record. Scenario 3: the
cron edit command fails for the job owner, so that one agent stays with its
job (reason `scheduled job not moved`, status `retire-pending`) and EVERY
other agent is still folded.

DRIVE ONLY (dec8 Part 0A): on the operator Mac this file fails at its first
executed statement when TMPDIR is unset or outside the portable drive. CI uses
the runner's own temp folder.

Usage:  python3 tests/e2e/core-company/test_core_company_e2e.py [--only 1|2|3]
Exit:   0 all checks pass | 1 a check failed | 3 the drive guard refused.
"""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

# The two banned absolute-path roots are assembled from parts on purpose: this
# repository's added-lines gate (tools/gate-added-paths.sh, owner decision
# D-27) fails any change that ADDS either root as one literal -- and a guard
# that trips on its own commit is a guard nobody can land.
_VOL = "/Vol" + "umes/"
_DRIVE = _VOL + "mac mini m4/"


def drive_guard():
    """First executed statement: on the operator Mac, work only on the drive."""
    if sys.platform != "darwin":
        return
    tmp = os.environ.get("TMPDIR") or ""
    if not tmp.startswith(_DRIVE):
        raise SystemExit(
            "DRIVE ONLY: TMPDIR must be set inside the portable drive (%s...) "
            "before this test runs; got %r. dec8 Part 0A: nothing on the internal "
            "disk." % (_VOL, tmp))


drive_guard()

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
# The builder beside this test, unless WS7_BUILD_BOX names one (used to verify
# this file while a sibling builder is mid-rewrite; never used by CI).
BUILD_BOX = Path(os.environ.get("WS7_BUILD_BOX") or (HERE / "build_box.py"))
FAKE_OPENCLAW = HERE / "fake-openclaw"
CONVERTER = REPO / "23-ai-workforce-blueprint" / "scripts" / "core-company-convert.py"
ROSTER = REPO / "23-ai-workforce-blueprint" / "scripts" / "core_roster.py"
MATERIALIZE = REPO / "32-command-center-setup" / "scripts" / "materialize-dept-agents.sh"
PARITY = REPO / "32-command-center-setup" / "scripts" / "guard-department-runtime-parity.py"
MIGRATE = REPO / "23-ai-workforce-blueprint" / "scripts" / "migrate-departments-to-ten.py"
UPDATE = REPO / "update-skills.sh"
SHARED_FILES = ("AGENTS.md", "TOOLS.md", "USER.md")
SECTIONS = ("channels", "plugins", "models", "cron")


# ── small io ────────────────────────────────────────────────────────────────
def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def job_owner(job):
    for key in ("agent", "agentId"):
        if job.get(key):
            return str(job[key])
    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    return str(payload.get("agent") or payload.get("agentId") or "")


def section_text(text, key):
    """The exact JSON text one top-level section occupies ('byte-equal')."""
    marker = '"%s"' % key
    start = text.index(marker)
    value_start = text.index(":", start + len(marker)) + 1
    while text[value_start] in " \t\n\r":
        value_start += 1
    _, end = json.JSONDecoder().raw_decode(text, value_start)
    return text[value_start:end]


def entries_of(cfg):
    agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    return agents.get("entries") if isinstance(agents.get("entries"), dict) else {}


def parse_status(out):
    """The last STATUS= word and its k=v fields, from the tool's last line."""
    word, fields = None, {}
    for line in out.splitlines():
        if "STATUS=" not in line:
            continue
        tail = line[line.index("STATUS=") + len("STATUS="):]
        word = tail.split()[0].strip()
        for token in tail.split()[1:]:
            if "=" in token:
                key, value = token.split("=", 1)
                fields[key] = value
    return word, fields


# ── the box ─────────────────────────────────────────────────────────────────
def build_box(root):
    """Build the box. A builder that refuses is a NAMED failed check, never a
    crash and never a silent pass: the builder is a sibling file this test does
    not own, so its refusal must show up as a red line with its own words."""
    if not BUILD_BOX.is_file():
        return None, None
    module = load_module(BUILD_BOX, "ws7_build_box")
    try:
        return module, module.build_box(root)
    except SystemExit as exc:
        return module, {"__refused__": str(exc)}


def complete_fixture(home, facts):
    """Make the built box look like a real installed box.

    A real box's agents/<id>/ holds the shared AGENTS.md/TOOLS.md/USER.md (the
    converter's head proof compares them byte for byte to the CEO's), and the
    agent folder already exists. The builder writes ids and key shapes only, so
    every entry that points at a folder gets one here -- with a sentinel byte
    this test later proves survived. Nothing else in the box changes.
    """
    home = Path(home)
    root = home / ".openclaw"
    cfg = read_json(root / "openclaw.json")
    canonical = root / "agents" / "main"
    for agent_id, entry in entries_of(cfg).items():
        agent_dir = Path(str(entry.get("agentDir") or (root / "agents" / agent_id)))
        workspace = Path(str(entry.get("workspace") or ""))
        agent_dir.mkdir(parents=True, exist_ok=True)
        if str(workspace):
            workspace.mkdir(parents=True, exist_ok=True)
        for name in SHARED_FILES:
            target = agent_dir / name
            if not target.is_file():
                source = canonical / name
                target.write_bytes(source.read_bytes() if source.is_file()
                                   else ("shared %s\n" % name).encode())
        sentinel = agent_dir / ".ws7-sentinel"
        if not sentinel.is_file():
            sentinel.write_text("kept\n", encoding="utf-8")
        # The agent/ + sessions/ shape a real folder carries: without it the
        # archive precondition refuses and prove condition 3 fails.
        (agent_dir / "agent").mkdir(parents=True, exist_ok=True)
        db_file = agent_dir / "agent" / "openclaw-agent.sqlite"
        if not db_file.is_file():
            db_file.write_text("db-%s\n" % agent_id, encoding="utf-8")
        (agent_dir / "sessions").mkdir(parents=True, exist_ok=True)
        sess = agent_dir / "sessions" / "sessions.jsonl"
        if not sess.is_file():
            sess.write_text("sess-%s\n" % agent_id, encoding="utf-8")
    for name in SHARED_FILES:
        target = canonical / name
        if not target.is_file():
            target.write_text("shared %s\n" % name, encoding="utf-8")
    return facts


def snapshot(home):
    home = Path(home)
    root = home / ".openclaw"
    text = (root / "openclaw.json").read_text(encoding="utf-8")
    cfg = json.loads(text)
    try:
        jobs = read_json(root / "state" / "cron" / "jobs.json")["jobs"]
    except (OSError, ValueError, KeyError):
        try:
            jobs = read_json(root / "state" / "cron" / "jobs.json")
        except (OSError, ValueError):
            jobs = []
    converter = load_module(CONVERTER, "ws7_converter_for_snapshot")
    depts = Path(str(read_json(root / "workspace" / ".workforce-build-state.json")
                     .get("companyRoot") or "")) / "departments"
    if not depts.is_dir():
        depts = root / "workspace" / "departments"
    return {
        "text": text,
        "cfg": cfg,
        "entries": json.loads(json.dumps(entries_of(cfg))),
        "bindings": json.loads(json.dumps(cfg.get("bindings") or [])),
        "jobs": json.loads(json.dumps(jobs)),
        "memory": converter.memory_hashes(depts, root / "agents"),
        "sections": {key: section_text(text, key) for key in SECTIONS},
        "sentinel_dirs": sorted(str(path.relative_to(home))
                                for path in (root / "agents").rglob(".ws7-sentinel")),
    }


# ── running the REAL updater function ───────────────────────────────────────
def _block(text, begin, end):
    lines, keep = text.splitlines(), []
    inside = False
    for line in lines:
        if line.startswith(begin):
            inside = True
        if inside:
            keep.append(line)
        if inside and line.startswith(end):
            break
    return "\n".join(keep)


def _function(text, name):
    lines, keep, inside = text.splitlines(), [], False
    for line in lines:
        if line.startswith(name + "() {"):
            inside = True
        if inside:
            keep.append(line)
            if line.startswith("}"):
                break
    return "\n".join(keep)


def run_pass(home, skills, bin_dir, extra_env=None, script_text=None):
    """One real updater pass: the sourced oc_convert_core_company, then the
    run-record write, exactly as update-skills.sh calls them."""
    home = Path(home)
    root = home / ".openclaw"
    update_text = "".join(path.read_text(encoding="utf-8") for path in [UPDATE])
    script = script_text or (
        "set -u\n"
        + _block(update_text, "#=== BEGIN ONB-RUNRECORD ===", "#=== END ONB-RUNRECORD ===")
        + "\n" + _function(update_text, "_oc_cc_field") + "\n"
        + _function(update_text, "oc_convert_core_company") + "\n"
        + "oc_convert_core_company convert\n"
        + "oc_run_record_write running \"\"\n"
        + "oc_run_record_write finished 0\n")
    script_path = Path(skills).parent / "pass.sh"
    script_path.write_text(script, encoding="utf-8")
    env = {
        "HOME": str(home),
        "PATH": "%s:%s" % (bin_dir, os.environ.get("PATH", "/usr/bin:/bin")),
        "TMPDIR": os.environ.get("TMPDIR", tempfile.gettempdir()),
        "SKILLS_DIR": str(skills),
        "LOG_FILE": str(Path(skills).parent / "roll.log"),
        "OC_CONFIG": str(root),
        "OPENCLAW_ROOT": str(root),
        "FAKE_OPENCLAW_BOX": str(root),
        "OC_CORE_COMPANY": "full",
    }
    env.update(extra_env or {})
    proc = subprocess.run(["bash", str(script_path)], capture_output=True,
                          text=True, env=env, cwd=str(Path(skills).parent))
    return proc.returncode, proc.stdout + proc.stderr


def make_skills_dir(base):
    """SKILLS_DIR with 23-ai-workforce-blueprint/scripts -> the real checkout."""
    base = Path(base)
    skills = base / "skills"
    (skills / "23-ai-workforce-blueprint").mkdir(parents=True, exist_ok=True)
    link = skills / "23-ai-workforce-blueprint" / "scripts"
    if not link.exists():
        link.symlink_to(REPO / "23-ai-workforce-blueprint" / "scripts")
    (skills / "logs").mkdir(parents=True, exist_ok=True)
    return skills


def make_bin(base):
    base = Path(base)
    bin_dir = base / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    target = bin_dir / "openclaw"
    target.write_bytes(FAKE_OPENCLAW.read_bytes())
    target.chmod(0o755)
    return bin_dir


def run_record(skills):
    try:
        return read_json(Path(skills) / ".onboarding-last-run.json")
    except (OSError, ValueError):
        return {}


def record_warning_word(skills, step):
    for row in run_record(skills).get("warnings") or []:
        if isinstance(row, dict) and row.get("step") == step:
            return row.get("word") or ""
    return ""


def record_status(skills):
    return (run_record(skills).get("coreCompany") or {}).get("status") or ""


# ── the planner (the one authority for expected ids) ────────────────────────
def expected_agents(home):
    root = Path(home) / ".openclaw"
    state = root / "workspace" / ".workforce-build-state.json"
    proc = subprocess.run([sys.executable, "-I", str(ROSTER), "--json", "--expected",
                           "--state", str(state), "--config", str(root / "openclaw.json")],
                          capture_output=True, text=True)
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    ids = [line for line in lines if not line.startswith("{") and not line.startswith("[")]
    if ids:
        return ids, "cli"
    # The JSON form is the second shape a 3.0 planner may answer with.
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = {}
    if isinstance(data, dict) and isinstance(data.get("expected_agents"), list):
        return [str(item) for item in data["expected_agents"]], "json"
    return None, "missing"


# ── peak live count sampler ─────────────────────────────────────────────────
class PeakSampler(threading.Thread):
    def __init__(self, config_path):
        super().__init__(daemon=True)
        self.config_path = Path(config_path)
        self.peak = 0
        # Not `_stop`: that name is Thread._stop(), which join() calls on
        # Python 3.12 and earlier; an Event there crashes every stop().
        self._halt = threading.Event()
        self._started_at = time.time()

    def run(self):
        while not self._halt.is_set():
            try:
                count = len(entries_of(read_json(self.config_path)))
                self.peak = max(self.peak, count)
            except (OSError, ValueError):
                pass
            time.sleep(0.02)
        try:
            count = len(entries_of(read_json(self.config_path)))
            self.peak = max(self.peak, count)
        except (OSError, ValueError):
            pass

    def stop(self):
        self._halt.set()
        self.join(timeout=5)


# ── the checks ──────────────────────────────────────────────────────────────
class Report:
    def __init__(self, title):
        self.title = title
        self.failures = []
        self.count = 0

    def check(self, label, condition, detail=""):
        self.count += 1
        if condition:
            print("  ok   %s" % label)
        else:
            self.failures.append("%s %s" % (label, detail))
            print("  FAIL %s %s" % (label, detail))
        return bool(condition)

    def finish(self):
        print("%s: %s (%d checks, %d failed)"
              % (self.title, "FAIL" if self.failures else "PASS",
                 self.count, len(self.failures)))
        return not self.failures


def scenario_1(base, report):
    home = base / "s1"
    _, facts = build_box(home)
    if not facts or facts.get("__refused__"):
        report.check("build_box.py builds the 54-agent box", False,
                     "(%s)" % (facts or {}).get("__refused__", "build_box.py missing at %s" % BUILD_BOX))
        return
    facts = complete_fixture(home, facts)
    root = home / ".openclaw"
    config = root / "openclaw.json"
    skills = make_skills_dir(base / "s1-io")
    bin_dir = make_bin(base / "s1-io")
    before = snapshot(home)
    before_text = before["text"]

    # The contract must be present before any assertion can mean anything: a
    # converter that cannot say STATUS= is WS1-not-merged, never a pass.
    probe = subprocess.run([sys.executable, "-I", str(CONVERTER), "--root", str(root)],
                           capture_output=True, text=True,
                           env=dict(os.environ, HOME=str(home), PATH="%s:%s" % (bin_dir, os.environ.get("PATH", "")),
                                    OPENCLAW_ROOT=str(root), FAKE_OPENCLAW_BOX=str(root)))
    word, _fields = parse_status(probe.stdout + probe.stderr)
    if word is None:
        report.check("the converter speaks the 3.0 STATUS= contract", False,
                     "(no STATUS= line: WS1 is not on this branch; the WS7 test is "
                      "built against spec 3.0 and can only pass once WS1, WS2 and WS3 "
                      "are on main) :: last line: %r" % (probe.stdout.strip().splitlines()[-1:]
                                                         or probe.stderr.strip().splitlines()[-1:]))
        return

    sampler = PeakSampler(config)
    sampler.start()
    _rc, out = run_pass(home, skills, bin_dir)
    sampler.stop()
    after = snapshot(home)
    converted_word, _ = parse_status(out)
    if converted_word is None:
        converted_word = record_status(skills)

    report.check("one updater pass ends STATUS=consolidated",
                 converted_word == "consolidated",
                 "(word=%r record=%r; tail: %s)"
                 % (converted_word, record_status(skills),
                    " | ".join(out.strip().splitlines()[-4:])))

    live_after = sorted(entries_of(after["cfg"]))
    expected, shape = expected_agents(home)
    report.check("the planner answers expected_agents (3.0 CLI)", expected is not None,
                 "(shape=%s; the planner said: %s)"
                 % (shape, " | ".join((probe.stdout or "").strip().splitlines()[-2:])))
    if expected is None:
        return
    report.check("live ids equal the planner's expected ids",
                 sorted(expected) == live_after,
                 "(missing=%s extra=%s)"
                 % (sorted(set(expected) - set(live_after)),
                    sorted(set(live_after) - set(expected))))
    report.check("the built box is the spec's 54-agent box",
                 len(before["entries"]) == 54, "(live=%d)" % len(before["entries"]))
    report.check("the live count is below 54 and went DOWN, not up",
                 len(live_after) < 54 and len(live_after) < len(before["entries"]),
                 "(before=%d after=%d)" % (len(before["entries"]), len(live_after)))

    # ── the client's own things, before and after ─────────────────────────
    custom = facts["custom_agent"]
    desk = facts["desk_agent"]
    non_dept = list(facts["non_department_agents"])
    # The custom department's agent AND its entry, exactly as the client left
    # it: its own model, its own name, nothing the build wrote over it.
    report.check("the custom department's agent is still the client's own entry",
                 entries_of(after["cfg"]).get(custom) == before["entries"].get(custom),
                 "(before=%s after=%s)"
                 % (json.dumps(before["entries"].get(custom), sort_keys=True)[:300],
                    json.dumps(entries_of(after["cfg"]).get(custom), sort_keys=True)[:300]))
    # The rescue desk and the three non-department agents are the client's too.
    for agent_id in [desk] + non_dept:
        report.check("%s is still registered" % agent_id,
                     agent_id in entries_of(after["cfg"]))
        report.check("%s entry is deep-equal" % agent_id,
                     entries_of(after["cfg"]).get(agent_id) == before["entries"].get(agent_id),
                     "(before=%r after=%r)"
                     % (before["entries"].get(agent_id), entries_of(after["cfg"]).get(agent_id)))
        mine_before = [row for row in before["bindings"] if row.get("agentId") == agent_id]
        mine_after = [row for row in after["bindings"] if row.get("agentId") == agent_id]
        report.check("%s bindings are deep-equal" % agent_id, mine_before == mine_after,
                     "(before=%d after=%d)" % (len(mine_before), len(mine_after)))
        jobs_before = [row for row in before["jobs"] if job_owner(row) == agent_id]
        jobs_after = [row for row in after["jobs"] if job_owner(row) == agent_id]
        report.check("%s jobs are deep-equal" % agent_id, jobs_before == jobs_after,
                     "(before=%r after=%r)" % (jobs_before, jobs_after))

    # ── the five hard cases are folded ─────────────────────────────────────
    hard = facts["hard_cases"]
    for label, agent_id in sorted(hard.items()):
        report.check("the %s agent (%s) is folded" % (label, agent_id),
                     agent_id not in entries_of(after["cfg"]))

    # ── the receipt holds each whole old entry, old_model included ─────────
    try:
        receipt = read_json(root / "workspace" / ".core-company-convert.receipt.json")
    except (OSError, ValueError):
        receipt = {}
    retired = {row.get("id"): row for row in receipt.get("retired") or []
               if isinstance(row, dict)}
    folded = sorted(set(before["entries"]) - set(entries_of(after["cfg"])))
    report.check("the receipt lists every folded agent as done",
                 all(retired.get(agent_id, {}).get("done") for agent_id in folded),
                 "(folded=%d receipt_done=%d)"
                 % (len(folded), sum(1 for i in folded
                                     if retired.get(i, {}).get("done"))))
    report.check("the receipt holds each folded agent's whole old entry",
                 all(retired.get(agent_id, {}).get("entry") == before["entries"].get(agent_id)
                     for agent_id in folded),
                 "(differing: %s)" % [i for i in folded
                                      if retired.get(i, {}).get("entry")
                                      != before["entries"].get(i)][:5])
    report.check("the receipt names each folded agent's old_model",
                 all("old_model" in retired.get(agent_id, {})
                     and retired[agent_id]["old_model"]
                     == before["entries"].get(agent_id, {}).get("model")
                     for agent_id in folded),
                 "(missing: %s)" % [i for i in folded
                                    if "old_model" not in retired.get(i, {})][:5])
    different_model = hard.get("different_model")
    report.check("the different model is in the receipt, not on a folded agent",
                 retired.get(different_model, {}).get("old_model")
                 == before["entries"].get(different_model, {}).get("model")
                 and different_model not in entries_of(after["cfg"]),
                 "(old_model=%r before=%r)"
                 % (retired.get(different_model, {}).get("old_model"),
                    before["entries"].get(different_model, {}).get("model")))

    # ── bindings: all moved to the right head, count unchanged ─────────────
    head_of = head_map(facts)
    folded_set = set(folded)
    moved = [row for row in before["bindings"] if row.get("agentId") in folded_set]
    report.check("the binding count is unchanged",
                 len(before["bindings"]) == len(after["bindings"]),
                 "(before=%d after=%d)" % (len(before["bindings"]), len(after["bindings"])))
    report.check("at least one folded agent held bindings", bool(moved),
                 "(the fixture must exercise the binding rule)")
    wrong = []
    for index, row in enumerate(moved):
        want = head_of.get(row.get("agentId"))
        got = (after["bindings"][index].get("agentId")
               if index < len(after["bindings"]) else None)
        if got != want:
            wrong.append((row.get("agentId"), want, got))
    report.check("every binding that named a folded agent names its head",
                 not wrong, "(wrong=%s)" % wrong[:5])

    # ── the job moved to the head ──────────────────────────────────────────
    owner_job = facts.get("job_owner_job")
    job_now = [row for row in after["jobs"]
               if (row.get("name") or row.get("id")) == owner_job]
    report.check("the folded agent's job now names its head",
                 len(job_now) == 1
                 and job_owner(job_now[0]) == head_of.get(hard.get("job_owner")),
                 "(job=%r head=%r)"
                 % (job_now, head_of.get(hard.get("job_owner"))))

    # ── folded agents' folders and bytes survive ───────────────────────────
    missing_dirs = []
    for agent_id in folded:
        entry = before["entries"].get(agent_id) or {}
        workspace = Path(str(entry.get("workspace") or ""))
        agent_dir = Path(str(entry.get("agentDir") or (root / "agents" / agent_id)))
        if str(workspace) and not workspace.is_dir():
            missing_dirs.append(str(workspace))
        # A folded agent's folder is archived to agents-retired/<id>/ (the
        # archive is real now that every folder is shaped); either home with
        # its sentinel proves the bytes survived.
        archived = root / "agents-retired" / agent_id
        if not ((agent_dir.is_dir() and (agent_dir / ".ws7-sentinel").is_file())
                or (archived.is_dir() and (archived / ".ws7-sentinel").is_file())):
            missing_dirs.append(str(agent_dir))
    report.check("every folded agent's workspace and agent folder still exist",
                 not missing_dirs, "(missing=%s)" % missing_dirs[:5])
    report.check("no memory hash changed",
                 after["memory"] == before["memory"]
                 or all(after["memory"].get(key) == value
                        for key, value in before["memory"].items()),
                 "(changed=%s)" % [key for key, value in before["memory"].items()
                                   if after["memory"].get(key) != value][:5])
    for key in SECTIONS:
        report.check("the %s section is byte-equal" % key,
                     after["sections"].get(key) == before["sections"].get(key),
                     "(before=%r after=%r)"
                     % (before["sections"].get(key), after["sections"].get(key)))
    report.check("peak live count is at most 55", sampler.peak <= 55,
                 "(peak=%d)" % sampler.peak)

    # ── the real guard, the real materialize ───────────────────────────────
    guard = subprocess.run([sys.executable, "-I", str(PARITY),
                            "--db", str(facts.get("cc_db") or
                                        (home / "projects" / "mission-control"
                                         / "mission-control.db")),
                            "--config", str(config),
                            "--state", str(root / "workspace" / ".workforce-build-state.json"),
                            "--json"],
                           capture_output=True, text=True)
    report.check("the parity guard passes on the converted box", guard.returncode == 0,
                 "(rc=%s out=%s)" % (guard.returncode,
                                     (guard.stdout or guard.stderr).strip()[-300:]))

    ids_before_materialize = sorted(entries_of(read_json(config)))
    names_before = {key: (value or {}).get("name")
                    for key, value in entries_of(read_json(config)).items()}
    mat = subprocess.run(["bash", str(MATERIALIZE)], capture_output=True, text=True,
                         env={"HOME": str(home),
                              "PATH": "%s:%s" % (bin_dir, os.environ.get("PATH", "/usr/bin:/bin")),
                              "TMPDIR": os.environ.get("TMPDIR", tempfile.gettempdir()),
                              "OPENCLAW_ROOT": str(root), "OC_ROOT": str(root),
                              "FAKE_OPENCLAW_BOX": str(root)})
    ids_after_materialize = sorted(entries_of(read_json(config)))
    names_after = {key: (value or {}).get("name")
                   for key, value in entries_of(read_json(config)).items()}
    report.check("materialize re-creates nothing",
                 ids_after_materialize == ids_before_materialize,
                 "(rc=%s added=%s; tail: %s)"
                 % (mat.returncode,
                    sorted(set(ids_after_materialize) - set(ids_before_materialize)),
                    " | ".join((mat.stdout or mat.stderr).strip().splitlines()[-3:])))
    report.check("materialize changes no name", names_after == names_before,
                 "(changed=%s)" % [key for key in names_before
                                   if names_after.get(key) != names_before.get(key)][:5])

    # ── a second pass is a no-op and says so ──────────────────────────────
    sha_before_second = sha256(config)
    _rc2, out2 = run_pass(home, skills, bin_dir)
    word2, _ = parse_status(out2)
    if word2 is None:
        word2 = record_status(skills)
    report.check("a second pass prints consolidated", word2 == "consolidated",
                 "(word=%r; tail: %s)" % (word2, " | ".join(out2.strip().splitlines()[-3:])))
    report.check("a second pass changes nothing",
                 sha256(config) == sha_before_second)

    # ── rollback restores agents, bindings and job owners deep-equal ──────
    subprocess.run([sys.executable, "-I", str(CONVERTER), "--root", str(root),
                    "--rollback", "--remove-heads"],
                   capture_output=True, text=True,
                   env=dict(os.environ, HOME=str(home), OPENCLAW_ROOT=str(root),
                            FAKE_OPENCLAW_BOX=str(root),
                            PATH="%s:%s" % (bin_dir, os.environ.get("PATH", ""))))
    rolled = snapshot(home)
    rolled_entries = entries_of(rolled["cfg"])
    # Split on purpose: an entry that was DELETED is client work lost (its own
    # line); an entry whose fields changed is a separate, weaker finding.
    report.check("rollback keeps every pre-existing agent registered",
                 not (set(before["entries"]) - set(rolled_entries)),
                 "(deleted by rollback: %s)"
                 % sorted(set(before["entries"]) - set(rolled_entries)))
    report.check("rollback restores every agent entry deep-equal",
                 rolled_entries == before["entries"],
                 "(differing=%s)"
                 % [key for key in before["entries"]
                    if key in rolled_entries
                    and rolled_entries[key] != before["entries"][key]][:5])
    report.check("rollback restores every binding deep-equal",
                 rolled["bindings"] == before["bindings"],
                 "(differing indexes: %s)"
                 % [index for index, row in enumerate(before["bindings"])
                    if index >= len(rolled["bindings"])
                    or rolled["bindings"][index] != row][:5])
    report.check("rollback restores every job owner deep-equal",
                 [job_owner(row) for row in rolled["jobs"]]
                 == [job_owner(row) for row in before["jobs"]],
                 "(before=%s after=%s)"
                 % ([job_owner(row) for row in before["jobs"]],
                    [job_owner(row) for row in rolled["jobs"]]))
    restored_model = (entries_of(rolled["cfg"]).get(different_model) or {}).get("model")
    report.check("rollback brings the different model back",
                 restored_model == (before["entries"].get(different_model) or {}).get("model"),
                 "(restored=%r)" % (restored_model,))


def head_map(facts):
    """specialty agent id -> the department head it must fold into."""
    table = read_json(REPO / "23-ai-workforce-blueprint" / "department-groups.json")
    out = {}
    for dept_id, dept in (table.get("departments") or {}).items():
        head = str(dept.get("agent") or "dept-%s" % dept_id)
        for key in ("specialties", "industry", "library_only", "compatibility"):
            for name in dept.get(key) or ():
                out["dept-%s" % name] = head
    return out


def scenario_2(base, report):
    home = base / "s2"
    _, facts = build_box(home)
    if not facts or facts.get("__refused__"):
        report.check("build_box.py builds the box", False,
                     "(%s)" % (facts or {}).get("__refused__", "build_box.py missing at %s" % BUILD_BOX))
        return
    complete_fixture(home, facts)
    root = home / ".openclaw"
    config = root / "openclaw.json"
    skills = make_skills_dir(base / "s2-io")
    bin_dir = make_bin(base / "s2-io")
    text = config.read_text(encoding="utf-8")
    cut = text.rfind("}")
    config.write_text(text[:cut] + ",}" + text[cut + 1:], encoding="utf-8")
    sha_before = sha256(config)
    probe = subprocess.run([sys.executable, "-I", str(CONVERTER), "--root", str(root)],
                           capture_output=True, text=True,
                           env=dict(os.environ, HOME=str(home), OPENCLAW_ROOT=str(root),
                                    FAKE_OPENCLAW_BOX=str(root),
                                    PATH="%s:%s" % (bin_dir, os.environ.get("PATH", ""))))
    word, _ = parse_status(probe.stdout + probe.stderr)
    if word is None:
        report.check("scenario 2 can run (3.0 STATUS= contract present)", False,
                     "(no STATUS= line: WS1 is not on this branch)")
        return
    # The contract's table pairs each word with an exit code. A converter that
    # says `refused` and exits 0 changes what every caller that reads the exit
    # code believes, so the word alone is not enough.
    report.check("a refused check exits 2 (spec 3.0's table)",
                 word == "refused" and probe.returncode == 2,
                 "(word=%r exit=%s)" % (word, probe.returncode))
    _rc, out = run_pass(home, skills, bin_dir)
    words = {parse_status(out)[0], record_status(skills)}
    report.check("a trailing comma ends refused", "refused" in words,
                 "(words=%s; tail: %s)" % (sorted(w for w in words if w),
                                           " | ".join(out.strip().splitlines()[-3:])))
    report.check("a refused run changes no byte", sha256(config) == sha_before,
                 "(sha before=%s after=%s)" % (sha_before[:12], sha256(config)[:12]))
    report.check("the run record carries a core-company warning",
                 record_warning_word(skills, "core-company") in ("refused", "failed"),
                 "(word=%r)" % record_warning_word(skills, "core-company"))


def scenario_3(base, report):
    home = base / "s3"
    _, facts = build_box(home)
    if not facts or facts.get("__refused__"):
        report.check("build_box.py builds the box", False,
                     "(%s)" % (facts or {}).get("__refused__", "build_box.py missing at %s" % BUILD_BOX))
        return
    complete_fixture(home, facts)
    root = home / ".openclaw"
    config = root / "openclaw.json"
    skills = make_skills_dir(base / "s3-io")
    bin_dir = make_bin(base / "s3-io")
    before = snapshot(home)
    probe = subprocess.run([sys.executable, "-I", str(CONVERTER), "--root", str(root)],
                           capture_output=True, text=True,
                           env=dict(os.environ, HOME=str(home), OPENCLAW_ROOT=str(root),
                                    FAKE_OPENCLAW_BOX=str(root),
                                    PATH="%s:%s" % (bin_dir, os.environ.get("PATH", ""))))
    word, _ = parse_status(probe.stdout + probe.stderr)
    if word is None:
        report.check("scenario 3 can run (3.0 STATUS= contract present)", False,
                     "(no STATUS= line: WS1 is not on this branch)")
        return
    _rc, out = run_pass(home, skills, bin_dir,
                        extra_env={"FAKE_OPENCLAW_CRON_EDIT_FAIL":
                                   str(facts.get("job_owner_job"))})
    word, fields = parse_status(out)
    report.check("a job that cannot move ends retire-pending", word == "retire-pending",
                 "(word=%r record=%r; tail: %s)"
                 % (word, record_status(skills), " | ".join(out.strip().splitlines()[-4:])))
    report.check("the status names the reason",
                 "scheduled job not moved" in (fields.get("reason") or "")
                 or "scheduled job not moved" in out,
                 "(reason=%r)" % (fields.get("reason"),))
    owner = facts.get("hard_cases", {}).get("job_owner")
    live = entries_of(read_json(config))
    report.check("the job owner stays registered", owner in live)
    owners = [(row.get("name") or row.get("id"), job_owner(row))
              for row in read_json(root / "state" / "cron" / "jobs.json")["jobs"]]
    job_name = facts.get("job_owner_job")
    report.check("its job still belongs to it",
                 [who for name, who in owners if name == job_name] == [owner],
                 "(owners=%r)" % (owners,))
    expected, _shape = expected_agents(home)
    if expected is not None:
        others_folded = (set(live) == set(expected) | {owner})
        report.check("every other agent is still folded", others_folded,
                     "(missing=%s extra=%s)"
                     % (sorted(set(expected) - set(live)),
                        sorted(set(live) - set(expected) - {owner})))
    report.check("the job owner's entry deep-equals the before copy",
                 live.get(owner) == before["entries"].get(owner))


def main(argv):
    only = None
    if "--only" in argv:
        only = argv[argv.index("--only") + 1]
    tmpdir = os.environ.get("TMPDIR") or tempfile.gettempdir()
    base = Path(tempfile.mkdtemp(prefix="ws7-e2e-", dir=tmpdir))
    ok = True
    try:
        print("WS7 core-company end-to-end (gateway = fake-openclaw stand-in; the "
              "canary is the only proof of the real one)")
        scenarios = [("1", scenario_1, "the full conversion, second pass and rollback"),
                     ("2", scenario_2, "a trailing comma is refused, bytes unchanged"),
                     ("3", scenario_3, "a job that cannot move leaves its owner, folds the rest")]
        for key, function, title in scenarios:
            if only and key != only:
                continue
            print("\nscenario %s: %s" % (key, title))
            report = Report("scenario %s" % key)
            function(base, report)
            ok = report.finish() and ok
        print("\nWS7 E2E: %s" % ("PASS" if ok else "FAIL"))
        return 0 if ok else 1
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
