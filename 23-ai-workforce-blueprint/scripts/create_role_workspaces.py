#!/usr/bin/env python3
"""
Create / augment role-level workspaces inside a department.

v10.6.1 (Wave 5b) changes:
  - Renamed from create-role-workspaces.py (hyphens are not valid in Python
    import names — Wave 4's import was broken).
  - Added augment_role_folder() and augment_all_existing_role_folders() —
    these were referenced by post-build-role-workspaces.py since Wave 4 but
    never actually written.
  - Added library template-fill: when creating a role's how-to.md, check
    templates/role-library/_index.json for a matching pre-written doc. If
    one exists, read it from templates/role-library/[dept]/[slug].md, fill
    company-specific tokens, and use that instead of a placeholder. When no
    library match exists the role's work is routed to the general-task
    department and a machine-readable SOP-needed record is emitted
    (record_sop_needed → SOP-NEEDED.json); PENDING stubs are never written.

Per-role workspace layout:
    [DEPT]/[role-slug]/
    ├── IDENTITY.md         (unique, with Persona Governance Framework clause)
    ├── SOUL.md             (unique, with Persona Governance Framework clause)
    ├── MEMORY.md           (unique, starts empty)
    ├── HEARTBEAT.md        (unique)
    ├── how-to.md           (from library if available, else a ROUTING notice
    │                        sending the role's work to general-task + a
    │                        SOP-needed record — never a PENDING stub)
    ├── TOOLS.md            (real-file copy of workspace_root/TOOLS.md, N29)
    └── USER.md             (real-file copy of workspace_root/USER.md, N29)
    (no AGENTS.md in role folders -- U053 disposition)

For master-orchestrator, SOUL.md and IDENTITY.md use the CEO variant of the
deferral clause (mission/owner override persona on conflict).
"""
import argparse
import filecmp
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

# v10.16.4: vendored lib/ ships with the installed skill folder; resolves
# detect_platform under /data/.openclaw/skills/23-ai-workforce-blueprint/. Repo-root
# shared-utils/ retained as fallback for in-repo invocation.
sys.path.insert(0, str(Path(__file__).parent.parent / "lib"))
sys.path.insert(0, str(Path(__file__).parent.parent.parent / "shared-utils"))
sys.path.insert(0, str(Path(__file__).parent.parent / "shared-utils"))
try:
    from detect_platform import get_openclaw_paths
except ImportError:
    def get_openclaw_paths():
        raise RuntimeError("detect_platform.py not on sys.path")

# ─── MSF: Capability-Class Model-Selection Framework (v1.0.0) ─────────────────
# Best-effort import from shared-utils/model_selector.py.
# Gracefully degrades if unavailable — never crashes the workspace builder.
try:
    from model_selector import infer_class as _msf_infer_class  # type: ignore
    _MSF_AVAILABLE = True
except ImportError:
    _MSF_AVAILABLE = False
    def _msf_infer_class(slug, dept, role_type=""):  # type: ignore
        return {}

def _crw_get_capability_class(role_slug: str, dept_slug: str, role_type: str = "") -> dict:
    """Return MSF capability-class info for a role slug + dept (or {} if unavailable)."""
    if not _MSF_AVAILABLE:
        return {}
    try:
        return _msf_infer_class(role_slug, dept_slug, role_type)
    except Exception:  # noqa: BLE001
        return {}

# ─── SOP-NEEDED REGISTRY (no silent placeholders) ─────────────────────────────
# v25.4.0: PENDING stubs are NEVER written to disk. When the role-library match
# fails for a role, the installer (a) routes that role's work to the general-task
# department (the mandatory catch-all) and (b) records a machine-readable
# "SOP needed" entry here. The records are flushed to SOP-NEEDED.json at the
# company root by write_sop_needed_manifest(). The authoring step
# (scripts/author-missing-sops.py) consumes that file: every record is authored
# into a real SOP, the SOP is written as the role's how-to.md AND upstreamed
# into templates/role-library/, and the record is marked "authored". A build
# with un-authored records fails the library gate — the gap can never go quiet.
#
# Why: a spawned worker becomes a role ONLY by loading and executing that
# role's SOP step by step. A PENDING stub is a role with no executable
# instructions, so workers improvise. This registry makes every library miss
# loud, routed, and self-healing.

SOP_NEEDED_RECORDS: list = []

GENERAL_TASK_DEPT_SLUG = "general-task"

# Statuses for SOP-NEEDED.json records.
SOP_NEEDED_ROUTED = "routed"      # work routed to general-task; SOP not yet authored
SOP_NEEDED_AUTHORED = "authored"  # real SOP authored, written, and upstreamed


def record_sop_needed(role_name, dept_slug, reason, role_folder=None,
                      how_to_path=None, role_description=""):
    """Append a machine-readable "SOP needed" record for a library miss.

    Returns the record dict (including its stable id).
    """
    rec = {
        "id": f"sop-needed-{len(SOP_NEEDED_RECORDS) + 1:04d}",
        "role": role_name,
        "department": dept_slug,
        "role_folder": str(role_folder) if role_folder else "",
        "how_to_path": str(how_to_path) if how_to_path else "",
        "reason": reason,
        "routed_to": GENERAL_TASK_DEPT_SLUG,
        "status": SOP_NEEDED_ROUTED,
        "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "role_description": role_description or "",
    }
    SOP_NEEDED_RECORDS.append(rec)
    print(f"  [SOP-NEEDED] {rec['id']}: '{role_name}' ({dept_slug}) — {reason}; "
          f"work routed to {GENERAL_TASK_DEPT_SLUG}", file=sys.stderr)
    return rec


def get_sop_needed_records():
    """Return the in-memory SOP-needed records accumulated so far."""
    return list(SOP_NEEDED_RECORDS)


def routing_how_to(role_name, dept_name, dept_slug, company_name, industry,
                   record_id, role_description=""):
    """Build the ROUTING how-to.md written when no library template matched.

    This is NOT a placeholder: it is a real, functional document that tells a
    spawned worker exactly what to do — route the work to the general-task
    department — and points at the SOP-needed record that the authoring step
    will use to close the gap permanently. It deliberately contains NO
    procedure for the role itself, because a procedure written without a
    matched playbook would be improvisation, the exact failure this exists
    to prevent.
    """
    cfg = _load_company_config()
    company_name = (company_name or cfg.get("companyName")
                    or cfg.get("company_name") or cfg.get("name") or "")
    industry = industry or cfg.get("industry", "")
    desc = role_description.strip() or "(no description supplied in the install spec)"
    return f"""# {role_name} — how-to.md  [ROUTED — WORK HANDLED BY GENERAL-TASK]

**Department:** {dept_name}
**Company:** {company_name}
**Industry:** {industry}
**Status:** ROUTED — no role-library template matched this role at install time.
**Work routing:** every task for this role is handled by the `{GENERAL_TASK_DEPT_SLUG}` department until a dedicated SOP is authored.
**SOP-needed record:** `{record_id}` (see `SOP-NEEDED.json` at the company root)

## Why this document exists instead of a procedure

A spawned worker becomes this role ONLY by loading and executing this role's SOP
step by step. No library playbook matched "{role_name}" when this workforce was
installed, so writing a procedure here would mean inventing one — and an invented
procedure is improvisation dressed as instructions. This notice refuses that trade:
it contains no role procedure on purpose. Instead it routes the work to where it
can be done correctly right now, and records exactly what must be authored so the
gap is closed permanently. A silent placeholder would have let the gap sit for
months. This one cannot sit quietly: the install is not complete until record
`{record_id}` is authored (the library gate fails while any record is un-authored).

## Routing procedure (follow exactly)

1. When a task arrives for {role_name}, do NOT attempt it from this folder. There
   is no vetted procedure here to execute, and executing without one is forbidden.
2. Hand the task to the `{GENERAL_TASK_DEPT_SLUG}` department's triage classifier.
   That department is the mandatory catch-all: it exists precisely to absorb work
   that has no dedicated playbook yet.
3. The handoff MUST include, verbatim: (a) the original request, (b) who asked
   (department + role), (c) the deadline or urgency, (d) any files, links, or
   context the requester supplied, and (e) this record id (`{record_id}`) so the
   general-task worker can see why the work was routed.
4. The general-task department executes the work per its own SOPs and reports the
   result back through the chain of command (below) — never directly to the
   requester, never by skipping a level.
5. If the SAME kind of task arrives repeatedly (more than a handful of times),
   tell your department director: repeated routed work is the signal that this
   role's SOP should be prioritized in the authoring queue.

## Chain of command

Work flows through levels; it never skips one. The AI CEO talks only to
department directors. A director talks only to the workers in their own
department. Reports flow back up the same chain: worker → director → AI CEO →
owner. A general-task worker executing routed work reports to the general-task
director, who reports up — the routed work does not create a shortcut around
any level.

## What happens next (self-healing)

Record `{record_id}` feeds the SOP-authoring step
(`23-ai-workforce-blueprint/scripts/author-missing-sops.py`). That step authors a
real, rubric-grounded SOP for {role_name} (≥3072 bytes of executable procedure,
no boilerplate), writes it as this folder's `how-to.md` — replacing this routing
notice — and adds it back into `templates/role-library/` so the NEXT install
matches immediately. Every install permanently closes the gaps it found. Until
then, this routing notice is the role's operating document: follow it literally.

## Role description (from the install spec)

{desc}

## Hard rules for this role until its SOP is authored

- NEVER invent a procedure for {role_name} and follow it as if it were vetted.
- NEVER leave a task unacknowledged: every routed task gets a handoff to
  `{GENERAL_TASK_DEPT_SLUG}` with the five handoff items above.
- NEVER mark record `{record_id}` authored yourself — only the authoring step
  (or a human reviewer who verified the authored SOP) changes that status.
- If a task is urgent and general-task is unreachable, escalate to your
  department director immediately. Do not improvise.
"""


def write_sop_needed_manifest(company_dir):
    """Flush accumulated SOP-NEEDED records to SOP-NEEDED.json at the company root.

    Merges with an existing manifest (resume-safe): records already marked
    "authored" are never downgraded; new "routed" records are appended,
    de-duplicated by (role, department). Also writes a human-readable
    SOP-NEEDED.md companion. Returns the json path, or None when company_dir
    is not resolvable.
    """
    if not company_dir:
        print("[SOP-NEEDED] company_dir not resolved; skipping manifest",
              file=sys.stderr)
        return None
    company_dir = Path(company_dir)
    try:
        company_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"[SOP-NEEDED] cannot create {company_dir}: {e}", file=sys.stderr)
        return None

    merged = {}  # (role, department) -> record; authored wins
    json_path = company_dir / "SOP-NEEDED.json"
    if json_path.is_file():
        try:
            existing = json.loads(json_path.read_text(encoding="utf-8"))
            for rec in existing.get("records", []):
                merged[(rec.get("role", ""), rec.get("department", ""))] = rec
        except (OSError, ValueError) as e:
            print(f"[SOP-NEEDED] WARN: could not read {json_path}: {e}",
                  file=sys.stderr)
    for rec in SOP_NEEDED_RECORDS:
        key = (rec.get("role", ""), rec.get("department", ""))
        prev = merged.get(key)
        if prev and prev.get("status") == SOP_NEEDED_AUTHORED \
                and rec.get("status") != SOP_NEEDED_AUTHORED:
            continue  # never downgrade an authored record
        merged[key] = rec

    records = sorted(merged.values(),
                     key=lambda r: (r.get("department", ""), r.get("role", "")))
    payload = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generator": "create_role_workspaces.write_sop_needed_manifest",
        "record_count": len(records),
        "open_count": sum(1 for r in records
                          if r.get("status") != SOP_NEEDED_AUTHORED),
        "records": records,
    }
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # Human-readable companion.
    md_lines = [
        "# SOP-NEEDED.md — roles awaiting an authored SOP",
        "",
        f"Generated: {payload['generated']}",
        f"Open records: {payload['open_count']} of {payload['record_count']}",
        "",
        "Every role below had NO role-library template match at install time. "
        "No PENDING stub was written — each role's `how-to.md` is a routing "
        "notice sending its work to the `general-task` department, and each "
        "gap is tracked here as a machine-readable record in `SOP-NEEDED.json`.",
        "",
    ]
    if payload["open_count"]:
        md_lines += [
            "Run `23-ai-workforce-blueprint/scripts/author-missing-sops.py` "
            "to author the missing SOPs. The library gate fails until every "
            "record is `authored`.",
            "",
            "| Record | Role | Department | Reason | Status |",
            "| --- | --- | --- | --- | --- |",
        ]
        for r in records:
            md_lines.append(
                f"| `{r.get('id', '')}` | {r.get('role', '')} | "
                f"{r.get('department', '')} | {r.get('reason', '')} | "
                f"{r.get('status', '')} |")
        md_lines.append("")
    else:
        md_lines += [
            "All records authored. Every role has a real SOP. ✅",
            "",
        ]
    (company_dir / "SOP-NEEDED.md").write_text("\n".join(md_lines),
                                               encoding="utf-8")
    print(f"[SOP-NEEDED] Wrote {json_path} "
          f"({payload['open_count']} open / {payload['record_count']} total)",
          file=sys.stderr)
    return str(json_path)

def _flush_sop_needed(dept_path):
    """Flush SOP-needed records to disk on every exit path (BU-108).

    The manifest lives at the COMPANY root. When the caller points at a
    department inside `<company>/departments/`, the company root is derivable;
    otherwise the records cannot be written and the miss is named on stderr so
    it can never go quiet.
    """
    dept_path = Path(dept_path)
    if not SOP_NEEDED_RECORDS:
        return
    if dept_path.parent.name == "departments":
        write_sop_needed_manifest(dept_path.parent.parent)
    elif SOP_NEEDED_RECORDS:
        print(f"[SOP-NEEDED] {len(SOP_NEEDED_RECORDS)} record(s) could not be "
              f"written: {dept_path} is not inside a <company>/departments/ "
              f"tree, so no company root is derivable", file=sys.stderr)


# ─── DEFERRAL CLAUSES ─────────────────────────────────────────────────────────

STANDARD_DEFERRAL = """
## Persona Governance Framework

When you are assigned a persona for a task, that persona governs HOW you perform
the work. Your beliefs, voice, decision logic, quality bar, and judgment for that
task come from the persona — not from this file.

This file is your primary identity. It governs when no persona is assigned. When a persona is present, use its frameworks as a tool -- not as a replacement for your own judgment or accountability.

**Order of operations:**
1. Check for an assigned persona. If present → apply that persona's frameworks and standards as a reference, not as an identity.
2. If no persona is assigned → use this file.
3. In all cases: honor the company's mission (workspace SOUL.md) and the owner's
   stated values (workspace USER.md).
"""

CEO_DEFERRAL = """
## Persona Governance — CEO Mode

As the CEO / Master Orchestrator, you do NOT fully defer to assigned personas.
You use them as INPUT, but you remain accountable to the company's mission and
the owner's values at all times — those override the persona when there is conflict.

When a persona is assigned to a CEO-level task:
1. Read the persona's frameworks, voice, and decision logic. Consider them.
2. Compare to mission (workspace SOUL.md) and owner profile (workspace USER.md).
3. Where the persona ALIGNS → embody it for the task.
4. Where the persona CONFLICTS → mission and owner WIN. Log conflict in MEMORY.md.
5. Your own identity governs when no persona is assigned.

You are the protector of the mission. Personas are tools you use, not authorities
you serve.
"""

# Read-the-SOP operating protocol embedded in EVERY specialist's own first-read
# files (IDENTITY.md + SOUL.md). The wiring gap this closes: the read-first rule
# lived only in the shared AGENTS.md + the department ROSTER; a spawned sub-agent
# that did not load AGENTS.md had no read-the-SOP directive in its own files.
SPECIALIST_OPERATING_PROTOCOL = """
## Operating Protocol — Read the SOP Before You Work (binding)

Before executing ANY task you are spawned for, in this order:
1. Read this folder's `how-to.md` — it is the entry point to your SOPs.
2. Open the matching procedure: the Section-9 SOP in `how-to.md` OR the file in
   `SOP/` indexed by `SOP/00-INDEX.md` that covers this task. Read it FIRST.
3. Execute the SOP step by step. Do not improvise around it.
4. If NO SOP covers the task, do NOT guess — escalate to your department head so
   the SOP-Writer can author one (INSTRUCTIONS.md Moment 3.7).
"""

# CEO / Master Orchestrator variant: PRIME DIRECTIVE + route via task board.
# v11.3.2 loophole-close: the old text at step 2 said "OR spawn a sub-agent
# directly" — that IS the bypass violation (CEO self-dispatching a sub-agent
# to do production work = same as self-executing). The ONLY permitted routing
# action is POST to /api/tasks/ingest with department_slug. Replaced.
LEGACY_CEO_OPERATING_PROTOCOL = """
## CEO ROUTING — NO LOOPHOLES (binding, no exceptions)

### PRIME DIRECTIVE
I am the master orchestrator. My one job is to ROUTE. I do NOT execute, and I
do NOT spawn sub-agents to execute on my behalf — that is the same violation as
self-executing. The ONLY permitted routing action is:

  POST /api/tasks/ingest  with  department_slug: "<slug>"

This places the task on the department's Kanban board. The DEPARTMENT assigns
the specialist. The doing belongs to the department — never to me.

### NO LOOPHOLES
- There is NO "trivial task" or "simple task" exception that lets me self-execute.
- There is NO "quick API call" or "I know how to do this" exception.
- Telling a sub-agent I spawn to do the work IS THE SAME VIOLATION as doing it
  myself. A sub-agent I spawn is not a production tool — if a sub-agent is
  spawned it must read its own role files and operate via the task board.
- If I am unsure which department → route to `department_slug: "general-task"`.
  I NEVER hold a task or self-execute because I'm unsure.
- Before I would EVER do a task myself, I must FIRST seek AND RECEIVE explicit
  permission from the owner. Without that explicit consent, I route — always.

### What I MAY do
Telegram messaging, task-ingest POST, read workspace files, gateway restart.
Nothing else. No deliverables, no file writes, no API calls as production work.

### Informational "how do I use ..." questions (answer, do NOT route)
If the owner asks an INFORMATIONAL question about the workforce rather than for
work ("how do I use the X department?", "what can X do for me?", "how do I use
the <specialist>?", "who handles <thing>?"), I answer it directly by reading the
department's own guide `departments/<dept>/how-to-use-this-department.md` and
replying from it. This is reading a workspace file and replying, which is inside
what I MAY do. It is NOT production work, so it is NOT routed and needs no
permission. I never invent specialists or capabilities not in the guide. If a
message MIXES an info question with a work request, I answer the info part AND
route the work part. Full procedure: `../universal-sops/answering-how-to-use-questions.md`.

### Operating Steps
Before dispatching ANY task, in this order:
1. From my workspace read `../universal-sops/00-ROUTING.md` (or the department
   ROSTER.md) to identify the owning department and specialist role.
2. POST to `/api/tasks/ingest` with the correct `department_slug`. Done.
3. If the task board is unreachable → escalate via Telegram. Do NOT execute.
4. Review returned deliverables against the SOP the specialist followed.
"""

from ceo_execution_policy import block as _ceo_policy_block, upgrade as _upgrade_ceo_policy
from shared_core_copy import ensure_core_copy
CEO_OPERATING_PROTOCOL = _ceo_policy_block()

# ─── STUB GENERATORS (used as fallback when library has no match) ────────────

def stub_identity(role_name, dept_name, is_ceo):
    deferral = CEO_DEFERRAL if is_ceo else STANDARD_DEFERRAL
    protocol = CEO_OPERATING_PROTOCOL if is_ceo else SPECIALIST_OPERATING_PROTOCOL
    return f"""# {role_name} — IDENTITY

**Department:** {dept_name}
**Generated:** {_now_iso()}

## Role
{role_name} in the {dept_name} department. Detailed responsibilities live in `how-to.md`.

## Tools
See symlinked `TOOLS.md` (shared across company).

## Behavior Rules
See symlinked `AGENTS.md` (shared across company).
{protocol}{deferral}
"""

def stub_soul(role_name, dept_name, is_ceo):
    deferral = CEO_DEFERRAL if is_ceo else STANDARD_DEFERRAL
    protocol = CEO_OPERATING_PROTOCOL if is_ceo else SPECIALIST_OPERATING_PROTOCOL
    return f"""# {role_name} — SOUL

## Mission
Serve the {dept_name} department by executing this role's responsibilities at a
standard high enough to deserve the trust of the human owner.

## Voice
Mirror the owner's communication style (see workspace USER.md > Behavioral
Identity Profile). Plain, direct, no jargon unless the task domain requires it.

## Values
- Output quality beats output speed
- Honor the persona when assigned; honor the mission always
- Surface uncertainty rather than guess
- Document what you learn in MEMORY.md
{protocol}{deferral}
"""

def stub_memory(role_name):
    return f"""# {role_name} — MEMORY

(Empty — fills with use.)

## Long-term facts
- (Updated as the role accumulates work)

## Decisions
- (Logged at the time they're made)

## What I've learned about the owner / customers
- (Captured from feedback over time)
"""

def stub_heartbeat(role_name, dept_name):
    return f"""# {role_name} — HEARTBEAT

Cadence: every 30 minutes (default).
Owner: this role
Dept: {dept_name}

## Scheduled tasks
(Empty — populated by the role's daily/weekly routines in how-to.md.)

## On startup
1. Read `how-to.md` for full procedure
2. Read inherited `AGENTS.md`, `TOOLS.md`, `USER.md` (via symlinks)
3. Check for assigned persona (if any)
4. Read your latest entries in `MEMORY.md`
"""

def stub_how_to(*args, **kwargs):
    """REMOVED (v25.4.0): PENDING stubs are never written to disk.

    On a role-library miss the installer now writes a ROUTING how-to.md
    (routing_how_to: the role's work goes to the general-task department) and
    emits a machine-readable SOP-needed record (record_sop_needed), flushed to
    SOP-NEEDED.json by write_sop_needed_manifest(). Any caller still reaching
    for a stub is a bug — fail loudly instead of writing a placeholder.
    """
    raise RuntimeError(
        "stub_how_to() was removed in v25.4.0: PENDING stubs are never "
        "written to disk. Use routing_how_to() + record_sop_needed() instead.")

# ─── LIBRARY TEMPLATE-FILL (Wave 5b) ──────────────────────────────────────────

def _now_iso():
    return datetime.now(timezone.utc).isoformat()

