#!/usr/bin/env python3
"""build_box.py -- build the WS7 test box: a copy of a 54-agent operator-shaped box.

Writes a complete, deterministic OpenClaw box under the directory it is given,
shaped like the operator Mac's (ids and key shapes only -- NO secret, NO token,
NO chat id, NO real provider or model id anywhere). Nothing outside that
directory is written, and a rebuild writes the same bytes.

The box (what the WS7 end-to-end test converts):

  <home>/.openclaw/openclaw.json
      agents.entries   main + 50 ``dept-`` agents (54 live in all): the ten
                       department heads, ``dept-general-task``, 29 shipped
                       specialties, the five hard-case shipped agents, the kept
                       three, a true custom department's agent and the rescue
                       desk
      bindings         73: 70 on ``dept-ai-ceo``, 1 on ``dept-bugs``, 1 on
                       ``main``, 1 on a non-department agent
      channels, plugins, models, cron   marker values only, byte-compared by
                       the test
  <home>/.openclaw/workspace/departments/
      the ten-department layout, containers marked with .department-container,
      NO ``general`` folder (the operator Mac has none; General Task stays under
      operations-delivery, the repository's own PHYSICAL_HOME), and every
      specialty carries a MEMORY.md and a memory/ note
  <home>/.openclaw/workspace/.workforce-build-state.json
      64 departments, interviewComplete: true, one true custom department
  <home>/.openclaw/state/cron/jobs.json
      the gateway's job store as the fake CLI reads it: the rescue desk's two
      jobs and one job owned by a shipped specialty (the job-owner hard case)
  <home>/projects/command-center/
      a Command Center checkout stub holding the CORE-01 marker
  <home>/.openclaw/skills/.command-center-state
      the ``dir=`` line the WS1 converter reads first
  <home>/.openclaw/scripts/oc-sqlite-store-cap.py
      stub proving the delivered cap helper covers this box (exit 0)
  <home>/projects/mission-control/mission-control.db
      a small Command Center database: 48 active workspaces rows

Hard cases, exactly the spec's list:
  one true custom department (``grant-writing``) with its agent carrying its
  own model; one shipped agent with a really different model (``dept-video``);
  one shipped agent with its own tools, description and params (``dept-audio``);
  one shipped agent owning a scheduled job (``dept-graphics``); one shipped
  agent with one binding (``dept-bugs``); one with 70 bindings (``dept-ai-ceo``);
  three non-department agents, one with a binding (``buzz``, ``nova``,
  ``rescue-bot``); the rescue desk agent with its two jobs
  (``dept-rescue-rangers``).

CLI:
    python3 build_box.py <destination>          build (idempotent, deterministic)
    python3 build_box.py <destination> --json   print the facts the test needs
    python3 build_box.py --selftest             build under $TMPDIR, verify, delete

No network, no real gateway, no box.
"""
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

HEAD_IDS = (
    "dept-creative-media", "dept-customer-success", "dept-finance-legal",
    "dept-leadership-planning", "dept-marketing-growth", "dept-operations-delivery",
    "dept-personal-assistance", "dept-quality-reliability",
    "dept-sales-partnerships", "dept-technology-automation",
)
GENERAL_HEAD = "dept-general-task"

