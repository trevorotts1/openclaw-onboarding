#!/usr/bin/env python3
"""answers_to_config.py -- turn the gate's accepted answers into the build's config file.

Reads the gate state (interview-gate-state.json, through interview_gate.py itself),
the live canonical department list, and the owner's recorded department decisions,
then writes the JSON that a non-interactive build consumes
(`build-workforce.py --non-interactive --config-file <this file>`).

Every value comes from an answer or is left empty. This program invents nothing:
no wording is improved, no department is guessed, no value is defaulted to a
plausible-sounding string.

SPECIAL PROCEDURE (I5). A non-empty special_procedure answer is recorded in the
build state at canonicalReconciliation.customSops[<specialty>] -- the specialty
the focus_dept_1 mapping names, else general-task. Up to three titled procedures
are recorded (one list entry each); a single untitled answer is recorded exactly
as one plain string, as before. The build's capture_custom_sops() reads it and
writes <specialty>/owner-procedures.md.

CUSTOM DEPARTMENTS AND OWNER CONTEXT (CUST-C). A non-empty custom_departments
answer is written to the build config as `customDepartments`, one
{name, sentence} per team, up to three; build-workforce.apply_custom_departments()
then routes or creates each one. The answers the interview collects and nothing
else used (best customer, why customers choose the company, customer feeling,
where customers find it, stage, 90-day priority, anything else) go verbatim into
the company settings under one `ownerContext` block. The settings file is only
updated when it already exists (the build writes it); never created here, and no
value is invented for an unanswered question.

TEN DEPARTMENTS (WF-17). The build config also records `departmentGroups`: the
ten committed departments (department-groups.json, emitted as `groups` by
list-canonical-departments.py --json) with the specialties the owner kept under
each. The 22 questions, their order and the registry file are unchanged; the
flat `departments` build map keeps exactly today's shape.

Usage
  answers_to_config.py --state FILE --state-dir DIR --out FILE

Exit codes (interface contract, 01-BUILD-SPEC.md section 2.5)
  0  config written
  3  the gate's complete-check did not pass; nothing written
  1  tooling error (unreadable build state, registry or gate state, naming map or
     department-list script failure, write failure). Never reported as "not complete".

INDUSTRY PACK. When the build state records no industryPack.slug, this program
writes no pack and says so on standard error. record-industry-pack.sh's documented
flags take a blob file (--blob-file) or an already-chosen slug (--slug); none takes
a plain industry string, so the industry answer is never converted into a pack here
and industryPack is never written by hand.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import interview_gate  # noqa: E402  (the gate reads and validates its own state)
import canonical_decline  # noqa: E402  (the one shared owner-decision reader)

# Never an interview decision: build-workforce.load_canonical_floor() filters these
# back out (master-orchestrator is provisioned once, outside the interview, and has
# no decline path), so the buildable, declinable floor is what remains.
NOT_DECLINABLE = ("ceo", "master-orchestrator", "dept-ceo")

# The question whose answer names the team the owner cares about first, and the
# question whose answer is that team's first piece of work.
FOCUS_QUESTION = "focus_dept_1"

# CUST-C: the questions the interview collects and nothing else used. Each becomes
# one key of the company settings' one `ownerContext` block, verbatim. The key
# names are the interview question ids minus the suffix the reader already knows:
# an answered question is recorded, an unanswered one is left out (never "").
OWNER_CONTEXT_KEYS = (
    ("ideal_customer", "bestCustomer"),
    ("unique_differentiator", "whyCustomersChooseYou"),
    ("customer_feeling", "customerFeeling"),
    ("customer_channels", "whereCustomersFindYou"),
    ("business_stage", "businessStage"),
    ("top_priority_90d", "priority90Days"),
    ("anything_else", "anythingElse"),
)

# CUST-C: the custom department question (CUST-A). Up to three titled teams; a
# single untitled team is still one team (its title is then the name the build
# creates under, so it is required by the build path, not here).
CUSTOM_DEPARTMENTS_QUESTION = "custom_departments"
MAX_CUSTOM_ITEMS = 3

# CUST-B: the exact "I removed them all" value the team screen saves (DepartmentBoard's
# CUSTOM_NONE_ANSWER). Matching is case- and trailing-period-insensitive, and the bare
# words "none" / "n/a" are accepted the same way, because the answer can also be typed
# into the chat. None of these is ever a team name.
CUSTOM_NONE_ANSWERS = frozenset({"no custom teams", "none", "n/a"})

# CORE-13: the five goal answers, one key each in the same `ownerContext` block,
# verbatim. requirements 3 and 10: the morning report's recommendations name the
# owner's goals in the owner's words, so the goals have to reach the build.
# An unanswered one is left out, never written empty.
OWNER_GOAL_KEYS = (
    ("revenue_goal_12mo", "salesWin12Months"),
    ("five_year_vision", "fiveYearVision"),
    ("time_drain", "timeDrain"),
    ("biggest_frustration", "biggestFrustration"),
    ("what_you_love", "whatYouLove"),
)

# CORE-13: the optional names question (CORE-11), "Marketing: Tom, Sales: Ana".
# Agent names outlive the interview: a training run can renew a gate state and
# "a write to interviewProgress after completion un-verifies a finished build",
# so the build-state copy is what a rebuilt config reads back -- the same record
# core_roster.py reads. Each line is one name, keyed by the department it names.
NAMES_QUESTION = "agent_names"


def load_build_state(path: Path) -> dict:
    """The build-state object. Absent is {} (no decisions recorded); unreadable is an error."""
    if not path.exists():
        print(f"answers_to_config: no build state at {path}; no department decisions read", file=sys.stderr)
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise interview_gate.GateError(f"build state unreadable ({exc}): {path}")
    if not isinstance(data, dict):
        raise interview_gate.GateError(f"build state is not a JSON object: {path}")
    return data


def canonical_data() -> dict:
    """The live canonical department object from list-canonical-departments.py --json."""
    script = HERE / "list-canonical-departments.py"
    proc = subprocess.run([sys.executable, "-B", str(script), "--json"],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise interview_gate.GateError(
            f"list-canonical-departments.py exited {proc.returncode}: {proc.stderr.strip()[-400:]}")
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        raise interview_gate.GateError(f"list-canonical-departments.py printed no JSON ({exc})")
    if not isinstance(data, dict):
        raise interview_gate.GateError("list-canonical-departments.py printed a non-object")
    return data


def department_ids(data: dict) -> list:
    """The live canonical department ids, in the naming map's order, minus the undeclinable ones."""
    ids = []
    for group in ("mandatory", "universal_primary_vertical"):
        for dept in data.get(group) or []:
            did = str((dept or {}).get("id") or "").strip()
            if did and did not in ids:
                ids.append(did)
    return [d for d in ids if d not in NOT_DECLINABLE]