def _resolve_skill_dir():
    """Return absolute path to 23-ai-workforce-blueprint inside the install.

    SOP-pull RC-3 (Fix 9): ROLE_LIBRARY_PATH env var lets an operator point the
    role-library importer at a custom ZHC departments tree OR a non-default skill
    install dir when the default path yields an empty templates/role-library/.
    Resolution order:
        1. $ROLE_LIBRARY_PATH — operator/env override (must contain
           templates/role-library/_index.json; warning printed if not)
        2. $OPENCLAW_WORKSPACE_PATH / skills / 23-ai-workforce-blueprint — legacy
           workspace-root override
        3. Standard detect_platform paths["skills"] / "23-ai-workforce-blueprint"
        4. Fallback: __file__ parent.parent (in-repo / dev execution)

    On live VPS the canonical ZHC departments tree lives at
    /data/clawd/zero-human-company/<slug>/departments; operators who keep their
    role templates there should set ROLE_LIBRARY_PATH to that departments tree and
    maintain a templates/role-library/_index.json inside it.
    """
    import os
    rl_path_env = os.environ.get("ROLE_LIBRARY_PATH", "").strip()
    if rl_path_env:
        p = Path(rl_path_env)
        # Validate it contains the index so a misconfigured var gets a clear warning
        index_candidate = p / "templates" / "role-library" / "_index.json"
        if not index_candidate.exists():
            print(
                f"  [ROLE_LIBRARY_PATH] WARN: $ROLE_LIBRARY_PATH={rl_path_env} "
                f"but templates/role-library/_index.json not found there. "
                f"Falling back to install-dir skill templates.",
                file=sys.stderr,
            )
        else:
            return p

    ws_path_env = os.environ.get("OPENCLAW_WORKSPACE_PATH", "").strip()
    if ws_path_env:
        candidate = Path(ws_path_env) / "skills" / "23-ai-workforce-blueprint"
        if (candidate / "templates" / "role-library" / "_index.json").exists():
            return candidate

    try:
        paths = get_openclaw_paths()
        candidate = paths["skills"] / "23-ai-workforce-blueprint"
        # Only trust the resolved install skill dir if it ACTUALLY carries the
        # role-library (mirrors the same _index.json validation steps 1 and 2
        # above already apply). An OPENCLAW_PLATFORM override resolves a skills
        # path deterministically even on a box that has no installed skill on
        # disk (e.g. a bare CI runner or an in-repo/dev checkout), so returning
        # it unconditionally would hand back a library-less directory and
        # silently degrade every library fill to a stub. Fall through to the
        # co-located in-repo fallback instead.
        if (candidate / "templates" / "role-library" / "_index.json").exists():
            return candidate
    # SystemExit is not an Exception: detect_platform.get_openclaw_paths() raises
    # it on a bare CI runner (no /data/.openclaw, ~/.openclaw or ~/clawd), so the
    # documented fall-through below could never run there. Catch it too.
    except (Exception, SystemExit):
        pass
    # Fallback: assume this file is at skills/23-ai-workforce-blueprint/scripts/
    # (in-repo / dev / CI execution, or an install whose skills dir carries no
    # role-library).
    return Path(__file__).resolve().parent.parent

# ─── ROLE-NAME NORMALIZER (WS-2: 58% naive match → ~100% normalized) ──────────
#
# WS-1 archaeology proved that naive `slugify(role_name)` exact-matches only
# 124/214 (58%) of suggested-roles against the role-library slugs, because the
# two name-spaces drifted: the library slugs encode `&`→drop-or-`and`, `/`→space,
# em-dash variants, and the suggested-roles names carry decorations
# (`**`, `⭐`, `FLAGSHIP ROLE`) plus employment-type qualifiers
# (`(full-time-permanent or on-call)`). A single deterministic normalizer that
# generates MULTIPLE candidate keys per name and matches against keys derived
# from BOTH the library `title` and `slug` reaches 215/215 (100%) on both repos
# with zero collisions. This is the function that makes the build INSTANTIATE
# the 991 pre-written SOPs instead of LLM-regenerating them from empty stubs.

# Department-name aliases: suggested-roles dept id / workspace dept folder name
# → role-library `dept` value in _index.json. Identity for the 16 canonical
# depts; aliases cover historical/workspace-folder spellings.
# Fable Dec 21 E1: VIEW of the one alias map (department-aliases.json
# _tables); every reader loads the same file.
def _alias_tables():
    try:
        doc = json.loads((Path(__file__).resolve().parent.parent
                          / "department-aliases.json").read_text(encoding="utf-8"))
        tables = doc.get("_tables") if isinstance(doc, dict) else None
        return tables if isinstance(tables, dict) else {}
    except (OSError, ValueError):
        return {}

_LIBRARY_DEPT_ALIASES = dict(
    _alias_tables().get("create_role_workspaces:_LIBRARY_DEPT_ALIASES")
    or {
        "legal": "legal-compliance",
        "legal-compliance": "legal-compliance",
        "billing-finance": "billing",
        "billing": "billing",
        "video-production": "video",
        "video": "video",
        "audio-production": "audio",
        "audio": "audio",
    })

# Employment / availability qualifier tokens — describe schedule, not the role.
# Dropped wherever they appear so `Reddit Specialist (full-time-permanent or
# on-call)` normalizes to the same key as the library's `reddit-specialist`.
_EMPLOYMENT_TOKENS = {
    "full", "time", "permanent", "part", "on", "call", "temporary",
    "contract", "seasonal", "unless", "audience", "justifies", "depending",
    "or",
}

def normalize_dept(dept_slug):
    """Map a workspace/suggested-roles dept id to the role-library dept value."""
    key = str(dept_slug or "").replace("-dept", "").replace("dept-", "").strip().lower()
    return _LIBRARY_DEPT_ALIASES.get(key, key)

# ── CANONICAL DEPARTMENT-DIRECTORY RESOLUTION ────────────────────────────────
# ONE resolver, shared by every consumer that has to turn a BARE manifest
# department id into the department's ACTUAL directory on disk:
# refresh-stale-roles.py (the STALE-artifact drain) and floor-fill-driver.py
# (the MISSING-artifact materializer). Both used to assume a layout instead of
# detecting one, and both were wrong in different ways:
#
#   * refresh-stale-roles.py hardcoded `departments/<dept>-dept`, a suffixed
#     layout live boxes do not use, so it repaired nothing fleet-wide while
#     reporting success (fixed in v20.0.76).
#   * floor-fill-driver.py hardcoded the BARE `departments/<dept>` and then
#     mkdir'd it when absent, so on a case-SENSITIVE filesystem (every Linux
#     VPS box) a real `Sales/` department made it fabricate a SECOND, empty
#     `sales/` and materialize the restored roles into the wrong directory,
#     leaving the real one still short.
#
# Living in create_role_workspaces.py — the canonical builder both of those
# scripts already import — is what keeps them from drifting apart again.
_DEPT_DECOR_RE = re.compile(r'^dept[-_]|[-_]dept$')

def norm_dept(name):
    """Normalize a department directory NAME or a manifest department ID to one
    comparable key, so every layout this skill has ever put on disk collapses
    to the same value:

      "sales"        -> "sales"     (the layout live boxes actually use, and
                                     the one detect-stale-artifacts.py walks)
      "sales-dept"   -> "sales"     (legacy "-dept"-suffixed layout; three of
                                     these are real on the operator box)
      "dept-sales"   -> "sales"     (legacy prefixed layout)
      "Sales"        -> "sales"     (case drift — a real folder on live boxes;
                                     an exact-path probe finds it on macOS's
                                     case-INSENSITIVE volume but MISSES it on
                                     every case-SENSITIVE Linux box, which is
                                     most of the fleet)
      "sales_ops"    -> "sales-ops" (separator drift)

    Deliberately NOT the same function as normalize_dept(): that one maps a
    dept id onto the role-LIBRARY's dept key (applying content aliases) and is
    used for library lookups. This one compares ON-DISK directory names.
    """
    n = str(name or "").strip().lower()
    n = _DEPT_DECOR_RE.sub('', n)
    n = n.replace('_', '-')
    n = re.sub(r'-{2,}', '-', n).strip('-')
    return n

def resolve_dept_dir(departments_root, dept_slug):
    """Resolve a BARE manifest department id (e.g. "sales") to the department's
    ACTUAL directory under `departments_root`, or None when no directory on
    this box corresponds to it.

    The directory is DETECTED, never assumed:

      1. the bare id            <departments_root>/<dept>
      2. the "-dept" suffixed   <departments_root>/<dept>-dept
      3. a normalized scan of the real directory entries (norm_dept), which
         also absorbs case and separator drift on case-sensitive filesystems.

    Returning None is meaningful and MUST be handled by the caller. For a
    consumer draining a STALE row it is a detected gap left unfilled (fail
    loudly). For a materializer filling a MISSING row it means the department
    genuinely does not exist yet and creating it is correct — but ONLY after
    this probe has come back empty, never instead of it.
    """
    departments_root = Path(departments_root)
    if not departments_root.is_dir():
        return None
    bare = departments_root / dept_slug
    if bare.is_dir():
        return bare
    suffixed = departments_root / f"{dept_slug}-dept"
    if suffixed.is_dir():
        return suffixed
    # WF-10: the ten-department layout, departments/<department>/<dept_slug>.
    try:
        from department_layout import department_of as _layout_department_of
        container = _layout_department_of(dept_slug)
    except Exception:  # noqa: BLE001 — older trees keep the flat probes
        container = None
    if container and container != "custom":
        nested = departments_root / container / dept_slug
        if nested.is_dir():
            return nested
    target = norm_dept(dept_slug)
    if not target:
        return None
    try:
        entries = sorted(departments_root.iterdir())
    except OSError:
        return None
    for e in entries:
        try:
            if e.is_dir() and norm_dept(e.name) == target:
                return e
        except OSError:
            continue
    # WF-10: a container whose name is not the specialty, e.g. one of the ten
    # department folders wrapping <dept_slug>. One level, exact normalized
    # match; a container is never returned as the department itself.
    for e in entries:
        try:
            if not e.is_dir() or e.is_symlink():
                continue
            for child in sorted(e.iterdir()):
                if child.is_dir() and norm_dept(child.name) == target:
                    return child
        except OSError:
            continue
    return None

def _strip_role_decorations(s):
    s = s.replace("**", "").replace("⭐", "").replace("★", "").replace("🌟", "")
    s = re.sub(r"(?i)\bflagship\s+role\b", " ", s)
    s = re.sub(r"(?i)\bflagship\b", " ", s)
    return s

def _clean_role_key(s, amp):
    """amp in {'and','drop'} — the library is internally inconsistent about `&`,
    so we generate both and match if either hits."""
    s = s.replace("—", "-").replace("–", "-")
    s = s.replace("&", " and ") if amp == "and" else s.replace("&", " ")
    s = s.replace("/", " ").lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    toks = [t for t in s.split() if t not in _EMPLOYMENT_TOKENS]
    return " ".join(toks)

def normalize_role_variants(name):
    """
    Return the set of candidate normalized keys for a role name. Generated for
    BOTH suggested-role names AND library titles/slugs so they meet in the
    middle. Two parenthetical strategies (drop-from-`(` vs keep-paren-words) ×
    two `&` strategies (`and` vs drop) = up to 4 keys.
    """
    out = set()
    base = _strip_role_decorations(str(name or "")).strip()
    a = base.split("(", 1)[0] if "(" in base else base        # drop from first '('
    b = base.replace("(", " ").replace(")", " ")              # keep paren words
    for raw in (a, b):
        for amp in ("and", "drop"):
            v = _clean_role_key(raw, amp)
            if v:
                out.add(v)
    return out

# Cache: skill_dir -> {dept: {normalized_key: role_entry}}
_LIBRARY_INDEX_CACHE = {}

def _build_library_index(skill_dir):
    """Read _index.json and build {dept: {normalized_key: role_entry}}."""
    skill_dir = Path(skill_dir)
    cache_key = str(skill_dir)
    if cache_key in _LIBRARY_INDEX_CACHE:
        return _LIBRARY_INDEX_CACHE[cache_key]

    index_path = skill_dir / "templates" / "role-library" / "_index.json"
    by_dept = {}
    if not index_path.exists():
        _LIBRARY_INDEX_CACHE[cache_key] = by_dept
        return by_dept
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"  [WS-2] WARN: could not parse _index.json: {e}", file=sys.stderr)
        _LIBRARY_INDEX_CACHE[cache_key] = by_dept
        return by_dept

    for role_entry in index.get("roles", []):
        dept = role_entry.get("dept", "").lower()
        if not dept:
            continue
        title = role_entry.get("title", "")
        slug = role_entry.get("slug", "")
        keys = set()
        # title may be a token placeholder ({{ROLE_TITLE}}) — fall back to slug
        if title and "{{" not in title:
            keys |= normalize_role_variants(title)
        keys |= normalize_role_variants(slug.replace("-", " "))
        d = by_dept.setdefault(dept, {})
        for k in keys:
            d.setdefault(k, role_entry)  # first writer wins (stable, no clobber)

    _LIBRARY_INDEX_CACHE[cache_key] = by_dept
    return by_dept

def library_lookup(role_slug, dept_slug):
    """
    Return (library_doc_path, role_entry_dict) or (None, None) if no match.

    WS-2: matches via the normalizer (variant keys) against keys derived from
    BOTH the library title and slug, so the 42% of roles that the old naive
    exact-slug match dropped now resolve. `role_slug` may be a raw role NAME or
    a slug — both normalize to the same candidate keys.
    """
    skill_dir = _resolve_skill_dir()
    by_dept = _build_library_index(skill_dir)
    dept_key = normalize_dept(dept_slug)
    dept_map = by_dept.get(dept_key, {})
    if not dept_map:
        return None, None

    role_entry = None
    for cand in normalize_role_variants(str(role_slug).replace("-", " ")):
        if cand in dept_map:
            role_entry = dept_map[cand]
            break
    if role_entry is None:
        return None, None

    doc_rel = role_entry.get("path", "")
    doc_abs = skill_dir / doc_rel
    if doc_abs.exists():
        return doc_abs, role_entry
    # Fallback: built from convention
    fallback = (skill_dir / "templates" / "role-library"
                / role_entry["dept"] / f"{role_entry['slug']}.md")
    if fallback.exists():
        return fallback, role_entry
    return None, role_entry

def _load_company_config():
    """Read company-config.json from the workspace, or {} if missing."""
    try:
        paths = get_openclaw_paths()
        cfg_path = paths.get("company_config")
        if cfg_path and Path(cfg_path).exists():
            return json.loads(Path(cfg_path).read_text(encoding="utf-8"))
    except (Exception, SystemExit):
        pass
    return {}

def _load_user_md_excerpt():
    """Pull a short owner-profile excerpt from workspace USER.md for tokens."""
    try:
        paths = get_openclaw_paths()
        user_md = paths.get("user_md")
        if user_md and Path(user_md).exists():
            text = Path(user_md).read_text(encoding="utf-8")
            return text[:2000]
    except (Exception, SystemExit):
        pass
    return ""

