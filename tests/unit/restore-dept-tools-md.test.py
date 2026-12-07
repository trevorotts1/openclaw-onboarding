#!/usr/bin/env python3
"""FR2: scripts/restore-dept-tools-md.py undoes OpenClaw doctor's TOOLS.md -> AGENTS.md
merge in department agents, and update-skills.sh runs it.

The fixtures are built by `doctor_merge` below, an independent port of OpenClaw
2026.12.3 dist/doctor-tools-md-migration (mergeToolsMdIntoAgentsMd +
appendWithSpacing + findToolsSection + the legacy-wording rewrite + the archive
naming <agentId>-<sha256>.md). It is written here on its own, not imported from
the script under test, so the script is checked against what doctor does.

Hermetic: every case builds its own <oc-root> in a temp dir; no real box, no
openclaw binary, no network.

    python3 tests/unit/restore-dept-tools-md.test.py
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "restore-dept-tools-md.py"
UPDATE = REPO / "update-skills.sh"
H = "### Local notes (migrated from TOOLS.md)"


def read(p):
    with open(p, encoding="utf-8") as fh:
        return fh.read()


# ---------------------------------------------------------------- doctor port
def _sp(x):
    return "" if x.endswith("\n\n") else ("\n" if x.endswith("\n") else "\n\n")


def _append(e, t, n=""):
    return e + ("" if not e else _sp(e)) + t + ("" if not n else _sp(t)) + n


def _tools_section(text):
    pos, head_end, fence = 0, 0, None
    for line in re.findall(r"[^\n\r  ]*(?:\n|\Z)", text):
        if not line:
            continue
        bare = line.rstrip("\n")
        mo = re.match(r"^\s*(`{3,}|~{3,})", bare)
        mc = re.match(r"^\s*(`{3,}|~{3,})\s*$", bare)
        if mo and fence is None:
            fence = mo.group(1)
        elif mc and fence and mc.group(1)[0] == fence[0] and len(mc.group(1)) >= len(fence):
            fence = None
        elif fence is None:
            m = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", bare)
            if m:
                if head_end and len(m.group(1)) <= 2:
                    return head_end, pos
                if len(m.group(1)) == 2 and m.group(2).strip().lower() == "tools":
                    head_end = pos + len(line)
        pos += len(line)
    return (head_end, len(text)) if head_end else None


LEGACY = ("- Keep environment-specific notes in `TOOLS.md` (notes for skills).",
          "- Keep environment-specific notes in this file's `## Tools` section.")


def _rewrite(text):
    out = text.replace(*LEGACY)
    if out == text:
        return text
    sec = _tools_section(out)
    if not sec or re.search(r"^###\s+Local notes(?:\s|$)", out[sec[0]:sec[1]], re.I | re.M):
        return out
    return out[:sec[0]] + "\n### Local notes\n" + out[sec[0]:]


def doctor_merge(agents, tools):
    n = _rewrite(agents)
    r = n.find(H)
    if r >= 0 and tools in n:
        return n
    ins = tools if r >= 0 else H + "\n\n" + tools
    a = r + 40 if r >= 0 else (_tools_section(n) or (None, None))[1]
    if a is None:
        return _append(n, "## Tools\n\n" + ins)
    return _append(n[:a], ins, n[a:])


def doctor_run(oc_root, agent_id, ws, delete_tools=True):
    """What `openclaw doctor --fix` does to one workspace (archive, merge, unlink)."""
    tp, ap = os.path.join(ws, "TOOLS.md"), os.path.join(ws, "AGENTS.md")
    tools = read(tp)
    sha = hashlib.sha256(tools.encode()).hexdigest()
    bdir = os.path.join(oc_root, "backups", "tools-md-migration")
    os.makedirs(bdir, exist_ok=True)
    bp = os.path.join(bdir, "%s-%s.md" % (re.sub(r"[^A-Za-z0-9._-]+", "-", agent_id), sha))
    with open(bp, "w", encoding="utf-8") as fh:
        fh.write(tools)
    with open(ap, encoding="utf-8") as fh:
        cur = fh.read()
    with open(ap, "w", encoding="utf-8") as fh:
        fh.write(doctor_merge(cur, tools))
    if delete_tools:
        os.unlink(tp)
    return bp


# ---------------------------------------------------------------- fixtures
CANON_AGENTS = (
    "# AGENTS.md\n\nShared rules for every agent.\n\n"
    "## Routing\n\n- route work to the right department\n- " + "x" * 400 + "\n\n"
    "## Tools\n\nSkills provide your tools.\n" + LEGACY[0] + "\n\n"
    "## Durable rules\n\n- never print secrets\n"
)
TOOLS_V1 = "# TOOLS.md\n\n## KIE.ai API\n\n- key name KIE_API_KEY\n- " + "y" * 600 + "\n"
TOOLS_V2 = TOOLS_V1 + "\n## Agnes Image API\n\n- model agnes-2.5-flash\n"


class Box:
    def __init__(self, root):
        self.root = root
        self.oc = os.path.join(root, ".openclaw")
        self.canon = os.path.join(root, "clawd")
        os.makedirs(self.canon)
        self.write(os.path.join(self.canon, "AGENTS.md"), CANON_AGENTS)
        self.write(os.path.join(self.canon, "TOOLS.md"), TOOLS_V2)
        self.entries = {"main": {"workspace": self.canon}}

    @staticmethod
    def write(p, text, mode=0o600):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(p, mode)

    def agent(self, aid, rel, agents=CANON_AGENTS, tools=TOOLS_V2):
        ws = os.path.join(self.oc, rel)
        self.write(os.path.join(ws, "AGENTS.md"), agents)
        self.write(os.path.join(ws, "TOOLS.md"), tools)
        self.write(os.path.join(ws, "IDENTITY.md"), "# %s\n" % aid, 0o644)
        self.entries[aid] = {"workspace": ws}
        return ws

    def save_config(self):
        os.makedirs(self.oc, exist_ok=True)
        with open(os.path.join(self.oc, "openclaw.json"), "w") as fh:
            json.dump({"agents": {"defaults": {"workspace": self.canon}, "entries": self.entries}}, fh)

    def run(self, *args, script=SCRIPT):
        p = subprocess.run([sys.executable, "-I", str(script), "--oc-root", self.oc] + list(args),
                           capture_output=True, text=True, timeout=120)
        return p.returncode, p.stdout + p.stderr


def snapshot(root):
    out = {}
    for d, _, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            st = os.lstat(p)
            with open(p, "rb") as fh:
                digest = hashlib.sha256(fh.read()).hexdigest()
            out[p] = (st.st_ino, st.st_mtime_ns, st.st_size, digest)
    return out


class RestoreDeptToolsMd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fr2-tools-md-")
        self.box = Box(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # 1
    def test_merged_once_tools_deleted_is_restored_and_agents_back_to_canonical(self):
        b = self.box
        ws = b.agent("dept-graphics", "workspace/departments/creative-media/graphics")
        b.save_config()
        doctor_run(b.oc, "dept-graphics", ws)
        self.assertIn(TOOLS_V2, read(ws + "/AGENTS.md"))
        self.assertFalse(os.path.exists(ws + "/TOOLS.md"))
        rc, out = b.run("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(ws + "/AGENTS.md"), CANON_AGENTS)
        self.assertEqual(read(ws + "/TOOLS.md"), TOOLS_V2)
        self.assertEqual(os.stat(ws + "/TOOLS.md").st_mode & 0o777, 0o600)

    # 2
    def test_two_doctor_runs_both_undone_newest_tools_restored(self):
        b = self.box
        agents_no_heading = CANON_AGENTS.replace(LEGACY[0], "- notes live in TOOLS.md")
        b.write(os.path.join(b.canon, "AGENTS.md"), agents_no_heading)
        ws = b.agent("dept-legal", "workspace/departments/finance-legal/legal", agents=agents_no_heading,
                     tools=TOOLS_V1)
        b.save_config()
        doctor_run(b.oc, "dept-legal", ws)
        b.write(ws + "/TOOLS.md", TOOLS_V2)          # next roll copied the new shared TOOLS.md
        time.sleep(0.02)
        doctor_run(b.oc, "dept-legal", ws)            # second doctor run
        merged = read(ws + "/AGENTS.md")
        self.assertIn(TOOLS_V1, merged)
        self.assertIn(TOOLS_V2, merged)
        rc, out = b.run("--apply", "--json")
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(ws + "/AGENTS.md"), agents_no_heading)
        self.assertEqual(read(ws + "/TOOLS.md"), TOOLS_V2)
        self.assertEqual(json.loads(out)["workspaces"][0]["merges_undone"], 2)

    # 3
    def test_tools_present_identical_is_left_alone(self):
        b = self.box
        ws = b.agent("dept-video", "workspace/departments/creative-media/video")
        b.save_config()
        doctor_run(b.oc, "dept-video", ws, delete_tools=False)
        before = os.stat(ws + "/TOOLS.md")
        rc, out = b.run("--apply")
        self.assertEqual(rc, 0, out)
        after = os.stat(ws + "/TOOLS.md")
        self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))
        self.assertEqual(read(ws + "/AGENTS.md"), CANON_AGENTS)

    # 4
    def test_non_template_text_keeps_pre_doctor_content(self):
        b = self.box
        own = CANON_AGENTS + "\n## Department-only rule\n\n- this line exists nowhere else\n"
        ws = b.agent("dept-crm", "workspace/departments/technology-automation/crm", agents=own)
        b.save_config()
        doctor_run(b.oc, "dept-crm", ws)
        rc, out = b.run("--apply", "--json")
        self.assertEqual(rc, 0, out)
        got = read(ws + "/AGENTS.md")
        self.assertEqual(got, _rewrite(own))  # exactly what it was before doctor (doctor's own wording fix kept)
        self.assertIn("this line exists nowhere else", got)
        self.assertNotIn("KIE_API_KEY", got)
        self.assertEqual(read(ws + "/TOOLS.md"), TOOLS_V2)
        self.assertEqual(json.loads(out)["workspaces"][0]["agents_md_basis"], "pre-doctor")

    # 5
    def test_main_and_non_department_agents_are_never_touched(self):
        b = self.box
        buzz = b.agent("fizz", "workspace/buzz/fizz")
        rr = b.agent("rescue-rangers", "workspaces/rescue-rangers")
        b.save_config()
        doctor_run(b.oc, "main", b.canon)
        doctor_run(b.oc, "fizz", buzz)
        doctor_run(b.oc, "rescue-rangers", rr)
        before = snapshot(self.tmp)
        rc, out = b.run("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(snapshot(self.tmp), before, "a non-department or main file changed")

    # 6
    def test_tampered_backup_is_not_trusted(self):
        b = self.box
        ws = b.agent("dept-funnels", "workspace/departments/technology-automation/funnels")
        b.save_config()
        bp = doctor_run(b.oc, "dept-funnels", ws)
        with open(bp, "a", encoding="utf-8") as fh:
            fh.write("tampered\n")
        merged = read(ws + "/AGENTS.md")
        rc, out = b.run("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(ws + "/AGENTS.md"), merged)
        self.assertFalse(os.path.exists(ws + "/TOOLS.md"))

    # 7
    def test_another_agents_backup_is_not_used(self):
        b = self.box
        ws = b.agent("dept-courses", "workspace/departments/operations-delivery/courses")
        b.save_config()
        bp = doctor_run(b.oc, "dept-courses", ws)
        os.rename(bp, bp.replace("dept-courses-", "dept-other-"))
        merged = read(ws + "/AGENTS.md")
        rc, out = b.run("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(ws + "/AGENTS.md"), merged)

    # 8
    def test_different_tools_md_that_lacks_the_notes_is_a_conflict(self):
        b = self.box
        ws = b.agent("dept-billing", "workspace/departments/finance-legal/billing")
        b.save_config()
        doctor_run(b.oc, "dept-billing", ws)
        b.write(os.path.join(b.canon, "TOOLS.md"), "# TOOLS.md\n\nnew shared text\n")
        b.write(ws + "/TOOLS.md", "# TOOLS.md\n\nnew shared text\n")
        merged = read(ws + "/AGENTS.md")
        rc, out = b.run("--apply")
        self.assertEqual(rc, 3, out)
        self.assertIn("conflict", out)
        self.assertEqual(read(ws + "/AGENTS.md"), merged)
        self.assertEqual(read(ws + "/TOOLS.md"), "# TOOLS.md\n\nnew shared text\n")

    # 9 + 10
    def test_check_writes_nothing_and_second_apply_is_a_no_op(self):
        b = self.box
        ws = b.agent("dept-podcast", "workspace/departments/creative-media/podcast")
        b.save_config()
        doctor_run(b.oc, "dept-podcast", ws)
        before = snapshot(self.tmp)
        rc, out = b.run("--check")
        self.assertEqual(rc, 1, out)
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(b.run("--apply")[0], 0)
        after_first = snapshot(self.tmp)
        rc, out = b.run("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(snapshot(self.tmp), after_first, "second run wrote something")
        self.assertEqual(b.run("--check")[0], 0)

    # 11
    def test_no_tools_section_doctor_appended_one(self):
        b = self.box
        plain = "# AGENTS.md\n\n## Routing\n\n- route it\n"
        b.write(os.path.join(b.canon, "AGENTS.md"), plain)
        ws = b.agent("dept-sales", "workspace/departments/sales-partnerships/Sales", agents=plain)
        b.save_config()
        doctor_run(b.oc, "dept-sales", ws)
        self.assertIn("## Tools\n\n" + H, read(ws + "/AGENTS.md"))
        rc, out = b.run("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(read(ws + "/AGENTS.md"), plain)
        self.assertEqual(read(ws + "/TOOLS.md"), TOOLS_V2)

    # 12
    def test_doctor_legacy_wording_rewrite_is_template(self):
        b = self.box
        ws = b.agent("dept-research", "workspace/departments/leadership-planning/research")
        b.save_config()
        doctor_run(b.oc, "dept-research", ws)
        self.assertIn(LEGACY[1], read(ws + "/AGENTS.md"))
        self.assertEqual(b.run("--apply")[0], 0)
        self.assertEqual(read(ws + "/AGENTS.md"), CANON_AGENTS)

    # 13 the inventory reports counts and writes nothing
    def test_inventory(self):
        b = self.box
        ws = b.agent("dept-anthology", "workspace/departments/marketing-growth/anthology")
        b.save_config()
        doctor_run(b.oc, "dept-anthology", ws)
        before = snapshot(self.tmp)
        rc, out = b.run("--inventory")
        self.assertEqual(rc, 0, out)
        doc = json.loads(out)
        row = doc["department_workspaces"][0]
        self.assertEqual((row["migrated_headings"], row["verified_doctor_merges"], row["TOOLS.md"]), (1, 1, None))
        self.assertFalse(row["agents_md_is_canonical"])
        self.assertEqual(snapshot(self.tmp), before)

    # 14 department folder reached through a flat symlink (ten-department layout)
    def test_flat_symlink_workspace_path(self):
        b = self.box
        real = b.agent("dept-audio", "workspace/departments/creative-media/audio")
        link = os.path.join(b.oc, "workspace/departments/audio")
        os.symlink("creative-media/audio", link)
        b.entries["dept-audio"] = {"workspace": link}
        b.save_config()
        doctor_run(b.oc, "dept-audio", link)
        self.assertEqual(b.run("--apply")[0], 0)
        self.assertEqual(read(real + "/AGENTS.md"), CANON_AGENTS)
        self.assertEqual(read(real + "/TOOLS.md"), TOOLS_V2)

    # 15 unreadable config / missing canonical: fail closed, nothing written
    def test_fail_closed_without_canonical(self):
        b = self.box
        ws = b.agent("dept-coaching", "workspace/departments/operations-delivery/coaching")
        b.save_config()
        doctor_run(b.oc, "dept-coaching", ws)
        os.unlink(os.path.join(b.canon, "AGENTS.md"))
        before = snapshot(self.tmp)
        rc, out = b.run("--apply")
        self.assertEqual(rc, 2, out)
        self.assertEqual(snapshot(self.tmp), before)


class MutationProofs(unittest.TestCase):
    """The checks above fail when the guard they rely on is removed."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fr2-mut-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def mutant(self, old, new):
        src = SCRIPT.read_text()
        self.assertIn(old, src)
        p = Path(self.tmp) / "mutant.py"
        p.write_text(src.replace(old, new, 1))
        return p

    def test_without_sha_check_a_tampered_backup_would_be_used(self):
        m = self.mutant('sha256_text(text) != m.group("sha")', "False")
        b = Box(os.path.join(self.tmp, "box"))
        ws = b.agent("dept-funnels", "workspace/departments/technology-automation/funnels")
        b.save_config()
        bp = doctor_run(b.oc, "dept-funnels", ws)
        # rename the archive to a wrong hash: only the sha check stops it
        os.rename(bp, re.sub(r"-[0-9a-f]{64}\.md$", "-" + "0" * 64 + ".md", bp))
        b.run("--apply", script=m)
        self.assertTrue(os.path.exists(ws + "/TOOLS.md"), "mutant should have restored from an unverified archive")
        b2 = Box(os.path.join(self.tmp, "box2"))
        ws2 = b2.agent("dept-funnels", "workspace/departments/technology-automation/funnels")
        b2.save_config()
        bp2 = doctor_run(b2.oc, "dept-funnels", ws2)
        os.rename(bp2, re.sub(r"-[0-9a-f]{64}\.md$", "-" + "0" * 64 + ".md", bp2))
        b2.run("--apply")
        self.assertFalse(os.path.exists(ws2 + "/TOOLS.md"), "real script must refuse the unverified archive")

    def test_without_department_filter_buzz_would_be_rewritten(self):
        m = self.mutant('return "departments" in parts or any(i.startswith("dept-") for i in ids)', "return True")
        b = Box(os.path.join(self.tmp, "box"))
        buzz = b.agent("fizz", "workspace/buzz/fizz")
        b.save_config()
        doctor_run(b.oc, "fizz", buzz)
        merged = read(buzz + "/AGENTS.md")
        b.run("--apply")
        self.assertEqual(read(buzz + "/AGENTS.md"), merged, "real script left fizz alone")
        b.run("--apply", script=m)
        self.assertNotEqual(read(buzz + "/AGENTS.md"), merged, "mutant rewrote a non-department agent")

    def test_without_template_check_department_only_text_would_be_dropped(self):
        m = self.mutant("template_ok, extra = is_template(residue, canon_variants)", "template_ok, extra = True, []")
        own = CANON_AGENTS + "\n## Department-only rule\n\n- keep me\n"
        for script, expect_kept in ((SCRIPT, True), (m, False)):
            b = Box(tempfile.mkdtemp(dir=self.tmp))
            ws = b.agent("dept-crm", "workspace/departments/technology-automation/crm", agents=own)
            b.save_config()
            doctor_run(b.oc, "dept-crm", ws)
            b.run("--apply", script=script)
            self.assertEqual("- keep me" in read(ws + "/AGENTS.md"), expect_kept, str(script))


