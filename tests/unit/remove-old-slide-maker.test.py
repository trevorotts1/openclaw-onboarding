#!/usr/bin/env python3
"""An update and a re-install take the retired slide maker's own files off a box, and nothing else.

Runs the real blocks of update-skills.sh and install.sh, cut out by anchors, on scratch folders
only: no network, no box, no real home folder. The old files come from this repo's git history.

  python3 tests/unit/remove-old-slide-maker.test.py
  REPO_UNDER_TEST=<folder>   run the code of another checkout
"""
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent.parent
REPO = Path(os.environ.get("REPO_UNDER_TEST") or HERE)
SKILL = "23-ai-workforce-blueprint"
SCRIPTS = "templates/role-library/presentations/scripts"
OLD_LINKS = "department-groups/creative-media/%s/%s" % (SKILL, SCRIPTS)
OLD = "f975183ff90f7ad0e4e83ab928d43bbef3b51c79"  # the last main commit with the old slide maker
NEW = "f8102a7343930efdc171adadc4725d5983159cb6"
ENGINE = ["presentation_job.py", "work_order_dispatcher.py"] + ["presentation_job/%s.py" % n for n in (
    "__main__", "auto_resume", "autospawn", "dispatcher", "fanout", "heal", "launcher",
    "parallel_prompt_worker", "phases", "supervisor", "width_controller")]
WORK = Path(tempfile.mkdtemp(prefix="old slides "))
UPDATER = (REPO / "update-skills.sh").read_text(encoding="utf-8")
INSTALLER = (REPO / "install.sh").read_text(encoding="utf-8")


def git(*args):
    return subprocess.run(["git", "-C", str(HERE)] + list(args), check=True, stdout=subprocess.PIPE).stdout


GONE = [p.split("/presentations/scripts/")[1] for p in git(
    "diff", "--no-renames", "--diff-filter=D", "--name-only", OLD, NEW, "--", SKILL + "/" + SCRIPTS
).decode().splitlines()]


def plant_old(skill_root, scripts=None):
    """Put the old release's deleted files (and their old-path links) where an old box has them."""
    for where, target in ((SCRIPTS, scripts or skill_root / SCRIPTS), (OLD_LINKS, skill_root and skill_root / OLD_LINKS)):
        if not target:
            continue
        prefix = "%s/%s/" % (SKILL, where)
        tar = tarfile.open(fileobj=io.BytesIO(git("archive", OLD, "--", *[prefix + g for g in GONE])))
        for member in tar.getmembers():
            if member.isdir():
                continue
            out = target / member.name[len(prefix):]
            out.parent.mkdir(parents=True, exist_ok=True)
            if member.issym():
                os.symlink(member.linkname, out)
            else:
                out.write_bytes(tar.extractfile(member).read())


def snapshot(folder):
    return {str(p.relative_to(folder)): (os.readlink(p) if p.is_symlink() else p.read_bytes())
            for p in Path(folder).rglob("*") if p.is_symlink() or p.is_file()}


def cut(text, begin, end):
    start = text.index(begin)
    return text[start:text.index(end, start)]


