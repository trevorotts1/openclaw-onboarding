#!/usr/bin/env python3
"""repair-placeholder-sops.py: placeholder how-to.md files on an existing box get repaired.

Proves: every legacy stub shape is detected; a library-matched role is filled
(>= 3072 bytes, no stub marker left); a role with no template is handed to the
authoring path (ROUTED notice + open SOP-NEEDED.json record, never a guess);
aggregate department-level stubs are deleted; real content is never touched, even
under a stub-looking mention; dry run writes nothing; a second run changes nothing;
openclaw.json is never touched.

Run: python3 tests/unit/test_repair_placeholder_sops.py
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "23-ai-workforce-blueprint" / "scripts" / "repair" / "repair-placeholder-sops.py"

STUB_HYPHEN = ("# {t} - how-to.md  [PENDING - FILL FROM LIBRARY]\n\n"
               "**Status:** PENDING - no role-library template matched this role.\n")
STUB_ORIGINAL = ("# {t} — how-to.md (stub)  [PENDING — FILL FROM LIBRARY]\n\n**Department:** X\n"
                 "**Status:** PENDING — no pre-written library doc matched this role.\n\n"
                 "## 1. Role Identity\n\n### Who You Are\n{t} in X.\n\n### What This Role Is NOT\n"
                 "(Pending fill — see the one-shot instruction above.)\n\n## 2. Persona Governance Override\n"
                 "Defer to the governing persona.\n\n## 3-19. Pending fill — read the one-shot instruction.\n")
STUB_OWNER = ("# {t} - how-to.md  [PENDING - OWNER-REQUESTED CUSTOM ROLE - FILL FROM LIBRARY]\n\n"
              "**Owner request:** Handle the quarterly vendor audit for the owner.\n"
              "**Status:** PENDING - owner-requested custom role.\n\n## What This Role Does\n\n"
              "Handle the quarterly vendor audit for the owner.\n")
STUB_ADDROLE = ("# {t} — how-to.md (stub)  [PENDING — FILL FROM LIBRARY]\n\n**Department:** x\n"
                "**Status:** PENDING — fill this file with the role's SOPs before assigning work.\n\n"
                "## Quick-start\n1. Read IDENTITY.md to understand who this role is.\n"
                "2. Read SOUL.md to understand the mission and values.\n\n## Responsibilities\n"
                "(Fill from role-library template or write from interview)\n")
REAL = "# {t} how-to\n\n" + "Real owner-written procedure step.\n" * 200


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class _Box(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.home = Path(self._t.name)
        (self.home / ".openclaw" / "workspace").mkdir(parents=True)
        self.company = self.home / "company"
        self.depts = self.company / "departments"
        self.env = dict(os.environ, HOME=str(self.home), OPENCLAW_PLATFORM="mac", PATH="/usr/bin:/bin",
                        PYTHONDONTWRITEBYTECODE="1")  # keep the interpreter's own cache out of the box
        self.cfg = self.home / ".openclaw" / "openclaw.json"
        self.cfg.write_text('{"agents":{"defaults":{"model":"x/y"}}}')
        self.cfg_sha = sha(self.cfg)

    def tearDown(self):
        self._t.cleanup()

    def put(self, dept, folder, body):
        d = self.depts / dept / folder if folder else self.depts / dept
        d.mkdir(parents=True, exist_ok=True)
        (d / "how-to.md").write_text(body)
        return d / "how-to.md"

    def run_repair(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), "--departments-dir", str(self.depts), *args],
                              capture_output=True, text=True, env=self.env, timeout=180)

    def manifest(self):
        return json.loads((self.company / "SOP-NEEDED.json").read_text())

    def snapshot(self):
        return {str(p.relative_to(self.home)): p.read_bytes() for p in self.home.rglob("*") if p.is_file()}


class TestRepairPlaceholderSops(_Box):
    def fixture(self):
        f = {
            "fill_hyphen": self.put("marketing", "07-senior-copywriter", STUB_HYPHEN.format(t="Senior Copywriter")),
            "no_template": self.put("showings", "01-buyer-agent", STUB_ORIGINAL.format(t="Buyer Agent")),
            "owner": self.put("showings", "02-vendor-auditor", STUB_OWNER.format(t="Vendor Auditor")),
            "addrole": self.put("showings", "03-zzq-wrangler", STUB_ADDROLE.format(t="Zzq Wrangler")),
            "real": self.put("marketing", "01-cmo", REAL.format(t="CMO")),
            "mention": self.put("marketing", "02-notes",
                                "# Notes how-to\n\nOld stubs said FILL FROM LIBRARY in their title.\n" + "Real line.\n" * 300),
            "thin_real": self.put("marketing", "03-thin", STUB_HYPHEN.format(t="Thin") + "Owner wrote this.\n" * 40),
            "dept_stub": self.put("showings", None, STUB_ORIGINAL.format(t="Showings")),
            "sops_stub": self.put("showings", "sops", STUB_HYPHEN.format(t="Showings Sops")),
        }
        return f

    def test_apply_repairs_and_protects(self):
        f = self.fixture()
        real_before = {k: f[k].read_bytes() for k in ("real", "mention", "thin_real")}
        r = self.run_repair("--json")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)  # roles still need authoring + one manual review
        counts = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(counts["aggregate_stubs_deleted"], 2, counts)
        self.assertEqual(counts["needs_manual_review"], 1, counts)
        self.assertEqual(counts["errors"], 0, counts)
        # library fill: real content, floor met, signature gone, provenance stamped
        text = f["fill_hyphen"].read_text()
        self.assertGreaterEqual(len(text.encode()), 3072)
        self.assertNotIn("FILL FROM LIBRARY", text)
        self.assertIn("generator=repair-placeholder-sops.py", text)
        # no template: ROUTED notice + open record; the model is never chosen here
        recs = {x["role"]: x for x in self.manifest()["records"]}
        self.assertIn("[ROUTED — WORK HANDLED BY GENERAL-TASK]", f["no_template"].read_text())
        self.assertEqual(recs["Buyer Agent"]["status"], "routed")
        self.assertIn("quarterly vendor audit", recs["Vendor Auditor"]["role_description"])
        self.assertIn("quarterly vendor audit", f["owner"].read_text())  # owner's words survive
        self.assertNotIn("FILL FROM LIBRARY", f["addrole"].read_text())
        # aggregate stubs gone, aggregate-free departments keep their roles
        self.assertFalse(f["dept_stub"].exists())
        self.assertFalse(f["sops_stub"].exists())
        # real content and look-alikes untouched
        for k, v in real_before.items():
            self.assertEqual(f[k].read_bytes(), v, k)
        self.assertEqual(sha(self.cfg), self.cfg_sha, "openclaw.json must never change")

    def test_dry_run_writes_nothing(self):
        self.fixture()
        before = self.snapshot()
        r = self.run_repair("--dry-run")
        self.assertIn("DRY RUN", r.stdout)
        self.assertIn("WOULD FILL", r.stdout)
        self.assertEqual(before, self.snapshot())

    def test_idempotent(self):
        self.fixture()
        self.run_repair()
        after_first = self.snapshot()
        r = self.run_repair("--json")
        counts = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(counts["filled_from_library"] + counts["handed_to_authoring"]
                         + counts["aggregate_stubs_deleted"], 0, counts)
        self.assertEqual(after_first, self.snapshot(), "second run must change nothing")

    def test_clean_box_exits_zero(self):
        self.put("marketing", "01-cmo", REAL.format(t="CMO"))
        r = self.run_repair()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_symlinked_how_to_never_touched(self):
        target = self.home / "shared-stub.md"
        target.write_text(STUB_HYPHEN.format(t="Shared"))
        d = self.depts / "marketing" / "04-shared"
        d.mkdir(parents=True)
        (d / "how-to.md").symlink_to(target)
        self.run_repair()
        self.assertTrue((d / "how-to.md").is_symlink())
        self.assertEqual(target.read_text(), STUB_HYPHEN.format(t="Shared"))

    def test_missing_departments_dir(self):
        r = subprocess.run([sys.executable, str(SCRIPT), "--departments-dir", str(self.home / "nope")],
                           capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual(r.returncode, 2)

class TestRolesFromContainers(_Box):
    """roles--from-<old-department> folders are containers of role documents: nothing moves."""

    def container(self, parent, name="roles--from-old-dept", thin_doc=None):
        d = self.depts / parent / name
        (d / "SOP").mkdir(parents=True)
        (d / "IDENTITY.md").write_text("# Identity\n")
        (d / "01-old-head.md").write_text("Real role document.\n" * 200)
        if thin_doc:
            (d / thin_doc[0]).write_text(thin_doc[1])
        (d / "SOP" / "00-INDEX.md").write_text("# Index\n")
        return d

    def tree(self):
        return sorted(str(p.relative_to(self.depts)) for p in self.depts.rglob("*"))

    def test_nothing_is_moved_hidden_or_retired(self):
        self.container("publishing-studio")
        self.container("marketing-growth/communications")
        self.put("publishing-studio", "01-editor", REAL.format(t="Editor"))
        before = self.tree()
        r = self.run_repair("--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(before, self.tree(), "no file or folder may move, appear or vanish")
        self.assertFalse(any(".retired" in x for x in self.tree()))
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1])["role_documents_checked"], 2)

    def test_thin_role_document_gets_real_library_content_and_old_text_is_kept(self):
        old = "Bugs department SOP index, a short original.\n"
        d = self.container("healer", "roles--from-bugs", ("bugs-department-sops.md", old))
        r = self.run_repair("--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = (d / "bugs-department-sops.md").read_text()
        self.assertGreaterEqual(len(text.encode()), 3072)
        self.assertIn("Kept from the original role document", text)
        self.assertIn(old.strip(), text)
        self.assertTrue((d / "01-old-head.md").is_file() and (d / "SOP" / "00-INDEX.md").is_file())

    def test_thin_document_with_no_library_template_is_reported_not_changed(self):
        d = self.container("healer", "roles--from-bugs", ("no-such-role-anywhere.md", "short\n"))
        r = self.run_repair()
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("REVIEW", r.stdout)
        self.assertEqual((d / "no-such-role-anywhere.md").read_text(), "short\n")

    def test_dry_run_and_second_run(self):
        self.container("healer", "roles--from-bugs", ("bugs-department-sops.md", "short\n"))
        before = self.snapshot()
        r = self.run_repair("--dry-run")
        self.assertIn("WOULD FILL role document", r.stdout)
        self.assertEqual(before, self.snapshot())
        self.run_repair()
        after_first = self.snapshot()
        self.run_repair()
        self.assertEqual(after_first, self.snapshot(), "second run must change nothing")

    def test_a_stub_how_to_inside_a_container_is_an_aggregate_stub(self):
        d = self.container("healer", "roles--from-bugs")
        (d / "how-to.md").write_text(STUB_HYPHEN.format(t="Bugs"))
        self.run_repair()
        self.assertFalse((d / "how-to.md").exists())
        self.assertTrue((d / "01-old-head.md").is_file())


class TestDevilsAdvocateAndTreeChoice(_Box):
    def test_thin_devils_advocate_how_to_is_filled_from_the_library_and_the_old_text_kept(self):
        old = "Filled from role-library on 2026-06-01. This reconciled how-to preserves the role.\n"
        d = self.depts / "audio" / "devils-advocate"
        d.mkdir(parents=True)
        (d / "how-to.md").write_text(old)
        (d / "SOP.md").write_text("real SOP\n" * 400)
        r = self.run_repair("--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = (d / "how-to.md").read_text()
        self.assertGreaterEqual(len(text.encode()), 3072)
        self.assertIn("Kept from the original how-to.md", text)
        self.assertIn(old.strip(), text)
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1])["devils_advocate_filled"], 1)
        self.assertEqual((d / "SOP.md").read_text(), "real SOP\n" * 400)

    def test_devils_advocate_without_a_how_to_or_a_template_is_left_alone(self):
        d = self.depts / "zzq-no-such-dept" / "devils-advocate"
        d.mkdir(parents=True)
        (d / "how-to.md").write_text("short\n")
        r = self.run_repair()
        self.assertEqual((d / "how-to.md").read_text(), "short\n", r.stdout)
        e = self.depts / "audio" / "devils-advocate"
        e.mkdir(parents=True)
        (e / "SOP.md").write_text("x\n" * 50)
        self.run_repair()
        self.assertFalse((e / "how-to.md").exists(), "the repair never invents a how-to.md here")

    def test_no_argument_repair_works_on_the_tree_the_gate_checks(self):
        root = self.home / "ocroot"
        gate_tree = root / "workspace" / "departments"
        other = self.company / "departments"
        stub = gate_tree / "marketing" / "07-senior-copywriter" / "how-to.md"
        stub.parent.mkdir(parents=True)
        stub.write_text(STUB_HYPHEN.format(t="Senior Copywriter"))
        other_stub = other / "marketing" / "07-senior-copywriter" / "how-to.md"
        other_stub.parent.mkdir(parents=True)
        other_stub.write_text(STUB_HYPHEN.format(t="Senior Copywriter"))
        env = dict(self.env, OPENCLAW_ROOT=str(root))
        r = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, env=env, timeout=180)
        self.assertIn(f"departments tree: {gate_tree} (gate rule", r.stdout + r.stderr)
        self.assertNotIn("FILL FROM LIBRARY", stub.read_text(), "the gate's tree was repaired")
        self.assertIn("FILL FROM LIBRARY", other_stub.read_text(), "the other tree was not touched")

    def test_devils_advocate_stub_header_over_client_text_is_manual_review_and_byte_identical(self):
        old = ("# Devil's Advocate - how-to.md  [PENDING - FILL FROM LIBRARY]\n\n"
               + "".join(f"Client rule {i}: we always confirm the vendor in writing before paying.\n" for i in range(60)))
        d = self.depts / "crm" / "devils-advocate"
        d.mkdir(parents=True)
        (d / "how-to.md").write_text(old)
        # control: a role how-to.md of exactly the same shape is already left alone
        role = self.put("crm", "01-closer", old.replace("Devil's Advocate", "Closer"))
        before = (d / "how-to.md").read_bytes(), role.read_bytes()
        r = self.run_repair("--json")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("REVIEW crm/devils-advocate/how-to.md", r.stdout)
        self.assertEqual(((d / "how-to.md").read_bytes(), role.read_bytes()), before, "byte-identical")
        counts = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(counts["devils_advocate_filled"], 0)
        self.assertGreaterEqual(counts["needs_manual_review"], 2)

    def test_devils_advocate_never_overwrites_client_text_in_any_shape_role_howto_leaves_alone(self):
        hdr = "# {t} - how-to.md  [PENDING - FILL FROM LIBRARY]\n\n"
        rules = [f"we always confirm vendor {i} in writing before paying" for i in range(60)]

        def pad(text, to):  # pad with a blockquote line (boilerplate) to an exact size
            need = to - len(text.encode())
            return text + "> " + "x" * (need - 3) + "\n" if need > 3 else text

        shapes = {
            "plain lines": "".join(f"Client rule {i}: {r}.\n" for i, r in enumerate(rules)),
            "what this role does": "## What This Role Does\n\n" + "".join(f"Client rule {i}: {r}.\n" for i, r in enumerate(rules)),
            "persona override heading": "## Persona Governance Override\n\n" + "".join(f"{r}.\n" for r in rules),
            "numbered checklist": "".join(f"{i + 1}. Check that {r}.\n" for i, r in enumerate(rules)),
            "hash headings": "".join(f"### Client rule {i}: {r}\n" for i, r in enumerate(rules)),
            "blockquotes": "".join(f"> Client rule {i}: {r}\n" for i, r in enumerate(rules)),
            "parentheses": "".join(f"(Client rule {i}: {r})\n" for i, r in enumerate(rules)),
            "four plain lines": "".join(f"Client rule {i}: {r}.\n" for i, r in enumerate(rules[:4])),
            "exactly at the floor": pad(hdr.format(t="X") + "(client note)\n", 3072)[len(hdr.format(t="X")):],
            "above the floor": pad(hdr.format(t="X") + "(client note)\n", 3500)[len(hdr.format(t="X")):],
        }
        for name, body in shapes.items():
            with self.subTest(shape=name):
                d = self.depts / "crm" / "devils-advocate"
                shutil.rmtree(d.parent, ignore_errors=True)
                da = self.put("crm", "devils-advocate", hdr.format(t="Devil's Advocate") + body)
                role = self.put("crm", "01-closer", hdr.format(t="Closer") + body)
                before_da, before_role = da.read_bytes(), role.read_bytes()
                r = self.run_repair("--json")
                self.assertEqual(role.read_bytes(), before_role, "control: role how-to.md is left alone")
                self.assertEqual(da.read_bytes(), before_da, "devils-advocate must be left alone too\n" + r.stdout)
                self.assertIn("REVIEW crm/devils-advocate/how-to.md", r.stdout)
                self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1])["devils_advocate_filled"], 0)

    def test_devils_advocate_pure_stub_is_filled_exactly_like_a_pure_role_stub(self):
        stub = STUB_HYPHEN.format(t="Devil's Advocate")
        da = self.put("audio", "devils-advocate", stub)
        r = self.run_repair("--json")
        text = da.read_text()
        self.assertGreaterEqual(len(text.encode()), 3072, r.stdout)
        self.assertNotIn("FILL FROM LIBRARY", text)
        self.assertNotIn("Kept from the original", text)

    def test_installed_layout_finds_the_shared_resolver_in_root_scripts(self):
        """The updater puts scripts/ at <root>/scripts and the skill at <root>/skills/23-...; the
        repair (run with no arguments, as the front door does) must use the gate's tree, not the fallback."""
        root = self.home / "inst"
        skill = root / "skills" / "23-ai-workforce-blueprint"
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
        shutil.copytree(ROOT / "23-ai-workforce-blueprint" / "scripts", skill / "scripts", ignore=ignore)
        (root / "skills" / "shared-utils").mkdir(parents=True)
        shutil.copy(ROOT / "shared-utils" / "ceo_execution_policy.py", root / "skills" / "shared-utils")
        shutil.copytree(ROOT / "scripts" / "health", root / "scripts" / "health", ignore=ignore)
        gate_tree = root / "workspace" / "departments"
        stub = gate_tree / "marketing" / "07-senior-copywriter" / "how-to.md"
        stub.parent.mkdir(parents=True)
        stub.write_text(STUB_HYPHEN.format(t="Senior Copywriter"))
        other_stub = self.depts / "marketing" / "07-senior-copywriter" / "how-to.md"
        other_stub.parent.mkdir(parents=True)
        other_stub.write_text(STUB_HYPHEN.format(t="Senior Copywriter"))
        env = dict(self.env, OPENCLAW_ROOT=str(root))
        r = subprocess.run([sys.executable, str(skill / "scripts" / "repair" / "repair-placeholder-sops.py")],
                           capture_output=True, text=True, env=env, timeout=180)
        self.assertNotIn("falling back", r.stdout + r.stderr)
        self.assertIn(f"departments tree: {gate_tree} (gate rule", r.stdout + r.stderr)
        self.assertNotIn("FILL FROM LIBRARY", stub.read_text())
        self.assertIn("FILL FROM LIBRARY", other_stub.read_text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