class UpdaterWiring(unittest.TestCase):
    def test_called_after_departments_step_and_before_unification(self):
        src = UPDATE.read_text()
        main_body = src[src.index("\nmain() {"):]
        i_mig = main_body.index("\n  oc_migrate_departments_to_ten\n")
        i_fr2 = main_body.index("\n  oc_restore_dept_tools_md\n")
        i_lsc = main_body.index("if link_shared_core_files; then")
        self.assertLess(i_mig, i_fr2)
        self.assertLess(i_fr2, i_lsc)

    def test_real_function_restores_a_department(self):
        tmp = tempfile.mkdtemp(prefix="fr2-upd-")
        try:
            home = os.path.join(tmp, "home")
            os.makedirs(home)
            b = Box(home)
            ws = b.agent("dept-graphics", "workspace/departments/creative-media/graphics")
            b.save_config()
            doctor_run(b.oc, "dept-graphics", ws)
            funcs = os.path.join(tmp, "f.sh")
            text = UPDATE.read_text()
            parts = []
            for name in ("oc_resolve_workspace_announced", "oc_restore_dept_tools_md"):
                start = text.index("\n%s() {\n" % name) + 1
                end = text.index("\n}\n", start) + 3
                parts.append(text[start:end])
            Path(funcs).write_text("\n".join(parts))
            env = dict(os.environ, HOME=home, EXTRACTED_DIR=str(REPO), LOG_FILE=os.path.join(tmp, "log"))
            p = subprocess.run(["bash", "-c", "set -euo pipefail; source \"$1\"; oc_restore_dept_tools_md", "x", funcs],
                               capture_output=True, text=True, env=env, timeout=120)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("[tools-md-restore] done", p.stdout)
            self.assertEqual(read(ws + "/AGENTS.md"), CANON_AGENTS)
            self.assertEqual(read(ws + "/TOOLS.md"), TOOLS_V2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