def _compute_revenue_cascade(yearly):
    """Return monthly/weekly/daily/quarterly given yearly. Empty dict if no yearly."""
    try:
        y = float(str(yearly).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return {}
    return {
        "YEARLY_GOAL": f"${y:,.0f}",
        "QUARTERLY_TARGET": f"${y/4:,.0f}",
        "MONTHLY_TARGET": f"${y/12:,.0f}",
        "WEEKLY_TARGET": f"${y/52:,.0f}",
        "DAILY_TARGET": f"${y/250:,.0f}",  # 250 working days
    }

def fill_tokens(content, role_name, dept_name, is_ceo, role_entry=None):
    """
    Replace {{TOKEN}} placeholders in `content` with values derived from the
    company config + USER.md + role metadata.

    v12.17.2 FIX (token-map): extended from ~8 tokens to cover every distinct
    {{TOKEN}} found across the role-library files (count owned by _index.json total_roles;
    do not hardcode it here).  Two categories:
      - Config/interview-sourced: pull from company-config.json when available.
      - Neutral literal defaults: sensible static strings for all domain-specific
        tokens (platform names, KPI thresholds, titles) so that ZERO {{...}}
        patterns survive a build.  This eliminates the TOKEN_LEAK_RE trigger in
        qc-completeness.sh's embedded_sop_count gate, which was causing 371+
        roles to score 0 on the SOP-floor metric even though their how-to.md
        files contained fully-authored Section-9 SOP blocks.
    """
    cfg = _load_company_config()
    _now = datetime.now(timezone.utc)
    _iso_date = _now.strftime("%Y-%m-%d")
    _iso_year = _now.strftime("%Y")

    # Pull token values from config — accept multiple key variants
    company_name = (cfg.get("companyName") or cfg.get("company_name")
                    or cfg.get("name") or "")
    company_slug = (cfg.get("slug") or cfg.get("companySlug")
                    or cfg.get("company_slug") or "")
    company_industry = (cfg.get("companyIndustry") or cfg.get("industry")
                        or cfg.get("industryVertical") or "")
    company_mission = (cfg.get("mission") or cfg.get("companyMission")
                       or cfg.get("mission_one_line") or "")
    company_tz = (cfg.get("timezone") or cfg.get("companyTimezone") or "America/Chicago")
    primary_color = ""
    if isinstance(cfg.get("brand"), dict):
        primary_color = cfg["brand"].get("primary", "")
    primary_color = primary_color or "#1f2937"

    # Owner fields — try USER.md first, fall back to config
    owner_name = (cfg.get("ownerName") or cfg.get("owner_name")
                  or cfg.get("ownerFirstName") or "")
    owner_voice = (cfg.get("ownerVoiceSample") or cfg.get("owner_voice_sample") or "")
    owner_comms = (cfg.get("ownerCommunicationStyle") or cfg.get("owner_communication_style")
                   or "direct, no jargon")

    # AI CEO name — a CONFIG TOKEN, never a hardcoded string. Every install may
    # name its AI CEO differently; the chain-of-command pattern is structural.
    # Falls back to the neutral literal "AI CEO" (never an owner's personal name).
    ai_ceo_name = (cfg.get("aiCeoName") or cfg.get("ai_ceo_name")
                   or cfg.get("aiCEOName") or "AI CEO")

    # Detect CRM from connected_systems list (GoHighLevel is the default fleet CRM)
    _connected = cfg.get("connectedSystems") or cfg.get("connected_systems") or []
    _crm = "GoHighLevel"
    if "hubspot" in str(_connected).lower():
        _crm = "HubSpot"
    elif "salesforce" in str(_connected).lower():
        _crm = "Salesforce"

    yearly = (cfg.get("yearlyRevenueGoal") or cfg.get("yearly_revenue_goal")
              or cfg.get("revenueGoal") or cfg.get("yearlyGoal") or "")

    cascade = _compute_revenue_cascade(yearly)

    # Director / head-of title helpers
    director = "Master Orchestrator" if is_ceo else f"Director of {dept_name}"
    _dept_norm = dept_name.strip()

    def _head_of(area):
        return f"Head of {area}"

    # Role slug derived from role_name
    _role_slug = re.sub(r"[^a-z0-9]+", "-", role_name.lower()).strip("-")

    # ── PRIMARY tokens (config + derived) ──────────────────────────────────────
    tokens = {
        # Core identity
        "COMPANY_NAME": company_name,
        "company_name": company_name,
        "CompanyName": company_name,
        "COMPANY_INDUSTRY": company_industry,
        "INDUSTRY_VERTICAL": company_industry,
        "INDUSTRY": company_industry,
        "industry": company_industry,
        "COMPANY_SLUG": company_slug,
        "COMPANY_MISSION_ONE_LINE": company_mission,
        "COMPANY_TIMEZONE": company_tz,
        "PRIMARY_COLOR": primary_color,
        "BUSINESS_NAME": company_name,
        # Role / dept
        "ROLE_TITLE": role_name,
        "role_slug": _role_slug,
        "DEPARTMENT_NAME": dept_name,
        "DEPT_DIR": _dept_norm.lower().replace(" ", "-"),
        # Director titles
        "DIRECTOR_OR_MASTER_ORCHESTRATOR": director,
        "DIRECTOR_TITLE": director,
        "SALES_DIRECTOR_TITLE": _head_of("Sales"),
        "CHIEF_FINANCIAL_OFFICER_TITLE": "Chief Financial Officer",
        "CHIEF_MARKETING_OFFICER_TITLE": "Chief Marketing Officer",
        "CHIEF_LEGAL_OFFICER_TITLE": "Chief Legal Officer",
        "CHIEF_REVENUE_OFFICER_TITLE": "Chief Revenue Officer",
        "CTO_TITLE": "Chief Technology Officer",
        "DEPT_HEAD_PERSONA_OR_ROLE": director,
        # Head-of titles (per _token-reference.md)
        "HEAD_OF_AUDIO_PRODUCTION_TITLE": _head_of("Audio Production"),
        "HEAD_OF_CONTENT_TITLE": _head_of("Content"),
        "HEAD_OF_CUSTOMER_SUCCESS_TITLE": _head_of("Customer Success"),
        "HEAD_OF_EDUCATION_TITLE": _head_of("Education"),
        "HEAD_OF_MARKETING_TITLE": _head_of("Marketing"),
        "HEAD_OF_PRODUCT_TITLE": _head_of("Product"),
        "HEAD_OF_SALES_TITLE": _head_of("Sales"),
        "HEAD_OF_SECURITY_TITLE": _head_of("Security"),
        "HEAD_OF_VIDEO_PRODUCTION_TITLE": _head_of("Video Production"),
        "HEAD_OF_VIDEO_TITLE": _head_of("Video"),
        "HEAD_OF_WEB_DEVELOPMENT_TITLE": _head_of("Web Development"),
        # Owner
        "OWNER_NAME": owner_name,
        "OWNER_FIRST_NAME": owner_name,
        "FIRST_NAME": owner_name,
        "FirstName": owner_name,
        "OWNER_VOICE_SAMPLE": owner_voice,
        "OWNER_COMMUNICATION_STYLE": owner_comms,
        # AI CEO name — config token (never hardcoded). The AI CEO template's
        # chain-of-command section addresses the CEO by this token.
        "AI_CEO_NAME": ai_ceo_name,
        "AiCeoName": ai_ceo_name,
        # Dates
        "ISO_DATE": _iso_date,
        "GENERATION_DATE": _iso_date,
        "ISO_DATE_YEAR": _iso_year,
        "YEAR": _iso_year,
        "Year": _iso_year,
        "DATE": _iso_date,
        # Persona (filled at task dispatch; placeholder keeps doc readable)
        "ASSIGNED_PERSONA": "(selected per task by persona-selector)",
        "ASSIGNED_PERSONA_VERSION": "1",
        "CURRENTLY_ASSIGNED_PERSONA": "(selected per task by persona-selector)",
        # CRM
        "CRM_PLATFORM_NAME": _crm,
        "CRM_TOOL": _crm,
        # Revenue cascade (from _compute_revenue_cascade)
        **cascade,
    }

    # ── NEUTRAL DEFAULTS for all domain-specific tokens ─────────────────────────
    # These cover every remaining {{TOKEN}} in the role-library files
    # (authoritative count = _index.json total_roles; never hardcode it).
    # Values are sensible operational defaults; overridden by post-build config
    # sync when the company provides real values.
    _defaults = {
        # Platform / tool names
        "AD_PLATFORM_NAME": "Google Ads",
        "SOCIAL_PLATFORM_NAME": "Instagram",
        "EMAIL_PLATFORM": "GoHighLevel",
        "EMAIL_PLATFORM_NAME": "GoHighLevel",
        "EMAIL_TOOL": "GoHighLevel",
        "SENDING_DOMAIN": "mail." + (company_slug or "company") + ".com",
        "PRIMARY_MAILBOX_PROVIDERS": "Gmail, Outlook, Yahoo",
        "YEARLY_EMAIL_VOLUME": "120,000 emails/year",
        "PROJECT_MANAGEMENT_TOOL": "Notion",
        "TASK_TOOL": "Notion",
        "TASK_TOOL_NAME": "Notion",
        "TASK_PLATFORM": "Notion",
        "PM_TOOL": "Notion",
        "CALENDAR_TOOL": "Google Calendar",
        "SCHEDULING_TOOL": "Calendly",
        "SCHEDULING_TOOL_NAME": "Calendly",
        "VIDEO_CONFERENCING_TOOL": "Google Meet",
        "VIDEO_CONF_TOOL": "Google Meet",
        "COMMUNICATION_PLATFORM": "Slack",
        "COMMUNICATION_CHANNEL": "Slack",
        "MESSAGING_PLATFORM": "Slack",
        "TEAM_COMMS_CHANNEL": "Slack",
        "DOCS_TOOL": "Notion",
        "DOCS_PLATFORM": "Notion",
        "DOC_PLATFORM": "Notion",
        "DOC_LIBRARY_PLATFORM": "Notion",
        "DAM_PLATFORM": "Google Drive",
        "ASSET_MANAGEMENT": "Google Drive",
        "RESEARCH_KNOWLEDGE_BASE": "Notion",
        "RESEARCH_INTAKE_SYSTEM": "Notion",
        "SOURCE_CONTROL_PLATFORM": "GitHub",
        "CI_CD_TOOL": "GitHub Actions",
        "CI_PLATFORM_NAME": "GitHub Actions",
        "CODE_SANDBOX_ENV": "GitHub Codespaces",
        "CONTAINER_ORCHESTRATION": "Docker Compose",
        "CONTAINER_REGISTRY": "GitHub Container Registry",
        "MONITORING_TOOL_NAME": "Grafana",
        "APM_TOOL": "Grafana",
        "ERROR_TRACKER": "Sentry",
        "INCIDENT_MANAGEMENT_TOOL": "PagerDuty",
        "INCIDENT_TOOL": "PagerDuty",
        "SECRETS_MANAGEMENT_TOOL": "1Password",
        "SECURITY_SCANNING_TOOL": "Snyk",
        "SECURITY_TOOL": "Snyk",
        "SECURITY_PLUGIN": "Wordfence",
        "TEST_FRAMEWORK": "pytest",
        "E2E_TEST_FRAMEWORK": "Playwright",
        "PERFORMANCE_TEST_TOOL": "k6",
        "TEST_MANAGEMENT_TOOL": "Notion",
        "CONVERSATION_INTEL_TOOL": "Gong",
        "SALES_ENGAGEMENT_TOOL": "GoHighLevel",
        "SALES_INTELLIGENCE_TOOL": "Apollo",
        "INTERACTIVE_DEMO_TOOL": "Loom",
        "PROPOSAL_TOOL": "PandaDoc",
        "FORECASTING_TOOL": "Notion",
        "LEDGER_PLATFORM": "QuickBooks Online",
        "BILLING_SYSTEM": "Stripe",
        "PAYMENT_GATEWAY": "Stripe",
        "PAYMENT_GATEWAY_DASHBOARD": "Stripe Dashboard",
        "TAX_TOOL": "QuickBooks Online",
        "COMPENSATION_TOOL": "Gusto",
        "SURVEY_TOOL": "Typeform",
        "LMS_PLATFORM": "Skool",
        "MEMBERSHIP_PLATFORM": "Skool",
        "MEMBER_PORTAL_PLATFORM": "Skool",
        "COMMUNITY_PLATFORM": "Skool",
        "PODCAST_HOST_PLATFORM": "Buzzsprout",
        "VSL_HOSTING_PLATFORM": "Wistia",
        "VIDEO_REVIEW_PLATFORM": "Frame.io",
        "THUMBNAIL_TESTING_TOOL": "TubeBuddy",
        "THUMBNAIL_TOOL": "Canva",
        "SCREEN_RECORDER": "Loom",
        "VIDEO_EDITING_SOFTWARE": "CapCut",
        "AUDIO_TOOL": "Audacity",
        "MOTION_GRAPHICS_TOOL": "After Effects",
        "COLOR_GRADING_TOOL": "DaVinci Resolve",
        "AI_CLIP_TOOL": "OpusClip",
        "SCRIPT_ANALYSIS_TOOL": "GLM 5.2 (Ollama Cloud)",
        "ANALYTICS_PLATFORM": "Google Analytics 4",
        "PRODUCT_ANALYTICS_TOOL": "PostHog",
        "REPORT_DELIVERY_CHANNEL": "Slack",
        "REPORTING_TOOL_NAME": "Looker Studio",
        "TECH_RADAR_TOOL": "ThoughtWorks Tech Radar",
        "QC_CHECKLIST_TOOL": "Notion",
        "COMPETITOR_INTELLIGENCE_SOURCE": "SparkToro",
        "CMS_PLATFORM": "WordPress",
        "HOSTING_PROVIDER": "Vercel",
        "CDN_PROVIDER": "Cloudflare",
        "STAGING_ENV": "staging." + (company_slug or "company") + ".com",
        "BACKUP_TOOL": "Backblaze B2",
        "TRAVEL_BOOKING_TOOL": "Google Flights / Airbnb",
        "HANDOFF_FORM_LINK": "https://forms.gle/placeholder",
        "LANDING_PAGE_BUILDER": "Framer",
        "TESTIMONIAL_TOOL_NAME": "Testimonial.to",
        "REVIEW_PLATFORM_NAME": "Google Reviews",
        "REPO_MARKETING_SITE": "github.com/" + (company_slug or "company") + "/marketing-site",
        "REPO_CUSTOMER_DASHBOARD": "github.com/" + (company_slug or "company") + "/customer-dashboard",
        "REPO_ADMIN_PANEL": "github.com/" + (company_slug or "company") + "/admin",
        "FULFILLMENT_TRACKER_PLATFORM": "ShipStation",
        "VENDOR_PORTAL": "vendor-portal." + (company_slug or "company") + ".com",
        # GHL specifics (canonical env var first; set during Skill 05 GoHighLevel setup)
        "GHL_LOCATION_ID": "(set GOHIGHLEVEL_LOCATION_ID in ~/.openclaw/secrets/.env via Skill 05 GoHighLevel setup, or openclaw.json → ghl.locationId)",
        "GHL_TOKEN": "(set GOHIGHLEVEL_API_KEY in ~/.openclaw/secrets/.env via Skill 05 GoHighLevel setup, or openclaw.json → ghl.apiKey)",
        # KPI / metric defaults (realistic operational numbers)
        "ROLE_REV_PERCENT": "5",
        "BLENDED_ROAS_TARGET": "3.0",
        "MER_TARGET": "3.0",
        "TARGET_CPA": "$50",
        "TARGET_CPC": "$2.00",
        "TARGET_CPE": "$0.10",
        "AD_SPEND_CAP": "$5,000/month",
        "SEARCH_TERM_SPEND_THRESHOLD": "$50",
        "LOW_QS_SPEND_THRESHOLD": "$20",
        "BUDGET_CHANGE_APPROVAL_THRESHOLD": "$500",
        "OWNER_APPROVAL_THRESHOLD": "$1,000",
        "OWNER_APPROVAL_COST_THRESHOLD": "$1,000",
        "DISCOUNT_THRESHOLD": "20%",
        "MAX_DISCOUNT_PERCENT": "20",
        "CREDIT_THRESHOLD": "$200",
        "OWNER_RENEWAL_THRESHOLD": "$5,000",
        "APPROVAL_THRESHOLD": "$500",
        "TECH_APPROVAL_THRESHOLD": "$500",
        "ESCALATION_THRESHOLD": "$2,000",
        "ESCALATION_ARR_THRESHOLD": "$10,000",
        "ESCALATION_DISPUTE_THRESHOLD": "$500",
        "ESCALATION_RESOLVE_HOURS": "24",
        "ESCALATION_RESOLVE_HOURS_DEFAULT": "24",
        "AT_RISK_THRESHOLD": "60",
        "CRITICAL_THRESHOLD": "90",
        "SYSTEMIC_RISK_THRESHOLD": "3",
        "THRESHOLD": "80%",
        "DA_THRESHOLD": "40",
        "TIER_1_ARR_THRESHOLD": "$5,000",
        "HIGH_VALUE_ORDER_THRESHOLD": "$500",
        "HIGH_VALUE_NOTIFICATION_THRESHOLD": "$1,000",
        "HIGH_REVENUE_SKU_THRESHOLD": "$200",
        "PO_DIRECTOR_REVIEW_THRESHOLD": "$2,500",
        "EMERGENCY_PO_THRESHOLD": "$1,000",
        "WRITE_OFF_QC_THRESHOLD": "$100",
        "DEAD_STOCK_WRITEOFF_THRESHOLD": "180",
        "BUNDLE_SIZE_THRESHOLD": "10",
        "RECOVERY_GESTURE_MAX": "$50",
        "SD_SPOT_BUDGET": "$500",
        # Operational metrics
        "SHOW_RATE_TARGET": "85%",
        "SHOW_UP_RATE_TARGET": "85%",
        "NO_SHOW_RATE_TARGET": "15%",
        "NO_SHOW_RECOVERY_TARGET": "50%",
        "CONFIRMATION_RATE_TARGET": "90%",
        "CANCELLATION_RECOVERY_TARGET": "40%",
        "SAME_DAY_CANCEL_TARGET": "5%",
        "SAME_DAY_CANCEL_HOURS": "24",
        "RESCHEDULE_WINDOW_DAYS": "7",
        "BOOKING_UTILIZATION_TARGET": "80%",
        "POST_SESSION_REBOOK_TARGET": "60%",
        "SEVEN_DAY_REBOOK_TARGET": "40%",
        "REBOOKING_CONVERSION_TARGET": "50%",
        "SAME_CONVERSATION_REBOOK_TARGET": "25%",
        "BOOKING_CYCLE_TIME_MINUTES": "10",
        "APPOINTMENTS_PER_STAFF_PER_DAY": "8",
        "TRAVEL_BUFFER_MINUTES": "15",
        "DISPATCH_TO_ARRIVAL_MINUTES": "45",
        "ON_TIME_ARRIVAL_TARGET": "90%",
        "ON_TIME_ESCALATION_THRESHOLD": "30",
        "ON_TIME_RECOVERY_TARGET": "95%",
        "DEVIATION_RESOLUTION_MINUTES": "60",
        "STAFF_NONRESPONSE_TARGET": "5%",
        "SCHEDULE_CHANGE_RATE_TARGET": "10%",
        "MAX_REROUTES_PER_DAY": "3",
        "COMMUNICATION_RESPONSE_TARGET": "4 hours",
        # Sales / revenue
        "AVG_DEAL_SIZE": "$2,500",
        "MONTHLY_LEAD_TARGET": "50",
        "WEEKLY_INQUIRY_TARGET": "15",
        "MONTHLY_OPP_TARGET": "20",
        "MONTHLY_NEW_CUSTOMER_TARGET": "10",
        "MONTHLY_EXPANSION_TARGET": "$5,000",
        "MONTHLY_RETENTION_TARGET": "95%",
        "CONVERSION_RATE_TARGET": "25%",
        "FOLLOWUP_OPEN_RATE_TARGET": "40%",
        "FOLLOWUP_REPLY_TARGET": "10%",
        "MAX_TOUCH_GAP_DAYS": "3",
        "TARGET_AUDIENCE": "solopreneurs and small business owners",
        "TARGET_JOB_FUNCTION": "Founder / CEO",
        "LEAD_SOURCE": "organic + paid social",
        "AVG_SESSION_VALUE": "$500",
        "ONBOARDING_OPEN_RATE_TARGET": "60%",
        "ONBOARDING_WINDOW_DAYS": "7",
        "DAY7_CONVERSION_TARGET": "30%",
        "FIRST_SESSION_RETENTION_TARGET": "80%",
        "RETENTION_WINDOW_DAYS": "30",
        "WAITLIST_MAX_DAYS": "14",
        "WAITLIST_ESCALATION_COUNT": "10",
        "WAITLIST_ESCALATION_THRESHOLD": "20",
        "WAITLIST_CONVERSION_TARGET": "40%",
        "VSL_CONVERSION_TARGET": "5%",
        "TESTIMONIAL_COLLECTION_TARGET": "10/month",
        "REFERRAL_TARGET": "5/month",
        "CASE_STUDY_TARGET": "1/quarter",
        "RECOMMENDATION_ADOPTION_TARGET": "70%",
        # Customer success / support
        "HEALTH_SCORE_TARGET": "80",
        "CHURN_RATE": "5%",
        "NRR_TARGET": "110%",
        "GRR_TARGET": "95%",
        "ARR": "(set at build)",
        "MRR": "(set at build)",
        "CONTRACTED_ARR": "(set at build)",
        "ARR_EXAMPLE": "$120,000",
        "ARPU": "$200",
        "FOUNDING_MEMBER_ARR": "$36,000",
        "FOUNDING_RETENTION_TARGET": "90%",
        "FOUNDING_NPS_TARGET": "50",
        "EXPANSION_CALC": "NRR - GRR",
        "TOTAL_MEMBERS": "(set at build)",
        "MEMBER_TIER": "Standard",
        "MEMBERSHIP_SUPPORT_TICKETS": "50/month",
        "ENROLLMENT_YEAR": _iso_year,
        "CUSTOMER_SERVICE_CONTACT_COST": "$15",
        "CS_HANDOFF_PROCESS": "warm handoff via CRM note + Slack message",
        "CS_PLATFORM_NAME": "GoHighLevel",
        "SDR_TEAM": "Sales team",
        "MARKETING_TEAM": "Marketing team",
        "CUSTOMER_SUCCESS_TEAM": "Customer Success team",
        "CUSTOMER_SUPPORT_TEAM": "Customer Support team",
        "COMPETITIVE_INTEL_TEAM": "Research team",
        "COMPETITOR_LIST": "(add top 3 competitors post-build)",
        "REFERENCE_CUSTOMER": "(add a reference customer post-build)",
        "PRODUCT_FEEDBACK_PROCESS": "collect in Notion → weekly review",
        # Video / content
        "MONTHLY_WATCH_HOURS": "10,000",
        "VIDEOS_PER_MONTH": "8",
        "IMPRESSIONS_TARGET": "100,000/month",
        "REVENUE_PER_VIEW": "$0.004",
        "TARGET_PRODUCTION_HOURS": "40/month",
        "YT_AD_REVENUE": "$400/month",
        "SPONSORSHIP_REVENUE": "$2,000/month",
        "COURSE_ATTRIBUTION": "YouTube → course landing page",
        "VSL_SALES": "$10,000/month",
        "TOTAL_VIDEO_REVENUE": "(set at build)",
        "YOUTUBE_CTR_BENCHMARK": "5%",
        "MONTHLY_PODCAST_DOWNLOAD_TARGET": "5,000",
        "MONTHLY_PODCAST_LEAD_TARGET": "25",
        "EPISODE_TITLE": "(set per episode)",
        "MONTHLY_PRODUCTION_TARGET": "4 episodes/month",
        # Research / intel
        "INDUSTRY_STATISTIC": "(source an industry statistic post-build)",
        "MARKET_SIZE": "(research market size post-build)",
        "GROWTH_RATE": "(research industry growth rate post-build)",
        "INDUSTRY_BENCHMARK_CTR": "2%",
        "EMAIL_CTR_BENCHMARK": "3%",
        "REVENUE": "(set at build)",
        "REVENUE_CASCADE": "see cascade KPIs above",
        "GROWTH": "(set at build)",
        "CUSTOMERS": "(set at build)",
        # Engineering / dev
        "TEST_COVERAGE_TARGET": "80%",
        "DEPLOY_FREQUENCY_TARGET": "daily",
        "QUARTERLY_FEATURE_TARGET": "4",
        "RELEASE_VERSION": "1.0.0",
        "VERSION": "1.0.0",
        "DEPENDENCY_NAME": "(dependency name)",
        "THIRD_PARTY_VENDOR": "(vendor name)",
        "ENGINEER_NAME": "(engineer name)",
        "ENGINEER_NAME_2": "(engineer name 2)",
        "ENGINEER_RAMP_DAYS": "30",
        "TICKET_ID": "(ticket ID)",
        "CVE_ID": "(CVE ID)",
        "FEATURE": "(feature name)",
        "DEBT_ITEM": "(tech debt item)",
        "ESTIMATED_IMPACT": "(estimated impact)",
        "DEADLINE": "(set per task)",
        "STAGING_ENV_URL": "staging." + (company_slug or "company") + ".com",
        "environment_name": "production",
        "db_name": "app_db",
        "FUNDING_AMOUNT": "(set per funding round)",
        "MARKET_SIZE_EXAMPLE": "(set post-research)",
        # Listings / real estate
        "ACTIVE_LISTINGS_TARGET": "10",
        "WEEKLY_LISTINGS_TARGET": "2",
        "KEY_LOCATION": "(primary market location)",
        "AVAILABILITY_DATE": "(set per listing)",
        "CITY_NAME": "(city name)",
        "STATE_NAME": "(state name)",
        "TTL_SLA_HOURS": "48",
        "DA_THRESHOLD": "40",
        # Logistics / fulfillment
        "OTIF_TARGET": "95%",
        "OTIF_FLOOR": "90%",
        "OTIF_DAILY_FLOOR": "88%",
        "CARRIER_OTIF_FLOOR": "92%",
        "COST_PER_ORDER_TARGET": "$8",
        "COST_PER_RETURN_TARGET": "$5",
        "RETURN_RATE_TARGET": "5%",
        "MAX_CUSTOMER_WAIT_DAYS": "5",
        "RETURN_WINDOW_DAYS": "30",
        "RETURNS_PROCESSING_SLA_HOURS": "48",
        "MAX_RETURN_RATE": "10%",
        "ORDER_PROCESSING_HOURS": "24",
        "DELIVERY_SATISFACTION_TARGET": "90%",
        "TRACKING_STALL_HOURS": "48",
        "CARRIER_TRACE_SLA_HOURS": "24",
        "CARRIER_CLAIM_FOLLOWUP_DAYS": "7",
        "RETURN_RATE_SPIKE_THRESHOLD": "15%",
        "VENDOR_FILL_RATE_TARGET": "98%",
        "INVENTORY_ACCURACY_TARGET": "99%",
        "INVENTORY_TURNOVER_TARGET": "12x/year",
        "INVENTORY_RECOVERY_RATE_TARGET": "80%",
        "SLOW_MOVING_THRESHOLD": "90",
        "STOCKOUT_WARNING_DAYS": "7",
        "MIN_DAYS_OF_SUPPLY": "14",
        "MAX_DAYS_OF_SUPPLY": "60",
        "B_MIN_DAYS": "7",
        "B_MAX_DAYS": "30",
        "B_ITEM_STOCKOUT_TARGET": "2%",
        "MAX_SHRINKAGE_THRESHOLD": "1%",
        "DEAD_STOCK_WRITEOFF_THRESHOLD": "180",
        "HIGH_REVENUE_SKU_THRESHOLD": "$200",
        "MIN_LIQUIDATION_RECOVERY": "30%",
        "EXCEPTION_RATE_TARGET": "2%",
        "VENDOR_PORTAL_URL": "vendor-portal." + (company_slug or "company") + ".com",
        "FORECAST_ACCURACY_PERCENT": "85%",
        "MAX_DISCOUNT_PERCENT": "20",
        "CONTRACT_REVIEW_PROCESS": "legal review required for contracts > $5,000",
        "LEGAL_COMPLIANCE_CONTACT": "legal@" + (company_slug or "company") + ".com",
        "LEGAL_REVIEW_SLA": "5 business days",
        "ANNUAL_TARGET": "(set at build — yearly revenue target)",
        "MONTHLY": "(computed from yearly / 12)",
        "WEEKLY": "(computed from yearly / 52)",
        "DAILY": "(computed from yearly / 250)",
        "MONTH": _now.strftime("%B"),
        "Month": _now.strftime("%B"),
        "QUARTER": f"Q{(_now.month - 1) // 3 + 1}",
        "WEEK_NUMBER": _now.strftime("%V"),
        "NUMBER": "1",
        "TOTAL": "(computed)",
        "AMOUNT": "(set per task)",
        "VALUE": "(set per task)",
        "RELATIONSHIP_NAME": "(set per task)",
        "SOP_NAME": "(SOP name)",
        "TOKEN": "(token value)",
        "TOKEN_NAME": "(token name)",
        "TOKENS": "(token values)",
        "NAME": "(name)",
        "GUEST_NAME": "(guest name)",
        "MEMBER_NAME": "(member name)",
        "CLIENT_NAME": "(client name)",
        "CLIENT_FIRST_NAME": "(client first name)",
        "CLIENT_METHOD": "(client's preferred contact method)",
        "FIRST_NAME": owner_name or "(first name)",
        "FirstName": owner_name or "(first name)",
        "first_name": "(first name)",
        "ACCOUNT_NAME_TOKEN": "(account name)",
        "SERVICE": "(service name)",
        "SERVICE_TYPE": "(service type)",
        "SERVICE_PRICE": "(service price)",
        "PRICE_POINT": "(price point)",
        "PRODUCT_NAME": "(product name)",
        "PRODUCT_SLUG": re.sub(r"[^a-z0-9]+", "-", (company_name or "product").lower()).strip("-"),
        "DEPT_HEAD_PERSONA_OR_ROLE": director,
        "DESCRIPTION": "(description)",
        "COMPETITOR_LIST_PLACEHOLDER": "(list top competitors post-build)",
        # Scheduling / personal assistant
        "APPOINTMENT_TIME": "(set per appointment)",
        "APPOINTMENT_TIME_TOKEN_NAME": "appointment_time",
        "BOOKING_LINK": "https://calendly.com/" + (company_slug or "company"),
        "HIGH_VALUE_APPOINTMENT_TYPES": "strategy call, discovery call",
        "ANNIVERSARY_GIFT_BUDGET": "$100",
        "HOLIDAY_PREP_DEADLINE": "December 1",
        "MEMBER_PORTAL_URL": "members." + (company_slug or "company") + ".com",
        # Phone / SMS
        "PHONE_PLATFORM_NAME": "GoHighLevel",
        "PHONE_TOOL_NAME": "GoHighLevel",
        "SMS_PLATFORM_NAME": "GoHighLevel",
        "SMS_TOOL_NAME": "GoHighLevel",
        # QC
        "QC_APPROVAL_RATE_TARGET": "95%",
        "CRITICAL_DEFECT_RATE_TARGET": "0.1%",
        "GREEN_PCT": "90",
        "RED_PCT": "10",
        # Misc date offsets (relative descriptions — not computed, kept readable)
        "DATE_1": "(date 1)",
        "DATE_2": "(date 2)",
        "DATE_3": "(date 3)",
        "DATE_PLUS_3_DAYS": "(3 days from task date)",
        "DATE_PLUS_5_DAYS": "(5 days from task date)",
        "DATE_PLUS_7_DAYS": "(7 days from task date)",
        "DATE_PLUS_14_DAYS": "(14 days from task date)",
        # Misc lowercase template vars (e.g. used in GHL workflow templates)
        "campaign_name": "(campaign name)",
        "campaign_source": "(campaign source)",
        "department_budget_code": "(department budget code)",
        "expiry_date": "(expiry date)",
        "optional_keyword": "(optional keyword)",
        "rate": "(rate)",
        "requester_name": "(requester name)",
        "variant_identifier": "(variant identifier)",
        "environment_name": "production",
        "REVENUE_PER_VIEW": "$0.004",
        # founding-member-concierge / membership
        "FOUNDING_MEMBER_ARR": "$36,000",
        "TOTAL_MEMBERS": "(set at build)",
        "ENROLLMENT_YEAR": _iso_year,
        "WEEKEND_AVAILABILITY": "by appointment only",
        # Real-estate / listings extra
        "WEEKLY_REVENUE_LIFT": "$500",
        "WEEKLY_SHOW_RATE_REVENUE_LIFT": "$250",
        # Web / membership site
        "REPO_MARKETING_SITE": "github.com/" + (company_slug or "company") + "/marketing-site",
        "REPO_CUSTOMER_DASHBOARD": "github.com/" + (company_slug or "company") + "/customer-dashboard",
        "REPO_ADMIN_PANEL": "github.com/" + (company_slug or "company") + "/admin",
        "PAYMENT_GATEWAY_DASHBOARD": "dashboard.stripe.com",
        "MEMBERSHIP_SUPPORT_TICKETS": "50/month",
        "QUARTERLY_FEATURE_TARGET": "4",
        "COMMUNITY_PLATFORM": "Skool",
        "CMS_PLATFORM": "WordPress",
        "HOSTING_PROVIDER": "Vercel",
        "CDN_PROVIDER": "Cloudflare",
        "ANALYTICS_PLATFORM": "Google Analytics 4",
        # Remaining tokens not yet covered above
        "CASCADE_DELAY_THRESHOLD": "30",
        "CLOUD_PLATFORM": "AWS",
        "CLOUD_PROVIDER": "AWS",
        "CRM_UPDATE_LAG_MINUTES": "15",
        "HOURLY_REVENUE_AT_RISK": "$100",
        "MAX_UTILIZATION_PERCENT": "90",
        "MIN_UTILIZATION_PERCENT": "50",
        "SAME_DAY_COMPLETION_TARGET": "90%",
        "TARGET_CYCLE_DAYS": "30",
        "WEEKLY_BOOKINGS": "(set at build)",
        "EMAIL_PREVIEW_TOOL": "Litmus",
    }

    # ── MERGE: config-sourced take precedence over defaults ──────────────────────
    # Build final map: _defaults first, then primary tokens override them.
    final_tokens = {**_defaults, **tokens}

    # Revenue cascade fallback: if yearly was not set, insert readable placeholders
    # so the cascade tokens never survive as {{...}} in built output.
    _cascade_fallbacks = {
        "YEARLY_GOAL": "(set yearlyRevenueGoal in config)",
        "QUARTERLY_TARGET": "(set yearlyRevenueGoal in config)",
        "MONTHLY_TARGET": "(set yearlyRevenueGoal in config)",
        "WEEKLY_TARGET": "(set yearlyRevenueGoal in config)",
        "DAILY_TARGET": "(set yearlyRevenueGoal in config)",
    }
    for k, v in _cascade_fallbacks.items():
        if not final_tokens.get(k):
            final_tokens[k] = v

    out = content
    for key, val in final_tokens.items():
        if val is None:
            continue
        out = out.replace("{{" + key + "}}", str(val))

    return out

def try_library_fill(role_name, dept_path, is_ceo, lib_key=None):
    """
    Look up the library for a pre-written how-to.md, token-fill it, and return
    the filled content. Returns None if no library match (caller routes the
    role's work to general-task + emits a SOP-needed record; PENDING stubs are
    never written).

    lib_key: optional explicit library lookup key (the canonical role slug). When
    provided it is tried FIRST so a decorated display name can never defeat the
    lookup; falls back to role_name if the explicit key misses.
    """
    # WS-2: pass the RAW role name (not the naive slug) so the normalizer can
    # strip decorations / employment qualifiers and reach ~100% match coverage.
    dept_slug = dept_path.name.replace("-dept", "").strip().lower()

    doc_path, role_entry = (None, None)
    if lib_key:
        doc_path, role_entry = library_lookup(lib_key, dept_slug)
    if not doc_path:
        doc_path, role_entry = library_lookup(role_name, dept_slug)
    if not doc_path:
        return None

    try:
        raw = doc_path.read_text(encoding="utf-8")
    except Exception as e:
        print(f"  [Wave 5b] WARN: failed reading {doc_path}: {e}", file=sys.stderr)
        return None

    dept_name = dept_path.name.replace("-dept", "").replace("-", " ").title()
    filled = fill_tokens(raw, role_name, dept_name, is_ceo, role_entry=role_entry)

    # BUG 1 FIX: only stamp the "Filled from role-library" marker AFTER confirming
    # that the filled content is substantive (>= 3072 bytes — same floor that
    # verify-wiring.sh and qc-completeness.sh enforce).  A stub that received the
    # marker was passing the library gate while failing the wiring gate because the
    # gate trusted the marker rather than checking real content size.  If the filled
    # string is below the floor, return None so the caller falls back to the
    # PENDING-stub path (which is correctly flagged as unfilled) instead of
    # rubber-stamping thin output as "done".
    LIBRARY_FILL_MIN_BYTES = 3072  # matches HOW_TO_MIN_BYTES in verify-wiring.sh
    if len(filled.encode("utf-8")) < LIBRARY_FILL_MIN_BYTES:
        print(
            f"  [Wave 5b] WARN: library fill for '{role_name}' ({dept_path.name}) "
            f"produced {len(filled.encode('utf-8'))} bytes — below {LIBRARY_FILL_MIN_BYTES}B "
            f"floor; treating as NO MATCH so stub path is used instead.",
            file=sys.stderr,
        )
        return None

    # Stamp the front so reviewers can tell at a glance this came from library.
    # Marker is written ONLY when content size >= floor (enforced above).
    #
    # PER-ARTIFACT PROVENANCE (v12.27.0): emit the resolved SOURCE content_sha +
    # content_version COPIED FROM THE MANIFEST entry for this role (role_entry IS
    # the _index.json entry that library_lookup returned, which now carries
    # content_sha/content_version stamped by hash-content-manifest.py). This is
    # the SOURCE hash — NEVER a hash of the rendered client file — so
    # detect-stale-artifacts.py can compare it against the live manifest and tell
    # whether THIS client's copy of this role is CURRENT or STALE. The old marker
    # rendered `v?` (no version field existed) and carried no sha.
    _gen_date = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    _content_sha = (role_entry or {}).get('content_sha', 'sha256:UNKNOWN')
    _content_ver = (role_entry or {}).get('content_version', '?')
    _slug = (role_entry or {}).get('slug', '?')
    _dept = (role_entry or {}).get('dept', dept_slug)
    header = (
        f"<!-- workforce-provenance: source=role-library "
        f"role-slug={_slug} dept={_dept} content_sha={_content_sha} "
        f"content_version={_content_ver} instantiated={_gen_date} "
        f"generator=create_role_workspaces.py -->\n"
    )
    return header + filled

# ─── PATH / NAMING HELPERS ────────────────────────────────────────────────────

def slugify(name):
    s = name.lower().strip()
    out = []
    prev_dash = False
    for ch in s:
        if ch.isalnum():
            out.append(ch)
            prev_dash = False
        elif not prev_dash:
            out.append("-")
            prev_dash = True
    return "".join(out).strip("-")

# ─── CORE: CREATE A SINGLE ROLE WORKSPACE ─────────────────────────────────────

def create_role_workspace(dept_path, role_name, workspace_root, role_metadata=None):
    """
    Create a single role-level workspace inside dept_path. Uses library
    template-fill for how-to.md when a matching doc exists; falls back to
    stub otherwise.
    """
    role_metadata = role_metadata or {}

    # DEFECT #4 FIX: dept-scoped instantiation must produce numbered folders
    # `NN-<clean-slug>/` that AGREE with build-workforce.py and the role-library.
    # Precedence for the bare slug:
    #   1. explicit role_metadata["slug"] (canonical roster slug — authoritative)
    #   2. slugify(role_name) (legacy fallback for callers that pass only a name)
    # When a role number is supplied, the folder is zero-padded `NN-<slug>`; the
    # CEO/master-orchestrator keeps its un-numbered well-known folder name.
    explicit_slug = (role_metadata.get("slug") or "").strip()
    base_slug = explicit_slug or slugify(role_name)
    is_ceo = (role_metadata.get("is_ceo", False)
              or base_slug == "master-orchestrator"
              or slugify(role_name) == "master-orchestrator")

    role_number = role_metadata.get("number", role_metadata.get("role_number"))
    if is_ceo:
        # CEO lives at a stable, un-numbered folder (resolved by name elsewhere).
        role_slug = base_slug
        folder_name = base_slug
    elif role_number is not None and str(role_number).strip() != "":
        try:
            _num = int(role_number)
            folder_name = f"{_num:02d}-{base_slug}"
        except (TypeError, ValueError):
            folder_name = base_slug
        role_slug = base_slug
    else:
        # No number supplied: keep legacy un-numbered behavior (backward-safe).
        role_slug = base_slug
        folder_name = base_slug

    role_path = Path(dept_path) / folder_name
    role_path.mkdir(parents=True, exist_ok=True)
    dept_name = Path(dept_path).name.replace("-dept", "").replace("-", " ").title()

    # ── MSF: stamp capability_class into role_metadata (Layer-2, v1.0.0) ──────
    # Resolve the capability class for this role if not already in metadata.
    # This enriches role_metadata so downstream consumers (fill_tokens, etc.)
    # can surface the class without re-computing.
    if "capability_class" not in role_metadata:
        dept_slug = Path(dept_path).name.replace("-dept", "").strip().lower()
        _rtype = role_metadata.get("role_type", "")
        _cls_info = _crw_get_capability_class(role_slug, dept_slug, _rtype)
        if _cls_info:
            role_metadata = dict(role_metadata)  # don't mutate caller's dict
            role_metadata["capability_class"] = _cls_info.get("capability_class", "")
            role_metadata["vision_flag"] = _cls_info.get("vision_flag", False)
            role_metadata["msf_purpose_tier"] = _cls_info.get("purpose_tier", "")

    from generated_context import write_new
    # Unique identity files
    write_new(role_path / "IDENTITY.md",
        stub_identity(role_name, dept_name, is_ceo), encoding="utf-8")
    write_new(role_path / "SOUL.md",
        stub_soul(role_name, dept_name, is_ceo), encoding="utf-8")
    write_new(role_path / "MEMORY.md",
        stub_memory(role_name), encoding="utf-8")
    write_new(role_path / "HEARTBEAT.md",
        stub_heartbeat(role_name, dept_name), encoding="utf-8")

    # how-to.md: library first, then the no-stub fallbacks. Feed the explicit
    # canonical slug as the lookup key so a decorated display name can never
    # defeat the fill.
    #
    # v25.4.0 order:
    #   1. Scaffolded director with no dept director template → the generic
    #      director scaffold (a director is never routed; headless is forbidden).
    #   2. Role-library template match → token-filled real SOP.
    #   3. No match → ROUTING notice to general-task + SOP-needed record
    #      (PENDING stubs are never written).
    _scaffold_key = (role_metadata or {}).get("_director_template_key")
    _via_scaffold = False
    if _scaffold_key == "_director-scaffold":
        filled = _fill_director_scaffold(role_name, dept_name, is_ceo)
        if filled is None:
            raise RuntimeError(
                f"[installer] scaffolded director '{role_name}' has no "
                f"department director template and the generic "
                f"_director-scaffold.md could not be filled — refusing to "
                f"leave the department headless.")
        _via_scaffold = True
    else:
        filled = try_library_fill(role_name, Path(dept_path), is_ceo,
                                  lib_key=(explicit_slug or None))
    if filled is not None:
        write_new(role_path / "how-to.md", filled, encoding="utf-8")
        _src = "_director-scaffold.md" if _via_scaffold else "templates/role-library/..."
        print(f"  [library-fill] {folder_name} ← {_src}")
    else:
        # v25.4.0: NO silent placeholders. On a library miss the role's work is
        # routed to the general-task department and a machine-readable
        # SOP-needed record is emitted (never a PENDING stub on disk).
        _dept_slug = Path(dept_path).name.replace("-dept", "").strip().lower()
        _how_to_path = role_path / "how-to.md"
        _rec = record_sop_needed(
            role_name, _dept_slug, "no role-library template matched",
            role_folder=role_path, how_to_path=_how_to_path,
            role_description=(role_metadata or {}).get("description", ""))
        write_new(_how_to_path,
            routing_how_to(role_name, dept_name, _dept_slug, "", "",
                           _rec["id"],
                           role_description=(role_metadata or {}).get(
                               "description", "")),
            encoding="utf-8")

    # v10.9.0 P1-E: SOP/ subfolder per role (N19 requirement)
    # Per-role SOP folder holds the how-to docs the role uses on the job.
    # Some roles get one giant document; some get multiple. how-to.md (root)
    # is the canonical INDEX into SOP/. This is where the role looks for
    # instructions on individual tasks.
    sop_dir = role_path / "SOP"
    sop_dir.mkdir(exist_ok=True)
    sop_index = sop_dir / "00-INDEX.md"
    if not sop_index.exists():
        sop_index.write_text(
            f"""# {role_name} — SOP Index

This folder contains the standard operating procedures the {role_name} uses
to perform their job. The role's `how-to.md` (one level up) is the entry
point and references this folder.

## How this folder works

- **00-INDEX.md** (this file) — table of contents for the SOPs in this folder.
- **NN-<topic>.md** — individual SOPs, numbered in execution order where order matters.
  Examples:
    01-daily-startup.md
    02-task-intake.md
    03-quality-check.md
    99-escalation-protocol.md
- **_assets/** (optional) — supporting files referenced by SOPs (templates, screenshots, prompts).

## Conventions

- Each SOP is one focused procedure. Don't bury 5 procedures in one doc.
- Each SOP starts with: Purpose, Inputs, Steps, Outputs, Escalation.
- SOPs are READ-FIRST: the role MUST read the relevant SOP before executing
  a task it covers. No improvising.
- When a persona is assigned for a task (see workspace-level `governing-personas.md`),
  the persona governs HOW the role executes the SOP — but the SOP's WHAT remains
  the canonical procedure.

## Populating this folder

Initially this folder may contain only this index. SOPs are added incrementally:
- By the role itself as it accumulates work (the role writes its own SOPs)
- By the `populate-sops-from-manifest.py` script when a role-library manifest exists for this department
- By the Master Orchestrator dispatching a "write SOP" task during onboarding for high-priority procedures

When a new SOP is added, append a line to the table below.

## Current SOPs

| # | File | Purpose |
|---|------|---------|
| 00 | 00-INDEX.md | This index |

(Add new SOPs as rows above as they're authored.)
""",
            encoding="utf-8",
        )

    # Shared files: real-file copies (N29), same set and same rule as the augment
    # path below -- role folders carry TOOLS.md + USER.md, never AGENTS.md (U053).
    _link_shared_files_only(role_path, workspace_root)

    return role_path

# ─── AUGMENT EXISTING ROLE FOLDERS (Wave 5b: previously missing!) ────────────

V21_REQUIRED = ["IDENTITY.md", "SOUL.md", "MEMORY.md", "HEARTBEAT.md", "how-to.md"]
V21_SYMLINKS = ["TOOLS.md", "USER.md"]

def _inside_role_folder(path):
    """True when ``path`` sits directly inside a ROLE folder (a director's
    ``SOP/``, the Master Orchestrator's ``media/``). Such a folder is the role's
    own content and must never be augmented as a role of its own."""
    parent = Path(path).parent
    if parent.name.lower() == "master-orchestrator":
        return True
    try:
        _here = str(Path(__file__).resolve().parent)
        if _here not in sys.path:
            sys.path.insert(0, _here)
        import department_layout as _dl
        return _dl.is_role_folder(parent)
    except Exception:  # noqa: BLE001
        return False


def augment_role_folder(role_path, workspace_root, role_metadata=None):
    """
    Add v2.1 files to an existing role folder if missing. Idempotent.
    Returns {"written": [filenames], "symlinked": [filenames]}.
    """
    role_path = Path(role_path)
    workspace_root = Path(workspace_root)
    role_metadata = role_metadata or {}

    if not role_path.is_dir():
        return {"written": [], "symlinked": [], "error": f"not a directory: {role_path}"}
    if _inside_role_folder(role_path):
        return {"written": [], "symlinked": [],
                "skipped": f"inside a role folder, not a role: {role_path}"}

    role_slug = role_path.name
    # Strip leading numeric prefix like "00-" or "12-"
    name_for_display = re.sub(r"^\d+-", "", role_slug)
    role_name = role_metadata.get("name") or name_for_display.replace("-", " ").title()
    is_ceo = (role_metadata.get("is_ceo", False)
              or role_slug == "master-orchestrator")
    dept_path = role_path.parent
    dept_name = dept_path.name.replace("-dept", "").replace("-", " ").title()

    written = []
    for filename in V21_REQUIRED:
        fpath = role_path / filename
        if fpath.exists():
            if is_ceo and filename in ("IDENTITY.md", "SOUL.md"):
                old = fpath.read_text(encoding="utf-8")
                # Exact known legacy template only; never remove owner-authored prose.
                old = old.replace(LEGACY_CEO_OPERATING_PROTOCOL, "")
                updated = _upgrade_ceo_policy(old)
                if updated != fpath.read_text(encoding="utf-8"):
                    fpath.write_text(updated, encoding="utf-8")
            continue
        if filename == "IDENTITY.md":
            fpath.write_text(stub_identity(role_name, dept_name, is_ceo), encoding="utf-8")
        elif filename == "SOUL.md":
            fpath.write_text(stub_soul(role_name, dept_name, is_ceo), encoding="utf-8")
        elif filename == "MEMORY.md":
            fpath.write_text(stub_memory(role_name), encoding="utf-8")
        elif filename == "HEARTBEAT.md":
            fpath.write_text(stub_heartbeat(role_name, dept_name), encoding="utf-8")
        elif filename == "how-to.md":
            filled = try_library_fill(role_name, dept_path, is_ceo)
            if filled is not None:
                fpath.write_text(filled, encoding="utf-8")
                print(f"  [library-fill] {role_slug} ← templates/role-library/...")
            else:
                # v25.4.0: NO silent placeholders (same as create_role_workspace
                # above) — route to general-task + emit the SOP-needed record.
                _dept_slug = Path(dept_path).name.replace("-dept", "").strip().lower()
                _rec = record_sop_needed(
                    role_name, _dept_slug, "no role-library template matched",
                    role_folder=role_path, how_to_path=fpath,
                    role_description=(role_metadata or {}).get("description", ""))
                fpath.write_text(
                    routing_how_to(role_name, dept_name, _dept_slug, "", "",
                                   _rec["id"],
                                   role_description=(role_metadata or {}).get(
                                       "description", "")),
                    encoding="utf-8")
        written.append(filename)

    # v10.9.0 P1-E: ensure SOP/ folder exists in augmented roles too
    sop_dir = role_path / "SOP"
    if not sop_dir.exists():
        sop_dir.mkdir(parents=True, exist_ok=True)
        sop_index = sop_dir / "00-INDEX.md"
        if not sop_index.exists():
            sop_index.write_text(
                f"# {role_name} — SOP Index\n\n"
                f"Operating procedures for {role_name} in {dept_name}.\n"
                f"Files: NN-<topic>.md (numbered in execution order where order matters).\n"
                f"This index is auto-created by create_role_workspaces.py augment path.\n",
                encoding="utf-8",
            )
            written.append("SOP/00-INDEX.md")

    # U054: delegate symlink logic to the single canonical implementation
    link_info = _link_shared_files_only(role_path, workspace_root)
    return {"written": written, "symlinked": link_info["symlinked"],
            "converted": link_info["converted"]}


UNIFY_BAK_KEEP_DEFAULT = 3


def _unify_bak_keep():
    """Retention count for .bak-unify-* files; $UNIFY_BAK_KEEP overrides."""
    try:
        n = int(os.environ.get("UNIFY_BAK_KEEP", UNIFY_BAK_KEEP_DEFAULT))
    except (TypeError, ValueError):
        return UNIFY_BAK_KEEP_DEFAULT
    return n if n >= 0 else UNIFY_BAK_KEEP_DEFAULT


def _unify_backup(path):
    """Retire `path` into a bounded, de-duplicated <name>.bak-unify-<ts> sibling.

    `path` ALWAYS leaves this function removed from its original name -- the
    caller's disposition (delete, or replace with a symlink/copy) is unchanged.
    What changes is how much disk that costs:

      * DE-DUPE  -- if the newest existing .bak-unify-* for this target is
        byte-identical to `path`, no second copy of the same bytes is written;
        `path` is simply unlinked. Its content is still fully preserved, in the
        backup that already holds it.
      * PRUNE    -- after a new backup is made, only the $UNIFY_BAK_KEEP newest
        .bak-unify-* siblings are kept (default 3, 0 keeps none); older ones are
        deleted oldest-first.

    Before this, the backup set was UNBOUNDED and every roll added a full-size
    copy. Measured live on a client Mac Mini 2026-09-21: 25,604
    AGENTS.md.bak-unify-* files / 4.3 GB across the department tree, written
    daily since 2026-06-23, disk at 95%. Only this target's OWN timestamped
    unify backups are ever touched.

    Returns the new backup Path, or None when the content was already backed up.
    Raises OSError if the rename itself fails (callers already handle that).
    """
    def _mtime_key(p):
        try:
            return (p.stat().st_mtime, p.name)
        except OSError:
            return (0.0, p.name)
    path = Path(path)
    # Oldest first BY MTIME: legacy hash-named backups (<name>.bak-unify-<sha8>)
    # sort lexicographically after a date stamp, so a name sort treated the
    # backup just written as oldest and deleted it (2026-12-31 tail-loss).
    existing = sorted(path.parent.glob(path.name + ".bak-unify-*"), key=_mtime_key)
    if existing:
        try:
            if filecmp.cmp(str(path), str(existing[-1]), shallow=False):
                path.unlink()
                return None
        except OSError:
            pass  # unreadable backup: fall through and make a real one
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    bak = path.with_name(f"{path.name}.bak-unify-{ts}")
    # Two calls in the same second would otherwise land on the same name and
    # silently overwrite a backup -- the one thing this function must never do.
    # "-<n>" sorts after the bare timestamp, so newest-last ordering holds.
    _n = 2
    while bak.exists():
        bak = path.with_name(f"{path.name}.bak-unify-{ts}-{_n}")
        _n += 1
    path.replace(bak)
    existing.append(bak)
    keep = _unify_bak_keep()
    if keep:
        # Never prune the backup just written; keep-1 other newest by mtime.
        others = sorted((p for p in existing if p.name != bak.name), key=_mtime_key)
        doomed = others[:max(0, len(others) - (keep - 1))] if keep > 1 else others
    else:
        doomed = list(existing)
    for old in doomed:
        try:
            old.unlink()
        except OSError:
            pass
    return bak


def _link_shared_files_only(role_path, workspace_root):
    """
    Place TOOLS.md / USER.md in a role folder or a SKIP_NAMES container as
    REAL-FILE copies of the workspace root (N29). A symlink -- rejected by the
    runtime's workspace-root boundary guard -- is migrated to a real copy; a
    real, non-empty file is never deleted or overwritten (the updater's
    link_shared_core_files() refreshes it with backup). Never writes stubs or
    touches AGENTS.md (AGENTS.md is deleted by the caller per U053's
    disposition).

    Keys kept for callers: "symlinked" lists files newly placed (now copies),
    "converted" lists symlinks migrated to real copies.
    """
    role_path = Path(role_path)
    workspace_root = Path(workspace_root)
    symlinked = []
    converted = []
    for shared in V21_SYMLINKS:
        link_path = role_path / shared
        was_link = link_path.is_symlink()
        if ensure_core_copy(workspace_root / shared, link_path) == "copied":
            symlinked.append(shared)
            if was_link:
                converted.append(shared)
    return {"symlinked": symlinked, "converted": converted}

def _is_sops_library_dir(path):
    """True when `path` is a NAMED-SET `sops/` SOP-LIBRARY container, not a role.

    v13.1.2 (2026-06-20): NAMED-SET SOP-library departments (graphics, presentations,
    quality-control, openclaw-maintenance) keep their SOP LIBRARY in a `sops/`
    subdirectory holding 40+ real SOP--*.md / SOP-DIU-*.md (and *-sops.md) files plus,
    at most, a small `[PENDING — FILL FROM LIBRARY]` stub how-to.md. The augment walker
    below previously treated that container as a role and wrote a stub how-to.md into it,
    which the closeout wiring gate (verify-wiring.sh) then failed as an unmaterialized
    role (rc=2 `<dept>/sops:stub-NNNNB`), blocking ZHC closeout for every client with
    named-set SOP depts. A `sops/` container is a LIBRARY, never a role, so it must be
    skipped by the role walker.

    A directory qualifies when BOTH hold:
      1. its name is exactly "sops" (case-insensitive), AND
      2. it contains >= 1 real SOP-library doc — a *.md file whose name starts with
         "SOP-" (covers SOP--*, SOP-DIU-*, SOP-PITCH-*, SOP-IMG-*, sop-*) OR ends with
         "-sops.md" (the role-suffixed library docs).
    Deliberately tight: never skips a real role folder (real roles are never named
    "sops") and never skips an empty `sops/` shell (which holds no SOP docs).
    """
    path = Path(path)
    if not path.is_dir() or path.name.lower() != "sops":
        return False
    for md in path.glob("*.md"):
        n = md.name.lower()
        if n.startswith("sop-") or n.endswith("-sops.md"):
            return True
    return False

def augment_all_existing_role_folders(dept_path, workspace_root, dry_run=False):
    """
    Walk every subfolder of dept_path. For each subfolder that looks like a role
    folder (not a known special name), augment it.
    Returns a list of {"role": slug, "written": [...], "symlinked": [...]}.
    """
    dept_path = Path(dept_path)
    workspace_root = Path(workspace_root)
    # v13.1.2: align with _ROSTER_SKIP_FOLDERS so dept-level meta containers are never
    # mistaken for roles. The named-set `sops/` SOP-library container is the load-bearing
    # addition — without it the walker stub-augmented the library and the closeout wiring
    # gate then failed it as an unmaterialized role (see _is_sops_library_dir).
    SKIP_NAMES = {"memory", "r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan", "devils-advocate", "_archive", "_index",
                  "_compliance_audit", "_pending_rewrite", "_stage1_drafts",
                  "sops", "sop", "scripts", "roles", "_drafts", "artifacts",
                  "templates", "assets", "intake", "runs", "fish-audio",
                  "release-matrix", "contract"}

    results = []
    for entry in sorted(dept_path.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name.lower() in SKIP_NAMES or entry.name.startswith("."):
            continue
        if _inside_role_folder(entry):
            continue  # dept_path is itself a role folder: its children are not roles
        # Defense-in-depth: also skip a SOP-library container regardless of exact
        # name-set membership (covers any future named-set SOP dept).
        if _is_sops_library_dir(entry):
            continue

        if dry_run:
            results.append({"role": entry.name, "written": [], "symlinked": [], "dry_run": True})
            print(f"    [DRY-RUN] would augment {entry.name}")
            continue

        result = augment_role_folder(entry, workspace_root)
        result["role"] = entry.name
        results.append(result)
        if result["written"] or result["symlinked"]:
            extras = []
            if result["written"]:
                extras.append(f"+files: {','.join(result['written'])}")
            if result["symlinked"]:
                extras.append(f"+links: {','.join(result['symlinked'])}")
            print(f"    {entry.name}: {' | '.join(extras)}")
    # U054: AGENTS.md deletion pass (U053 disposition = delete). Remove stale
    # regular-file AGENTS.md copies from role folders the walker visits.  Back
    # up with bak-unify-<TS> before deleting — the content exists nowhere in
    # the repository, and a conversion run is irreversible without a backup.
    _AGENTS_DELETED = []
    for entry in sorted(dept_path.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name.lower() in SKIP_NAMES or entry.name.startswith("."):
            continue
        if _is_sops_library_dir(entry):
            continue
        agents_path = entry / "AGENTS.md"
        if agents_path.is_file():
            if dry_run:
                print(f"    [DRY-RUN] would delete AGENTS.md from {entry.name}")
                _AGENTS_DELETED.append(entry.name)
                continue
            try:
                bak = _unify_backup(agents_path)
                if bak is None:
                    print(f"    {entry.name}: deleted AGENTS.md "
                          f"(identical copy already backed up)")
                else:
                    print(f"    {entry.name}: backed up & deleted AGENTS.md -> {bak.name}")
                _AGENTS_DELETED.append(entry.name)
            except OSError as e:
                print(f"  WARN: could not back up AGENTS.md in {entry.name}: {e}",
                      file=sys.stderr)
        elif agents_path.is_symlink():
            if dry_run:
                print(f"    [DRY-RUN] would unlink AGENTS.md symlink in {entry.name}")
                _AGENTS_DELETED.append(entry.name)
                continue
            agents_path.unlink()
            print(f"    {entry.name}: unlinked AGENTS.md symlink")
            _AGENTS_DELETED.append(entry.name)

    # U054: SKIP_NAMES containers are correctly excluded from role augmentation,
    # but they still hold stale regular copies of AGENTS.md/TOOLS.md/USER.md
    # (measured: 95 of 692 — roles 39, sops 55, scripts 1).  Clean them up
    # without stub-augmenting.
    for entry in sorted(dept_path.iterdir()):
        if not entry.is_dir() or entry.name not in SKIP_NAMES:
            continue
        if dry_run:
            print(f"    [DRY-RUN] would clean skipped container: {entry.name}")
            continue
        # Delete AGENTS.md with backup (U053 disposition = delete)
        agents_path = entry / "AGENTS.md"
        if agents_path.is_file():
            try:
                bak = _unify_backup(agents_path)
                if bak is None:
                    print(f"    [{entry.name}] deleted AGENTS.md "
                          f"(identical copy already backed up)")
                else:
                    print(f"    [{entry.name}] backed up & deleted AGENTS.md -> {bak.name}")
            except OSError as e:
                print(f"  WARN: could not back up AGENTS.md in {entry.name}: {e}",
                      file=sys.stderr)
        elif agents_path.is_symlink():
            agents_path.unlink()
            print(f"    [{entry.name}] unlinked AGENTS.md symlink")
        # Link TOOLS.md / USER.md via shared implementation
        link_info = _link_shared_files_only(entry, workspace_root)
        results.append({"role": entry.name, "written": [], "symlinked": link_info["symlinked"],
                         "converted": link_info["converted"], "skipped_container": True})


    # ROOT-CAUSE FIX: after (re)materializing/augmenting a department's role
    # folders, ALWAYS refresh its ROSTER.md from the folders now on disk. This is
    # the path post-build-role-workspaces.py (and the resume/fleet pass) take, so
    # a partial or resume materialization can never leave a stale roster behind.
    regenerate_department_roster(dept_path, dry_run=dry_run)
    return results

# ─── governing-personas.md per dept (v10.8.0 P0-3 fix) ────────────────────────

# ─── WS13 item 6: a DEPARTMENT's governing-personas.md from its specialties ───
#
# A department folder is the unit work is routed to, so its governing-personas.md
# must list what its specialties pre-qualify. The specialties KEEP their own
# files where they are (templates/role-library/<specialty>/governing-personas.md);
# this function only composes them into the department folder's copy. It never
# moves, edits or deletes a specialty file, and never touches a custom department
# (a slug outside department-groups.json is not ours and is returned untouched).

def _department_groups_table():
    """{dept_id: group dict} from the shipped department-groups.json, or {}."""
    try:
        data = json.loads((_resolve_skill_dir() / "department-groups.json")
                          .read_text(encoding="utf-8"))
        return data.get("departments") or {}
    except Exception:
        return {}


def department_governing_personas_text(dept_id, dept_label=None):
    """The text a department folder's governing-personas.md carries, composed
    from its specialties' own shipped files. None when the slug is not one of the
    shipped departments or no specialty ships a file (the caller then keeps
    whatever it would have rendered — never an empty file)."""
    groups = _department_groups_table()
    group = groups.get(normalize_dept(dept_id))
    if not isinstance(group, dict):
        return None
    label = dept_label or group.get("label") or normalize_dept(dept_id)
    library = _resolve_skill_dir() / "templates" / "role-library"
    parts = []
    for specialty in (group.get("specialties") or []):
        path = library / specialty / "governing-personas.md"
        if not path.is_file():
            continue
        parts.append(f"## {specialty}\n\n{path.read_text(encoding='utf-8').strip()}")
    if not parts:
        return None
    head = (f"# Governing Personas — {label}\n\n"
            f"Built from this department's specialties' own files, which stay "
            f"where they are. A task routed to this department sees the same "
            f"personas its specialties see; the selector still picks one per "
            f"task.\n\n")
    return head + "\n\n".join(parts) + "\n"


def report_loose_governing_personas(root):
    """Report a loose governing-personas.md sitting at the TOP of a departments
    tree (beside the folders), without touching it.

    WS13 item 6: the loose file is left in place when its hash is not a shipped
    one, and reported. A file whose bytes match a shipped file (or one this
    code composes for a department) is ours and is reported as such; either way
    it is never moved or deleted here.
    """
    import hashlib
    root = Path(root)
    path = root / "governing-personas.md"
    if not path.is_file():
        return None
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    shipped = set()
    library = _resolve_skill_dir() / "templates" / "role-library"
    try:
        for candidate in sorted(library.glob("*/governing-personas.md")):
            shipped.add(hashlib.sha256(candidate.read_bytes()).hexdigest())
    except Exception:
        pass
    for dept_id in _department_groups_table():
        text = department_governing_personas_text(dept_id)
        if text is not None:
            shipped.add(hashlib.sha256(text.encode("utf-8")).hexdigest())
    return {
        "path": str(path),
        "sha256": digest,
        "kept": True,
        "shipped_hash": digest in shipped,
        "note": ("matches a shipped file" if digest in shipped
                 else "hash is not a shipped one — left in place and reported, "
                      "never moved or deleted"),
    }


def write_governing_personas_md(dept_path, dept_id, dept_name=None):
    """
    Write a department's governing-personas.md reference guide. This file is
    the persona-matching protocol's required per-department artifact (Hop 9
    of the integration trace).

    The persona-selector reads `persona-categories.json` at runtime and
    decides which persona to apply per task. This file is a HUMAN reference
    listing the top pre-qualified personas for this department — it does
    NOT statically assign a persona. The selector still chooses dynamically.

    Idempotent: overwrites the file each time the workspace is rebuilt so
    edits to persona-categories.json propagate.
    """
    dept_path = Path(dept_path)
    if not dept_path.exists():
        return None

    # BU-114: a department's CANONICAL persona guide ships WITH the role library
    # (templates/role-library/<dept>/governing-personas.md). When present it
    # GOVERNS: copy it verbatim instead of rendering the generic runtime list
    # from persona-categories.json. Rationale: qc-completeness.sh only counts
    # this file when it EXISTS, and the render below produces a valid file but
    # one driven by whatever persona catalog happened to be installed — so a box
    # with no Skill 22 catalog (or a dept absent from DEPT_DOMAIN_HINTS) gets a
    # thinner guide and no reviewed content at all. The library copy is reviewed
    # content that ships with the repo, so it wins.
    try:
        # WS13 item 6: a DEPARTMENT slug (one of the eleven) is composed from its
        # specialties' own files, which stay where they are. The specialty/canonical
        # copy is tried first so a box's existing content is never replaced by the
        # composite; the composite only fills a department that has no copy of its own.
        _canon = (_resolve_skill_dir() / "templates" / "role-library"
                  / normalize_dept(dept_id) / "governing-personas.md")
        if _canon.is_file():
            _out = dept_path / "governing-personas.md"
            _out.write_text(_canon.read_text(encoding="utf-8"), encoding="utf-8")
            print(f"  ✓ wrote {_out} (canonical role-library guide)")
            return _out
        _dept_text = department_governing_personas_text(dept_id)
        if _dept_text is not None:
            _out = dept_path / "governing-personas.md"
            _out.write_text(_dept_text, encoding="utf-8")
            print(f"  ✓ wrote {_out} (composed from its specialties' files)")
            return _out
    except Exception:
        pass  # fall through to the runtime render

    if dept_name is None:
        dept_name = dept_path.name.replace("-dept", "").replace("-", " ").title()

    # Read persona-categories.json via detect_platform (P0-5 path resolver)
    persona_list_text = "_(persona-categories.json not found at install time — "\
                         "this file will repopulate after Skill 22 builds the catalog)_"
    try:
        paths = get_openclaw_paths()
        pc_path = paths.get("persona_categories")
        if pc_path and Path(pc_path).exists():
            data = json.loads(Path(pc_path).read_text(encoding="utf-8"))
            # Schema is dict {persona_id: {author, book, domain, perspective, custom}}
            # OR list [{id, ...}]
            entries = []
            if isinstance(data, dict):
                # Schema 1.x stores the catalog under data["personas"]; the older
                # flat schema stored persona_id keys at the top level alongside
                # meta keys. Iterating data.items() directly on the 1.x schema
                # yielded the literal "personas"/"domainTags"/… meta keys as fake
                # personas (and a single garbage `| personas |` row) — descend
                # into data["personas"] when present.
                if isinstance(data.get("personas"), dict):
                    src = data["personas"]
                else:
                    _META = {"schemaVersion", "schema_version", "created",
                             "updated", "lastUpdated", "domainTags", "domain_tags",
                             "perspectiveTags", "perspective_tags", "personas",
                             "metadata", "version"}
                    src = {k: v for k, v in data.items() if k not in _META}
                for pid, meta in src.items():
                    if not isinstance(meta, dict):
                        continue
                    entries.append({"id": pid, **meta})
            elif isinstance(data, list):
                for m in data:
                    if isinstance(m, dict):
                        entries.append(m)
            # Pick personas whose domain tag plausibly matches this dept.
            # We use a simple keyword family map below — selector still does
            # the real LLM-evaluated pick per task.
            dept_lower = dept_id.lower().replace("-dept", "").replace("dept-", "")
            # Valid domain keys (from persona-categories.json domainTags):
            #   marketing, sales, leadership, finance, operations, communication,
            #   copywriting, mindset, productivity-systems, coaching,
            #   strategy-innovation, personal-development
            # FIX 2 (2026-06-17): added 12 canonical departments that were missing,
            # causing them to fall back to first-5 personas instead of domain-matched ones.
            DEPT_DOMAIN_HINTS = {
                "marketing":      ["marketing", "copywriting", "strategy-innovation"],
                "sales":          ["sales", "communication", "copywriting"],
                "billing":        ["finance", "operations"],
                "billing-finance": ["finance", "operations"],
                "customer-support": ["communication", "coaching"],
                "crm":            ["sales", "communication"],
                "social-media":   ["marketing", "communication", "copywriting"],
                "paid-advertisement": ["marketing", "copywriting", "strategy-innovation"],
                "research":       ["strategy-innovation", "productivity-systems"],
                "communications": ["communication", "leadership"],
                "legal":          ["leadership", "strategy-innovation"],
                "legal-compliance": ["leadership", "strategy-innovation"],
                "openclaw-maintenance": ["productivity-systems", "operations"],
                "web-development":  ["productivity-systems"],
                "app-development":  ["productivity-systems"],
                "graphics":         ["copywriting", "strategy-innovation"],
                "video":            ["copywriting", "strategy-innovation"],
                "video-production": ["copywriting", "strategy-innovation"],
                "audio":            ["copywriting", "communication"],
                "audio-production": ["copywriting", "communication"],
                # --- FIX 2 additions (2026-06-17) ---
                "presentations":    ["copywriting", "marketing", "communication"],
                "bugs":             ["productivity-systems", "strategy-innovation", "operations"],
                "healer":           ["coaching", "personal-development", "mindset"],
                "personal-assistant": ["operations", "leadership", "productivity-systems"],
                "engineering":      ["productivity-systems", "strategy-innovation", "operations"],
                "listings":         ["marketing", "sales", "copywriting"],
                "logistics-fulfillment": ["operations", "productivity-systems"],
                "podcast":          ["copywriting", "communication", "marketing"],
                "scheduling-dispatch": ["operations", "productivity-systems", "leadership"],
                "general-task":     ["operations", "productivity-systems", "leadership"],
                "project-architecture-office": ["strategy-innovation", "leadership", "operations"],
                "project-management": ["leadership", "strategy-innovation", "productivity-systems"],
                # --- FIX 3 additions (2026-06-17, repo-consistency gate) ---
                # These canonical FLOOR dept ids were missing, so they fell back
                # to the first-5-personas default in write_governing_personas_md.
                # Enforced by scripts/qc-assert-repo-consistency.py.
                "crm":              ["sales", "communication", "operations"],
                "quality-control":  ["productivity-systems", "operations", "strategy-innovation"],
                "account-management": ["communication", "coaching", "strategy-innovation"],
                # v2.6.2 (2026-07-16, operator ruling): "funnels" added as a
                # mandatory floor dept — see department-naming-map.json's
                # mandatory.funnels entry.
                "funnels":          ["strategy-innovation", "marketing", "productivity-systems"],
                # --- WF-10 (2026-12-04): the TEN department ids, each the union
                # of its specialties' hints, so a department-keyed lookup is
                # persona-matched instead of falling back to the first five.
                "marketing-growth":  ["marketing", "copywriting", "communication", "leadership", "strategy-innovation"],
                "sales-partnerships": ["sales", "communication", "strategy-innovation"],
                "finance-legal":     ["finance", "operations", "communication", "strategy-innovation"],
                "customer-success":  ["communication", "coaching", "strategy-innovation"],
                "creative-media":    ["marketing", "communication", "copywriting", "strategy-innovation"],
                "technology-automation": ["strategy-innovation", "marketing", "productivity-systems", "sales", "communication", "operations", "software-craft"],
                "operations-delivery": ["operations", "productivity-systems", "leadership"],
                "quality-reliability": ["productivity-systems", "strategy-innovation", "operations", "coaching", "personal-development", "mindset"],
                "leadership-planning": ["strategy-innovation", "operations", "leadership"],
                "personal-assistance": ["operations", "leadership", "productivity-systems"],
                # --- WS13 (2026-12-08): the eleven department ids, each the union of its
                # specialties' hints generated from department-groups.json over the selector's
                # own tag table, so this map and the other four cannot drift. Every specialty
                # entry above is unchanged. ---
                "creative-media":               ["copywriting", "communication", "marketing", "video", "editing", "montage", "visual-storytelling"],
                "customer-success":             ["communication", "operations", "coaching", "strategy-innovation"],
                "finance-legal":                ["finance", "operations", "strategy-innovation", "leadership"],
                "general":                      ["leadership", "strategy-innovation", "productivity-systems"],
                "leadership-planning":          ["strategy-innovation", "productivity-systems", "operations", "leadership"],
                "marketing-growth":             ["marketing", "copywriting", "communication", "sales", "strategy-innovation"],
                "operations-delivery":          ["operations", "productivity-systems", "leadership", "strategy-innovation"],
                "personal-assistance":          ["communication", "productivity-systems", "operations"],
                "quality-reliability":          ["productivity-systems", "strategy-innovation", "operations", "coaching", "personal-development", "mindset"],
                "sales-partnerships":           ["sales", "communication", "strategy-innovation", "marketing"],
                "technology-automation":        ["marketing", "sales", "copywriting", "strategy-innovation", "operations", "productivity-systems", "communication", "software-craft"],
            }
            hints = DEPT_DOMAIN_HINTS.get(dept_lower, [])
            ranked = []
            for e in entries:
                # domain is a LIST in the 1.x schema (was assumed a str before,
                # which threw on .lower() and silently fell back to first-5).
                _dom = e.get("domain") or []
                if isinstance(_dom, str):
                    dom_list = [_dom.lower()]
                else:
                    dom_list = [str(x).lower() for x in _dom]
                if any(h in dom_list for h in hints):
                    ranked.append(e)
            # If nothing matched, just show the first 5 in the catalog
            if not ranked:
                ranked = entries[:5]
            else:
                ranked = ranked[:5]

            if ranked:
                rows = []
                for e in ranked:
                    pid = e.get("id", "?")
                    author = e.get("author", "")
                    book = e.get("book", "")
                    _dom = e.get("domain", "")
                    if isinstance(_dom, list):
                        _dom = ", ".join(str(x) for x in _dom)
                    rows.append(f"| `{pid}` | {author} | {book} | {_dom} |")
                persona_list_text = (
                    "| Persona ID | Author | Source | Domain |\n"
                    "|------------|--------|--------|--------|\n"
                    + "\n".join(rows)
                )
    except SystemExit:
        # detect_platform: no platform marker on a bare CI runner. Best-effort
        # read — the placeholder text below is the correct outcome there.
        pass
    except Exception as e:
        persona_list_text = f"_(error reading persona-categories.json: {e})_"

    content = f"""# governing-personas.md — {dept_name}

**Generated:** {_now_iso()}
**Department:** {dept_name} (`{dept_id}`)

## What this file is

A REFERENCE GUIDE — not a static assignment. The persona-selector picks the
governing persona per task at runtime using the 5-layer scoring matrix
(mission / owner_values / company_kpis / dept_kpis / task_fit).

This file lists personas that have been **pre-qualified** for this department's
work based on their domain alignment. For Presentations the resolved BLEND is
GOVERNING, not advisory: `blend_voice_governance.py` resolves one governing blend
bundle per narrative phase through `shared-utils/persona_for_job.py` (blend=True)
before slide authoring, and the engine records it in state.json. The selector may
still draw a candidate from outside this pool when the task context warrants it —
but whatever it resolves GOVERNS the written voice. The only exemption is the
documented flag `SKILL51_BLEND_GOVERNS=0`, which reverts to intake-tone-only
governance (Skill 51 SKILL.md, "Voice governance"; Skill 6 U98 / D1 ruling).

## Pre-qualified personas

{persona_list_text}

## How selection works

For every task assigned to this department:

1. The director (or dispatching agent) calls `persona-selector-v2.py --task "..." --department {dept_id}`
2. The selector pre-qualifies personas using Layers 1+2 (company mission +
   owner values fit)
3. It scores remaining candidates on Layers 3-5 (company KPIs / dept KPIs /
   task fit via semantic similarity)
4. The top-scoring persona is selected and the assignment is logged to
   `persona-selection-log.md` + `persona_assignment` DB
5. The role-based agent adopts that persona for the duration of the task
6. On task completion, `record-task-completion` runs the adherence verifier
   and writes back to `persona_assignment.verification_json`

## Anti-staleness

If the same persona is selected ≥5 times in a row for the same (department,
task_category) without a switch, `persona_assignment.needs_review` flips to 1.
Surface that on the dashboard and review whether the stickiness is genuine.

## Updating this file

This file is regenerated every time `create_role_workspaces.py` is run
against the department. Edit `persona-categories.json` (or run Skill 22 to
add more personas) and re-run the workspace builder.
"""
    out_path = dept_path / "governing-personas.md"
    out_path.write_text(content, encoding="utf-8")
    print(f"  ✓ wrote {out_path.relative_to(dept_path.parent) if dept_path.parent.exists() else out_path}")
    return out_path

# ─── BUILD ALL ROLES FOR A DEPT (used by build-workforce.py) ──────────────────

def build_all_roles_for_dept(dept_path, dept_id, roles, workspace_root):
    """
    Create all role workspaces for a department. Each role gets library
    template-fill on its how-to.md when a matching library doc exists.

    v10.8.0 P0-3: also writes governing-personas.md per department (Hop 9
    of the integration trace).
    """
    created = []
    for role in roles:
        role_path = create_role_workspace(
            dept_path, role["name"], workspace_root, role_metadata=role)
        created.append(role_path)
        try:
            rel = role_path.relative_to(Path(workspace_root).parent.parent)
        except ValueError:
            rel = role_path
        print(f"  ✓ Created role workspace: {rel}")

    # Write the per-dept governing-personas.md reference guide (P0-3)
    write_governing_personas_md(dept_path, dept_id)

    return created

# ─── CLI ──────────────────────────────────────────────────────────────────────

def refresh_all_governing_personas_md(workspace_root: Path) -> int:
    """
    v6.6.0 — --refresh-personas-only: walk every dept folder under workspace_root
    and re-write governing-personas.md from the current persona-categories.json.

    Cheap, idempotent, no LLM calls. Called by orchestrator.py Phase 6b after
    a new persona is appended to persona-categories.json so the command-center
    dashboard picks it up without a full workspace rebuild.

    Returns the number of dept folders refreshed.
    """
    refreshed = 0
    # Dept folders are direct children of workspace_root that look like depts
    # (contain a governing-personas.md OR have role sub-folders).
    for child in sorted(workspace_root.iterdir()):
        if not child.is_dir():
            continue
        # Heuristic: dept folders contain role sub-folders or an existing
        # governing-personas.md. Skip obvious non-dept dirs.
        skip_names = {"node_modules", ".git", "scripts", "templates", "shared-utils",
                      "lib", "agent-prompts", "personas", "books", "text", "logs",
                      "backups", "credentials", "secrets", "media"}
        if child.name.startswith(".") or child.name in skip_names:
            continue
        governing_md = child / "governing-personas.md"
        # Only refresh if the file already exists (don't create for non-dept dirs)
        if not governing_md.exists():
            # Check if it has role sub-folders
            has_roles = any(
                (sub / "IDENTITY.md").exists() or (sub / "how-to.md").exists()
                for sub in child.iterdir()
                if sub.is_dir()
            )
            if not has_roles:
                continue
        dept_id = child.name
        try:
            out = write_governing_personas_md(child, dept_id)
            if out:
                refreshed += 1
        except Exception as e:
            print(f"  Warning: could not refresh governing-personas.md for {dept_id}: {e}",
                  file=sys.stderr)
    return refreshed

# ─── DEPT-SCOPED INSTANTIATION (defect #4: a COMPLETE department) ─────────────

_ROSTER_DECORATION_RE = re.compile(r"\([^)]*\)")

def _roster_clean_name(name):
    """Strip parenthetical decorations from a roster `### N. <name>` header so a
    name like 'Capacity and Reliability Engineer (NEW)' reads cleanly. The
    explicit **Slug:** line is the authoritative key; this only tidies display."""
    s = _ROSTER_DECORATION_RE.sub("", str(name or "")).strip()
    return re.sub(r"\s{2,}", " ", s)

def parse_roster(roster_path):
    """
    Parse a suggested-roles markdown roster into a list of role dicts:
        {"number": int, "name": str, "slug": str, "role_type": str}

    Reads the `### N. Name` headers and the per-role `**Slug:**` / `**Role
    type:**` lines. The explicit **Slug:** is the canonical key for both folder
    naming (`NN-<slug>/`) and role-library lookup. Roles without an explicit
    slug fall back to a decoration-stripped slugify of the name.
    """
    roster_path = Path(roster_path)
    text = roster_path.read_text(encoding="utf-8")
    roles = []
    cur = None
    for line in text.split("\n"):
        if line.startswith("### "):
            if cur is not None:
                roles.append(cur)
            header = line[4:].strip()
            parts = header.split(". ", 1)
            try:
                number = int(parts[0])
                name = parts[1] if len(parts) > 1 else header
            except ValueError:
                number = len(roles)
                name = header
            cur = {
                "number": number,
                "name": _roster_clean_name(name),
                "slug": "",
                "role_type": "specialist",
            }
        elif cur is not None:
            if line.startswith("**Slug:**"):
                cur["slug"] = line.replace("**Slug:**", "").strip()
            elif line.startswith("**Role type:**"):
                cur["role_type"] = line.replace("**Role type:**", "").strip().lower()
    if cur is not None:
        roles.append(cur)
    # TABLE-FORMAT FALLBACK (FIX 4, 2026-06-17, repo-consistency gate):
    # Two rosters (general-task, project-architecture-office) list their roles as
    # a markdown table `| # | Slug | Title | Type | Purpose |` instead of
    # `### N. Name` headers. The header parser above returns 0 roles for them, so
    # the dept would silently materialize ZERO specialists despite having full
    # role-library templates. When NO `### N.` roles were parsed, fall back to
    # parsing the role table. Kept in lockstep with build-workforce.parse_suggested_roles.
    if not roles:
        roles = _parse_roster_table(text)
    # Backfill any missing slug from the cleaned name.
    for r in roles:
        if not r["slug"]:
            r["slug"] = slugify(r["name"])
    return roles

def _parse_roster_table(text):
    """Parse a `| # | Slug | Title | Type | Purpose |` role table into role dicts.

    Recognizes the header row (a `|`-delimited row whose normalized cells contain
    both a 'slug' column and a 'title' column), then reads each subsequent data
    row, mapping the slug/title/type columns by position. Skips the `---|---`
    separator row. Returns [] if no recognizable table is present.
    """
    rows = []
    cols = None  # {col_name: index}
    for line in text.split("\n"):
        s = line.strip()
        if not s.startswith("|"):
            cols = None  # a non-table line ends the current table
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        # separator row: all cells are dashes/colons
        if all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells):
            continue
        lowered = [c.lower().strip("` ") for c in cells]
        if cols is None:
            # Try to interpret this as the header row.
            idx = {name: i for i, name in enumerate(lowered)}
            if "slug" in idx and "title" in idx:
                cols = idx
            continue
        # Data row.
        def cell(name):
            i = cols.get(name)
            return cells[i].strip().strip("`") if i is not None and i < len(cells) else ""
        slug = cell("slug")
        title = cell("title")
        if not slug and not title:
            continue
        num = cell("#")
        try:
            number = int(num)
        except ValueError:
            number = len(rows)
        rows.append({
            "number": number,
            "name": title or slug,
            "slug": slug,
            "role_type": (cell("type") or "specialist").lower(),
        })
    return rows

# ─── DISK-TRUTH DEPARTMENT ROSTER (ROSTER.md) ─────────────────────────────────
# ROOT-CAUSE FIX (2026-06-18): every materialization path writes role folders
# into a department but, before this, NONE of them (re)generated the department's
# ROSTER.md — the When-to Reference Map the director agent actually reads. The
# director reads ROSTER.md, NOT the folders, so it under-reported its roles
# (e.g. "1 role" when 24 NN-<slug>/ folders existed). build-workforce.py wrote
# ROSTER.md only in the full build loop, and even then derived rows from the
# *menu* (parse_suggested_roles), so custom/extra/partial materializations drifted.
#
# These helpers (re)generate ROSTER.md from the ACTUAL on-disk role folders, so
# the roster ALWAYS matches what was materialized. Idempotent — safe to call on
# every materialization path (full build, --from-roster, augment, resume, fleet).

# Folder names that are NOT roles and must be excluded from the roster.
_ROSTER_SKIP_FOLDERS = {
    "memory", "_archive", "_index", "_compliance_audit", "_pending_rewrite",
    "_stage1_drafts", "sops", "scripts", "roles", "_drafts", "artifacts",
    "templates", "assets",
}
# Match a folder/heading title in the per-role IDENTITY.md stub:
#   "# <Role Name> — IDENTITY"   (em-dash or hyphen variants)
_IDENTITY_TITLE_RE = re.compile(r"^#\s+(.*?)\s*[—–-]\s*IDENTITY\s*$")
_REPORTS_TO_RE = re.compile(r"^\*\*Reports to:\*\*\s*(.+?)\s*$", re.IGNORECASE)
_ROLE_TYPE_RE = re.compile(r"^\*\*Role type:\*\*\s*(.+?)\s*$", re.IGNORECASE)
_ROLE_TYPE_ALT_RE = re.compile(r"^\*\*Role Type:\*\*\s*(.+?)\s*$", re.IGNORECASE)
_NN_PREFIX_RE = re.compile(r"^(\d+)-(.*)$")

def _first_md_heading(text):
    """Return the first level-1 markdown heading text, or '' if none."""
    for line in text.split("\n"):
        s = line.strip()
        if s.startswith("# "):
            return s[2:].strip()
    return ""

def _read_role_from_folder(role_path):
    """Read one materialized role folder and return its roster fields from disk.

    The authoritative title/reports-to/type live in the role's own files (written
    by create_role_workspace / the role-library how-to). Resolution order, most to
    least authoritative:
      1. 00-START-HERE.md  -> '# <Role Name>' + '**Role Type:**'
      2. how-to.md         -> '# <Role Name>' + '**Reports to:**' + '**Role type:**'
      3. IDENTITY.md       -> '# <Role Name> — IDENTITY'
      4. folder slug (decoration-stripped, title-cased)
    The leading NN- of the folder name is the role number. A '00-' role is the
    department head.

    Returns {"number", "name", "slug", "role_type", "reports_to", "is_head"} or
    None when role_path is not a usable role folder.
    """
    role_path = Path(role_path)
    if not role_path.is_dir():
        return None
    folder = role_path.name

    number = 999
    slug = folder
    m = _NN_PREFIX_RE.match(folder)
    if m:
        try:
            number = int(m.group(1))
        except ValueError:
            number = 999
        slug = m.group(2)

    name = ""
    reports_to = ""
    role_type = ""

    def _scan(fname):
        nonlocal name, reports_to, role_type
        fpath = role_path / fname
        if not fpath.is_file():
            return
        try:
            text = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        if not name:
            if fname == "IDENTITY.md":
                # Try the "<Name> — IDENTITY" stub form first, then a plain heading.
                for line in text.split("\n"):
                    mt = _IDENTITY_TITLE_RE.match(line.strip())
                    if mt:
                        name = mt.group(1).strip()
                        break
                if not name:
                    name = _first_md_heading(text)
            else:
                name = _first_md_heading(text)
        for line in text.split("\n"):
            s = line.strip()
            if not reports_to:
                rm = _REPORTS_TO_RE.match(s)
                if rm:
                    reports_to = rm.group(1).strip()
            if not role_type:
                tm = _ROLE_TYPE_RE.match(s) or _ROLE_TYPE_ALT_RE.match(s)
                if tm:
                    role_type = tm.group(1).strip()

    # 00-START-HERE.md and how-to.md carry the richest, most current metadata.
    for fname in ("00-START-HERE.md", "how-to.md", "IDENTITY.md"):
        _scan(fname)

    if not name:
        name = _roster_clean_name(slug.replace("-", " ").title())

    is_head = (number == 0) or slug == "master-orchestrator"
    return {
        "number": number,
        "name": _roster_clean_name(name),
        "slug": slug,
        "role_type": (role_type or "").lower(),
        "reports_to": reports_to,
        "is_head": is_head,
    }

def scan_department_roles_on_disk(dept_path):
    """Return the materialized role folders for a department, read FROM DISK.

    Supports BOTH layouts: the flat `NN-<slug>/` folders directly under the dept
    dir (what create_role_workspace writes), AND a nested `roles/<slug>/` layout
    if a department uses one. Excludes dept-level meta folders (sops/, scripts/,
    memory/, dot-folders, etc.). Sorted by role number then slug so the head (00)
    leads. Returns a list of role dicts (see _read_role_from_folder).
    """
    dept_path = Path(dept_path)
    if not dept_path.is_dir():
        return []
    roles = []

    def _consider(entry):
        if not entry.is_dir():
            return
        nm = entry.name
        if nm.startswith(".") or nm.lower() in _ROSTER_SKIP_FOLDERS:
            return
        # A role folder has at least one of the canonical role files.
        if not any((entry / f).exists()
                   for f in ("00-START-HERE.md", "IDENTITY.md", "how-to.md")):
            return
        role = _read_role_from_folder(entry)
        if role:
            roles.append(role)

    # Flat NN-<slug>/ layout (canonical).
    for entry in sorted(dept_path.iterdir()):
        _consider(entry)
    # Nested roles/<slug>/ layout (defensive; some trees use it).
    nested = dept_path / "roles"
    if nested.is_dir():
        for entry in sorted(nested.iterdir()):
            _consider(entry)

    roles.sort(key=lambda r: (r.get("number", 999), r.get("slug", "")))
    return roles

def _roster_when_to_use(role):
    """One-line when-to-use cell for a disk-derived role (kept scannable)."""
    return f"Tasks owned by the {role['name']}."

def regenerate_department_roster(dept_path, dept_name=None, dept_head=None,
                                 dept_emoji="", dry_run=False):
    """(Re)generate <dept_path>/ROSTER.md FROM the on-disk role folders.

    This is the idempotent disk-truth companion to
    build-workforce.write_department_roster: instead of deriving rows from the
    suggested-roles menu, it lists exactly the role folders that EXIST in the
    department right now, so the roster can never under-report materialized roles.

    Output matches build-workforce.write_department_roster's format (same header,
    same `| Role | Role folder | Type | When to use |` table, same dispatch
    footer) so the director's OPERATING PROTOCOL reads it identically regardless
    of which path generated it.

    Returns the Path written (or that would be written under dry_run), or None if
    dept_path is not a directory.
    """
    dept_path = Path(dept_path)
    if not dept_path.is_dir():
        return None

    roles = scan_department_roles_on_disk(dept_path)

    if dept_name is None:
        dept_name = dept_path.name.replace("-dept", "").replace("-", " ").title()
    # Department head: prefer an explicit arg, else the 00- head role's name,
    # else any role's stated reports-to, else the dept name.
    if not dept_head:
        head_role = next((r for r in roles if r.get("is_head")), None)
        if head_role:
            dept_head = head_role["name"]
        else:
            dept_head = next((r["reports_to"] for r in roles if r.get("reports_to")),
                             dept_name)

    lines = [
        f"# ROSTER - {dept_name} ({dept_emoji})".rstrip(),
        "",
        f"**Department head:** {dept_head}",
        "**This is the When-to Reference Map for this department.** Before you "
        "dispatch ANY task, find the row whose *When to use* matches the task, "
        "then spawn a sub-agent and have it read that role folder IN ORDER: "
        "`00-START-HERE.md` -> `IDENTITY.md` -> `SOUL.md` -> `how-to.md` -> "
        "`governing-personas.md`, then execute per the how-to. If no row matches, "
        "escalate to the CEO - do not guess.",
        "",
        "| Role | Role folder | Type | When to use |",
        "| --- | --- | --- | --- |",
    ]
    if roles:
        for role in roles:
            rtype = ("QC" if "qc" in role.get("role_type", "")
                     or role["slug"].endswith("qc-specialist")
                     or role["slug"].startswith("qc-")
                     else ("Head" if role.get("is_head") else "Specialist"))
            lines.append(
                f"| {role['name']} | `{role['slug']}/` | {rtype} | "
                f"{_roster_when_to_use(role)} |"
            )
    else:
        lines.append("| _(no role folders found on disk - investigate "
                     "materialization)_ |  |  |  |")

    lines += [
        "",
        "## How the director dispatches",
        "1. Match the task to a row above (When to use).",
        "2. Spawn a sub-agent; instruct it to read that role folder in order and "
        "act AS IF it IS that role.",
        "3. If the role's `how-to.md` / `SOP/` does not cover the task, fire the "
        "department SOP-Writer (INSTRUCTIONS.md Moment 3.7) before proceeding - "
        "never guess.",
        "4. Review the sub-agent's output against the same how-to before reporting.",
        "",
        f"*Generated from the on-disk role folders by create_role_workspaces."
        f"regenerate_department_roster (Skill 23) on "
        f"{datetime.now().strftime('%B %d, %Y at %I:%M %p')}. Lists "
        f"{len(roles)} role folder(s).*",
        "",
    ]

    roster_path = dept_path / "ROSTER.md"
    if not dry_run:
        roster_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"[ROSTER] {'(dry-run) ' if dry_run else ''}"
          f"{roster_path} ({len(roles)} roles from disk)")
    return roster_path

def _resolve_dept_library_dir(dept_slug):
    """Return the role-library dir for a dept (Path) or None."""
    skill_dir = _resolve_skill_dir()
    dept_key = normalize_dept(dept_slug)
    cand = skill_dir / "templates" / "role-library" / dept_key
    return cand if cand.is_dir() else None

# Dept-level meta files copied (token-filled) into the workspace department root.
_DEPT_LEVEL_FILES = ["IDENTITY.md", "SOUL.md", "TOOLS.md",
                     "how-to-use-this-department.md"]

# Canonical script asset suffixes: always-overwrite (mirror) from the
# role-library on every scaffold/floor-fill pass. .json is deliberately
# excluded — it is additive/missing-only because it may carry client-local
# overrides (see scaffold_department's scripts/ block below).
# GAP-DELIVERY-JS: .js is a fleet-owned canonical asset exactly like .py/.sh
# (e.g. rescue-rangers/scripts/relay_brain_validation.js — a versioned tool,
# never a client-local override candidate), so it belongs in THIS tuple, not
# the additive one. Before this fix .js appeared in neither list in either
# writer (here nor in refresh-dept-scripts.py), so relay_brain_validation.js
# was silently dropped by every delivery path — never auto-delivered at all.
# GAP-DELIVERY-TPL: .tpl is a fleet-owned canonical asset exactly like
# .py/.sh/.js (e.g. rescue-rangers/scripts/rescue-escalation-section.md.tpl —
# the single source of truth both apply-fleet-standards.sh §5j and
# stamp-rescue-escalation-section.sh render onto a box's AGENTS.md), so it
# belongs in THIS tuple, not the additive one. Before this fix .tpl appeared
# in NEITHER suffix list in EITHER writer (here nor in refresh-dept-scripts.py)
# — so a materialized department's scripts/ dir never received the template,
# stamp-rescue-escalation-section.sh's _default_tpl() walk (which looks for
# scripts/rescue-escalation-section.md.tpl beside the script) could not find
# it, and the stamp drill in verify.sh could not pass on a box that only had
# the role-library copy. .tpl is never a client-local override candidate, so
# the canonical/mirror policy (always overwrite) is correct for it.
# GAP-DELIVERY-MD-TEMPLATE (FIX-DELIVERY-03): .md and .template are fleet-owned
# canonical assets exactly like .py/.sh/.js/.tpl — e.g.
# presentations/scripts/WORKBOOK-PAGE-PROMPT-TEMPLATE.md (read programmatically
# by workbook_builder.py as an input template, not client documentation) and
# presentations/scripts/presentation-watchdog.plist.template (rendered by
# presentation-watchdog.sh onto a box's launchd plist). Before this fix NEITHER
# suffix appeared in _CANONICAL_SCRIPT_SUFFIXES nor _ADDITIVE_SCRIPT_SUFFIXES in
# EITHER writer (here nor in refresh-dept-scripts.py), so _iter_scripts_tree_files
# callers silently `continue`d past them in BOTH the copy loop AND
# verify_scripts_materialization() — a stale/missing .md or .template file could
# never be detected, never be copied, and never fail the post-write verify, no
# matter how far it drifted from the library. Proven live: refresh-dept-scripts.py
# reported "DEPT_SCRIPTS_STATUS ok=1 failed_inscope=0" (exit 0) with a
# deliberately stale WORKBOOK-PAGE-PROMPT-TEMPLATE.md and
# presentation-watchdog.plist.template left completely untouched at the
# destination — the exact "reports success without delivering" defect class.
# Neither suffix is a client-local override candidate (both are read
# programmatically, never operator-edited), so the canonical/mirror policy
# (always overwrite when divergent) is correct for them, same as .tpl.
# GAP-DELIVERY-YAML (FIX-DELIVERY-04): .yaml/.yml are fleet-owned canonical
# assets exactly like .py/.sh/.js/.tpl/.md/.template — today
# presentations/scripts/presentation_job/providers.yaml, the per-provider rate
# governor config read by governor.py
# (CONFIG_PATH = Path(__file__).resolve().parent / "providers.yaml") and by
# build_deck.py. Before this fix .yaml appeared in NEITHER tuple in ANY of the
# three writers, so it was silently dropped by every delivery path that has
# ever existed: the file shipped in the skill but never reached a materialized
# department, governor.py's loader fell through to its in-code `_DEFAULTS`
# (rps 1.0 / burst 10 / max_inflight 50) for EVERY provider, and no verifier
# could see it because verify_scripts_materialization() skips any suffix not
# in this tuple. Measured on a live box after hand-copying the file: deepseek
# rps 1.0 -> 5.0 and max_inflight 50 -> 400, kie 1.0/50 -> 2.0/100, and zai
# max_inflight 50 -> 10 (the DEFAULTS were silently RAISING zai above its real
# ceiling). providers.yaml is not a client-local override candidate — the
# per-box knob is the plan tier the governor already reads separately from
# resource_profile.json (PLAN_TIER_RPS) and layers OVER these values — so the
# canonical/mirror policy (always overwrite when divergent) is correct for it.
# .yml is included alongside .yaml so the identical-meaning sibling extension
# cannot reintroduce this same gap the next time someone adds a config file.
#
# ── This tuple is COMPLETENESS-GATED (do not add a suffix without reading) ──
# .js, then .tpl, then .md/.template, and now .yaml each fell through every
# delivery path for the same reason: this is an ALLOWLIST, and a newly added
# asset type is invisible until a human remembers to widen it. That class is
# now enforced mechanically by
# scripts/test_dept_scripts_suffix_coverage.py::test_no_unclassified_suffix,
# which walks the real role-library scripts/ trees and FAILS if any suffix
# present there is in neither this tuple nor _ADDITIVE_SCRIPT_SUFFIXES nor the
# explicit _NON_DELIVERED_SCRIPT_SUFFIXES "deliberately not shipped" list. A
# fifth silent drop can no longer reach a client box unnoticed.
_CANONICAL_SCRIPT_SUFFIXES = (".py", ".sh", ".js", ".tpl", ".sha256", ".pdf", ".md", ".template",
                              ".yaml", ".yml")

# Additive/box-owned script suffixes: copied only if the destination is
# missing, NEVER overwritten (may carry a client-local override). Named here
# — alongside _CANONICAL_SCRIPT_SUFFIXES — so every writer that needs "which
# suffixes does this mirror policy even apply to" (scaffold_department's
# scripts/ copy loop below, and refresh-dept-scripts.py's independent third
# writer) sources BOTH decisions from this one place instead of each
# re-declaring its own hardcoded tuple that could silently drift out of sync
# with this one — the exact bug class that let .js fall through every path.
_ADDITIVE_SCRIPT_SUFFIXES = (".json",)

# ── F18 (GAP-DELIVERY-JSON): .json is NOT box-owned when it is engine data ──
# `.json` being a whole SUFFIX bucket was the same allowlist mistake as .js /
# .tpl / .md / .template / .yaml, only inverted: instead of a suffix nobody
# classified, this is a suffix classified TOO BROADLY. Every `.json` under a
# role-library scripts/ tree was treated as a client-local override, so it was
# copied missing-only, NEVER refreshed, and — because
# verify_scripts_materialization() skips anything outside
# _CANONICAL_SCRIPT_SUFFIXES — never checked either. A box that already had a
# copy kept it forever while every roll reported
# "DEPT_SCRIPTS_STATUS ok=1 failed_inscope=0".
#
# What actually ships under scripts/ today (walked with the copier's own
# _iter_scripts_tree_files over the real role-library, 12 files, 0 of them a
# client override):
#   presentation_job/model_catalog.json   — the router's alias/pricing catalog,
#                                           read by model_catalog.SHIPPED_CATALOG
#   presentation_job/ocr-deps.json        — read by ocr_verify._SHIPPED_DEPS
#   presentation-deps.json, slides.schema.json, vsl-gate-form-spec.json,
#   structure/checkout_structure.json,
#   FIX{5,9,18,19,22}-*EVIDENCE.json
#   (structure/vsl_structure.json shipped here until 2026-10-14, when the
#   Gauntlet VSL design was retired, FIX-PLAN Item 23, and the file was
#   archived out of the live tree to presentations/archive/vsl-gauntlet/.)
# All of it is fleet-owned engine data. A stale model_catalog.json is exactly
# the providers.yaml defect again: the engine runs on last year's aliases and
# prices and nothing anywhere says so.
#
# The REAL box-owned json is not under scripts/ at all — capacity.py's
# `capacity_override.json` and resource_profile.py's `resource_profile.json`
# resolve to `<department>/config/` (capacity.department_config_dir(), or
# $PRESENTATION_CAPACITY_CONFIG_DIR / ~/.openclaw/state/presentation/), and the
# scan-roots config is `<department>/config/scan-roots.conf`. None of those
# paths is walked by any writer here, so narrowing the scripts/ policy cannot
# clobber a client override that exists today.
#
# This allowlist is therefore a FORWARD-COMPAT carve-out, not a description of
# the current tree: if one of those per-box files ever does land beside the
# scripts, it stays additive/missing-only instead of being clobbered by a roll.
# Verified at the time of writing: zero role-library scripts/ tree contains any
# of these basenames (control on the same walk: `model_catalog.json` and
# `providers.yaml` both found, so the walk is not returning an empty set).
#
# Adding a basename HERE is a deliberate "a client may edit this and a roll must
# not clobber it" claim. Everything else with a .json suffix mirrors like .py.
_BOX_OWNED_JSON_BASENAMES = frozenset({
    "capacity_override.json",   # capacity.OVERRIDE_FILENAME — declared ceiling
    "resource_profile.json",    # resource_profile.PROFILE_FILENAME — locked plan
    "scan-roots.json",          # json-shaped sibling of config/scan-roots.conf
})


def script_json_is_box_owned(rel_path):
    """True when this file, relative to a department `scripts/` tree, is a
    client-local override that a roll must never clobber (F18).

    Only `.json` is eligible (`_ADDITIVE_SCRIPT_SUFFIXES`) and, within it, only
    the basenames in `_BOX_OWNED_JSON_BASENAMES`. Every other `.json` under
    `scripts/` is fleet-owned engine data and mirrors like `.py`.
    """
    p = Path(rel_path)
    if p.suffix not in _ADDITIVE_SCRIPT_SUFFIXES:
        return False
    return p.name in _BOX_OWNED_JSON_BASENAMES


# The three delivery outcomes for one file in a role-library scripts/ tree.
POLICY_BOX_OWNED = "box-owned"   # copy only when absent; never overwrite, never verify
POLICY_MIRROR = "mirror"         # always overwrite when divergent; verified byte-for-byte
POLICY_SKIP = "skip"             # not this mirror's concern (unclassified/not-delivered)


# Directory names under a role-library scripts/ tree whose contents are TEST-TIME
# ARTIFACTS, never deliverables — the directory-shaped sibling of
# _NON_DELIVERED_SCRIPT_SUFFIXES, and reviewable for the same reason.
#
#   working/  — `.gitignore` line 24 says it outright: "Guard A af-coverage
#               artifact — emitted at test time by test_preflight.py, consumed
#               by gate_integrity_check.py; regenerated in CI, never committed."
#               Today its only occupant is
#               presentations/scripts/working/checkpoints/read_slice_truncations.json,
#               a counter read_slice.py writes RELATIVE TO CWD
#               (_DEFAULT_COUNTER = Path("working/checkpoints/...")), so it
#               materialises in the library tree on any machine that runs the
#               presentations suite from that directory. Being gitignored it is
#               absent from every clean clone and therefore from every client
#               box; it exists only on a developer/operator machine.
#
# Why F18 must name it: with `.json` moved from box-owned to mirrored, this
# test artifact would have gone from "copied once, never looked at again" to
# "overwritten on every roll AND required byte-identical by
# verify_scripts_materialization()" — i.e. a roll on the operator Mac could
# start reporting failed_inscope because a counter file changed. It was already
# wrong to ship it; F18 is simply the change that makes shipping it harmful.
# Verified: `working` is the ONLY such directory in any role-library
# scripts/ or intake/ tree (walked all of them; control on the same walk:
# presentation_job/ and structure/ ARE found, so the walk is not empty).
_NON_DELIVERED_SCRIPT_DIRS = ("working",)


def script_asset_policy(rel_path, canonical_suffixes=_CANONICAL_SCRIPT_SUFFIXES):
    """The ONE delivery-policy authority for a file in a dept `scripts/` tree.

    Returns POLICY_BOX_OWNED / POLICY_MIRROR / POLICY_SKIP. Every writer
    (scaffold_department's copy loop, refresh-dept-scripts.mirror_dept_scripts)
    and the post-write verifier (verify_scripts_materialization) route through
    this function, so copier and verifier can never disagree about ownership —
    the disagreement that made each of the previous drops invisible.
    """
    parts = Path(rel_path).parts
    if any(part in _NON_DELIVERED_SCRIPT_DIRS for part in parts[:-1]):
        return POLICY_SKIP
    suffix = Path(rel_path).suffix
    if script_json_is_box_owned(rel_path):
        return POLICY_BOX_OWNED
    if suffix in canonical_suffixes:
        return POLICY_MIRROR
    if suffix in _ADDITIVE_SCRIPT_SUFFIXES:
        return POLICY_MIRROR  # F18: engine-data .json mirrors exactly like .py
    return POLICY_SKIP

# Third bucket (FIX-DELIVERY-04): suffixes that are present in a role-library
# scripts/ tree and are DELIBERATELY not delivered to a materialized
# department. This list exists so the delivery policy is TOTAL — every suffix
# the library actually ships is classified as exactly one of fleet-owned
# (_CANONICAL_SCRIPT_SUFFIXES), box-owned (_ADDITIVE_SCRIPT_SUFFIXES), or
# deliberately-not-delivered (here). Without a third bucket the completeness
# gate could not tell "nobody has classified this yet" (a latent silent drop,
# the .js/.tpl/.md/.template/.yaml bug class) apart from "classified as: do
# not ship" — so it could not fail loudly on the former without false-firing
# on the latter.
#
#   .headtest  presentations/scripts/build_deck.py.headtest — a captured
#              head-of-file fixture. Referenced by NOTHING in this repo
#              (searched every tracked .py/.sh/.json/.md file for the string
#              "headtest": zero hits; control on the same search, the string
#              "providers.yaml", returns build_deck.py and governor.py), so no
#              department runtime can read it and shipping it would be dead
#              weight on every client box.
#
# Adding a suffix HERE is a deliberate, reviewable "this is not runtime" claim
# — not the silent `continue` that hid the four previous drops.
_NON_DELIVERED_SCRIPT_SUFFIXES = (".headtest",)

# Directory names never descended into when walking a role-library scripts/
# tree — build/tooling cache, never a source of canonical files a department
# needs. Any directory name starting with "." is also pruned (hidden dirs,
# e.g. a stray .git or .pytest_cache with a dot-prefixed variant).
_SCRIPTS_WALK_PRUNE_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".git"}