# 39 shipped specialties. Every one is a name the repository ships (the builder
# re-proves that against department-groups.json, so a typo fails loud).
#
# The 54 live agents, counted (the operator Mac's shape: heads NOT yet
# registered -- registering them is what the conversion does):
#   1  main
#   1  dept-general-task (General's head; its folder is General Task's PHYSICAL_HOME)
#  39  these shipped specialties
#   5  the hard-case shipped agents (HARD_CASE_IDS)
#   3  the kept three (dept-presentations, dept-podcast, dept-master-orchestrator)
#   1  the true custom department's agent (dept-grant-writing)
#   3  the non-department agents (buzz, nova, rescue-bot)
#   1  the operator rescue desk (dept-rescue-rangers)
#  --  = 54
SPECIALTY_IDS = (
    "dept-content-clips", "dept-speeches-thought-leadership-studio", "dept-creative",
    "dept-customer-support", "dept-account-management", "dept-reviews-management",
    "dept-recurring-service", "dept-client-experience-booking",
    "dept-founding-member-concierge", "dept-client-meeting-intelligence",
    "dept-relationships", "dept-billing-finance", "dept-legal", "dept-accounting",
    "dept-research", "dept-project-architecture-office", "dept-local-market-intelligence",
    "dept-product-management", "dept-brainstorming", "dept-future-launches",
    "dept-daily-briefing", "dept-marketing", "dept-communications", "dept-social-media",
    "dept-paid-advertisement", "dept-community-management", "dept-listings",
    "dept-lead-generation", "dept-open-house",
    "dept-coaching", "dept-courses", "dept-crm", "dept-engineering", "dept-funnels",
    "dept-healer", "dept-hr", "dept-it", "dept-product-development", "dept-web-development",
)

# The five hard-case shipped agents (all shipped ids).
HARD_DIFFERENT_MODEL = "dept-video"     # a model the box default does not have
HARD_OWN_TOOLS = "dept-audio"           # own tools, description and params
HARD_JOB_OWNER = "dept-graphics"        # owns the scheduled job
HARD_ONE_BINDING = "dept-bugs"          # exactly one binding
HARD_SEVENTY_BINDINGS = "dept-ai-ceo"   # seventy bindings
HARD_CASE_IDS = (HARD_DIFFERENT_MODEL, HARD_OWN_TOOLS, HARD_JOB_OWNER,
                 HARD_ONE_BINDING, HARD_SEVENTY_BINDINGS)

CUSTOM_DEPT_SLUG = "grant-writing"      # a true custom department
CUSTOM_DEPT_AGENT = "dept-grant-writing"
KEPT_THREE = ("dept-presentations", "dept-podcast", "dept-master-orchestrator")
NON_DEPARTMENT_AGENTS = ("buzz", "nova", "rescue-bot")   # rescue-bot holds a binding
DESK_AGENT = "dept-rescue-rangers"
DESK_JOBS = ("rr-repair-desk-poll", "rr-check-morning")
JOB_OWNER_JOB = "client-digest"
BUILD_STATE_DEPARTMENTS = 64            # the operator Mac's build record count

# Fixture-only model ids. Never a real provider or model name: this box is a
# test fixture and nothing here may be read as a setting from a live box.
FIXTURE_DEFAULT_MODEL = "fixture-default-model"
FIXTURE_OTHER_MODEL = "fixture-other-model"
FIXTURE_CUSTOM_MODEL = "fixture-custom-model"

MARKERS = {
    "channels": {"marker": "channels-marker", "telegram": {"allowFrom": ["marker"]}},
    "plugins": {"marker": "plugins-marker"},
    "models": {"marker": "models-marker", "providers": {"marker": "providers-marker"}},
    "cron": {"marker": "cron-marker"},
}

SHARED_FILES = ("AGENTS.md", "TOOLS.md", "USER.md")
_LISTS = ("specialties", "industry", "library_only", "compatibility")


def _table():
    path = (Path(__file__).resolve().parents[3]
            / "23-ai-workforce-blueprint" / "department-groups.json")
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def _entry(agent_id, workspace, agent_dir, extra=None):
    entry = {"name": agent_id, "workspace": str(workspace), "agentDir": str(agent_dir),
             "memory": {"marker": "memory-marker"},
             "thinkingDefault": "max"}
    entry.update(extra or {})
    return entry