def bash(script, home, **env):
    full = {"PATH": os.environ["PATH"], "HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": str(WORK)}
    full.update({k: str(v) for k, v in env.items()})
    run = subprocess.run(["bash", "-c", "set -euo pipefail\n" + script], env=full, cwd=str(WORK),
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return run.returncode, run.stdout.decode("utf-8", "replace")


FUNCTION = ""
if "oc_remove_old_slide_maker() {" in UPDATER:
    FUNCTION = cut(UPDATER, "oc_remove_old_slide_maker() {", "\n}\n") + "\n}\n"
STUBS = '_oc_root_dir() { printf %s "$HOME/.openclaw"; }\nLOG_FILE=/dev/null\n' + FUNCTION
MIRROR = cut(UPDATER, '  DEPT_SCRIPTS_REFRESH="$SKILLS_DIR', "\n  # ------")
NOTHING_NEW = cut(UPDATER, "_content_current_exit() {", "\n}\n") + "\n}\n"
RELEASE = WORK / "release"


def setUpModule():
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    for part in ("scripts", SCRIPTS, OLD_LINKS):
        shutil.copytree(REPO / SKILL / part, RELEASE / SKILL / part, symlinks=True, ignore=ignore)
    shutil.copytree(REPO / "shared-utils", RELEASE / "shared-utils", symlinks=True, ignore=ignore)
    shutil.copy2(REPO / SKILL / "templates/role-library/_index.json", RELEASE / SKILL / "templates/role-library")
    (RELEASE / "48-facebook-ad-generator/tools").mkdir(parents=True)
    shutil.copy2(REPO / "48-facebook-ad-generator/tools/ghl_media.py", RELEASE / "48-facebook-ad-generator/tools")


def tearDownModule():
    shutil.rmtree(WORK, ignore_errors=True)


class Box(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="home ", dir=str(WORK)))
        self.skills = self.home / ".openclaw/skills"
        shutil.copytree(RELEASE, self.skills, symlinks=True)
        self.dept = self.home / ".openclaw/workspace/departments/Presentations"
        self.scripts = self.dept / "scripts"
        # What a client owns, beside and inside the department's scripts folder.
        for rel in ("runs/client deck/state.json", "runs/client deck/RUN.json", "runs/client deck/deck.pptx",
                    "intake/answers.json", "scripts/working/state.json", "scripts/my_notes.py"):
            (self.dept / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.dept / rel).write_text("made by the client: " + rel)
        self.client = {k: v for k, v in snapshot(self.dept).items()}
        plant_old(None, self.scripts)

    def update(self):
        rc, out = bash(STUBS + 'OC_WORKSPACE="$HOME/.openclaw/workspace"\n' + MIRROR, self.home,
                       SKILLS_DIR=self.skills)
        self.assertEqual(rc, 0, out)
        return out

    def left(self, folder=None):
        return sorted(g for g in GONE if os.path.lexists((folder or self.scripts) / g))

    def named(self, out):
        """The kept files the tool named; lower case, because a Mac does not tell them apart."""
        return sorted(m.lower() for m in re.findall(r"^  \[old-slides\] kept (.*?): it ", out, re.M))

    def test_update_removes_the_shipped_files_and_nothing_else(self):
        self.assertEqual(self.left(), sorted(GONE))
        self.assertEqual([e for e in ENGINE if e not in GONE], [])
        out = self.update()
        self.assertEqual(self.left(), [], out)
        after = snapshot(self.dept)
        for rel, data in self.client.items():
            self.assertEqual(after.get(rel), data, rel)
        # Everything the new slide maker uses is there, presentation_job/ included.
        want = {k: v for k, v in snapshot(self.skills / SKILL / SCRIPTS).items() if k.endswith((".py", ".sh"))}
        self.assertGreater(len([k for k in want if k.startswith("presentation_job/")]), 40)
        self.assertEqual([k for k, v in want.items() if after.get("scripts/" + k) != v], [])
        out = self.update()
        self.assertEqual({k: v for k, v in snapshot(self.dept).items()}, after)
        self.assertNotIn("[old-slides]", out)

    def test_every_older_shipped_version_is_recognised(self):
        rel = "presentation_job/dispatcher.py"
        path = "%s/%s/%s" % (SKILL, SCRIPTS, rel)
        first = git("log", "--full-history", "--diff-filter=A", "--format=%H", OLD, "--", path).decode().split()[-1]
        data = git("show", "%s:%s" % (first, path))
        self.assertNotEqual(data, (self.scripts / rel).read_bytes())
        (self.scripts / rel).write_bytes(data)
        self.update()
        self.assertEqual(self.left(), [])

    def test_an_edited_file_is_kept_and_named(self):
        edited = self.scripts / "presentation_job/phases.py"
        edited.write_bytes(edited.read_bytes() + b"\n# my change\n")
        data = edited.read_bytes()
        out = self.update()
        self.assertEqual(self.left(), ["presentation_job/phases.py"])
        self.assertEqual(edited.read_bytes(), data)
        self.assertEqual(self.named(out), [str(edited).lower()], out)

    def test_a_link_out_of_the_folder_is_not_followed(self):
        outside = self.home / "elsewhere"
        shutil.copytree(self.scripts / "tests", outside / "tests")
        shutil.copy2(self.scripts / "presentation_job.py", outside / "presentation_job.py")
        shutil.rmtree(self.scripts / "tests")
        (self.scripts / "tests").symlink_to(outside / "tests")
        (self.scripts / "presentation_job.py").unlink()
        (self.scripts / "presentation_job.py").symlink_to(outside / "presentation_job.py")
        out = self.update()
        kept = [g for g in GONE if g.startswith("tests/")] + ["presentation_job.py"]
        self.assertEqual([g for g in kept if not (outside / g).is_file()], [])
        self.assertEqual(self.named(out), sorted(str(self.scripts / g).lower() for g in kept), out)
        self.assertTrue((self.scripts / "presentation_job.py").is_symlink())
        self.assertFalse((self.scripts / "work_order_dispatcher.py").exists())

    def test_a_scripts_folder_that_is_a_link_out_is_left_alone(self):
        outside = self.home / "elsewhere"
        shutil.move(str(self.scripts), str(outside))
        self.scripts.symlink_to(outside)
        out = self.update()
        self.assertEqual(self.left(outside), sorted(GONE))
        self.assertIn("left alone", out)

    def test_a_failed_update_removes_nothing(self):
        (self.scripts / "runner").write_text("in the way of the new files")
        out = self.update()
        self.assertIn("COPY FAILED", out)
        self.assertEqual(self.left(), sorted(GONE))
        self.assertIn("not in place yet", out)
        (self.scripts / "runner").unlink()
        self.update()
        self.assertEqual(self.left(), [])

    def test_a_running_old_slide_maker_keeps_its_files_until_the_next_update(self):
        sleep = [sys.executable, "-c", "import time; time.sleep(120)"]
        for argv, cwd in ((sleep + [str(self.scripts / "presentation_job.py"), "--run"], self.home),
                          (sleep + ["-m", "presentation_job.launcher", "--resume"], self.scripts)):
            process = subprocess.Popen(argv, cwd=str(cwd))
            try:
                out = self.update()
                self.assertEqual(self.left(), sorted(GONE), out)
                self.assertIn("still running", out)
                self.assertIn("process %d" % process.pid, out)
            finally:
                process.kill()
                process.wait()
        # The same program from another folder is not this box's old slide maker.
        other = self.home / "other"
        other.mkdir()
        (other / "presentation_job.py").write_text("")
        process = subprocess.Popen(sleep + [str(other / "presentation_job.py")], cwd=str(other))
        try:
            # The next update finds nothing new to install, and still finishes the job.
            rc, out = bash(STUBS + "migrate_backups_out_of_departments() { :; }\n_m5_marker_sweep() { :; }\n"
                           "oc_zhc_welcome_step() { :; }\nwire_ghl_mcp() { :; }\n" + NOTHING_NEW +
                           "_content_current_exit\n", self.home, SKILLS_DIR=self.skills,
                           TEMP_EXTRACT=self.home / "none", TEMP_ZIP=self.home / "none.zip")
        finally:
            process.kill()
            process.wait()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.left(), [], out)

    def test_a_module_launch_from_outside_the_folder_keeps_its_files(self):
        sleep = [sys.executable, "-c", "import time; time.sleep(120)"]
        # An outside-directory module launch keeps files with or without PYTHONPATH.
        for env, cwd in ((dict(os.environ, PYTHONPATH=str(self.scripts)), self.home),
                         ({k: v for k, v in os.environ.items() if k != "PYTHONPATH"}, self.home)):
            process = subprocess.Popen(sleep + ["-m", "presentation_job.launcher"], cwd=str(cwd), env=env)
            try:
                out = self.update()
                self.assertEqual(self.left(), sorted(GONE), out)
                self.assertIn("still running", out)
                self.assertIn("process %d" % process.pid, out)
            finally:
                process.kill()
                process.wait()
        # Launched through a link under another name, the old engine is still this folder's.
        link = self.home / "old_slides_link.py"
        link.symlink_to(self.scripts / "presentation_job.py")
        process = subprocess.Popen(sleep + [str(link)], cwd=str(self.home))
        try:
            out = self.update()
            self.assertEqual(self.left(), sorted(GONE), out)
            self.assertIn("still running", out)
            self.assertIn("process %d" % process.pid, out)
        finally:
            process.kill()
            process.wait()
        # Another package directory is not proof of which copy a live process loaded.
        other = self.home / "other"
        (other / "presentation_job").mkdir(parents=True)
        process = subprocess.Popen(sleep + ["-m", "presentation_job.launcher"], cwd=str(other),
                                   env=dict(os.environ, PYTHONPATH=str(other)))
        try:
            out = self.update()
            self.assertEqual(self.left(), sorted(GONE), out)
            self.assertIn("process %d" % process.pid, out)
        finally:
            process.kill()
            process.wait()
        self.update()
        self.assertEqual(self.left(), [])

    def test_a_missing_shared_utils_keeps_everything_without_a_traceback(self):
        shutil.rmtree(self.skills / "shared-utils")
        tool = self.skills / SKILL / "scripts/remove_old_slide_maker.py"
        run = subprocess.run([sys.executable, "-B", str(tool), "--skill-dir", str(self.skills / SKILL),
                              "--workspace", str(self.home / ".openclaw/workspace")],
                             env={"PATH": os.environ["PATH"], "HOME": str(self.home), "TMPDIR": str(WORK)},
                             cwd=str(WORK), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = run.stdout.decode("utf-8", "replace")
        self.assertEqual(run.returncode, 0, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("cannot load", out)
        self.assertEqual(self.left(), sorted(GONE))

    def test_a_nested_engine_file_through_a_link_keeps_its_files_and_a_copy_elsewhere_does_not(self):
        sleep = [sys.executable, "-c", "import time; time.sleep(120)"]
        # A link under another name to a nested engine file (presentation_job/launcher.py):
        # samefile against folder/<rel>, not folder/<basename>.
        link = self.home / "run_alias.py"
        link.symlink_to(self.scripts / "presentation_job/launcher.py")
        process = subprocess.Popen(sleep + [str(link)], cwd=str(self.home))
        try:
            out = self.update()
            self.assertEqual(self.left(), sorted(GONE), out)
            self.assertIn("still running", out)
            self.assertIn("process %d" % process.pid, out)
        finally:
            process.kill()
            process.wait()
        # Control: a byte-identical copy elsewhere, linked under the same link name, is a different
        # file and must not refuse the cleanup.
        elsewhere = self.home / "elsewhere"
        (elsewhere / "presentation_job").mkdir(parents=True)
        shutil.copy2(self.scripts / "presentation_job/launcher.py",
                     elsewhere / "presentation_job/launcher.py")
        other_link = self.home / "run_other_alias.py"
        other_link.symlink_to(elsewhere / "presentation_job/launcher.py")
        process = subprocess.Popen(sleep + [str(other_link)], cwd=str(self.home))
        try:
            out = self.update()
            self.assertEqual(self.left(), [], out)
        finally:
            process.kill()
            process.wait()

    def test_a_hardlink_under_another_name_is_still_this_folders_old_engine(self):
        sleep = [sys.executable, "-c", "import time; time.sleep(120)"]
        # A hard link under another name to a nested engine file (presentation_job/launcher.py):
        # the same file (same inode), found by samefile, must keep its files while it runs.
        hard = self.home / "hard_alias.py"
        os.link(self.scripts / "presentation_job/launcher.py", hard)
        process = subprocess.Popen(sleep + [str(hard)], cwd=str(self.home))
        try:
            out = self.update()
            self.assertEqual(self.left(), sorted(GONE), out)
            self.assertIn("still running", out)
            self.assertIn("process %d" % process.pid, out)
        finally:
            process.kill()
            process.wait()
        # Control: a byte-identical copy elsewhere (a different file) must not refuse the cleanup.
        elsewhere = self.home / "elsewhere_hard"
        (elsewhere / "presentation_job").mkdir(parents=True)
        shutil.copy2(self.scripts / "presentation_job/launcher.py",
                     elsewhere / "presentation_job/launcher.py")
        other_hard = self.home / "other_hard_alias.py"
        os.link(elsewhere / "presentation_job/launcher.py", other_hard)
        process = subprocess.Popen(sleep + [str(other_hard)], cwd=str(self.home))
        try:
            out = self.update()
            self.assertEqual(self.left(), [], out)
        finally:
            process.kill()
            process.wait()

    def test_a_reinstall_cleans_the_saved_copy_and_the_skills_folder(self):
        saved = self.home / ".openclaw/onboarding"
        shutil.copytree(RELEASE, saved, symlinks=True)
        extracted = self.home / "extract/openclaw-onboarding-main"
        extracted.parent.mkdir()
        shutil.copytree(RELEASE, extracted, symlinks=True)
        plant_old(saved / SKILL)
        plant_old(self.skills / SKILL)
        # Older installers followed the links and left real copies at the old path.
        for rel in ("work_order_dispatcher.py", "tests/test_heal.py"):
            link = self.skills / SKILL / OLD_LINKS / rel
            data = (self.skills / SKILL / SCRIPTS / rel).read_bytes()
            link.unlink()
            link.write_bytes(data)
        stranger = self.skills / SKILL / OLD_LINKS / "presentation_job.py"
        stranger.unlink()
        stranger.symlink_to(self.dept / "scripts/my_notes.py")
        calls = re.findall(r"^ *python3 [^\n]*remove_old_slide_maker\.py\"(?: \\\n)?[^\n]*$", INSTALLER, re.M)
        self.assertEqual(len(calls), 2, "install.sh must clean its saved copy and the skills folder")
        rc, out = bash("\n".join(calls), self.home, TEMP_EXTRACT=extracted.parent, ONBOARDING_DIR=saved,
                       SKILL_DIR="%s/%s/" % (saved, SKILL), SKILLS_DIR=self.skills, SKILL_NAME=SKILL)
        self.assertEqual(rc, 0, out)
        for root in (saved, self.skills):
            self.assertEqual(self.left(root / SKILL / SCRIPTS), [], out)
        self.assertEqual(self.left(saved / SKILL / OLD_LINKS), [])
        self.assertEqual(self.left(self.skills / SKILL / OLD_LINKS), ["presentation_job.py"])
        self.assertEqual(self.named(out), [str(stranger).lower()], out)
        self.assertEqual(snapshot(saved / SKILL), snapshot(RELEASE / SKILL))

    def test_the_list_of_shipped_files_matches_git_history(self):
        tool = HERE / SKILL / "scripts/remove_old_slide_maker.py"
        run = subprocess.run([sys.executable, str(tool), "--check-list"], stderr=subprocess.PIPE)
        self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
