"""F114-A3: the four files that look in the container account's home ask the server for it, and name no folder.

shared-utils/ghl_creds.py, shared-utils/secret_helper.py, shared-utils/llm_score.py and Skill 6's tools/cc_board.py
each hold the same _node_home(). Here every copy is asked the same question on five kinds of server, built from
made-up account tables in a temporary folder: the account is there, it is not, only its folder is, a Mac, and root.
A folder named 'node' with no account of that name is never looked in.

On a real Linux server that has the account, LiveServerTests asks the real account table. Set F114_EXPECT_NODE_HOME
to the folder that must come back and the test fails, instead of being skipped, when the account is missing.

Standard library only, no network.
"""
from __future__ import annotations

import importlib.util
import os
import pwd
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
FILES = {
    "ghl_creds": "shared-utils/ghl_creds.py",
    "secret_helper": "shared-utils/secret_helper.py",
    "llm_score": "shared-utils/llm_score.py",
    "cc_board": "06-ghl-install-pages/tools/cc_board.py",
}
ENV_TAILS = ("/.openclaw/secrets/.env", "/.openclaw/.env")


def load(name: str):
    """A fresh copy of the file, so what it works out while loading is worked out on the server of this test."""
    spec = importlib.util.spec_from_file_location(f"f114_node_home_{name}", ROOT / FILES[name])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up while it loads
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return module


class Server:
    """A made-up server: its kind, its account table, who runs the program and that user's home."""

    def __init__(self, platform="linux", accounts=(), uid=1000, home=""):
        self.platform, self.uid, self.home = platform, uid, str(home)
        self.accounts = [SimpleNamespace(pw_name=n, pw_uid=u, pw_dir=str(d)) for n, u, d in accounts]

    def getpwnam(self, name):
        for account in self.accounts:
            if account.pw_name == name:
                return account
        raise KeyError(name)

    def getpwuid(self, uid):
        for account in self.accounts:
            if account.pw_uid == uid:
                return account
        raise KeyError(uid)

    def __enter__(self):
        self.patches = [
            mock.patch.object(sys, "platform", self.platform),
            mock.patch.object(pwd, "getpwnam", self.getpwnam),
            mock.patch.object(pwd, "getpwuid", self.getpwuid),
            mock.patch.object(pwd, "getpwall", lambda: list(self.accounts)),
            mock.patch.object(os, "getuid", lambda: self.uid),
            mock.patch.dict(os.environ, {"HOME": self.home}),
        ]
        for patch in self.patches:
            patch.start()
        for name in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG", "OPENCLAW_SECRETS"):
            os.environ.pop(name, None)
        return self

    def __exit__(self, *exc):
        for patch in reversed(self.patches):
            patch.stop()


def answers() -> dict:
    """What each of the four files says on the server of the moment."""
    out = {}
    for name in FILES:
        module = load(name)
        out[name] = module._node_home()
    return out


def stores() -> dict:
    """Every key store each file would look in on the server of the moment."""
    return {
        "ghl_creds": load("ghl_creds").store_paths(),
        "secret_helper": list(load("secret_helper").ENV_FILE_CANDIDATES),
        "llm_score": load("llm_score")._secret_store_files(),
    }


class NodeHomeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="f114-node-home-")).resolve()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.homes = self.tmp / "homes"
        self.node = self.homes / "node"
        self.someone = self.homes / "someone"
        self.someone.mkdir(parents=True)

    def assert_all(self, expected: str):
        got = answers()
        self.assertEqual(got, {name: expected for name in FILES})

    def assert_stores_hold(self, folder: str):
        for name, paths in stores().items():
            for tail in ENV_TAILS:
                self.assertIn(folder + tail, paths, name)

    def assert_no_store_under(self, folder: Path):
        for name, paths in stores().items():
            self.assertEqual([p for p in paths if p.startswith(str(folder) + os.sep)], [], name)

    def evidence_base(self, home: Path) -> str:
        (home / ".openclaw").mkdir(parents=True, exist_ok=True)
        env = {"HOME": str(home), "SKILL6_DATA_ROOT": str(self.tmp / "no-data-root")}
        return load("cc_board").resolve_evidence_base(env)

    def test_account_present_gives_the_accounts_own_home(self):
        self.node.mkdir()
        with Server(accounts=[("node", 1000, self.node)], uid=1000, home=self.node):
            self.assert_all(str(self.node))
            self.assert_stores_hold(str(self.node))
            self.assertEqual(self.evidence_base(self.node), str(self.node / ".openclaw" / "clawd" / "skill6-fix"))

    def test_account_present_with_a_home_somewhere_else_is_followed_there(self):
        elsewhere = self.tmp / "srv" / "n"
        elsewhere.mkdir(parents=True)
        self.node.mkdir()  # a folder of that name beside the homes does not win over the account
        with Server(accounts=[("node", 1000, elsewhere), ("someone", 1001, self.someone)], uid=1001, home=self.someone):
            self.assert_all(str(elsewhere))
            self.assert_stores_hold(str(elsewhere))

    def test_account_absent_and_no_folder_skips_it(self):
        with Server(accounts=[("someone", 1000, self.someone)], uid=1000, home=self.someone):
            self.assert_all("")
            self.assert_no_store_under(self.node)
            for name, paths in stores().items():
                self.assertFalse([p for p in paths if p.startswith(("/.openclaw", ".openclaw"))], name)
            self.assertEqual(self.evidence_base(self.someone), str(self.someone / "clawd" / "skill6-fix"))

    def test_folder_without_account_is_skipped(self):
        """The order: no account named node, no looking there. The folder may be anyone's (think /tmp/node)."""
        self.node.mkdir()
        (self.node / ".openclaw" / "secrets").mkdir(parents=True)
        (self.node / ".openclaw" / ".env").write_text("PLANTED=1\n", encoding="utf-8")
        with Server(accounts=[("someone", 1000, self.someone)], uid=1000, home=self.someone):
            self.assert_all("")
            self.assert_no_store_under(self.node)
            self.assertEqual(self.evidence_base(self.someone), str(self.someone / "clawd" / "skill6-fix"))

    def test_folder_without_account_when_the_program_runs_from_that_folder(self):
        """A container started under a user id with no line in the account table, its HOME set to that folder."""
        self.node.mkdir()
        with Server(accounts=[], uid=4242, home=self.node):
            self.assert_all("")  # it is that user's own home and is read as such, never as the account's
            self.assertEqual(self.evidence_base(self.node), str(self.node / "clawd" / "skill6-fix"))

    def test_a_file_named_node_is_not_a_folder(self):
        self.node.write_text("not a folder", encoding="utf-8")
        with Server(accounts=[("someone", 1000, self.someone)], uid=1000, home=self.someone):
            self.assert_all("")

    def test_a_mac_never_looks_there(self):
        self.node.mkdir()
        for accounts in ([("node", 501, self.node)], [("someone", 501, self.someone)]):
            with self.subTest(accounts[0][0]):
                with Server(platform="darwin", accounts=accounts, uid=501, home=self.someone):
                    self.assert_all("")
                    self.assert_no_store_under(self.node)
                    self.assertEqual(self.evidence_base(self.someone), str(self.someone / "clawd" / "skill6-fix"))
                with Server(platform="darwin", accounts=accounts, uid=501, home=self.node):
                    self.assertEqual(self.evidence_base(self.node), str(self.node / "clawd" / "skill6-fix"))

    def test_root_with_the_account(self):
        root_home = self.tmp / "roothome" / "root"
        root_home.mkdir(parents=True)
        self.node.mkdir()
        with Server(accounts=[("root", 0, root_home), ("node", 1000, self.node)], uid=0, home=root_home):
            self.assert_all(str(self.node))
            self.assert_stores_hold(str(self.node))
            self.assertEqual(self.evidence_base(root_home), str(root_home / "clawd" / "skill6-fix"))

    def test_root_without_the_account_skips_the_folder_where_ordinary_accounts_live(self):
        root_home = self.tmp / "roothome" / "root"
        root_home.mkdir(parents=True)
        self.node.mkdir()
        with Server(accounts=[("root", 0, root_home), ("someone", 1000, self.someone)], uid=0, home=root_home):
            self.assert_all("")
            self.assert_no_store_under(self.node)

    def test_root_without_the_account_and_without_ordinary_accounts_skips_it(self):
        root_home = self.tmp / "roothome" / "root"
        root_home.mkdir(parents=True)
        self.node.mkdir()
        with Server(accounts=[("root", 0, root_home), ("daemon", 1, self.homes / "daemon")], uid=0, home=root_home):
            self.assert_all("")

    def test_a_home_at_the_top_of_the_disk_points_nowhere(self):
        top = os.sep + "f114-no-such-home"
        with Server(accounts=[("someone", 1000, top)], uid=1000, home=top):
            self.assert_all("")

    def test_a_pinned_installation_still_shuts_the_account_home_out(self):
        self.node.mkdir()
        pinned = self.tmp / "pinned"
        with Server(accounts=[("node", 1000, self.node)], uid=1000, home=self.node):
            files = load("llm_score")._secret_store_files({"OPENCLAW_ROOT": str(pinned), "HOME": str(self.node)})
        self.assertTrue(files)
        self.assertEqual([f for f in files if not f.startswith(str(pinned))], [])

    def test_the_four_copies_are_one_function(self):
        import ast
        bodies = set()
        for name, rel in FILES.items():
            tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
            found = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_node_home"]
            self.assertEqual(len(found), 1, rel)
            bodies.add(ast.dump(found[0]))
        self.assertEqual(len(bodies), 1)


class LiveServerTests(unittest.TestCase):
    """The real account table of the machine the test runs on."""

    def test_the_real_account_named_node(self):
        expected = os.environ.get("F114_EXPECT_NODE_HOME", "")
        try:
            real = pwd.getpwnam("node").pw_dir if sys.platform.startswith("linux") else ""
        except KeyError:
            real = ""
        if expected:
            self.assertEqual(real, expected, "F114_EXPECT_NODE_HOME is set and this server's account says otherwise")
        elif not real:
            self.skipTest("no Linux account named node on this machine")
        for name in FILES:
            self.assertEqual(load(name)._node_home(), real, name)
        for name, paths in stores().items():
            for tail in ENV_TAILS:
                self.assertIn(real + tail, paths, name)


if __name__ == "__main__":
    unittest.main()