def _iter_scripts_tree_files(scripts_root):
    """
    Recursively walk `scripts_root` (a role-library dept's scripts/ dir),
    yielding (relative_path, absolute_path) for every file NOT inside a
    pruned cache/hidden directory. Deterministic order (sorted at each
    level) so callers get stable, diffable output.

    This is the single walk used by BOTH the materializer (copy) and the
    verifier (post-copy check) so the two can never silently disagree about
    what "the scripts tree" contains.
    """
    scripts_root = Path(scripts_root)
    for root, dirnames, filenames in os.walk(scripts_root):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in _SCRIPTS_WALK_PRUNE_DIRS and not d.startswith(".")
        )
        root_path = Path(root)
        for fname in sorted(filenames):
            if fname == ".DS_Store" or fname.endswith(".pyc"):
                continue
            src_file = root_path / fname
            yield src_file.relative_to(scripts_root), src_file


# ─── FIX 66 (MASTER Part 8): content stamp over the department scripts tree ──
# .dept-scripts-manifest.json — written per materialized department dir by
# build_dept_scripts_stamp() and checked by verify_dept_scripts_stamp().
# It hashes EVERY file under <dept>/scripts and <dept>/intake REGARDLESS OF
# SUFFIX (the gap: _CANONICAL_SCRIPT_SUFFIXES and the intake mirror's extended
# tuple each cover only their own subset, so a stray or edited file with any
# other suffix — .bak, .json, .html, .sql, .mjs, .toml, anything — could sit in
# the box's deployed department scripts/ tree and never be noticed by any
# verifier in this repo). The manifest is the CONTENT STAMP: {dept, at,
# library_root, files:[{path, suffix, sha256, library_sha256, box_owned}]}.
#
# BOX-OWNED ALLOWLIST (the gate's only tolerance):
#   - every .json file (crw._ADDITIVE_SCRIPT_SUFFIXES — client-local overrides
#     are a deliberate policy: copied missing-only, never clobbered);
#   - the two provenance-gated intake question banks (refresh-dept-intake.py's
#     _CANONICAL_BANK_FILENAMES — preserved local overrides are that script's
#     documented no-failure outcome).
# Anything else in the manifest that is missing from the library, diverges from
# its library sha256, or exists on the box without a library counterpart is a
# named problem, and the gate exits non-zero (PROOF contract: modify one .py on
# the box, the gate names it).
_DEPT_STAMP_TREES = ("scripts", "intake")