def department_groups(data: dict, declined: set) -> list:
    """The ten departments with the specialties the owner kept under each.

    The committed department-groups.json decides the ten cards and their
    specialties (list-canonical-departments.py --json emits them as `groups`); a
    specialty the owner provenance-declined is dropped from its card. All ten
    cards are recorded in committed order, even one whose every specialty was
    declined (present with no kept specialties -- the interview's three-state
    card). The record is canonical structure, not an invented answer.
    """
    groups = []
    for group in data.get("groups") or []:
        kept = [s for s in (group.get("specialties") or [])
                if canonical_decline.norm(s) not in declined]
        groups.append({"id": group.get("id"), "label": group.get("label"), "specialties": kept})
    return groups


def record_custom_sop(state: dict, specialty: str, procedure: str) -> dict:
    """Add one owner procedure to canonicalReconciliation.customSops[<specialty>].

    The build's capture_custom_sops() reads this list from the build state and
    writes `<specialty>/owner-procedures.md`; the entry is a plain string, which
    that reader accepts. The procedure is never reworded.
    """
    recon = state.get("canonicalReconciliation")
    if not isinstance(recon, dict):
        recon = {}
    sops = recon.get("customSops")
    if not isinstance(sops, dict):
        sops = {}
    entries = sops.get(specialty)
    if not isinstance(entries, list):
        entries = []
    if procedure not in entries:
        entries.append(procedure)
    sops[specialty] = entries
    recon["customSops"] = sops
    state["canonicalReconciliation"] = recon
    return state

def custom_sop_items(text: str) -> list:
    """The owner's special procedures from one list answer: up to three, verbatim.
    A single line without a colon is the old answer shape, returned exactly as it
    is. Titled items stay whole (the build's reader splits "title: steps" itself)."""
    items = interview_gate.split_items(text)
    if len(items) == 1 and not interview_gate.item_title(items[0]):
        return [items[0]]
    return items[:MAX_CUSTOM_ITEMS]

def custom_departments(text: str) -> list:
    """The owner's missing teams as [{"name", "sentence"}], up to three, verbatim.
    A plain line without a colon is one team whose name is empty (the build routes
    or creates from that line, never from a guess).

    CUST-B: the team screen saves "No custom teams" when the owner removes every
    added team (the gate refuses an empty answer and the transcript is
    append-only). That line means NO teams; passed through, build-workforce would
    use the sentence as a name and create a department called "No custom teams".
    """
    out = []
    for item in interview_gate.split_items(text)[:MAX_CUSTOM_ITEMS]:
        title = interview_gate.item_title(item)
        if title:
            _head, _sep, sentence = item.partition(":")
            out.append({"name": title, "sentence": sentence.strip()})
        elif item.strip().rstrip(".").lower() in CUSTOM_NONE_ANSWERS:
            continue
        else:
            out.append({"name": "", "sentence": item})
    return out

