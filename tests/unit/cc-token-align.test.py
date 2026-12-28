#!/usr/bin/env python3
"""cc-token-align.test.py — one MC_API_TOKEN / WEBHOOK_SECRET per box.

Drives the REAL installer functions and the REAL credential guard in temporary
homes with invented values. Every assertion compares booleans, so a failure
never prints a value.

Run: python3 -I tests/unit/cc-token-align.test.py
"""
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "32-command-center-setup"
INSTALLER = SKILL / "scripts" / "run-full-install.sh"
GUARD = ROOT / "scripts" / "fleet-roll" / "preflight-credential-guard.sh"
FUNCTIONS = ("log", "cc_env_has_nonempty", "cc_env_set_if_absent", "cc_env_get", "cc_env_correct_retired",
             "cc_mirror_api_auth_to_agent_secrets", "cc_realign_agent_secrets", "_cc_gen_secret",
             "cc_resolve_sovereign_model", "cc_resolve_judge_model", "cc_write_env_local")

NEW, NEW_HOOK = "invented-new-token-111", "invented-new-hook-222"
OLD, OLD_HOOK = "invented-old-token-333", "invented-old-hook-444"
VALUES = (NEW, NEW_HOOK, OLD, OLD_HOOK)

CC = f"MC_API_TOKEN='{NEW}'\nWEBHOOK_SECRET='{NEW_HOOK}'\n"
AGENT = (f"# note\nOTHER_KEY=keep\r\nexport MC_API_TOKEN=\"{OLD}\"  # why\r\n"
         f"#MC_API_TOKEN={OLD}\nWEBHOOK_SECRET={OLD_HOOK}")
FIXED = AGENT.replace(f'"{OLD}"', f'"{NEW}"').replace(f"={OLD_HOOK}", f"={NEW_HOOK}")


def fragment():
    text = INSTALLER.read_text()
    out = []
    for name in FUNCTIONS:
        match = re.search(r"^%s\(\) \{.*?^\}" % name, text, re.S | re.M)
        assert match, "could not extract " + name
        out.append(match.group(0))
    return "\n".join(out)


class Box:
    def __init__(self, root, cc=CC, env=AGENT, secrets_env=AGENT):
        self.root = Path(root)
        self.oc = self.root / ".openclaw"
        self.app = self.root / "projects" / "mission-control"
        (self.oc / "secrets").mkdir(parents=True)
        self.app.mkdir(parents=True)
        self.cc = self.app / ".env.local"
        self.env = self.oc / "secrets" / ".env"
        self.secrets_env = self.oc / "secrets" / "secrets.env"
        for path, text in ((self.cc, cc), (self.env, env), (self.secrets_env, secrets_env)):
            if text is not None:
                path.write_bytes(text.encode())
                path.chmod(0o600)

    def run(self, update_only, body="cc_write_env_local", path=None):
        script = 'source "$1"; ' + body
        (self.root / "fragment.sh").write_text(fragment())
        env = {"PATH": path or os.environ["PATH"], "HOME": str(self.root), "OC_ROOT": str(self.oc),
               "DASHBOARD_DIR": str(self.app), "SKILL_DIR": str(SKILL), "OC_CONFIG": str(self.oc / "none.json"),
               "STATE_FILE": str(self.oc / "none-state.json"), "LOG_FILE": str(self.root / "install.log"),
               "UPDATE_ONLY": "true" if update_only else "false"}
        done = subprocess.run(["bash", "-c", script, "bash", str(self.root / "fragment.sh")],
                              env=env, capture_output=True, text=True, timeout=120)
        return done.stdout + done.stderr + (self.root / "install.log").read_text()

    def done_phase6(self):
        """The installer's real `commandCenterPhase6Done` branch, deploy helpers stubbed."""
        text = INSTALLER.read_text()
        match = re.search(r"""^elif \[\[ "\$\(state_get '\.commandCenterPhase6Done'\)" == "true" \]\]; then\n(.*?)^else$""",
                          text, re.S | re.M)
        assert match, "could not extract the done branch"
        stubs = "".join(f"{n}() {{ return 0; }}\n" for n in
                        ("cc_security_preflight", "cc_served_build_current", "cc_phase6_serving_proof", "state_set"))
        return self.run(False, stubs + match.group(1))

    def guard(self, mode, live=None):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.root)}
        if live is not None:
            env["MC_API_TOKEN"] = live
        done = subprocess.run(["bash", str(GUARD), mode, str(self.root / "snapshot")],
                              env=env, capture_output=True, text=True, timeout=120)
        output = done.stdout + done.stderr
        assert not any(v in output for v in VALUES), "the guard printed a value"
        return done.returncode, output