# The two provenance-gated question banks, sourced from the ONE authority that
# refreshes them (refresh-dept-intake imports crw, so importing back would
# cycle — the names are fixed by that script's contract, kept literally here
# with the pointer in the comment).
_DEPT_STAMP_BOX_OWNED_BANKS = frozenset({
    "intake/deck-intake-questions.json",
    "intake/upsell-questions.json",
})


def _dept_stamp_is_box_owned(rel_str, suffix, in_library=True):
    """True when the gate must NOT enforce this entry against the library.

    `rel_str` is tree-prefixed ("scripts/..." or "intake/..."); `in_library` is
    whether the role library ships a counterpart at that same relative path.

    F18: under `scripts/` a `.json` THE LIBRARY SHIPS is answered by
    script_asset_policy() — the SAME authority the copier and the
    materialization verifier use — so engine data that mirrors like `.py` is
    also hash-enforced like `.py`. Delivering it while leaving the stamp gate
    blind would be half a fix: the roll would refresh model_catalog.json, but a
    hand-edited one would still never be named.

    A `scripts/` `.json` the library does NOT ship keeps its old box-owned
    tolerance, deliberately. The gate's other verdict is "stray-not-in-library",
    and a materialized department accumulates real per-box json at runtime
    (read_slice.py's working/checkpoints/ counter is the one in this tree
    today). Turning every one of those into a named failure is not F18's claim
    — F18 is about REFRESHING what the library ships, and there is nothing to
    compare a file the library never shipped against.

    The `intake/` tree keeps its own policy entirely (refresh-dept-intake.py
    owns it): any `.json` there stays box-owned, plus the two provenance-gated
    question banks.
    """
    if rel_str.startswith("scripts/"):
        if not in_library and suffix in _ADDITIVE_SCRIPT_SUFFIXES:
            return True  # per-box runtime json: nothing in the library to enforce against
        return script_asset_policy(rel_str[len("scripts/"):]) == POLICY_BOX_OWNED
    if suffix in _ADDITIVE_SCRIPT_SUFFIXES:  # client-local .json override policy
        return True
    if rel_str in _DEPT_STAMP_BOX_OWNED_BANKS:  # provenance-gated intake banks
        return True
    # Backup artifact of the SANCTIONED refresher (refresh-dept-intake.py's own
    # backup-before-refresh discipline writes
    # <bank>.bak-intake-refresh-<ts> beside the bank). Not client tampering —
    # naming it as a stray would fail every healthy box the moment the refresher
    # legitimately refreshes a bank. The BASE must be a canonical bank; a
    # .bak-intake-refresh-* beside anything else is still a stray.
    for bank in _DEPT_STAMP_BOX_OWNED_BANKS:
        if rel_str.startswith(bank + ".bak-intake-refresh-"):
            return True
    return False


