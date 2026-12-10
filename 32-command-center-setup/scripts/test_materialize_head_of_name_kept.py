#!/usr/bin/env python3
"""FIX-A6 + FIX-A16: non-converted boxes say "Head Of <Department>", and a
name the client set is never overwritten on ANY box.

On main the non-converted path wrote C-suite titles (PRETTY_NAMES) and, at
the name guard, overwrote any existing name when CORE_HEADS was None:

    if existing.get("name") != name and CORE_HEADS is None:

So an unconverted box kept "Chief Marketing Officer" / "Head of Web
Development" (order A6 broken there) and an update renamed a client's
agent back (order A16 broken there).

Now: pretty_name() returns "Head Of <label>" (ten-department label for a
ten id or a shipped specialty folder, the folder's own titlecase for a
client-custom folder), and the guard is unconditional -- a set name is
written only when it is empty/absent or still a shipped default title
(today's title, an old C-suite title, or -- for slugs outside main's
18-slug PRETTY_NAMES table only -- the old titlecase). Phase 2
scaffolds IDENTITY.md via scaffold-agent-files.sh write_if_missing (never
appended to), so a second run leaves it byte-identical -- the before/after
proof below asserts that plus the config.

Runs the REAL script against temp boxes under TMPDIR. On main this fails:
"Tom" becomes "Chief Marketing Officer" and a nameless branding agent
becomes "Branding", never a "Head Of ..." title.

Run: python3 32-command-center-setup/scripts/test_materialize_head_of_name_kept.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "materialize-dept-agents.sh")

failures = []


def check(label, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + "%s: %r" % (label, got)
          + ("" if ok else " (want %r)" % (want,)))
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
        # No rosterModel: the unconverted box of orders A6/A16.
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
    in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
    if not lane_tmp and in_ci:
        lane_tmp = os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()
    if not lane_tmp:
        print("TMPDIR must be set to the lane scratch folder outside CI")
        return 2
    root = tempfile.mkdtemp(prefix="fix-a6a16-", dir=lane_tmp)
    try:
        cron = os.path.join(root, "cron.json")
        with open(cron, "w") as f:
            f.write("[]")

        # A16 before/after: custom dept + client names survive both runs,
        # and IDENTITY.md (seeded by run 1) is byte-identical after run 2.
        box = build_box(root, {
            "main": {"name": "Main", "workspace": "~/.openclaw/workspace"},
            "dept-marketing": {"name": "Tom", "workspace": "~/.openclaw/workspace"},
            "dept-branding-dept": {"name": "Maya", "workspace": "~/.openclaw/workspace"},
            "dept-sales": {"workspace": "~/.openclaw/workspace"},
        }, ["marketing", "branding-dept", "sales", "web-development"])
        rc, _out = run(box, cron)
        check("script exits 0", rc, 0)
        got = names(box)
        check("client name 'Tom' survives", got.get("dept-marketing"), "Tom")
        check("custom dept agent name survives", got.get("dept-branding-dept"), "Maya")
        check("nameless specialty gets Head Of home dept",
              got.get("dept-sales"), "Head Of Sales & Partnerships")
        check("new specialty folder gets Head Of home dept",
              got.get("dept-web-development"), "Head Of Technology & Automation")
        check("unrelated agent untouched", got.get("main"), "Main")

        cfg_path = os.path.join(box, ".openclaw", "openclaw.json")
        before_cfg = open(cfg_path, "rb").read()
        ws = os.path.join(box, ".openclaw", "workspace")
        id_paths = []
        for dirpath, _dirs, files in os.walk(ws):
            for fn in files:
                if fn == "IDENTITY.md":
                    id_paths.append(os.path.join(dirpath, fn))
        before_ids = {p: open(p, "rb").read() for p in id_paths}
        check("run 1 scaffolded at least one IDENTITY.md", len(id_paths) >= 1, True)

        rc2, _ = run(box, cron)
        check("second run exits 0", rc2, 0)
        check("second run config byte-identical", open(cfg_path, "rb").read(), before_cfg)
        check("second run IDENTITY.md byte-identical (no append)",
              {p: open(p, "rb").read() for p in id_paths}, before_ids)
        got2 = names(box)
        check("client name 'Tom' survives run 2", got2.get("dept-marketing"), "Tom")

        # A6: a shipped default title moves forward to Head Of; workspace
        # repair still works (the guard must not block other repairs).
        stale = os.path.join(root, "gone-workspace")
        box2 = build_box(os.path.join(root, "b2"), {
            "main": {"name": "Main", "workspace": "~/.openclaw/workspace"},
            "dept-marketing": {"name": "Chief Marketing Officer", "workspace": stale},
        }, ["marketing"])
        rc3, _ = run(box2, cron)
        check("second box exits 0", rc3, 0)
        check("shipped C-suite title refreshed to Head Of",
              names(box2).get("dept-marketing"), "Head Of Marketing & Growth")
        ws2 = json.load(open(os.path.join(box2, ".openclaw", "openclaw.json")))[
            "agents"]["entries"]["dept-marketing"]["workspace"]
        check("stale workspace was still repaired", "gone-workspace" in ws2, False)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print("")
    if failures:
        print("%d FAILED: %s" % (len(failures), ", ".join(failures)))
        return 1
    print("All FIX-A6-A16 head-name tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
