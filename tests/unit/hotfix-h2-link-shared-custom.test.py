#!/usr/bin/env python3
"""HOTFIX-H2: link_shared_core_files never writes at or under a custom department folder.

Mac hotfix 2026-12-11 10:00 PM Eastern: installed update-skills.a8634ec
link_shared_core_files skipped any workspace at or under a custom folder.
TOP1 PR4421 covers exact-match only; a registered workspace nested under
the custom folder still got BACKUP/COPY/CREATE. This test proves both
scripts skip at and under, while shipped folders still sync.

    python3 -I tests/unit/hotfix-h2-link-shared-custom.test.py
"""
import hashlib, json, os, shutil, subprocess, tempfile, unittest
from pathlib import Path
REPO = Path(__file__).resolve().parents[2]
def tree_hashes(p):
    return {str(f.relative_to(p)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(Path(p).rglob("*")) if f.is_file()}
class H2LinkSharedCustom(unittest.TestCase):
    def test_at_and_under_custom_skipped_both_scripts_shipped_synced(self):
        for src_name in ("update-skills.sh", "install.sh"):
            with self.subTest(script=src_name):
                sandbox = Path(tempfile.mkdtemp(prefix="h2-link-"))
                try:
                    home = sandbox / "home"; ws = home / ".openclaw" / "workspace"; depts = ws / "departments"; ws.mkdir(parents=True)
                    master = "# Shared\n" + "shared\n" * 400
                    (ws / "AGENTS.md").write_text(master); (ws / "TOOLS.md").write_text("#T\n"); (ws / "USER.md").write_text("#U\n")
                    shipped = depts / "leadership-planning"; custom = shipped / "daily-briefing-dept"; sub = custom / "sub-agent"; sub.mkdir(parents=True)
                    (shipped / "AGENTS.md").write_text(master[:800]); (shipped / "IDENTITY.md").write_text("#L\n")
                    (custom / "AGENTS.md").write_text("# Custom own\n" + "x\n" * 60); (custom / "IDENTITY.md").write_text("#C\n")
                    (sub / "AGENTS.md").write_text("# Sub own\n" + "y\n" * 60); (sub / "IDENTITY.md").write_text("#S\n")
                    state = {"companySlug": "acme", "departments": [{"slug": "daily-briefings", "name": "Daily", "status": "pending"}]}
                    (ws / ".workforce-build-state.json").write_text(json.dumps(state))
                    cfg = {"agents": {"defaults": {"workspace": str(ws)}, "entries": {"main": {"workspace": str(ws)}, "dept-leadership-planning": {"workspace": str(shipped)}, "dept-daily-briefings": {"workspace": str(custom)}, "dept-sub": {"workspace": str(sub)}}}}
                    (home / ".openclaw" / "openclaw.json").write_text(json.dumps(cfg))
                    bp = home / ".openclaw" / "skills" / "23-ai-workforce-blueprint"; bp.mkdir(parents=True)
                    shutil.copy(REPO / "23-ai-workforce-blueprint" / "department-groups.json", bp / "department-groups.json")
                    before = tree_hashes(custom)
                    lines = (REPO / src_name).read_text().splitlines()
                    start = next(i for i, l in enumerate(lines) if l.startswith("link_shared_core_files() {"))
                    end = next(i for i in range(start, len(lines)) if lines[i] == "}")
                    runner = sandbox / "run.sh"
                    runner.write_text("note() { printf '%s\\n' \"$*\"; }\nwarn() { printf 'WARN %s\\n' \"$*\" >&2; }\n" + "\n".join(lines[start:end+1]) + "\nSKILLS_DIR=\"$HOME/.openclaw/skills\"\nexport SKILLS_DIR\nlink_shared_core_files \"$@\"\n")
                    env = dict(os.environ); env["HOME"] = str(home); env.pop("COMPANY_SLUG", None)
                    proc = subprocess.run(["bash", str(runner), str(ws)], capture_output=True, text=True, timeout=300, env=env, cwd=str(sandbox))
                    self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                    self.assertEqual(tree_hashes(custom), before, "%s wrote at/under custom" % src_name)
                    self.assertEqual((shipped / "AGENTS.md").read_text(), master, "%s broke shipped sync" % src_name)
                finally:
                    shutil.rmtree(sandbox, ignore_errors=True)
if __name__ == "__main__":
    unittest.main(verbosity=2)