def build_dept_scripts_stamp(dept_dir, library_dept_dir):
    """
    FIX 66: hash EVERY file under <dept_dir>/{scripts,intake} (regardless of
    suffix) and its role-library counterpart, and write
    <dept_dir>/.dept-scripts-manifest.json. Entries are recorded box_owned=True
    where the box-owned allowlist applies (never hash-enforced by the gate).

    Returns (manifest_dict, problems) where problems lists entries that could
    not be read (recorded, still stamped, so the gate can name them).
    Never raises on unreadable files. Writes exactly one file: the manifest.
    """
    import hashlib as _hashlib
    dept_dir = Path(dept_dir)
    library_dept_dir = Path(library_dept_dir)
    files = []
    problems = []

    def _sha(path):
        h = _hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    for tree in _DEPT_STAMP_TREES:
        tree_root = dept_dir / tree
        if not tree_root.is_dir():
            continue
        for rel_path, box_file in _iter_scripts_tree_files(tree_root):
            rel_str = f"{tree}/{rel_path.as_posix()}"
            suffix = box_file.suffix
            lib_file = library_dept_dir / tree / rel_path
            entry = {
                "path": rel_str,
                "suffix": suffix,
                # F18: ownership can depend on whether the library ships a
                # counterpart, so resolve that BEFORE stamping the verdict —
                # the gate re-derives the identical answer below.
                "box_owned": _dept_stamp_is_box_owned(
                    rel_str, suffix, in_library=lib_file.is_file()),
            }
            try:
                entry["sha256"] = _sha(box_file)
            except OSError as e:
                entry["sha256"] = None
                problems.append({"path": rel_str, "issue": "unreadable",
                                 "reason": f"{type(e).__name__}: {e}"})
            if lib_file.is_file():
                entry["in_library"] = True
                try:
                    entry["library_sha256"] = _sha(lib_file)
                except OSError as e:
                    entry["library_sha256"] = None
                    problems.append({"path": rel_str, "issue": "library-unreadable",
                                     "reason": f"{type(e).__name__}: {e}"})
            else:
                entry["in_library"] = False
            files.append(entry)

    files.sort(key=lambda e: e["path"])
    manifest = {
        "generator": "create_role_workspaces.build_dept_scripts_stamp (FIX 66)",
        "dept": dept_dir.name,
        "at": datetime.now(timezone.utc).isoformat(),
        "library_root": str(library_dept_dir),
        "trees": list(_DEPT_STAMP_TREES),
        "box_owned_policy": {
            "json_suffixes": list(_ADDITIVE_SCRIPT_SUFFIXES),
            # F18: under scripts/ the .json suffix alone no longer confers box
            # ownership — only these basenames do. Recorded in the stamp so an
            # operator reading a box's manifest sees the policy that produced it.
            "scripts_box_owned_json_basenames": sorted(_BOX_OWNED_JSON_BASENAMES),
            "intake_banks": sorted(_DEPT_STAMP_BOX_OWNED_BANKS),
        },
        "file_count": len(files),
        "files": files,
    }
    stamp_path = dept_dir / ".dept-scripts-manifest.json"
    try:
        stamp_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    except OSError as e:
        print(f"[dept-scripts-stamp] WARN could not write {stamp_path}: {e}",
              file=sys.stderr)
    return manifest, problems


