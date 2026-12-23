#!/usr/bin/env bash
# Skill 86 (Ultimate Funnel AI) guard.
#
# 1. Runs every test folder under 86-ultimate-funnel-ai/tests/ (folders are found, not listed, so a
#    new feature's tests join the day they land).
# 2. Runs the shared owner approval tests in shared-utils/owner_approval/.
# 3. Runs the read-first guard's own tests (manifest rules always; the full suite whenever the
#    workspace and temp paths have no spaces, which is true on GitHub's Linux runner).
# 4. Runs the F07 checks: the map entry and role slugs, the routing precedence, the seasonal
#    exception, the which-skill table against F01's data file, the stage state and event lists,
#    SOP-00 and the Skill 83 read receipt, the skill paths and storage boundary, the guard's own
#    Linux placement, and the scan of 86-ultimate-funnel-ai/ufa/ for a call to a Mac-only program.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"

(
echo "--- step: Every test folder under 86-ultimate-funnel-ai/tests/"
set -eo pipefail
fg_step='Every test folder under 86-ultimate-funnel-ai/tests/'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill-86-ultimate-funnel: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
folders="$(find 86-ultimate-funnel-ai/tests -type f -name 'test_*.py' -exec dirname {} \; | sort -u)"
[ -n "$folders" ] || { echo "no test folder with test_*.py found under 86-ultimate-funnel-ai/tests"; exit 1; }
count=0
while IFS= read -r folder; do
  [ -n "$folder" ] || continue
  rel="${folder#86-ultimate-funnel-ai/}"
  echo "--- folder: $folder"
  (cd 86-ultimate-funnel-ai && python3 -m unittest discover -s "$rel" -p 'test_*.py' -v)
  count=$((count + 1))
done <<< "$folders"
echo "Skill 86 test folders run: $count"
)

(
echo "--- step: Shared owner approval tests"
set -eo pipefail
fg_step='Shared owner approval tests'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill-86-ultimate-funnel: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
case "$PWD$TMPDIR" in
  *" "*)
    echo "path contains a space: shared owner approval tests skipped here (their temporary script paths are split unquoted by the existing tests); GitHub's Linux path has no spaces and runs them in full"
    ;;
  *)
    python3 -m unittest discover -s shared-utils/owner_approval -p 'test_*.py' -v
    ;;
esac
)

(
echo "--- step: Read-first guard tests"
set -eo pipefail
fg_step='Read-first guard tests'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill-86-ultimate-funnel: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
# Name every test file: Node 22 and 24 run a bare folder name as one file and fail.
guard_tests=()
while IFS= read -r guard_test; do
  [ -z "$guard_test" ] || guard_tests+=("$guard_test")
done <<< "$(find extensions/full-read-guard/test -type f -name '*.test.mjs' | sort)"
[ "${#guard_tests[@]}" -gt 0 ] || { echo "no test file (*.test.mjs) found under extensions/full-read-guard/test"; exit 1; }
case "$PWD$TMPDIR" in
  *" "*)
    echo "path contains a space: skipping the two fixtures that embed an unquoted temp path; GitHub's Linux paths have no spaces and run all 72 tests"
    node --test --test-skip-pattern="recorded-shape events|act-before-read" "${guard_tests[@]}"
    ;;
  *)
    (cd extensions/full-read-guard && node --test "${guard_tests[@]#extensions/full-read-guard/}")
    ;;
esac
)