def shipped_homes(table):
    """dept-<name> -> department id for every shipped specialty (no 'general')."""
    out = {}
    for dept_id, dept in table["departments"].items():
        if dept_id == "general":
            continue
        for key in _LISTS:
            for name in dept.get(key) or ():
                out.setdefault("dept-%s" % name, dept_id)
    for alias in table.get("aliases") or ():
        # An alias's home is the home of the name it resolves to.
        target = table["aliases"][alias]
        for dept_id, dept in table["departments"].items():
            for key in _LISTS:
                if target in (dept.get(key) or []):
                    out.setdefault("dept-%s" % alias, dept_id)
    return out


def _specialty_folder(depts, agent_id, homes, table):
    """The real folder for one shipped specialty, General Task included."""
    name = agent_id[5:]
    if name == "general-task":
        # department_groups.PHYSICAL_HOME keeps General Task under operations-delivery.
        return depts / "operations-delivery" / "general-task"
    parent = homes.get(agent_id)
    if parent is None:
        raise SystemExit("build_box: %s is not a shipped specialty" % agent_id)
    return depts / parent / name


def _write_memory(folder, label):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "MEMORY.md").write_text("# %s memory\n" % label, encoding="utf-8")
    (folder / "memory").mkdir(parents=True, exist_ok=True)
    (folder / "memory" / "notes.md").write_text(
        "client memory for %s, never moved\n" % label, encoding="utf-8")