def owner_context(answers: dict) -> dict:
    """The collected-and-unused answers, verbatim; an unanswered question adds no key."""
    block = {}
    for qid, key in OWNER_CONTEXT_KEYS + OWNER_GOAL_KEYS:
        value = (answers.get(qid) or "").strip()
        if value:
            block[key] = value
    return block


def _name_entries(text: str) -> list:
    """"Marketing: Tom, Sales: Ana" -> [(title, name)], one per name.

    Split on lines and commas, then on the first colon. A piece with no colon has
    no department title, so nothing says which agent it names and it is dropped --
    never guessed onto a team. A name longer than the registry's 24 characters is
    cut to 24 here too (the gate already trimmed it; a hand-written state may not).
    """
    out = []
    for line in interview_gate.split_items(text):
        for piece in line.split(","):
            title, sep, name = piece.partition(":")
            title, name = title.strip(), name.strip()[:24].strip()
            if sep and title and name:
                out.append((title, name))
    return out


def _slug(text: str) -> str:
    return "-".join(w for w in "".join(
        c if c.isalnum() else " " for c in (text or "").lower()).split())


def agent_names(text: str, departments: dict, custom_departments_list: list) -> dict:
    """The owner's names as {agent key: given name} (Fable plan 5.2), or {}.

    The key is the department id the name belongs to, `ceo` for the CEO, and
    `custom:<slug>` for a team that is not on the list (the build registers each
    custom department under that same slug). A title that matches no department
    the build will have is dropped: naming an agent that is not built would be a
    record of something that does not exist.
    """
    known = set(departments)
    custom = {_slug(c.get("name") or "") for c in custom_departments_list}
    names = {}
    for title, name in _name_entries(text):
        slug = _slug(title)
        if slug == "ceo":
            names["ceo"] = name
        elif slug in known:
            names[slug] = name
        elif slug in custom:
            names["custom:" + slug] = name
    return names


def live_names(stored, departments: dict, custom_departments_list: list) -> dict:
    """Names carried from an earlier run, minus any whose agent this build will not have.

    A team the owner later declined loses its head, so its name goes too: a name is
    a record of an agent that exists, never of one that does not.
    """
    if not isinstance(stored, dict):
        return {}
    custom = {_slug(c.get("name") or "") for c in custom_departments_list}
    return {k: v for k, v in stored.items() if v and (
        k == "ceo" or k in departments
        or (k.startswith("custom:") and k[len("custom:"):] in custom))}

def write_owner_context(company_dir: Path, block: dict) -> str:
    """Merge `ownerContext` into the company settings file, or return "" when absent.
    Updated, never created: a missing file means the company is not built yet and
    inventing one would fabricate a company record. Other keys are preserved."""
    if not block:
        return ""
    path = Path(company_dir) / "company-config.json"
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise interview_gate.GateError(f"company settings unreadable ({exc}): {path}")
    if not isinstance(data, dict):
        raise interview_gate.GateError(f"company settings is not a JSON object: {path}")
    merged = dict(data.get("ownerContext") or {}) if isinstance(data.get("ownerContext"), dict) else {}
    merged.update(block)
    data["ownerContext"] = merged
    write_json(path, data)
    return str(path)