class Align(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def box(self, **files):
        return Box(self.tmp.name, **files)

    def same(self, path, text):
        self.assertTrue(path.read_bytes() == text.encode(), "unexpected bytes in " + path.name)

    def quiet(self, log):
        self.assertFalse(any(v in log for v in VALUES), "a value reached the log or output")
        self.assertFalse("command not found" in log, "a function was missing")

    def test_both_modes_realign_only_the_values(self):
        for update_only in (False, True):
            with self.subTest(update_only=update_only), tempfile.TemporaryDirectory() as tmp:
                box = Box(tmp)
                cc_before = box.cc.read_bytes()
                log = box.run(update_only)
                for path in (box.env, box.secrets_env):
                    self.same(path, FIXED)
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertTrue(box.cc.read_bytes().startswith(cc_before), "an existing .env.local code changed")
                self.assertEqual(sorted(p.name for p in box.env.parent.iterdir()), [".env", "secrets.env"])
                self.assertIn("GATEWAY RESTART NEEDED", log)
                self.assertNotIn("POST-CONDITION", log)
                self.quiet(log)

    def test_a_full_install_with_phase_6_done_still_realigns(self):
        box = self.box()
        log = box.done_phase6()
        self.same(box.env, FIXED)
        self.same(box.secrets_env, FIXED)
        (box.oc / ".env").write_text(f"MC_API_TOKEN={OLD}\n")
        self.assertIn("POST-CONDITION FAILED", box.done_phase6())
        self.quiet(log)

    def test_every_agent_side_place_is_read_before_a_code_is_created(self):
        places = (".openclaw/.env", ".openclaw/workspace/.env", "clawd/secrets/.env",
                  ".openclaw/service-env/ai.openclaw.gateway.env")
        for place in places:
            with self.subTest(place), tempfile.TemporaryDirectory() as tmp:
                box = Box(tmp, cc="", env=None, secrets_env=None)
                path = box.root / place
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(f"export MC_API_TOKEN='{OLD}'\nexport WEBHOOK_SECRET='{OLD_HOOK}'\n")
                log = box.run(True)
                lines = box.cc.read_text().split("\n")
                self.assertTrue(f"MC_API_TOKEN='{OLD}'" in lines and f"WEBHOOK_SECRET='{OLD_HOOK}'" in lines,
                                "the agent value was not adopted")
                self.quiet(log)

    def test_copies_that_differ_create_and_change_nothing(self):
        for update_only in (False, True):
            with self.subTest(update_only=update_only), tempfile.TemporaryDirectory() as tmp:
                box = Box(tmp, cc="OTHER_KEY=keep\n", env=f"MC_API_TOKEN={OLD}\nWEBHOOK_SECRET={OLD_HOOK}\n",
                          secrets_env=None)
                other = box.oc / ".env"
                other.write_text(f"MC_API_TOKEN={NEW}\n")
                before = [p.read_bytes() for p in (box.env, other)]
                log = box.run(update_only)
                self.assertFalse(re.search(r"^(MC_API_TOKEN|WEBHOOK_SECRET)=", box.cc.read_text(), re.M),
                                 "a code was written to .env.local")
                self.assertTrue([p.read_bytes() for p in (box.env, other)] == before, "an agent file changed")
                self.assertTrue(f"MC_API_TOKEN differs between {os.path.realpath(box.env)}, "
                                f"{os.path.realpath(other)}" in log, "the message does not name the files")
                self.quiet(log)

    def test_a_new_code_never_reaches_a_child_argument_or_environment(self):
        box = self.box(cc="", env=None, secrets_env=None)
        bin_dir, seen = box.root / "bin", box.root / "seen"
        bin_dir.mkdir()
        shim = bin_dir / "python3"
        shim.write_text(f'#!/bin/bash\n{{ printf "%s\\n" "$@"; /usr/bin/env; }} >> "{seen}"\n'
                        f'exec "{sys.executable}" "$@"\n')
        shim.chmod(0o700)
        box.run(False, path=f"{bin_dir}:{os.environ['PATH']}")
        made = re.findall(r"^(?:MC_API_TOKEN|WEBHOOK_SECRET)=.?([0-9a-f]{64})", box.cc.read_text(), re.M)
        self.assertEqual(len(made), 2)
        received = seen.read_text()
        self.assertFalse(any(value in received for value in made), "a child received a new code")
        self.assertTrue("\nMC_API_TOKEN\n" in received, "the writing child was not observed")

    def test_no_line_is_ever_added_to_secrets_env(self):
        box = self.box(secrets_env="OTHER_KEY=keep\nMC_API_TOKEN=\n")
        box.run(False)
        self.same(box.secrets_env, "OTHER_KEY=keep\nMC_API_TOKEN=\n")

    def test_update_only_creates_nothing_agent_side(self):
        box = self.box(env=None, secrets_env=None)
        self.quiet(box.run(True))
        self.assertFalse(box.env.exists() or box.secrets_env.exists())

    def test_env_local_without_a_code_adopts_the_agent_value(self):
        for name, files in (("secrets/.env", {"secrets_env": None}), ("secrets.env", {"env": None})):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                box = Box(tmp, cc="OTHER_KEY=keep\n", **files)
                held = box.env if name == "secrets/.env" else box.secrets_env
                log = box.run(True)
                lines = box.cc.read_text().split("\n")
                self.assertTrue(f"MC_API_TOKEN='{OLD}'" in lines and f"WEBHOOK_SECRET='{OLD_HOOK}'" in lines,
                                "the agent value was not adopted")
                self.same(held, AGENT)
                self.quiet(log)

    def test_a_code_is_generated_only_when_neither_side_has_one(self):
        box = self.box(cc="", env="OTHER_KEY=keep\n", secrets_env=None)
        log = box.run(False)
        made = re.findall(r"^(?:MC_API_TOKEN|WEBHOOK_SECRET)=.?([0-9a-f]{64})", box.cc.read_text(), re.M)
        self.assertEqual(len(made), 2)
        self.assertTrue(all(value in box.env.read_text() for value in made), "agents did not receive the new codes")
        self.assertFalse(any(value in log for value in made), "a new code reached the log")

    def test_a_split_the_realign_cannot_reach_fails_the_post_condition(self):
        box = self.box()
        (box.oc / ".env").write_text(f"MC_API_TOKEN={OLD}\n")
        log = box.run(False)
        self.assertIn("POST-CONDITION FAILED", log)
        self.assertIn("agent:.openclaw/.env", log)
        self.assertNotIn("match the agents'", log)
        self.quiet(log)

    def test_guard_accepts_the_realign_in_a_file_and_the_live_env(self):
        box = self.box()
        self.assertEqual(box.guard("snapshot", live=OLD)[0], 0)
        box.run(True)
        code, output = box.guard("verify", live=NEW)
        self.assertEqual(code, 0, output)

    def test_guard_refuses_an_allowed_and_a_forbidden_line_together(self):
        box = self.box()
        box.guard("snapshot")
        box.env.write_bytes(FIXED.replace("OTHER_KEY=keep", "OTHER_KEY=changed").encode())
        code, output = box.guard("verify")
        self.assertEqual(code, 1, output)
        self.assertIn("openclaw-secrets-env", output)
        self.assertEqual(box.guard("restore")[0], 0)
        self.same(box.env, AGENT)

    def test_guard_refuses_every_other_change(self):
        for name, after in (("added line", FIXED + "\nNEW_KEY=1\n"),
                            ("comment edited", FIXED.replace("# why", "# else")),
                            ("value that is not .env.local's", AGENT.replace(OLD, "invented-third-555")),
                            ("line removed", FIXED.replace("# note\n", ""))):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                box = Box(tmp)
                box.guard("snapshot")
                box.env.write_bytes(after.encode())
                self.assertEqual(box.guard("verify")[0], 1)

    def test_guard_refuses_another_live_value_or_no_command_center(self):
        box = self.box()
        box.guard("snapshot", live=OLD)
        self.assertEqual(box.guard("verify", live="invented-third-555")[0], 1)
        box.cc.unlink()
        self.assertEqual(box.guard("verify", live=NEW)[0], 1)


if __name__ == "__main__":
    unittest.main()