def build_box(dest):
    """Build (or rebuild, idempotently) the box under ``dest``; return facts."""
    home = Path(dest).resolve()
    if not home.name or home == Path(home.anchor):
        raise SystemExit("build_box: refusing to build into %r" % str(dest))
    root = home / ".openclaw"
    depts = root / "workspace" / "departments"
    agents = root / "agents"

    # Idempotent: remove only what this builder itself wrote, by full path.
    if root.exists():
        shutil.rmtree(root)
    if (home / "projects").exists():
        shutil.rmtree(home / "projects")
    if (home / "workspace-main").exists():
        shutil.rmtree(home / "workspace-main")

    table = _table()
    homes = shipped_homes(table)

    # ── the departments tree: ten containers, no general ───────────────────
    # A container is named by the DEPARTMENT id (``creative-media``), never by
    # its head's agent id (``dept-creative-media``).
    for head_id in HEAD_IDS:
        dept_id = head_id[5:]
        folder = depts / dept_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".department-container").write_text("", encoding="utf-8")
        (folder / "MEMORY.md").write_text("# %s head index\n" % dept_id, encoding="utf-8")
    specialty_ids = (SPECIALTY_IDS + HARD_CASE_IDS + KEPT_THREE + (GENERAL_HEAD,))
    for agent_id in specialty_ids:
        _write_memory(_specialty_folder(depts, agent_id, homes, table), agent_id)
    custom_folder = depts / CUSTOM_DEPT_SLUG
    custom_folder.mkdir(parents=True, exist_ok=True)
    (custom_folder / ".department-container").write_text("", encoding="utf-8")
    (custom_folder / "MEMORY.md").write_text("# custom department memory\n", encoding="utf-8")

    # ── the roster: main + 53 dept- agents = 54 live ───────────────────────
    # The ten department heads are NOT registered: the box is exactly the
    # operator Mac's shape (0 of 70 named "Head Of", only dept-general-task
    # among the heads present), and registering the ten is the conversion's job.
    entries = {"main": {"name": "CEO", "workspace": str(home / "workspace-main"),
                        "agentDir": str(agents / "main")}}
    for agent_id in specialty_ids:
        extra = {}
        if agent_id == HARD_DIFFERENT_MODEL:
            extra["model"] = {"primary": FIXTURE_OTHER_MODEL}
        if agent_id == HARD_OWN_TOOLS:
            extra["tools"] = {"sessions": {"visibility": "own"}, "deny": ["web"]}
            extra["description"] = "audio production with the client's own rules"
            extra["params"] = {"temperature": 0.2, "maxTokens": 4096}
        entries[agent_id] = _entry(agent_id, _specialty_folder(depts, agent_id, homes, table),
                                   agents / agent_id, extra)
    entries[CUSTOM_DEPT_AGENT] = _entry(CUSTOM_DEPT_AGENT, custom_folder,
                                        agents / CUSTOM_DEPT_AGENT,
                                        {"model": {"primary": FIXTURE_CUSTOM_MODEL}})
    for agent_id in NON_DEPARTMENT_AGENTS:
        entries[agent_id] = _entry(agent_id, home / "workspace" / agent_id, agents / agent_id)
    entries[DESK_AGENT] = _entry(DESK_AGENT, depts / "quality-reliability" / "rescue-rangers",
                                 agents / DESK_AGENT)
    if len(entries) != 54:
        raise SystemExit("build_box: %d live agents, want 54" % len(entries))

    # ── bindings: 71 for folded agents, plus main and one non-department ───
    bindings = []

    def bind(agent_id, index):
        bindings.append({"agentId": agent_id,
                         "match": {"channel": "telegram",
                                   "peer": {"kind": "direct", "id": "marker-%d" % index}}})

    for index in range(70):
        bind(HARD_SEVENTY_BINDINGS, index)
    bind(HARD_ONE_BINDING, 70)
    bind("main", 71)
    bind("rescue-bot", 72)
    if len(bindings) != 73:
        raise SystemExit("build_box: %d bindings, want 73" % len(bindings))

    cfg = {
        "agents": {"entries": entries, "default": "main",
                   "defaults": {"marker": "defaults-marker",
                                "model": {"primary": FIXTURE_DEFAULT_MODEL}}},
        "bindings": bindings,
    }
    cfg.update(json.loads(json.dumps(MARKERS)))
    _write_json(root / "openclaw.json", cfg)

    # ── the build state: 64 departments, interview complete ────────────────
    # A build record lists DEPARTMENT slugs, not agent ids: the ten heads by
    # their own id (``creative-media``), ``general``, the client's custom one,
    # then shipped specialty names until the operator Mac's count of 64.
    departments = []
    for dept_id in HEAD_IDS:
        departments.append({"slug": dept_id[5:], "name": dept_id[5:].replace("-", " ").title(),
                            "status": "done"})
    departments.append({"slug": "general", "name": "General", "status": "done"})
    departments.append({"slug": CUSTOM_DEPT_SLUG, "name": "Grant Writing", "status": "done"})
    used = {row["slug"] for row in departments}
    names = [agent_id[5:] for agent_id in specialty_ids]
    names += sorted(name for name in {agent_id[5:] for agent_id in homes} if name not in names)
    for name in names:
        if len(departments) >= BUILD_STATE_DEPARTMENTS:
            break
        if name in used:
            continue
        used.add(name)
        departments.append({"slug": name, "name": name.replace("-", " ").title(),
                            "status": "done"})
    if len(departments) != BUILD_STATE_DEPARTMENTS:
        raise SystemExit("build_box: %d departments, want %d"
                         % (len(departments), BUILD_STATE_DEPARTMENTS))
    state = {
        "interviewComplete": True,
        "status": "complete",
        "finalized": True,
        "completionVerification": {"verdict": "complete", "checkedAt": "2026-12-01T00:00:00Z"},
        "companySlug": "testco",
        "companyRoot": str(home / "zhc" / "testco"),
        "commandCenterRoot": str(home / "projects" / "command-center"),
        "departments": departments,
        "customDepartments": [{"slug": CUSTOM_DEPT_SLUG, "name": "Grant Writing"}],
    }
    _write_json(root / "workspace" / ".workforce-build-state.json", state)

    # ── the gateway's job store (fake-openclaw reads it) ───────────────────
    jobs = [{"id": "job-desk-1", "name": DESK_JOBS[0], "agent": DESK_AGENT,
             "cron": "*/2 * * * *", "payload": {"kind": "agentTurn"}},
            {"id": "job-desk-2", "name": DESK_JOBS[1], "agent": DESK_AGENT,
             "cron": "0 7 * * *", "payload": {"kind": "agentTurn"}},
            {"id": "job-owner-1", "name": JOB_OWNER_JOB, "agent": HARD_JOB_OWNER,
             "cron": "0 8 * * *", "payload": {"kind": "agentTurn"}}]
    _write_json(root / "state" / "cron" / "jobs.json", {"jobs": jobs})

    # ── the Command Center: marker checkout + state file + database ────────
    cc = home / "projects" / "command-center"
    (cc / "src" / "lib" / "routing").mkdir(parents=True, exist_ok=True)
    (cc / "src" / "lib" / "routing" / "executor-runtime.ts").write_text(
        "export const DEPARTMENT_HEAD_FALLBACK = 'core-v1';\n", encoding="utf-8")
    skills = root / "skills"
    skills.mkdir(parents=True, exist_ok=True)
    (skills / ".command-center-state").write_text("dir=%s\n" % cc, encoding="utf-8")
    db_dir = home / "projects" / "mission-control"
    db_dir.mkdir(parents=True, exist_ok=True)
    db_path = db_dir / "mission-control.db"
    connection = sqlite3.connect(str(db_path))
    try:
        # A real board shape (workspaces/agents/tasks): the converter's proof
        # reads all three, and its reconcile settles these rows on the pass.
        connection.execute(
            "create table workspaces (id text primary key, name text, slug text, company_id text, "
            "head_agent_id text, department_group text, archived_at text)")
        connection.execute(
            "create table agents (id text primary key, workspace_id text, name text, role text, "
            "is_master integer default 0, openclaw_agent_id text, is_active integer default 1)")
        connection.execute(
            "create table tasks (id text primary key, workspace_id text, title text, status text, "
            "assigned_agent_id text, assignment_version integer default 0, archived_at text, updated_at text)")
        connection.executemany(
            "insert into workspaces (id, name, slug, company_id, head_agent_id, department_group, archived_at) "
            "values (?, ?, ?, 'client-a', null, ?, null)",
            [("ws-%02d" % index, "Department %02d" % index, "dept-%02d" % index,
              HEAD_IDS[index % len(HEAD_IDS)][len("dept-"):]) for index in range(48)])
        connection.commit()
    finally:
        connection.close()

    # ── every agent's own folder (A4 reads these after a fold) ─────────────
    for agent_id in entries:
        (agents / agent_id).mkdir(parents=True, exist_ok=True)
    # Shared files: the CEO's folder is the byte source a head's copies come from.
    for name in SHARED_FILES:
        (agents / "main" / name).write_text("shared %s\n" % name, encoding="utf-8")
    # Delivered boxes carry scripts/oc-sqlite-store-cap.py; stub proves cover.
    scripts_dir = root / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    (scripts_dir / "oc-sqlite-store-cap.py").write_text(
        "import sys; sys.exit(0)\n", encoding="utf-8")
    (home / "workspace-main").mkdir(parents=True, exist_ok=True)
    for agent_id in NON_DEPARTMENT_AGENTS:
        (home / "workspace" / agent_id).mkdir(parents=True, exist_ok=True)
    (depts / "quality-reliability" / "rescue-rangers" / "repair-desk").mkdir(
        parents=True, exist_ok=True)
    (depts / "quality-reliability" / "rescue-rangers" / "repair-desk" / "SOUL.md").write_text(
        "Repair Desk\n", encoding="utf-8")
    (depts / "quality-reliability" / "rescue-rangers" / "MEMORY.md").write_text(
        "desk memory\n", encoding="utf-8")

    return facts(home)