def write_json(path: Path, data: dict) -> None:
    """Temp file then rename, mode 0600: a reader never sees half a config."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def build_config(state_path: Path, state_dir: Path, out_path: Path) -> tuple:
    """Write the config. Returns (exit code, number of departments)."""
    registry = interview_gate._registry_default(HERE)
    gate = interview_gate.Gate(registry, state_dir)
    rc, report = gate.cmd_complete_check()
    if rc != 0:
        print(f"answers_to_config: interview not complete; nothing written. {json.dumps(report, ensure_ascii=False)}",
              file=sys.stderr)
        return 3, 0

    answers = {qid: (str(entry.get("value", "")) if isinstance(entry, dict) else "")
               for qid, entry in gate.state["answers"].items()}

    def ans(qid: str) -> str:
        return answers.get(qid, "")

    tools = ans("tools_used").replace("|", ", ")
    state = load_build_state(state_path)
    declined = canonical_decline.canonical_decline_set(state)   # normalized ids
    data = canonical_data()

    departments = {}
    for did in department_ids(data):
        if canonical_decline.norm(did) in declined:
            continue
        departments[did] = {"enabled": True, "activities": "", "kpis": "", "tools": tools, "challenges": ""}

    # The ten departments the interview shows, each with the specialties the
    # owner kept under it (declined specialties removed; all ten cards kept).
    groups = department_groups(data, declined)

    # The team the owner named as most important gets the two answers about it.
    spec = (gate.by_id.get(FOCUS_QUESTION) or {}).get("teamFrom") or {}
    focus = (spec.get("map") or {}).get(ans(spec.get("question") or ""), spec.get("default") or "")
    if focus in departments:
        departments[focus]["activities"] = ans(FOCUS_QUESTION)
        departments[focus]["kpis"] = ans("revenue_goal_12mo")

    # The owner's special procedure becomes their own SOP for the team they named
    # first; with no team named, or when the owner declined that team, it goes to
    # general-task (a team that will not be built has no owner-procedures.md).
    # The build's capture_custom_sops() reads build-state
    # canonicalReconciliation.customSops and writes <specialty>/owner-procedures.md.
    # CUST-C: up to three procedures are recorded, one entry each.
    special = ans("special_procedure").strip()
    sop_items = custom_sop_items(special) if special else []
    for item in sop_items:
        record_custom_sop(state, focus if focus in departments else "general-task", item)

    # CUST-C: the teams the owner needs that are not on the list (CUST-A's
    # question), verbatim, in the config the build reads. The build runs
    # net-new-department.py --check-only on each and either routes the sentence
    # to the department it resolves to or creates the team.
    custom_depts = custom_departments(ans(CUSTOM_DEPARTMENTS_QUESTION))

    # CUST-C: the answers the build never read, verbatim, under one settings block.
    # They ride the build state (not this config's leaves, which are answer
    # strings only) and write_company_config_json() puts the block into the
    # company settings; an already-built company gets it written here as well.
    # CORE-13: the five goal answers join the same block.
    owner_block = owner_context(answers)
    if owner_block:
        state["ownerContext"] = {**(state.get("ownerContext") or {}), **owner_block}

    # CORE-13: the owner's names for the CEO and the team leaders, keyed by the
    # department each one names. This run's names are merged over the build
    # state's record so a later rebuild keeps them. No answer, no key: never an
    # empty object.
    new_names = agent_names(ans(NAMES_QUESTION), departments, custom_depts)
    if new_names:
        state["agentNames"] = {**(state.get("agentNames") or {}), **new_names}
    names = live_names(state.get("agentNames"), departments, custom_depts)

    config = {
        "company_name": ans("company_name"),
        "industry": ans("industry"),
        "company_description": ans("what_you_sell"),
        "tools": tools,
        "biggest_challenge": ans("time_drain"),
        "option": "A",
        "departments": departments,
        "departmentGroups": groups,
        "_source": "answers_to_config.py",
        "_answersLog": str(state_dir / interview_gate.LOG_NAME),
    }
    if custom_depts:
        config["customDepartments"] = custom_depts
    if names:
        config["agentNames"] = names

    if not ((state.get("industryPack") or {}).get("slug")):
        print("answers_to_config: the build state records no industryPack.slug. record-industry-pack.sh "
              "takes --blob-file or --slug and has no flag that accepts a plain industry string, so no "
              "pack was recorded and industryPack is not written here. Record the pack with that script "
              "if the build lane needs it.", file=sys.stderr)

    # Persist the recorded procedures, the owner context and the names before the
    # config, so a failed state write leaves no config that silently lost them.
    if sop_items or owner_block or new_names:
        write_json(state_path, state)

    write_json(out_path, config)

    # The company settings file, when the company has already been built once:
    # the same block lands there so the Command Center and the agents read it
    # without a rebuild. An absent settings file is left absent -- the build
    # writes it from the build state's ownerContext (write_company_config_json).
    company_dir = str((state.get("companyRoot") or os.environ.get("ZERO_HUMAN_COMPANY_DIR") or "")).strip()
    settings_path = write_owner_context(Path(company_dir), owner_block) if company_dir else ""
    if owner_block and not settings_path:
        print("answers_to_config: no company settings file yet; ownerContext is recorded in the "
              "build state and the build writes it to company-config.json.", file=sys.stderr)

    print(f"answers_to_config: wrote {len(departments)} departments to {out_path}"
          + (f", {len(custom_depts)} custom department(s)" if custom_depts else "")
          + (f", ownerContext -> {settings_path}" if settings_path else ""))
    return 0, len(departments)


def main() -> int:
    ap = argparse.ArgumentParser(description="Turn interview answers into the build's config file")
    ap.add_argument("--state", required=True, help="the build state file (.workforce-build-state.json)")
    ap.add_argument("--state-dir", help="the company-discovery folder (default: the platform workspace's)")
    ap.add_argument("--out", required=True, help="output config JSON")
    args = ap.parse_args()
    try:
        state_dir = Path(args.state_dir) if args.state_dir else interview_gate.default_state_dir()
        rc, _ = build_config(Path(args.state), state_dir, Path(args.out))
        return rc
    except interview_gate.GateError as exc:
        print(f"answers_to_config: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"answers_to_config: file error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