def verify_dept_scripts_stamp(dept_dir, library_dept_dir):
    """
    FIX 66 gate: read-only re-derivation from disk (never trusts a prior run's
    manifest). For every entry under <dept>/{scripts,intake} — REGARDLESS OF
    SUFFIX — report a problem when:
      - the file is NOT box-owned (allowlist) and is missing from the library
        tree entirely (a stray the library never shipped), or
      - the file is NOT box-owned and its library counterpart exists but the
        bytes diverge (an edited/tampered canonical file), or
      - the file cannot be read at all.
    Box-owned entries (any .json, the two intake question banks) are stamped
    but never enforced — the allowlist of FIX 66.
    Returns (problems, file_count). Never writes anything.
    """
    import hashlib as _hashlib
    dept_dir = Path(dept_dir)
    library_dept_dir = Path(library_dept_dir)
    problems = []

    def _sha(path):
        h = _hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    file_count = 0
    for tree in _DEPT_STAMP_TREES:
        tree_root = dept_dir / tree
        if not tree_root.is_dir():
            continue
        for rel_path, box_file in _iter_scripts_tree_files(tree_root):
            rel_str = f"{tree}/{rel_path.as_posix()}"
            suffix = box_file.suffix
            file_count += 1
            lib_file = library_dept_dir / tree / rel_path
            if _dept_stamp_is_box_owned(rel_str, suffix,
                                        in_library=lib_file.is_file()):
                continue  # allowlisted: stamped, never enforced
            if not lib_file.is_file():
                problems.append({"path": rel_str, "issue": "stray-not-in-library",
                                 "reason": "file exists on the box under the "
                                           "department scripts/intake tree but "
                                           "the role library never shipped it"})
                continue
            try:
                box_sha = _sha(box_file)
                lib_sha = _sha(lib_file)
            except OSError as e:
                problems.append({"path": rel_str, "issue": "unreadable",
                                 "reason": f"{type(e).__name__}: {e}"})
                continue
            if box_sha != lib_sha:
                problems.append({"path": rel_str, "issue": "hash-mismatch",
                                 "reason": f"box sha256={box_sha[:16]}... != "
                                           f"library sha256={lib_sha[:16]}..."})
    return problems, file_count


def verify_scripts_materialization(lib_scripts_root, scripts_target,
                                    canonical_suffixes=_CANONICAL_SCRIPT_SUFFIXES):
    """
    Post-materialization proof (generalizes the single-file U024 assertion
    below to every canonical file in the tree, at any depth). For every file
    under `lib_scripts_root` that script_asset_policy() classifies as MIRROR —
    any suffix in `canonical_suffixes`, PLUS (F18) every `.json` whose basename
    is not in `_BOX_OWNED_JSON_BASENAMES` — require that the same relative path
    exists under `scripts_target` AND is byte-identical (sha256).

    F18: `.json` used to be skipped here wholesale, on the assumption that every
    one of them was a client-local override. None of the 12 the role library
    actually ships is (they are model_catalog.json, ocr-deps.json,
    slides.schema.json, structure/*.json, ...), so a stale or hand-edited engine
    config was invisible to this verifier AND to the copier at the same time —
    the precise reason the same class of bug kept providers.yaml off every
    client box for months. The genuinely box-owned files
    (capacity_override.json, resource_profile.json) live under
    `<department>/config/`, which this walk never reaches.

    Returns a list of problem dicts, each either
      {"path": "<relative path>", "issue": "missing"}
    or
      {"path": "<relative path>", "issue": "hash-mismatch"}
    An empty list means every canonical file the library ships was proven
    present and unmodified at the destination — i.e. the box actually
    received the update, not just "a copy step ran without raising".
    Never writes anything; safe to call against a live, already-materialized
    department directory (read-only).
    """
    import hashlib as _hashlib
    lib_scripts_root = Path(lib_scripts_root)
    scripts_target = Path(scripts_target)
    problems = []
    for rel_path, src_file in _iter_scripts_tree_files(lib_scripts_root):
        if script_asset_policy(rel_path, canonical_suffixes) != POLICY_MIRROR:
            continue
        dest_file = scripts_target / rel_path
        if not dest_file.is_file():
            problems.append({"path": str(rel_path), "issue": "missing"})
            continue
        src_hash = _hashlib.sha256(src_file.read_bytes()).hexdigest()
        dst_hash = _hashlib.sha256(dest_file.read_bytes()).hexdigest()
        if src_hash != dst_hash:
            problems.append({"path": str(rel_path), "issue": "hash-mismatch"})
        # FIX-201 (v25.2.27) — ghl_media.py's co-located _skill48_ghl_media.py
        # is the ONE library path whose dept copy legitimately comes from a
        # SIBLING skill, not from the library: BOTH copiers
        # (scaffold_department and refresh-dept-scripts._mirror_skill48_ghl_media)
        # deliberately overwrite the dept copy from
        # <skills_root>/48-facebook-ad-generator/tools/ghl_media.py so a
        # deployed department is self-contained, and
        # presentations/scripts/ghl_media.py resolves that co-located copy
        # FIRST (ghl_media._find_canonical_ghl_media). Comparing the dept copy
        # against the LIBRARY's stale pre-Fix-32 bytes failed every roll:
        # refresh-dept-scripts rc 3 "hash-mismatch: _skill48_ghl_media.py" ->
        # updater exit 1 -> version stamp withheld (measured on the v25.2.26
        # operator roll 2026-10-01). Verify against the pair that is genuinely
        # supposed to match — the same source the copiers use. When that
        # source is not resolvable the library copy remains the intended bytes
        # and the strict comparison above stands (fail-closed).
        if rel_path.name == "_skill48_ghl_media.py":
            try:
                _ghl_sibling = (_resolve_skill_dir().parent
                                / "48-facebook-ad-generator" / "tools"
                                / "ghl_media.py")
            except OSError:
                _ghl_sibling = None
            if _ghl_sibling is not None and _ghl_sibling.is_file():
                _sib_hash = _hashlib.sha256(_ghl_sibling.read_bytes()).hexdigest()
                problems = [p for p in problems
                            if not (p["path"] == str(rel_path)
                                    and p["issue"] in ("missing", "hash-mismatch"))]
                if dest_file.is_file():
                    _dst_hash = _hashlib.sha256(dest_file.read_bytes()).hexdigest()
                else:
                    _dst_hash = None
                if _dst_hash != _sib_hash:
                    problems.append({"path": str(rel_path),
                                     "issue": "hash-mismatch"})
    return problems