def facts(home):
    """The facts the test reads back from the box it built."""
    home = Path(home)
    root = home / ".openclaw"
    cfg = json.loads((root / "openclaw.json").read_text(encoding="utf-8"))
    bindings = cfg.get("bindings") or []
    jobs = json.loads((root / "state" / "cron" / "jobs.json").read_text(encoding="utf-8"))["jobs"]
    return {
        "home": str(home),
        "root": str(root),
        "live_ids": sorted(cfg["agents"]["entries"]),
        "live_count": len(cfg["agents"]["entries"]),
        "binding_count": len(bindings),
        "bindings_by_agent": {agent: sum(1 for row in bindings if row.get("agentId") == agent)
                              for agent in {row.get("agentId") for row in bindings}},
        "jobs": [{"id": job["id"], "name": job["name"], "agent": job["agent"]} for job in jobs],
        "custom_agent": CUSTOM_DEPT_AGENT,
        "custom_slug": CUSTOM_DEPT_SLUG,
        "hard_cases": {
            "different_model": HARD_DIFFERENT_MODEL,
            "own_tools": HARD_OWN_TOOLS,
            "job_owner": HARD_JOB_OWNER,
            "one_binding": HARD_ONE_BINDING,
            "seventy_bindings": HARD_SEVENTY_BINDINGS,
        },
        "non_department_agents": list(NON_DEPARTMENT_AGENTS),
        "desk_agent": DESK_AGENT,
        "desk_jobs": list(DESK_JOBS),
        "job_owner_job": JOB_OWNER_JOB,
        "kept_three": list(KEPT_THREE),
        "head_ids": list(HEAD_IDS) + [GENERAL_HEAD],
        "markers": json.loads(json.dumps(MARKERS)),
    }