(
echo "--- step: F07 checks"
set -eo pipefail
fg_step='F07 checks'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill-86-ultimate-funnel: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 - <<'PY'
"""F07 checks. Standard library only. Read-only: reads repository files and prints PASS."""
from __future__ import annotations

import ast
import hashlib
import json
import re
import shlex
import sys
from pathlib import Path

ROOT = Path.cwd()
SKILL = ROOT / "86-ultimate-funnel-ai"


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------------------
# F07-A1: real map structure, role slugs and routing precedence
# ---------------------------------------------------------------------------
MAP_PATH = ROOT / "23-ai-workforce-blueprint" / "skill-department-map.json"
skill_map = load(MAP_PATH)
rows86 = [s for s in skill_map["skills"] if s.get("skill") == "86"]
assert len(rows86) == 1, f"F07-A1: expected exactly one map entry for skill 86, found {len(rows86)}"
entry86 = rows86[0]
assert entry86["slug"] == "ultimate-funnel-ai", entry86.get("slug")
assert entry86["name"] == "ultimate-funnel-ai", entry86.get("name")
assert entry86["client_facing"] is True, "F07-A1: skill 86 must be client_facing"
# F59: the map names the one cluster of the UFA procedures; every page is there and names its one owner.
UFA_PAGES = {
    "funnel-optimization/SOP-UFA-01-CAMPAIGN-SETUP.md": "marketing/funnel-strategist",
    "funnel-optimization/SOP-UFA-02-ADS-AND-PAID-LAUNCH.md": "paid-advertisement/facebook-instagram-ad-run-producer",
    "funnel-optimization/SOP-UFA-03-PAGES-IN-CONVERT-AND-FLOW.md": "web-development/landing-page-specialist",
    "funnel-optimization/SOP-UFA-04-FORMS-TAGS-AND-WORKFLOWS.md": "crm/automation-workflow-specialist",
    "funnel-optimization/SOP-UFA-05-TRACKING-TESTS-AND-WEEKLY-REPORT.md": "marketing/marketing-analytics-specialist",
    "funnel-optimization/SOP-UFA-06-ALERTS-UNDO-AND-RECOVERY.md": "funnels/funnel-qa-conversion-verification-specialist",
    "signature-page-craft/SOP-UFA-07-1-CHOOSE-THE-LOOK.md": "web-development/conversion-rate-optimization-cro-specialist",
    "signature-page-craft/SOP-UFA-07-2-THE-LOOK-AND-REPAIR.md": "web-development/conversion-rate-optimization-cro-specialist",
    "signature-page-craft/SOP-UFA-07-3-VERSION-B-AND-LEARNING.md": "web-development/conversion-rate-optimization-cro-specialist",
    "funnel-optimization/SOP-UFA-07-3-VERSION-B-AND-LEARNING.md": "web-development/conversion-rate-optimization-cro-specialist",
}
bad_pages = [page for page, owner in UFA_PAGES.items()
             if not (ROOT / "universal-sops" / page).is_file()
             or f"**Owner:** {owner}\n" not in (ROOT / "universal-sops" / page).read_text(encoding="utf-8")]
assert entry86.get("execution_sops") == ["funnel-optimization"] and not bad_pages, (
    f"F07-A1: execution_sops {entry86.get('execution_sops')}, UFA pages missing or without their owner: {bad_pages}")

EXPECTED_DEPARTMENTS = ["marketing", "paid-advertisement", "web-development", "funnels", "crm", "graphics"]
assert sorted(entry86.get("departments", [])) == sorted(EXPECTED_DEPARTMENTS), entry86.get("departments")
EXPECTED_ROLES = {
    ("marketing", "funnel-strategist", True),
    ("paid-advertisement", "facebook-instagram-ad-run-producer", False),
    ("marketing", "conversion-copywriter", False),
    ("web-development", "landing-page-specialist", False),
    ("graphics", "ad-creative-specialist", False),
    ("crm", "automation-workflow-specialist", False),
    ("marketing", "marketing-analytics-specialist", False),
    ("web-development", "conversion-rate-optimization-cro-specialist", False),
    ("funnels", "funnel-qa-conversion-verification-specialist", False),
}
got_roles = {(r["dept"], r["slug"], bool(r.get("primary"))) for r in entry86.get("roles", [])}
assert got_roles == EXPECTED_ROLES, f"F07-A1: role bindings differ: {sorted(got_roles)}"
assert sum(1 for r in entry86.get("roles", []) if r.get("primary")) == 1, "F07-A1: exactly one primary role"
EXPECTED_TRIGGERS = [
    "match my ads to pages and test them",
    "fill my class and keep improving the campaign",
    "show which ads brought people who showed up",
    "improve my ad to booking results",
]
assert sorted(entry86.get("intent_triggers", [])) == sorted(EXPECTED_TRIGGERS), entry86.get("intent_triggers")

# The map covers every numbered skill folder on disk and has no duplicates, in numeric order.
nums = [s["skill"] for s in skill_map["skills"]]
assert nums == sorted(nums, key=int), "F07-A1: map skills are not in numeric order"
assert len(nums) == len(set(nums)), "F07-A1: duplicate skill number in the map"
disk_nums = {d.name[:2] for d in ROOT.iterdir() if d.is_dir() and re.match(r"^\d+-", d.name)}
assert disk_nums <= set(nums) and set(nums) <= disk_nums, "F07-A1: map and numbered skill folders differ"

# Every role slug exists in the real role library, in the department it names.
role_index = load(ROOT / "23-ai-workforce-blueprint" / "templates" / "role-library" / "_index.json")
live_depts = set(role_index["departments"])
live_pairs = {(r["dept"], r["slug"]) for r in role_index["roles"]}
for r in entry86["roles"]:
    assert r["dept"] in live_depts, f"F07-A1: unknown department {r['dept']}"
    assert (r["dept"], r["slug"]) in live_pairs, f"F07-A1: orphan role {r['dept']}/{r['slug']}"
    assert r["dept"] in entry86["departments"], f"F07-A1: role dept {r['dept']} missing from departments"

instr_raw = (SKILL / "INSTRUCTIONS.md").read_text(encoding="utf-8")
skill_raw = (SKILL / "SKILL.md").read_text(encoding="utf-8")
install_raw = (SKILL / "INSTALL.md").read_text(encoding="utf-8")
instr = norm(instr_raw).lower()
skill_low = norm(skill_raw).lower()

PRECEDENCE_BOTH = [
    "resolve an existing campaign before creating a new one",
    "seasonal sale exception survives",
    "stays with skill 83",
    "request for ads alone stays with skill 48",
    "focused single page stays with skill 71",
    "multi-step production stays with skill 49",
    "installation stays with skill 6",
    "workflow-only work stays with skill 44",
    "simple page-only request cannot start advertising",
    "never take a specialist's request",
    "respect declined departments",
]
for phrase in PRECEDENCE_BOTH:
    assert phrase in skill_low, f"F07-A1: SKILL.md misses precedence phrase: {phrase!r}"
for phrase in PRECEDENCE_BOTH + [
    "check for a matching run by client, offer, destination and request id",
    "sop-07",
    "may attach without rebuilding",
    "dedicated direct-response stack stays with skill 56",
    "named dependency gap",
    "combined ad-to-result requests route under marketing",
]:
    assert phrase in instr, f"F07-A1: INSTRUCTIONS.md misses precedence phrase: {phrase!r}"

# ---------------------------------------------------------------------------
# F07-A2: the seasonal exception survives, and the new ad-to-result exception sits in SOP-07 Step 1
# ---------------------------------------------------------------------------
SOP07 = (ROOT / "23-ai-workforce-blueprint" / "department-groups" / "leadership-planning"
         / "23-ai-workforce-blueprint" / "master-orchestrator-dept"
         / "SOP-07-Full-Funnel-Build-Orchestration.md")
SOP07_LINK = ROOT / "23-ai-workforce-blueprint" / "master-orchestrator-dept" / "SOP-07-Full-Funnel-Build-Orchestration.md"
SOP00 = (ROOT / "23-ai-workforce-blueprint" / "department-groups" / "leadership-planning"
         / "23-ai-workforce-blueprint" / "master-orchestrator-dept" / "SOP-00-Owner-Task-Routing.md")
SOP00_LINK = ROOT / "23-ai-workforce-blueprint" / "master-orchestrator-dept" / "SOP-00-Owner-Task-Routing.md"
assert SOP07.is_file() and SOP07_LINK.resolve() == SOP07.resolve(), "F07-A8: SOP-07 link does not resolve"
assert SOP00.is_file() and SOP00_LINK.resolve() == SOP00.resolve(), "F07-A8: SOP-00 link does not resolve"
sop07 = SOP07.read_text(encoding="utf-8")
sop00 = SOP00.read_text(encoding="utf-8")

SEASONAL = ("**Seasonal sale launch (Black Friday / holiday sale / launch-week sale) is NOT a P0→P5 funnel request.** "
            "When the owner asks to get a Black Friday or other seasonal sale launch ready (sales page, order form, "
            "upsell, downsell, thank-you page, launch emails and texts), do NOT create the parent funnel epic here. "
            "Route it to the `black-friday-launcher` skill (Skill 83, `83-black-friday-launcher`): the department-map "
            "entry for slug `black-friday-launcher` (`23-ai-workforce-blueprint/skill-department-map.json`) is the "
            "source of truth for its intent triggers and departments, and Skill 83 reads this SOP (a read receipt is "
            "required before it assembles). A request that is a plain full-funnel build with no seasonal sale launch stays here.")
assert SEASONAL in sop07, "F07-A2: the SOP-07 seasonal exception has changed"
assert sop07.count("**Seasonal sale launch") == 1, "F07-A2: expected one seasonal exception in SOP-07"

SOP07_FF_LINES = [
    '- Owner message contains any of: "full funnel," "build me a funnel," "website factory," "sales funnel," "opt-in page + follow-up," "landing page + automation," "funnel + emails," "VSL funnel," "webinar funnel," "lead magnet + sequence."',
    "- Owner message describes a multi-stage conversion flow: top-of-funnel capture → nurture → sales → automation.",
    "- Owner message explicitly names both a page-builder output (landing page, funnel, website) AND a follow-up automation (email sequence, workflow, CRM automation) in the same request.",
    "**If full-funnel intent is detected:** do NOT single-route. Proceed to Step 2. Acknowledge to the owner:",
    "**If intent is ambiguous:** apply standard SOP-00 Step-2 single-department routing. When in doubt, single-route.",
]
for line in SOP07_FF_LINES:
    assert line in sop07, f"F07-A2: SOP-07 full-funnel line changed: {line[:70]!r}"

step1 = sop07.split("## Step 1", 1)[1].split("## Step 2", 1)[0]
assert step1.count("**An ad-to-result campaign request") == 1, "F07-A2: one ad-to-result exception in SOP-07 Step 1"
assert "Skill 86" in step1 and "86-ultimate-funnel-ai/" in step1 and "do NOT create the parent funnel epic here" in step1
assert "83-black-friday-launcher" in step1 and "Black Friday" in step1, "F07-A2: seasonal routing stays in Step 1"
exc_line = next(ln for ln in step1.splitlines() if ln.startswith("**An ad-to-result campaign request"))
assert "ultimate-funnel-ai" in exc_line and "skill 48" in exc_line.lower() and "cannot start advertising" in exc_line.lower()

m83 = [s for s in skill_map["skills"] if s.get("skill") == "83"]
assert len(m83) == 1, "F07-A2: Skill 83 map entry is missing"
assert m83[0]["slug"] == "black-friday-launcher" and m83[0]["departments"] == ["web-development", "funnels", "marketing"]
assert m83[0]["intent_triggers"] == ["build my black friday launch", "run the launcher for my launch", "compose my upsell and downsell pages"]

# The Skill 83 SOP-07 read receipt is re-stamped on the exact bytes and heading count.
receipt = load(ROOT / "83-black-friday-launcher" / "receipts" / "sop-read" / "SOP-07-Full-Funnel-Build-Orchestration.json")
assert receipt.get("sha256") == hashlib.sha256(SOP07.read_bytes()).hexdigest(), "F07-A8: SOP-07 receipt sha256 is stale"
assert receipt.get("read_in_full") is True and receipt.get("reader_session"), "F07-A8: SOP-07 receipt does not prove reading"


def heading_count(text: str) -> int:
    fence = re.compile(r"^\s{0,3}(```|~~~)")
    heading = re.compile(r"^\s{0,3}#{1,6}\s+\S")
    count, fenced = 0, False
    for line in text.splitlines():
        if fence.match(line):
            fenced = not fenced
        elif not fenced and heading.match(line):
            count += 1
    return count


assert receipt.get("sections") == heading_count(sop07), "F07-A8: SOP-07 receipt sections count is stale"

# ---------------------------------------------------------------------------
# F07-A3: a simple page-only request cannot start advertising
# ---------------------------------------------------------------------------
assert "a simple page-only request cannot start advertising" in instr, "F07-A3: page-only rule missing"
assert "cannot start advertising" in exc_line.lower(), "F07-A3: SOP-07 exception misses the page-only rule"
triggers86 = {t.lower() for t in entry86["intent_triggers"]}
for num in ("71", "48", "49", "83"):
    other = [s for s in skill_map["skills"] if s.get("skill") == num][0]
    overlap = triggers86 & {t.lower() for t in other.get("intent_triggers", [])}
    assert not overlap, f"F07-A3: skill 86 shares intent triggers with skill {num}: {sorted(overlap)}"
for page_only in ("build me a landing page", "build my landing page", "landing page", "squeeze page",
                  "build my black friday launch", "make me facebook ads", "make me instagram ads",
                  "signature funnel", "build my funnel"):
    assert page_only not in triggers86, f"F07-A3: skill 86 claims the specialist trigger {page_only!r}"

# ---------------------------------------------------------------------------
# F07-A5: the mode phrases and the exact sentence when the app is not turned on
# ---------------------------------------------------------------------------
EXACT_SENTENCE = "The app is not turned on for you yet. I can do it here."
assert EXACT_SENTENCE in instr_raw, "F07-A5: exact app sentence missing from INSTRUCTIONS.md"
MODE_ROWS = [
    ('"let me drive"', "drive_it_myself"),
    ('"manual mode"', "drive_it_myself"),
    ('"drive it myself"', "drive_it_myself"),
    ('"you do it"', "do_it_for_me"),
    ('"do it for me"', "do_it_for_me"),
]
for phrase, mode in MODE_ROWS:
    matching = [ln for ln in instr_raw.splitlines() if phrase in ln]
    assert len(matching) == 1, f"F07-A5: expected one mode row for {phrase} and {mode}"
    assert "campaign.set_mode" in matching[0] and mode in matching[0] and "campaign in hand" in matching[0], matching[0]
assert "never start a new campaign" in instr, "F07-A5: mode phrases must never start a new campaign"
assert "for the campaign in hand" in instr, "F07-A5: mode phrases must act on the campaign in hand"

# ---------------------------------------------------------------------------
# F07-A6: the which-skill table in INSTRUCTIONS.md equals F01's data file row for row
# ---------------------------------------------------------------------------
def parse_which_skill(text: str):
    start = text.index("<!-- WHICH-SKILL-TABLE:BEGIN -->") + len("<!-- WHICH-SKILL-TABLE:BEGIN -->")
    end = text.index("<!-- END WHICH-SKILL-TABLE -->")
    lines = [ln.strip() for ln in text[start:end].splitlines() if ln.strip()]
    assert len(lines) >= 3, "F07-A6: which-skill table missing"
    assert lines[0].lower() == "| job | what | skill | folder | entry point | features |", lines[0]
    rows = []
    for line in lines[2:]:
        cells = [c.strip() for c in line.strip("|").split("|")]
        assert len(cells) == 6, f"F07-A6: bad table row: {line[:120]}"
        job, what, skill, folder, entry_point, features = cells
        rows.append({
            "job": job,
            "what": what,
            "skill": int(skill),
            "folder": folder,
            "entry_point": entry_point,
            "features": [f.strip() for f in features.split(",") if f.strip()],
        })
    return rows


which_rows = load(SKILL / "ufa" / "core" / "contracts" / "which-skill.json")["rows"]
printed_rows = parse_which_skill(instr_raw)
assert printed_rows == which_rows, (
    "F07-A6: INSTRUCTIONS.md which-skill table differs from ufa/core/contracts/which-skill.json: "
    + repr([(a.get("job"), b.get("job")) for a, b in zip(printed_rows, which_rows) if a != b][:3])
)

# ---------------------------------------------------------------------------
# F07-A7: the SOP-07 exception and the fixed work-order text name no status or event outside the two lists
# ---------------------------------------------------------------------------
common = load(SKILL / "ufa" / "core" / "contracts" / "schemas" / "common.json")
STAGE_STATES = common["$defs"]["stage_state"]["enum"]
assert STAGE_STATES == ["working", "checking", "waiting_on_owner", "failed", "done", "cancelled"], STAGE_STATES
# Command Center's ten card statuses, read in the Command Center at commit 6b46568 (spec, board section).
CC_CARD_STATUSES = ["backlog", "inbox", "planning", "assigned", "pending_dispatch", "in_progress", "review", "testing", "blocked", "done"]
assert len(CC_CARD_STATUSES) == 10
ALLOWED_NAMES = set(STAGE_STATES) | set(CC_CARD_STATUSES)
assert len(set(STAGE_STATES)) == 6 and len(set(CC_CARD_STATUSES)) == 10
assert ALLOWED_NAMES == set(STAGE_STATES) | set(CC_CARD_STATUSES)  # "done" is in both lists, 15 names in all

work_order = instr_raw.split("<!-- WORK-ORDER-TEXT:BEGIN -->", 1)[1].split("<!-- END WORK-ORDER-TEXT -->", 1)[0]
FORBIDDEN_STATUS_OR_EVENT = [
    "waiting_on_dependency", "pending", "queued", "running", "stopped", "waiting", "approved", "verified",
    "complete", "completed", "canceled", "canceled", "in_review", "not_started", "in_progress",
    "task_created", "task_updated", "task_completed", "task_failed", "task_approved", "task_verified",
    "task_deleted", "board_handoff", "handoff_event", "item_blocked", "item_closed", "card_created",
    "card_moved", "stage_changed", "step_event", "step_created", "event_emitted", "board_event",
]
# in_progress is a real card status; it stays allowed. Remove it from the forbidden probe.
FORBIDDEN_STATUS_OR_EVENT = [w for w in FORBIDDEN_STATUS_OR_EVENT if w not in ALLOWED_NAMES]
for label, text in (("SOP-07 ad-to-result exception", exc_line), ("fixed work-order text", work_order)):
    low = text.lower()
    for word in FORBIDDEN_STATUS_OR_EVENT:
        assert not re.search(r"(?<![a-z0-9_])" + re.escape(word) + r"(?![a-z0-9_])", low), (
            f"F07-A7: {label} names {word!r}, which Command Center lacks")
    for token in set(re.findall(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b", low)):
        assert token in ALLOWED_NAMES, f"F07-A7: {label} names the status/event {token!r} outside the two lists"
    assert "event" not in set(re.findall(r"[a-z]+", low)), f"F07-A7: {label} names an event"

for state in STAGE_STATES:
    assert f"`{state}`" in instr_raw, f"F07-A7: stage state {state!r} missing from INSTRUCTIONS.md"
for needle in ("Department:", "Campaign:", "Stage:", "Exact command:", "What finished means:",
               "Register the result file as this card's deliverable."):
    assert needle in work_order, f"F07-A7: fixed work-order text misses {needle!r}"
assert "Task ID:" not in work_order and "@" not in work_order, "F07-A7: fixed work-order text carries a Task ID line or an address"
assert "posted once per stage, never once per step" in instr, "F07-A7: work orders are once per stage"
assert "say go and i will do the next step" in instr

# ---------------------------------------------------------------------------
# F07-A8: SOP-00 carries one routing row and one Step 2 line for Skill 86 and keeps the full-funnel lines
# ---------------------------------------------------------------------------
sop00_lines = sop00.splitlines()
routing_rows = [ln for ln in sop00_lines if ln.lstrip().startswith("|") and "skill 86 `ultimate-funnel-ai`" in ln.lower()
                and "ad-to-result" in ln.lower()]
assert len(routing_rows) == 1, f"F07-A8: expected one SOP-00 routing row for Skill 86, found {len(routing_rows)}"
assert routing_rows[0].rstrip().endswith("`marketing` |"), routing_rows[0]
step2 = sop00.split("### Step 2", 1)[1].split("### Step 3", 1)[0]
step2_lines = [ln for ln in step2.splitlines() if "If ad-to-result intent is detected:" in ln]
assert len(step2_lines) == 1, f"F07-A8: expected one SOP-00 Step 2 line for Skill 86, found {len(step2_lines)}"
assert "Skill 86 `ultimate-funnel-ai`" in step2_lines[0] and "cannot start advertising" in step2_lines[0].lower()

SOP00_FF_LINES = [
    "**Full-funnel / website-factory branch (check FIRST, before single-department routing):**",
    "- Request names both a page/funnel deliverable AND a follow-up automation in the same message (e.g., \"build me a landing page and email follow-up sequence,\" \"create a funnel with workflows,\" \"VSL funnel with automation\").",
    "- Request describes a multi-stage conversion flow: capture → nurture → sales → automation.",
    "- Request uses any of: \"full funnel,\" \"build me a funnel,\" \"sales funnel,\" \"lead magnet + sequence,\" \"funnel + emails,\" \"website factory,\" \"webinar funnel,\" \"opt-in + follow-up.\"",
    "- A single focused page request with NO follow-up automation and NO multi-stage flow (landing, opt-in, squeeze, webinar/event registration, 5-day challenge, booking, lead-generation) is NOT full-funnel intent: single-route it below. Skill 71 `blackceo-signature-page` owns single BlackCEO pages; Skill 49 `signature-funnel` owns multi-step 3/5/7 Signature Funnels.",
    "**If full-funnel intent is detected:** Do NOT single-route. Hand to SOP-07 (Full-Funnel Build Orchestration). SOP-07 creates the parent epic (`task_type: funnel_epic`) and the seven staged child cards (P0, P1, P2, P2e, P3, P4, P5) with `depends_on` edges. Idempotency: carry the parent `idempotency_key` on the epic; derive each child key as `sha256(parent_key + ':' + stage_slug)` so a Telegram retry cannot duplicate the funnel or any stage.",
    "**If intent is ambiguous:** apply single-department routing below. When in doubt, single-route.",
]
for line in SOP00_FF_LINES:
    assert line in sop00, f"F07-A8: SOP-00 full-funnel line changed: {line[:70]!r}"

# The managed CEO execution policy block in SOP-00 is still byte-identical to the canonical POLICY.
policy_src = (ROOT / "shared-utils" / "ceo_execution_policy.py").read_text(encoding="utf-8")
POLICY = None
for node in ast.parse(policy_src).body:
    if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "POLICY" for t in node.targets):
        POLICY = ast.literal_eval(node.value)
assert isinstance(POLICY, str), "F07-A8: canonical POLICY not found"
MARKER, END_MARKER = "<!-- CEO_EXECUTION_POLICY_V4_3 -->", "<!-- END CEO_EXECUTION_POLICY_V4_3 -->"
policy_region = sop00[sop00.index(MARKER) + len(MARKER) + 1:sop00.index(END_MARKER)]
assert policy_region == POLICY, "F07-A8: SOP-00 managed policy block differs from shared-utils/ceo_execution_policy.py"

# ---------------------------------------------------------------------------
# F07-A9: read-first guard entry, INSTALL paths, storage boundary, no Mac-only program in ufa/
# ---------------------------------------------------------------------------
manifest_dir = ROOT / "extensions" / "full-read-guard" / "manifest.d"
manifest_entries = []
for shard in sorted(manifest_dir.glob("*.json")):
    data = load(shard)
    for s in data.get("skills", []):
        manifest_entries.append((shard.name, s))
ours = [(shard, s) for shard, s in manifest_entries if s.get("skill") == "86-ultimate-funnel-ai"]
assert len(ours) == 1, f"F07-A9: expected one read-first guard entry for skill 86, found {len(ours)}"
assert ours[0][0] == "signature.json", f"F07-A9: entry is in {ours[0][0]}, expected signature.json"
ours_entry = ours[0][1]
assert ours_entry.get("depends_on"), "F07-A9: manifest entry needs depends_on"
for dep in ours_entry.get("depends_on", []):
    assert (ROOT / dep / "SKILL.md").is_file(), f"F07-A9: dependency {dep} does not resolve"
skill_files = [p.relative_to(SKILL).as_posix() for p in SKILL.rglob("*") if p.is_file()]
for rule in ours_entry.get("lookup", []):
    glob = rule["glob"] if isinstance(rule, dict) else rule
    if glob == "ufa/**":
        assert any(f.startswith("ufa/") for f in skill_files), "F07-A9: ufa/** lookup matches nothing"
    else:
        assert any(f.startswith(glob.rstrip("*/")) for f in skill_files), f"F07-A9: lookup {glob} matches nothing"

assert "~/.openclaw/skills/" in install_raw, "F07-A9: INSTALL.md misses the Mac skills folder"
assert "/data/.openclaw/skills/" in install_raw, "F07-A9: INSTALL.md misses the server box skills folder"
assert "86-ultimate-funnel-ai/" in install_raw and "/data/.openclaw/" in install_raw
assert "MANDATORY TYP CHECK" in install_raw[:400], "F07-A9: INSTALL.md TYP check block is not at the top"
inst_low = norm(install_raw).lower()
assert "writes outside the skill folder" in inst_low and "workspace folder" in inst_low, "F07-A9: storage boundary missing from INSTALL.md"
assert "writes outside the skill folder" in skill_low and "workspace folder" in skill_low, "F07-A9: storage boundary missing from SKILL.md"


def outside_write_hits(source: str, filename: str):
    """Write calls whose target is a constant outside the skill folder or a run folder."""
    tree = ast.parse(source)
    hits = []
    module_names = {"os", "shutil"}
    for imp in ast.walk(tree):
        if isinstance(imp, ast.Import):
            for alias in imp.names:
                if alias.name.split(".")[0] in ("os", "shutil"):
                    module_names.add(alias.asname or alias.name.split(".")[0])

    def cstr(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        return None

    def suspicious(path: str):
        p = path.strip()
        if not p:
            return False
        if p.startswith("/") or p.startswith("~") or p.startswith("$HOME") or p.startswith("%USERPROFILE%"):
            return True
        if ".." in Path(p).parts or p.startswith("../"):
            return True
        return "/tmp" in p or ".openclaw" in p or ".claude" in p

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        fname = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
        if fname == "open":
            mode = cstr(node.args[1]) if len(node.args) > 1 else None
            for kw in node.keywords:
                if kw.arg == "mode":
                    mode = cstr(kw.value)
            if mode and any(c in mode for c in "wax+"):
                target = cstr(node.args[0]) if node.args else None
                if target and suspicious(target):
                    hits.append((filename, node.lineno, target))
        elif fname in ("write_text", "write_bytes", "mkdir", "touch", "unlink", "rmdir"):
            recv = fn.value if isinstance(fn, ast.Attribute) else None
            target = None
            if isinstance(recv, ast.Call) and recv.args:
                name = recv.func.id if isinstance(recv.func, ast.Name) else getattr(recv.func, "attr", "")
                if name in ("Path", "PurePath", "PosixPath"):
                    target = cstr(recv.args[0])
            for arg in (node.args or [])[:1]:
                target = target or cstr(arg)
            if target and suspicious(target):
                hits.append((filename, node.lineno, target))
        elif fname in ("remove", "unlink", "rename", "replace", "copy", "copyfile", "move", "rmtree", "makedirs"):
            # str.replace(old, new[, count]) is text, never a write; Path.replace(target) takes one
            # target and os.replace(src, dst) is a module call.
            if (fname == "replace" and isinstance(fn, ast.Attribute) and len(node.args) >= 2
                    and not (isinstance(fn.value, ast.Name) and fn.value.id in module_names)):
                continue
            for arg in (node.args or [])[:2]:
                target = cstr(arg)
                if target and suspicious(target):
                    hits.append((filename, node.lineno, target))
    return hits


# Prove the write scanner leaves string replace alone and still catches real writes to constant paths.
assert outside_write_hits('def f(rel):\n    return rel.replace(os.sep, "/")\n', "planted") == [], "F07-A9: str.replace false positive"
assert outside_write_hits('open("/tmp/x", "w")\n', "planted"), "F07-A9: positive control missed open write"
assert outside_write_hits('import os\nos.replace("/tmp/a", "/tmp/b")\n', "planted"), "F07-A9: positive control missed os.replace"
assert outside_write_hits('from pathlib import Path\nPath("x").replace("/tmp/y")\n', "planted"), "F07-A9: positive control missed Path.replace"

ufa_dir = SKILL / "ufa"
py_files = sorted(ufa_dir.rglob("*.py"))
assert py_files, "F07-A10: no engine files under 86-ultimate-funnel-ai/ufa/"
write_hits = []
for path in py_files:
    write_hits += outside_write_hits(path.read_text(encoding="utf-8"), path.relative_to(ROOT).as_posix())
assert not write_hits, f"F07-A9: write outside the skill/workspace folder: {write_hits[:3]}"

MAC_ONLY = {
    "open", "osascript", "pbcopy", "pbpaste", "launchctl", "defaults", "sips", "plutil", "say", "afplay",
    "qlmanage", "mdfind", "mdls", "osacompile", "codesign", "sw_vers", "xcrun", "brew", "hdiutil",
    "diskutil", "networksetup", "scutil", "system_profiler", "textutil", "screencapture", "pmset",
    "softwareupdate", "caffeinate", "ditto", "afconvert", "atsutil", "csrutil",
}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}


def programs_in_command(command: str):
    out = []
    for segment in re.split(r"\|\||&&|[;|&\n]", command):
        try:
            toks = shlex.split(segment)
        except ValueError:
            toks = segment.split()
        i = 0
        while i < len(toks) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[i]):
            i += 1
        while i < len(toks) and toks[i] in {"env", "sudo", "nohup", "exec", "command", "time"}:
            i += 1
        if i >= len(toks):
            continue
        prog = Path(toks[i]).name
        out.append(prog)
        if prog in SHELLS:
            for j, tok in enumerate(toks):
                if tok in ("-c", "-lc", "-ec") and j + 1 < len(toks):
                    out.extend(programs_in_command(toks[j + 1]))
    return out


def mac_only_hits(source: str, filename: str = "<source>"):
    tree = ast.parse(source)
    aliases, direct = {}, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                aliases[a.asname or a.name.split(".")[0]] = a.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            for a in node.names:
                direct[a.asname or a.name] = node.module + "." + a.name

    def dotted(n):
        if isinstance(n, ast.Attribute):
            base = dotted(n.value)
            return f"{base}.{n.attr}" if base else None
        if isinstance(n, ast.Name):
            return aliases.get(n.id, direct.get(n.id, n.id))
        return None

    def is_exec(name):
        if name in {"subprocess.run", "subprocess.Popen", "subprocess.call", "subprocess.check_call",
                    "subprocess.check_output", "subprocess.getoutput", "subprocess.getstatusoutput",
                    "os.system", "os.popen", "asyncio.create_subprocess_exec", "asyncio.create_subprocess_shell",
                    "pty.spawn"}:
            return True
        return bool(name and (name.startswith("os.exec") or name.startswith("os.spawn")
                              or name.startswith("os.posix_spawn") or name.startswith("asyncio.create_subprocess")))

    def from_expr(expr):
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            return programs_in_command(expr.value)
        if isinstance(expr, (ast.List, ast.Tuple)) and expr.elts:
            first = expr.elts[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                out = [Path(first.value).name]
                if Path(first.value).name in SHELLS:
                    vals = [e.value for e in expr.elts[1:] if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                    for j, v in enumerate(vals):
                        if v in ("-c", "-lc", "-ec") and j + 1 < len(vals):
                            out.extend(programs_in_command(vals[j + 1]))
                return out
        return []

    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and is_exec(dotted(node.func) or ""):
            exprs = list(node.args[:2])
            for kw in node.keywords:
                if kw.arg in ("args", "cmd", "command"):
                    exprs.append(kw.value)
            for expr in exprs:
                for prog in from_expr(expr):
                    if prog in MAC_ONLY:
                        hits.append((filename, node.lineno, prog))
    return hits


# Prove the scanner catches planted Mac-only calls and leaves a benign call alone.
assert mac_only_hits('import subprocess\nsubprocess.run(["open", "x"])\n', "planted")
assert mac_only_hits('import os\nos.system("osascript -e 1")\n', "planted")
assert mac_only_hits('import subprocess\nsubprocess.run("pbcopy", shell=True)\n', "planted")
assert mac_only_hits('import subprocess\nsubprocess.run(["python3", "-V"])\n', "clean") == []
mac_hits = []
for path in py_files:
    mac_hits += mac_only_hits(path.read_text(encoding="utf-8"), path.relative_to(ROOT).as_posix())
assert not mac_hits, f"F07-A10: engine file calls a program that exists only on a Mac: {mac_hits[:3]}"

# ---------------------------------------------------------------------------
# F07-A4 and F07-A10: the guard is wired into a suite whose GitHub job runs on Linux, and runs every test folder
# ---------------------------------------------------------------------------
guard_json = load(ROOT / "scripts" / "ci" / "fast-guards.d" / "skill-86-ultimate-funnel.json")
assert guard_json["name"] == "skill-86-ultimate-funnel"
assert guard_json["script"] == "scripts/ci/fast-guards.d/skill-86-ultimate-funnel.sh"
assert guard_json["python311"] is True
assert guard_json["suite"] == "node-skills"
for event in ("push", "pull_request"):
    paths = guard_json["events"][event]["paths"]
    assert "86-ultimate-funnel-ai/**" in paths, f"F07-A10: guard paths for {event} miss the skill folder"
    assert "scripts/ci/fast-guards.d/skill-86-ultimate-funnel.sh" in paths

fast_guards_src = (ROOT / "scripts" / "ci" / "fast_guards.py").read_text(encoding="utf-8")
JOBS = None
for node in ast.parse(fast_guards_src).body:
    if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "JOBS" for t in node.targets):
        JOBS = ast.literal_eval(node.value)
assert isinstance(JOBS, dict), "F07-A10: JOBS table not found in scripts/ci/fast_guards.py"
job_name = next((j for j, suites in JOBS.items() if guard_json["suite"] in suites), None)
assert job_name, f"F07-A10: suite {guard_json['suite']!r} is in no GitHub job"
workflow = (ROOT / ".github" / "workflows" / "fast-guards.yml").read_text(encoding="utf-8")
m = re.search(r"-\s+job:\s*" + re.escape(job_name) + r"\s*\n\s+runner:\s*(\S+)", workflow)
assert m and m.group(1).startswith("ubuntu"), f"F07-A10: job {job_name} does not run on a Linux runner"
assert "python3 scripts/ci/fast_guards.py --job" in workflow

guard_script = (ROOT / "scripts" / "ci" / "fast-guards.d" / "skill-86-ultimate-funnel.sh").read_text(encoding="utf-8")
assert "find 86-ultimate-funnel-ai/tests" in guard_script and "unittest discover" in guard_script, "F07-A4: guard does not find and run every test folder"
test_folders = sorted({p.parent for p in (SKILL / "tests").rglob("test_*.py")}) if (SKILL / "tests").is_dir() else []
assert test_folders, "F07-A4: no test folder under 86-ultimate-funnel-ai/tests/"

print("F07 checks: PASS (A1 map/roles/precedence, A2 seasonal exception, A3 page-only rule, A4 guard test folders, "
      "A5 mode phrases, A6 which-skill table, A7 status/event lists, A8 SOP-00/receipt, A9 manifest/paths/storage, "
      "A10 Linux guard and Mac-only program scan)")
PY
)