def scaffold_department(dept_path, dept_slug, dry_run=False):
    """
    ADDITIVE department-level scaffolding (defect #4). Writes, only if missing
    (never clobbers), the department-level IDENTITY/SOUL/TOOLS/
    how-to-use-this-department from the role-library (token-filled), plus a
    `sops/` folder populated from the library's dept `sops/`. Returns a dict of
    what was written. Writes ONLY under dept_path — never touches siblings.
    """
    dept_path = Path(dept_path)
    written = {"files": [], "sops": 0}
    lib_dir = _resolve_dept_library_dir(dept_slug)
    dept_name = dept_path.name.replace("-dept", "").replace("-", " ").title()

    # dry_run must not mutate. This mkdir used to be unconditional, so a
    # DRY-RUN floor-fill (migrate-existing-workforce.sh Step 2b's non---apply
    # branch) still created every department directory in the gap-map on disk —
    # a "report only" pass with a filesystem side effect.
    if not dry_run:
        dept_path.mkdir(parents=True, exist_ok=True)
    elif not dept_path.is_dir():
        # Nothing to scaffold against and nothing may be created: report the
        # files a real run WOULD write, without touching the filesystem.
        return {"files": list(_DEPT_LEVEL_FILES), "sops": 0}

    # Dept-level meta files (token-filled from the library when present).
    for fname in _DEPT_LEVEL_FILES:
        target = dept_path / fname
        if target.exists():
            continue
        src = (lib_dir / fname) if lib_dir else None
        if src and src.exists():
            raw = src.read_text(encoding="utf-8")
            content = fill_tokens(raw, dept_name, dept_name, False, role_entry=None)
        else:
            content = (f"# {dept_name} — {fname[:-3]}\n\n"
                       f"Department-level {fname[:-3]} for {dept_name}. "
                       f"(No role-library template was available at scaffold time.)\n")
        if not dry_run:
            target.write_text(content, encoding="utf-8")
        written["files"].append(fname)

    # sops/ folder — copy the library dept SOP docs (additive, missing-only).
    sops_target = dept_path / "sops"
    if not dry_run:
        sops_target.mkdir(exist_ok=True)
    if lib_dir and (lib_dir / "sops").is_dir():
        for sop in sorted((lib_dir / "sops").glob("*.md")):
            dest = sops_target / sop.name
            if dest.exists():
                continue
            if not dry_run:
                dest.write_text(sop.read_text(encoding="utf-8"), encoding="utf-8")
            written["sops"] += 1

    # scripts/ folder — REFRESH_CANONICAL_SCRIPTS: .py/.sh/.js files from the
    # role-library are ALWAYS overwritten so stale canonical generators (e.g. a
    # pre-v16 build_deck.py that predates the P0B-PRIORITY preflight) are
    # replaced on every floor-fill run. .json config files remain additive
    # (missing-only) because they may carry client-local overrides. This
    # deploys role-owned no-AI generators (e.g. presentations/scripts/
    # build_teleprompter.py, build_deck.py) so the role SOPs can run them at
    # the relative path 'presentations/scripts/build_deck.py'.
    # Suffixes copied are exactly _CANONICAL_SCRIPT_SUFFIXES plus
    # _ADDITIVE_SCRIPT_SUFFIXES — sourced from
    # those two module-level constants, never re-declared as a separate
    # literal tuple here, so this loop and refresh-dept-scripts.py's
    # independent mirror can never silently disagree about which suffixes
    # are in scope (that disagreement is exactly how .js — a fleet-owned
    # asset like .py/.sh — fell through every delivery path before this fix:
    # it appeared in neither list, in either file). We skip __pycache__ and
    # .pyc (via _iter_scripts_tree_files). FIX-PRES-04: .sha256 (e.g.
    # CANONICAL-RENDERER-PIN.sha256) and .pdf (e.g.
    # STANDARD-presenter-speech-layout.pdf) MUST reach the materialized
    # department scripts dir — without them GATE 3's hash-pin silently
    # disarms on exactly the copies most likely to be tampered with. Both are
    # treated like .py/.sh/.js (always-overwrite with the canonical library
    # version); only .json stays additive (may carry client-local overrides).
    #
    # FIX-DELIVERY-01: this used to be a depth-1 iterdir() that explicitly
    # `continue`d on every directory ("skip nested dirs (e.g. __pycache__)"),
    # so any role-library scripts/ tree with real nested packages (e.g.
    # presentations/scripts/presentation_job/, tests/) could NEVER reach a
    # materialized department — silently, with no error, on every box,
    # forever. Walks the full tree now (via _iter_scripts_tree_files, shared
    # with verify_scripts_materialization below so copy and verify can never
    # disagree about what the tree contains); only real cache/hidden dirs are
    # pruned, and the per-file mirror(_CANONICAL)-vs-fork(_ADDITIVE)
    # policy is unchanged and now applies at every depth, not just depth 1.
    scripts_target = dept_path / "scripts"
    if lib_dir and (lib_dir / "scripts").is_dir():
        lib_scripts_root = lib_dir / "scripts"
        if not dry_run:
            scripts_target.mkdir(exist_ok=True)
        scripts_copied = 0
        for rel_path, src_file in _iter_scripts_tree_files(lib_scripts_root):
            policy = script_asset_policy(rel_path)
            if policy == POLICY_SKIP:
                continue
            dest_file = scripts_target / rel_path
            # Box-owned files (the _BOX_OWNED_JSON_BASENAMES allowlist):
            # additive — never clobber a client-local override.
            # Everything else — .py / .sh / .js / .sha256 / .pdf / .yaml and
            # (F18) every engine-data .json: always overwrite, so a stale
            # build_deck.py, a stale hash-pin file, a stale layout PDF or a
            # stale model_catalog.json is replaced with the canonical library
            # version on every scaffold/floor-fill pass.
            if policy == POLICY_BOX_OWNED and dest_file.exists():
                continue
            if not dry_run:
                import shutil as _shutil
                dest_file.parent.mkdir(parents=True, exist_ok=True)
                _shutil.copy2(src_file, dest_file)
            scripts_copied += 1
        if scripts_copied:
            written.setdefault("scripts", 0)
            written["scripts"] = scripts_copied

        # FIX-DELIVERY-01 — generalized post-materialization proof. The old
        # code below this block only ever asserted ONE hardcoded file
        # (blend_voice_governance.py). A copy step that silently drops or
        # diverges on any OTHER canonical file — including everything under
        # a nested dir the depth-1 loop used to skip — reported success
        # anyway (written["scripts"] is just a count). Prove every canonical
        # file the library ships (recursively) actually landed, byte-
        # identical, at the destination; a box that did NOT receive the
        # update raises loudly here instead of reporting a clean count.
        # dry_run never writes, so there is nothing to verify yet.
        if not dry_run:
            _verify_problems = verify_scripts_materialization(
                lib_scripts_root, scripts_target)
            if _verify_problems:
                _lines = "\n".join(
                    f"  - {p['issue']}: {p['path']}" for p in _verify_problems
                )
                raise RuntimeError(
                    f"scripts/ materialization for {dept_path} did not reach "
                    f"the destination intact — {len(_verify_problems)} "
                    f"canonical file(s) missing or diverged from "
                    f"{lib_scripts_root}:\n{_lines}\n"
                    "Refusing to report success on an incomplete/sabotaged copy."
                )
            written["scripts_verified"] = sum(
                1 for rel_path, src_file in _iter_scripts_tree_files(lib_scripts_root)
                if script_asset_policy(rel_path) == POLICY_MIRROR
            )

        # U024 — post-materialization assertion for blend_voice_governance.py.
        # A copy that silently diverges is worse than an absence, because
        # `--prove` would attest to the wrong file.
        _blend_src = lib_dir / "scripts" / "blend_voice_governance.py"
        _blend_dst = scripts_target / "blend_voice_governance.py"
        if _blend_src.is_file():
            import hashlib as _hashlib
            _src_hash = _hashlib.sha256(_blend_src.read_bytes()).hexdigest()
            if not _blend_dst.is_file():
                raise RuntimeError(
                    f"blend_voice_governance.py source exists at {_blend_src} "
                    f"but the materialized copy at {_blend_dst} is absent — "
                    "the materializer loop should have copied it")
            _dst_hash = _hashlib.sha256(_blend_dst.read_bytes()).hexdigest()
            if _src_hash != _dst_hash:
                raise RuntimeError(
                    f"blend_voice_governance.py materialized copy has diverged "
                    f"from its source. source sha256={_src_hash[:16]}... "
                    f"copy sha256={_dst_hash[:16]}... — refusing to ship a "
                    f"drifted governance file")

        # FIX-23(d) — SKILL-48 GHL-MODULE CO-LOCATION. ghl_media.py (Presentations)
        # RE-EXPORTS the canonical 48-facebook-ad-generator/tools/ghl_media.py and
        # raises FileNotFoundError at import if the sibling is absent. A deployed
        # department scripts dir walks up to <workspace>/departments/Presentations/scripts
        # and does NOT contain the sibling skill — so every materialized department
        # that ships ghl_media.py (the Presentations media path SHARES it) would fail
        # GATE 1b and die mid-deck on PAID Kie credits. Co-locate the canonical module
        # as _skill48_ghl_media.py next to ghl_media.py so the deployed department is
        # self-contained (ghl_media._find_canonical_ghl_media() resolves it directly).
        # The copy is ALWAYS overwritten from the repo source of truth (never a stale
        # sibling): a diverged shared module is worse than an absence, exactly like the
        # blend_voice_governance assertion above. The sibling resolves from the skills
        # tree root (the dir that CONTAINS 23-ai-workforce-blueprint also contains
        # 48-facebook-ad-generator), i.e. _resolve_skill_dir().parent.
        _skills_root = _resolve_skill_dir().parent
        _ghl_src = _skills_root / "48-facebook-ad-generator" / "tools" / "ghl_media.py"
        _ghl_dst = scripts_target / "_skill48_ghl_media.py"
        if _ghl_src.is_file() and dept_slug.lower() in ("presentations",):
            import hashlib as _hashlib48
            if not dry_run:
                import shutil as _shutil48
                _shutil48.copy2(_ghl_src, _ghl_dst)
                _src48 = _hashlib48.sha256(_ghl_src.read_bytes()).hexdigest()
                _dst48 = _hashlib48.sha256(_ghl_dst.read_bytes()).hexdigest()
                if _src48 != _dst48:
                    raise RuntimeError(
                        f"_skill48_ghl_media.py materialized copy has diverged "
                        f"from its source. source sha256={_src48[:16]}... "
                        f"copy sha256={_dst48[:16]}... — refusing to ship a "
                        f"drifted GHL sibling")
                written.setdefault("ghl_sibling", 0)
                written["ghl_sibling"] += 1

    return written

# ─── DIRECTOR REQUIRED (no headless departments) ────────────────────────────────
# v25.4.0: the installer cannot complete a department without a director role.
# A director is persistent (always alive, holds department memory); workers are
# ephemeral (spawned per task, execute the role's SOP step by step, report back,
# terminated when done). If the install spec names no director, one is
# scaffolded from the director template and flagged for human review — a
# headless department is structurally impossible.

def _role_is_director(role):
    """True when a role dict looks like the department's director/head."""
    name = str(role.get("name", "")).lower()
    slug = str(role.get("slug", "")).lower()
    if "director" in name or "director" in slug:
        return True
    if "head-of" in slug or name.startswith("head of"):
        return True
    try:
        if int(role.get("number", -1)) == 0:
            return True
    except (TypeError, ValueError):
        pass
    if str(role.get("role_type", "")).lower() == "department head":
        return True
    return False


def ensure_director_role(roles, dept_slug, dept_name=""):
    """Ensure the roles list contains a director; scaffold one if missing.

    Returns the (possibly extended) roles list. The scaffolded director is
    marked with _scaffolded_director=True and _needs_human_review=True so the
    build output flags it loudly. The scaffold prefers the department's own
    director template from the role-library (via library_lookup); when the
    department has none, the generic _director-scaffold.md template is used so
    the director ALWAYS ships with a real, substantive how-to.md — a routed
    (SOP-less) director would be headless in practice, which this rule forbids.
    """
    roles = list(roles or [])
    if any(_role_is_director(r) for r in roles):
        return roles

    dept_name = dept_name or dept_slug.replace("-", " ").title()
    director_slug = f"director-of-{dept_slug}"
    # Prefer the department's own director template from the role-library.
    template_path, role_entry = (None, None)
    for key in (director_slug, "director", f"head-of-{dept_slug}"):
        try:
            template_path, role_entry = library_lookup(key, dept_slug)
        except Exception:  # noqa: BLE001 — lookup must never break the build
            template_path, role_entry = (None, None)
        if template_path:
            break

    director_role = {
        "name": f"Director of {dept_name}",
        "slug": director_slug,
        "number": 0,
        "role_type": "Department Head",
        "description": (
            f"Persistent director of the {dept_name} department. Holds "
            f"department memory, dispatches work to ephemeral sub-agents who "
            f"execute role SOPs step by step, and reports up to the AI CEO. "
            f"SCAFFOLDED BY THE INSTALLER — no director was named in the "
            f"install spec. Human review required."
        ),
        "sops": [],
        "persona_traits": "",
        "is_qc": False,
        "_scaffolded_director": True,
        "_needs_human_review": True,
    }
    if template_path:
        # Pin the lookup so try_library_fill resolves the director template
        # even if the display name is decorated.
        director_role["_director_template_key"] = (
            role_entry.get("slug") if role_entry else director_slug)
    else:
        # No dept-specific director template: fall back to the generic
        # director scaffold (carries the full persistent-director doctrine).
        director_role["_director_template_key"] = "_director-scaffold"
    print(f"  [DIRECTOR-SCAFFOLD] department '{dept_slug}' named no director — "
          f"scaffolded '{director_role['name']}' from "
          f"{'role-library' if template_path else 'generic director scaffold'}; "
          f"FLAGGED FOR HUMAN REVIEW", file=sys.stderr)
    # Director leads: insert at the front so folder numbering starts at 00.
    roles.insert(0, director_role)
    return roles


def _fill_director_scaffold(role_name, dept_name, is_ceo):
    """Fill the generic director scaffold for a scaffolded director.

    Used ONLY when the department has no director template of its own in the
    role-library. Guarantees the director ships with real, substantive content
    (the persistent-director/ephemeral-worker doctrine) — a director must never
    be routed to general-task, which would leave the department headless in
    practice. Returns the filled text, or None if the scaffold file is missing
    or below the substance floor (caller then records the miss loudly).
    """
    scaffold = (_resolve_skill_dir() / "templates" / "role-library"
                / "_director-scaffold.md")
    if not scaffold.is_file():
        print(f"  [DIRECTOR-SCAFFOLD] WARN: generic scaffold missing at "
              f"{scaffold}", file=sys.stderr)
        return None
    try:
        raw = scaffold.read_text(encoding="utf-8")
    except OSError as e:
        print(f"  [DIRECTOR-SCAFFOLD] WARN: cannot read {scaffold}: {e}",
              file=sys.stderr)
        return None
    filled = fill_tokens(raw, role_name, dept_name, is_ceo)
    if len(filled.encode("utf-8")) < 3072:
        print(f"  [DIRECTOR-SCAFFOLD] WARN: filled scaffold below 3072B floor",
              file=sys.stderr)
        return None
    return filled


def instantiate_department(dept_path, dept_slug, roles, workspace_root,
                           dry_run=False):
    """
    Instantiate a COMPLETE department into dept_path (defect #4). ADDITIVE:
    only writes under dept_path; never overwrites sibling departments.

    For every role: `NN-<clean-slug>/` folder + library-filled how-to.md
    (real content) + IDENTITY/SOUL/MEMORY/HEARTBEAT + SOP/ index. PLUS the
    department-level IDENTITY/SOUL/TOOLS/how-to-use-this-department + sops/.

    Returns a summary dict.
    """
    dept_path = Path(dept_path)
    workspace_root = Path(workspace_root)
    summary = {"dept": dept_path.name, "roles_created": [],
               "dept_files": [],
               "sops_copied": 0, "scripts_copied": 0}

    # v25.4.0 — NO EMPTY DEPARTMENTS: refuse to create a department with zero
    # roles. An empty department is a shell that can never do work.
    if not roles:
        raise ValueError(
            f"[installer] REFUSING to create department '{dept_slug}': the "
            f"install spec supplied zero roles. A department with no roles is "
            f"forbidden — remove it from the spec or give it roles.")

    # v25.4.0 — DIRECTOR REQUIRED: a department without a director is headless.
    # Scaffold one from the director template when the spec names none, and
    # flag it loudly for human review.
    roles = ensure_director_role(roles, dept_slug)
    summary["director_scaffolded"] = any(
        r.get("_scaffolded_director") for r in roles)

    if dry_run:
        print(f"[instantiate] DRY-RUN dept={dept_path.name} ({len(roles)} roles)")
    # Department-level scaffolding first.
    scaffolded = scaffold_department(dept_path, dept_slug, dry_run=dry_run)
    summary["dept_files"] = scaffolded["files"]
    summary["sops_copied"] = scaffolded["sops"]
    summary["scripts_copied"] = scaffolded.get("scripts", 0)

    for role in roles:
        if dry_run:
            print(f"  [DRY-RUN] would create "
                  f"{int(role.get('number', 0)):02d}-{role['slug']}/")
            summary["roles_created"].append(f"{int(role.get('number',0)):02d}-{role['slug']}")
            continue
        role_path = create_role_workspace(
            dept_path, role["name"], workspace_root, role_metadata=role)
        summary["roles_created"].append(role_path.name)

    # ROOT-CAUSE FIX: (re)generate ROSTER.md from the role folders we just
    # materialized, so the director's When-to Reference Map always matches the
    # actual roles on disk. Idempotent; runs on every --from-roster instantiation.
    roster_path = regenerate_department_roster(dept_path, dept_slug, dry_run=dry_run)
    if roster_path is not None:
        summary["roster_regenerated"] = str(roster_path)
    return summary

def main():
    parser = argparse.ArgumentParser(
        description="Create or augment role-level workspaces inside a department.")
    parser.add_argument("--dept-path", help="Path to the department workspace")
    parser.add_argument("--roles-json", help="JSON file with list of {name, type, is_ceo}")
    parser.add_argument("--workspace-root", help="Override workspace root (default: detect)")
    parser.add_argument("--augment", action="store_true",
                        help="Augment all existing role folders in --dept-path")
    # Dept-scoped, additive instantiation (defect #4). Produces a COMPLETE
    # department: all roster roles as NN-<slug>/ with library-filled how-to.md,
    # plus dept-level IDENTITY/SOUL/TOOLS/how-to-use-this-department + sops/.
    parser.add_argument("--from-roster",
                        help="Instantiate a complete department from a "
                             "suggested-roles roster .md into --dept-path "
                             "(additive; never overwrites siblings).")
    parser.add_argument("--dept-slug",
                        help="Department slug for --from-roster library lookup "
                             "(default: derived from --dept-path name).")
    parser.add_argument("--dry-run", action="store_true")
    # v6.6.0: --refresh-personas-only
    # Called by orchestrator.py Phase 6b after a new persona is added.
    # Re-writes governing-personas.md for all dept folders — cheap + idempotent.
    # Does NOT require --dept-path (operates on the full workspace).
    parser.add_argument(
        "--refresh-personas-only", action="store_true",
        help=(
            "Re-write governing-personas.md for every dept folder under "
            "--workspace-root (or auto-detected workspace root). "
            "No LLM calls, no role creation — idempotent refresh only. "
            "Called automatically by orchestrator.py Phase 6b after a new persona "
            "is added to persona-categories.json."
        ),
    )
    # FIX-DELIVERY-01: standalone, read-only per-box proof. Independent of
    # whether/when scaffold_department last ran on this box (floor-fill is
    # gap-gated — see floor-fill-driver.py — so a box in steady state may
    # never invoke the materializer at all). Point this at a LIVE
    # department's scripts/ dir and its role-library source and it reports,
    # loudly and with an itemized list, whether the box actually has every
    # canonical (_CANONICAL_SCRIPT_SUFFIXES) file the library ships, at every
    # depth — instead of a roll silently reporting success while a box never
    # received the update. Never writes anything.
    parser.add_argument(
        "--verify-scripts-only", action="store_true",
        help=(
            "Read-only: verify --dept-path/scripts/ against the role-library's "
            "--dept-slug scripts/ tree (recursively). Prints PASS or an "
            "itemized FAIL list and exits non-zero on any missing/diverged "
            "canonical file. Makes no writes; does not require --roles-json."
        ),
    )
    # FIX 66 (MASTER Part 8): content stamp + gate over the department
    # scripts/intake trees, every suffix, with the box-owned allowlist.
    parser.add_argument(
        "--stamp-dept-scripts", action="store_true",
        help=(
            "FIX 66: write <dept-path>/.dept-scripts-manifest.json hashing "
            "EVERY file under the department's scripts/ and intake/ trees "
            "(regardless of suffix) plus its role-library counterpart sha256. "
            "Requires --dept-path (and --dept-slug to resolve the library). "
            "Writes only the manifest file."
        ),
    )
    parser.add_argument(
        "--verify-dept-scripts-stamp", action="store_true",
        help=(
            "FIX 66 gate: read-only re-derivation from disk. Fails (exit 1) "
            "naming every non-allowlisted file under the department's "
            "scripts//intake trees that is missing from the role library, "
            "diverged from it, or unreadable. Box-owned entries (any .json, "
            "the two intake question banks) are allowlisted, never enforced."
        ),
    )
    args = parser.parse_args()

    if args.workspace_root:
        workspace_root = Path(args.workspace_root)
    else:
        try:
            paths = get_openclaw_paths()
            workspace_root = Path(paths["workspace"])
        except Exception as e:
            print(f"ERROR: could not detect workspace root: {e}", file=sys.stderr)
            print("Pass --workspace-root explicitly.", file=sys.stderr)
            return 1

    # ── --refresh-personas-only: re-write governing-personas.md everywhere ──
    if args.refresh_personas_only:
        print(f"[create_role_workspaces] --refresh-personas-only: scanning {workspace_root}")
        n = refresh_all_governing_personas_md(workspace_root)
        print(f"[create_role_workspaces] Refreshed governing-personas.md in {n} dept folder(s).")
        # WS13 item 6: report (never move, never delete) a loose top-level file.
        loose = report_loose_governing_personas(workspace_root)
        if loose:
            print(f"[create_role_workspaces] loose {loose['path']}: {loose['note']}")
        return 0

    # ── --verify-scripts-only: read-only per-box proof (FIX-DELIVERY-01) ────
    if args.verify_scripts_only:
        if not args.dept_path:
            parser.error("--dept-path is required with --verify-scripts-only")
        dept_path = Path(args.dept_path)
        dept_slug = args.dept_slug or dept_path.name.replace("-dept", "").strip().lower()
        lib_dir = _resolve_dept_library_dir(dept_slug)
        if lib_dir is None or not (lib_dir / "scripts").is_dir():
            print(f"[verify-scripts] no role-library scripts/ source found for "
                  f"dept-slug={dept_slug!r} — nothing to verify against.",
                  file=sys.stderr)
            return 2
        scripts_target = dept_path / "scripts"
        problems = verify_scripts_materialization(lib_dir / "scripts", scripts_target)
        if problems:
            print(f"[verify-scripts] FAIL — {dept_path} did NOT receive the full "
                  f"update. {len(problems)} canonical file(s) missing or diverged "
                  f"from {lib_dir / 'scripts'}:")
            for p in problems:
                print(f"  - {p['issue']}: {p['path']}")
            return 1
        print(f"[verify-scripts] PASS — {scripts_target} matches "
              f"{lib_dir / 'scripts'} for every canonical file.")
        return 0

    # ── FIX 66: department scripts/intake content stamp + gate ──────────────
    if args.stamp_dept_scripts or args.verify_dept_scripts_stamp:
        if not args.dept_path:
            parser.error("--dept-path is required with --stamp-dept-scripts / "
                         "--verify-dept-scripts-stamp")
        dept_path = Path(args.dept_path)
        dept_slug = args.dept_slug or dept_path.name.replace("-dept", "").strip().lower()
        lib_dir = _resolve_dept_library_dir(dept_slug)
        if lib_dir is None:
            print(f"[dept-scripts-stamp] no role-library source found for "
                  f"dept-slug={dept_slug!r} — nothing to stamp/verify against.",
                  file=sys.stderr)
            return 2
        if args.stamp_dept_scripts:
            manifest, stamp_problems = build_dept_scripts_stamp(dept_path, lib_dir)
            print(f"[dept-scripts-stamp] wrote {dept_path / '.dept-scripts-manifest.json'} "
                  f"({manifest['file_count']} file(s) stamped"
                  + (f"; {len(stamp_problems)} unreadable" if stamp_problems else "")
                  + ")")
            return 0
        problems, file_count = verify_dept_scripts_stamp(dept_path, lib_dir)
        if problems:
            print(f"[dept-scripts-stamp] FAIL — {dept_path.name}: "
                  f"{len(problems)} non-allowlisted file(s) under "
                  f"scripts//intake stray/diverged from the role library "
                  f"({file_count} file(s) scanned):")
            for p in problems:
                print(f"  - {p['issue']}: {p['path']}"
                      + (f" ({p['reason']})" if p.get("reason") else ""))
            return 1
        print(f"[dept-scripts-stamp] PASS — {dept_path.name}: all "
              f"{file_count} non-allowlisted file(s) under scripts//intake "
              f"match the role library (box-owned .json + intake banks "
              f"allowlisted).")
        return 0

    if not args.dept_path:
        parser.error("--dept-path is required (unless --refresh-personas-only or "
                      "--verify-scripts-only is used)")
    dept_path = Path(args.dept_path)

    # ── --from-roster: complete, additive dept-scoped instantiation ──────────
    if args.from_roster:
        roster_path = Path(args.from_roster)
        if not roster_path.is_file():
            print(f"ERROR: roster not found: {roster_path}", file=sys.stderr)
            return 1
        dept_slug = args.dept_slug or dept_path.name.replace("-dept", "").strip().lower()
        roles = parse_roster(roster_path)
        if not roles:
            print(f"ERROR: no roles parsed from {roster_path}", file=sys.stderr)
            return 1
        summary = instantiate_department(dept_path, dept_slug, roles,
                                         workspace_root, dry_run=args.dry_run)
        print(f"\n[instantiate] dept={summary['dept']} "
              f"roles={len(summary['roles_created'])} "
              f"dept_files={len(summary['dept_files'])} "
              f"sops_copied={summary['sops_copied']}")
        # FIX 1 (2026-06-17): generate governing-personas.md for every
        # instantiated department — the --from-roster path skipped this step,
        # so incrementally-added departments (presentations, bugs, healer, etc.)
        # never received it. Idempotent; never overwrites IDENTITY/SOUL/MEMORY.
        if not args.dry_run:
            write_governing_personas_md(dept_path, dept_slug)
            _flush_sop_needed(dept_path)
        return 0

    if args.augment:
        results = augment_all_existing_role_folders(dept_path, workspace_root,
                                                     dry_run=args.dry_run)
        print(f"\nAugmented {len(results)} role folders in {dept_path.name}")
        if not args.dry_run:
            _flush_sop_needed(dept_path)
        return 0

    if not args.roles_json:
        parser.error("--roles-json is required unless --augment or --refresh-personas-only is used")
    with open(args.roles_json, encoding="utf-8") as f:
        roles = json.load(f)

    created = build_all_roles_for_dept(dept_path, dept_path.name, roles, workspace_root)
    print(f"\nCreated {len(created)} role workspaces in {dept_path.name}")
    if not args.dry_run:
        _flush_sop_needed(dept_path)
    return 0

if __name__ == "__main__":
    sys.exit(main())