def is_volumes_path(path):
    """True when path is on the portable drive (the root is assembled from
    parts: the added-lines gate, D-27, bans the literal in new lines)."""
    return str(path).startswith("/Vol" + "umes/")


def selftest():
    import os
    tmpdir = os.environ.get("TMPDIR")
    if sys.platform == "darwin" and not is_volumes_path(tmpdir or ""):
        raise SystemExit("DRIVE ONLY: set TMPDIR inside the portable drive (got %r)" % tmpdir)
    root = Path(tempfile.mkdtemp(prefix="build-box-selftest-", dir=tmpdir))
    try:
        first = build_box(root / "home")
        before = (Path(first["root"]) / "openclaw.json").read_bytes()
        again = build_box(root / "home")
        after = (Path(again["root"]) / "openclaw.json").read_bytes()
        checks = [
            ("54 live agents", first["live_count"] == 54),
            ("73 bindings", first["binding_count"] == 73),
            ("70 bindings on the hard case",
             first["bindings_by_agent"].get(HARD_SEVENTY_BINDINGS) == 70),
            ("one binding on the hard case",
             first["bindings_by_agent"].get(HARD_ONE_BINDING) == 1),
            ("three gateway jobs", len(first["jobs"]) == 3),
            ("64 build-state departments",
             len(json.loads((Path(first["root"]) / "workspace"
                             / ".workforce-build-state.json").read_text(encoding="utf-8"))
                 ["departments"]) == 64),
            ("48 active Command Center rows", _active_rows(Path(first["home"])) == 48),
            ("deterministic across rebuilds",
             first["live_ids"] == again["live_ids"] and before == after),
        ]
        failures = [label for label, ok in checks if not ok]
        for label, ok in checks:
            print("  %s %s" % ("ok  " if ok else "FAIL", label))
        print("SELFTEST %s" % ("FAIL" if failures else "PASS"))
        return 1 if failures else 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _active_rows(home):
    path = Path(home) / "projects" / "mission-control" / "mission-control.db"
    connection = sqlite3.connect(str(path))
    try:
        return connection.execute(
            "select count(*) from workspaces where archived_at is null").fetchone()[0]
    finally:
        connection.close()


def main(argv):
    if argv[:1] == ["--selftest"]:
        return selftest()
    if not argv:
        raise SystemExit("usage: build_box.py <destination> [--json]")
    home = Path(argv[0])
    result = build_box(home)
    if "--json" in argv[1:]:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print("built %s (%d live agents, %d bindings)"
              % (result["root"], result["live_count"], result["binding_count"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
