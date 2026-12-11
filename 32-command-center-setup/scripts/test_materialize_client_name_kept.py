#!/usr/bin/env python3
"""WS3-a (audit row A16): a name the client set is never overwritten.

`materialize-dept-agents.sh` used to write its own title over ANY existing
`name` on a box that is not converted (main, `:807`:

    if existing.get("name") != name and CORE_HEADS is None:

). The audit found a box where a client had renamed an agent "Tom" and the
update put the shipped title back.

The rule now: write the name only when the current one is empty or absent, or
when it equals the shipped default title for that agent -- ONE list generated
from the shipped table (TEN_LABELS/SPECIALTY_HOME plus pretty_name's
custom-slug rule, and the old C-suite titles in SHIPPED_TITLES), never
a second hand-written copy beside the condition that reads it.

Runs the REAL script against temp boxes built under TMPDIR (Part 0A: nothing is
written outside the lane; HOME points at the temp box). On a GitHub runner,
where there is no drive, it uses RUNNER_TEMP instead (main() gates that on
GITHUB_ACTIONS) so the check this test carries can actually run in CI.

Discriminator vs main: on main the first fixture's "Tom" becomes "Chief
Marketing Officer" and the check fails. On this branch it stays "Tom".

Run: python3 32-command-center-setup/scripts/test_materialize_client_name_kept.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "materialize-dept-agents.sh")

# FIX-A6 supersedes the old C-suite table: marketing (specialty) ships
# "Head Of Marketing & Growth"; an old C-suite default may refresh forward
# to it (guarded by test_materialize_head_of_name_kept.py).
TITLE_MARKETING = "Head Of Marketing & Growth"
TITLE_BRANDING = "Head Of Branding"             # custom slug: Head Of + own words

failures = []


def check(label, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + "%s: %r" % (label, got) + ("" if ok else " (want %r)" % (want,)))
    if not ok:
        failures.append(label)


def build_box(root, entries, slugs):
    box = os.path.join(root, "box")
    ws = os.path.join(box, ".openclaw", "workspace")
    os.makedirs(os.path.join(ws, "departments"), exist_ok=True)
    for slug in slugs:
        os.makedirs(os.path.join(ws, "departments", slug), exist_ok=True)
        with open(os.path.join(ws, "departments", slug, "role-definition.md"), "w") as f:
            f.write("role-definition\n")
    with open(os.path.join(box, ".openclaw", "openclaw.json"), "w") as f:
        json.dump({"agents": {"ownership": "explicit", "entries": entries}}, f)
    with open(os.path.join(ws, ".workforce-build-state.json"), "w") as f:
        # Deliberately NO rosterModel: this is the "unconverted box" of row A16,
        # the one whose :807 branch fired and renamed the client's agent.
        json.dump({"interviewComplete": True, "companySlug": "name-fixture"}, f)
    return box


def run(box, cron_json):
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin"),
        "HOME": box,
        "LANG": os.environ.get("LANG", "C"),
        "TMPDIR": os.environ.get("TMPDIR", tempfile.gettempdir()),
        "OC_CRON_JSON": cron_json,
    }
    p = subprocess.run(["bash", SCRIPT], env=env, capture_output=True, text=True)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def names(box):
    with open(os.path.join(box, ".openclaw", "openclaw.json")) as f:
        cfg = json.load(f)
    return {k: (v or {}).get("name") for k, v in (cfg["agents"].get("entries") or {}).items()}


def main():
    lane_tmp = os.environ.get("TMPDIR", "")
    # Part 0A keeps every run ON THE OPERATOR MAC on the portable drive. A
    # GitHub runner has no such drive: it sets GITHUB_ACTIONS=true and gives
    # the job RUNNER_TEMP. There -- and only there -- the runner's own temp
    # folder is the run root, so the check that carries this fix can actually
    # run in CI instead of refusing on every Linux job. Everywhere else the
    # refusal is byte-for-byte what it was.
    in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
    if not lane_tmp and in_ci:
        lane_tmp = os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()
    # Outside CI the lane must name its own scratch folder through TMPDIR (the
    # portable drive lane folder); the script never falls back to the system
    # temp folder and carries no machine-specific path.
    if not lane_tmp:
        print("TMPDIR must be set to the lane scratch folder outside CI")
        return 2
    root = tempfile.mkdtemp(prefix="ws3a-name-", dir=lane_tmp)
    try:
        cron = os.path.join(root, "cron.json")
        with open(cron, "w") as f:
            f.write("[]")

        # ── Fixture 1: the audit's own case ─────────────────────────────────
        box = build_box(root, {
            "main": {"name": "Main", "workspace": "~/.openclaw/workspace"},
            # the client's own name -- must survive
            "dept-marketing": {"name": "Tom", "workspace": "~/.openclaw/workspace"},
            # no name at all -- must get one
            "dept-branding": {"workspace": "~/.openclaw/workspace"},
        }, ["marketing", "branding"])
        rc, out = run(box, cron)
        check("script exits 0", rc, 0)
        got = names(box)
        check("client name 'Tom' survives", got.get("dept-marketing"), "Tom")
        check("missing name created", got.get("dept-branding"), TITLE_BRANDING)
        check("unrelated agent untouched", got.get("main"), "Main")

        cfg_path = os.path.join(box, ".openclaw", "openclaw.json")
        before = open(cfg_path, "rb").read()
        rc2, _ = run(box, cron)
        check("second run exits 0", rc2, 0)
        check("second run is byte-identical", open(cfg_path, "rb").read(), before)

        # ── Fixture 2: still on the shipped title, a second field changes ───
        # An agent on its shipped title keeps that title (and is not rewritten
        # to something else); a stale workspace still moves. Proves the name
        # rule does not block the other repairs.
        stale = os.path.join(root, "gone-workspace")
        box2 = build_box(os.path.join(root, "b2"), {
            "main": {"name": "Main", "workspace": "~/.openclaw/workspace"},
            "dept-marketing": {"name": TITLE_MARKETING, "workspace": stale},
        }, ["marketing"])
        rc3, _ = run(box2, cron)
        check("second box exits 0", rc3, 0)
        got2 = names(box2)
        check("shipped title is stable", got2.get("dept-marketing"), TITLE_MARKETING)
        ws2 = json.load(open(os.path.join(box2, ".openclaw", "openclaw.json")))[
            "agents"]["entries"]["dept-marketing"]["workspace"]
        check("stale workspace was still repaired", "gone-workspace" in ws2, False)

        # ── Fixture 3: a name that only LOOKS like ours ─────────────────────
        # "Sales Team" was never a shipped title for the sales slug (the shipped
        # forms are "Chief Revenue Officer" and today's "Head Of Sales &
        # Partnerships"). Bare "Sales" is NOT shipped for the sales slug either
        # (main's table title for sales is "Chief Revenue Officer", never the
        # titlecase), so "Sales"/"Sales Team" kept below are the client's.
        box3 = build_box(os.path.join(root, "b3"), {
            "main": {"name": "Main", "workspace": "~/.openclaw/workspace"},
            "dept-sales": {"name": "Sales Team", "workspace": "~/.openclaw/workspace"},
        }, ["sales"])
        rc4, _ = run(box3, cron)
        check("third box exits 0", rc4, 0)
        check("a non-default name is kept", names(box3).get("dept-sales"), "Sales Team")

        # ── Fixture 4: bare titlecase splits by slug (main's table) ─────────
        # branding is outside main's 18-slug PRETTY_NAMES table, so main DID
        # ship bare "Branding" -- ours, refreshes to Head Of. sales is inside
        # the table (main shipped "Chief Revenue Officer"), so bare "Sales"
        # is the client's and is kept.
        box4 = build_box(os.path.join(root, "b4"), {
            "main": {"name": "Main", "workspace": "~/.openclaw/workspace"},
            "dept-branding": {"name": "Branding", "workspace": "~/.openclaw/workspace"},
            "dept-sales": {"name": "Sales", "workspace": "~/.openclaw/workspace"},
        }, ["branding", "sales"])
        rc5, _ = run(box4, cron)
        check("fourth box exits 0", rc5, 0)
        check("main-shipped titlecase 'Branding' refreshed",
              names(box4).get("dept-branding"), "Head Of Branding")
        check("bare 'Sales' kept (never shipped for sales)",
              names(box4).get("dept-sales"), "Sales")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print("")
    if failures:
        print("%d FAILED: %s" % (len(failures), ", ".join(failures)))
        return 1
    print("All WS3-a client-name tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
