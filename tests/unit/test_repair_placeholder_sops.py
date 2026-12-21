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
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_onb_stubclean import pending_stub  # noqa: E402  the exact bytes the installer's old writer produced
SCRIPT = ROOT / "23-ai-workforce-blueprint" / "scripts" / "repair" / "repair-placeholder-sops.py"

STUB_HYPHEN = ("# {t} - how-to.md  [PENDING - FILL FROM LIBRARY]\n\n"
               "**Status:** PENDING - no role-library template matched this role.\n")
STUB_ORIGINAL = ("# {t} — how-to.md (stub)  [PENDING — FILL FROM LIBRARY]\n\n**Department:** Showings\n"
                 "**Status:** PENDING — no pre-written library doc matched this role.\n\n"
                 "## 1. Role Identity\n\n### Who You Are\n{t} in Showings.\n\n### What This Role Is NOT\n"
                 "(Pending fill — see the one-shot instruction above.)\n\n## 2. Persona Governance Override\n"
                 "Defer to the governing persona.\n\n## 3-19. Pending fill — read the one-shot instruction.\n")
STUB_OWNER = ("# {t} - how-to.md  [PENDING - OWNER-REQUESTED CUSTOM ROLE - FILL FROM LIBRARY]\n\n"
              "**Owner request:** Handle the quarterly vendor audit for the owner.\n"
              "**Status:** PENDING - owner-requested custom role.\n\n## What This Role Does\n\n"
              "Handle the quarterly vendor audit for the owner.\n")
STUB_ADDROLE = ("# {t} — how-to.md (stub)  [PENDING — FILL FROM LIBRARY]\n\n**Department:** Showings\n"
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
            "dept_stub": self.put("showings", None, pending_stub("Showings", "Showings")),
            "sops_stub": self.put("showings", "sops", pending_stub("Sops", "Showings")),
            # a heuristic-looking stub (not the installer's bytes) is NEVER deleted: left byte-identical, reported
            "sops_heuristic": self.put("marketing", "sops", STUB_HYPHEN.format(t="Marketing Sops")),
        }
        return f

    def test_hand_off_never_rewrites_an_older_writer_stub_that_holds_client_text(self):
        self.put("showings", "00-director-of-showings", REAL.format(t="Director"))
        self.put("sales", "00-director-of-sales", REAL.format(t="Director"))
        shapes = {
            "01-buyer-agent": STUB_ORIGINAL.format(t="Buyer Agent").replace(
                "Defer to the governing persona.", "Client rule: speak only in the brand voice."),
            "02-vendor-auditor": STUB_OWNER.format(t="Vendor Auditor") + "Client: cc the owner.\n",
            "03-zzq-wrangler": STUB_ADDROLE.format(t="Zzq Wrangler").replace(
                "(Fill from role-library template or write from interview)", "(Never handle payroll.)"),
            "04-note-taker": STUB_ORIGINAL.format(t="Note Taker") + "> Client note: approve every quote.\n",
        }
        files = {k: self.put("showings", k, v) for k, v in shapes.items()}
        before = {k: f.read_bytes() for k, f in files.items()}
        r = self.run_repair("--json")
        counts = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(counts["handed_to_authoring"], 0, counts)
        self.assertEqual(counts["needs_manual_review"], 4, counts)
        for k, f in files.items():
            self.assertEqual(f.read_bytes(), before[k], k)

    def test_apply_repairs_and_protects(self):
        f = self.fixture()
        real_before = {k: f[k].read_bytes() for k in ("real", "mention", "thin_real", "sops_heuristic")}
        r = self.run_repair("--json")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)  # roles still need authoring + one manual review
        counts = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(counts["aggregate_stubs_deleted"], 2, counts)
        self.assertEqual(counts["needs_manual_review"], 2, counts)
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

    def test_empty_how_to_is_filled_from_library_but_unmatched_and_real_stay(self):
        zero = self.put("paid-advertisement", "05-facebook-instagram-ad-run-producer", "")
        blank = self.put("video", "07-automated-video-production-specialist-openmontage", " \n\t\n")
        nomatch = self.put("showings", "01-buyer-agent", "")
        near = self.put("marketing", "05-brand-copywriter", "")  # only a nearest-in-dept template: never used
        real = self.put("marketing", "01-cmo", REAL.format(t="CMO"))
        real_before = real.read_bytes()
        r = self.run_repair("--json")
        counts = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(counts["filled_from_library"], 2, counts)
        self.assertEqual(counts["handed_to_authoring"], 0, counts)
        self.assertEqual(counts["needs_manual_review"], 2, counts)  # nomatch + near: reported, never hidden
        self.assertIn("role-slug=automated-video-production-specialist-openmontage", blank.read_text())
        self.assertEqual(near.read_bytes(), b"", "near template only: never filled")
        text = zero.read_text()
        self.assertGreaterEqual(len(text.encode()), 3072)
        self.assertIn("generator=repair-placeholder-sops.py", text)
        self.assertEqual(nomatch.read_bytes(), b"", "no template: never invented, stays reported")
        self.assertEqual(real.read_bytes(), real_before)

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

    def test_z10_nested_carry_store_is_never_entered(self):
        """D5: a carry store nested under a real department is converter-owned at any depth.
        --apply must not rebuild its empty SOP index, and the real role beside it rebuilds."""
        for sop_dir in ("creative-media/r1-carry/dept-x/SOP", "creative-media/R1-Carry/dept-y/SOP",
                        "r1-carry/dept-x/SOP"):
            d = self.depts / sop_dir
            d.mkdir(parents=True)
            (d / "thing.md").write_text("# thing\n")
            (d / "00-INDEX.md").write_bytes(b"")
        real = self.depts / "creative-media" / "01-real-role" / "SOP"
        real.mkdir(parents=True)
        (real / "thing.md").write_text("# thing\n")
        (real / "00-INDEX.md").write_bytes(b"")
        extra = "creative-media/r1-carry-projects/01-role/SOP"
        ctrl = self.depts / extra
        ctrl.mkdir(parents=True)
        (ctrl / "thing.md").write_text("# thing\n")
        (ctrl / "00-INDEX.md").write_bytes(b"")
        r = self.run_repair("--apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for sop_dir in ("creative-media/r1-carry/dept-x/SOP", "creative-media/R1-Carry/dept-y/SOP",
                        "r1-carry/dept-x/SOP"):
            self.assertEqual((self.depts / sop_dir / "00-INDEX.md").stat().st_size, 0, sop_dir)
        self.assertGreater((real / "00-INDEX.md").stat().st_size, 0)
        self.assertGreater((ctrl / "00-INDEX.md").stat().st_size, 0)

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
        body = pending_stub("Bugs", "Healer")
        (d / "how-to.md").write_text(body)
        self.run_repair()
        self.assertFalse((d / "how-to.md").exists())
        self.assertTrue((d / "01-old-head.md").is_file())
        # F5A: a byte copy is kept beside the deletion (.retired-howto/).
        copies = list((d / ".retired-howto").glob("how-to.md.*.md.bak")) if (d / ".retired-howto").is_dir() else []
        self.assertEqual(len(copies), 1, copies)
        self.assertEqual(copies[0].read_text(), body)

    def test_a_non_installer_stub_inside_a_container_is_left_alone(self):
        d = self.container("healer", "roles--from-bugs")
        (d / "how-to.md").write_text(STUB_HYPHEN.format(t="Bugs"))
        before = (d / "how-to.md").read_bytes()
        self.run_repair()
        self.assertEqual((d / "how-to.md").read_bytes(), before)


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
        self.assertIn("## Kept from the original file (verbatim)", text)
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

    HDR = "# {t} - how-to.md  [PENDING - FILL FROM LIBRARY]\n\n"

    def _fixture_of_size(self, title, size, first_line="(client note)\n"):
        """A stub-headed file of EXACTLY `size` bytes (checked), padded with one blockquote line."""
        text = self.HDR.format(t=title) + first_line
        need = size - len(text.encode())
        text += "> " + "x" * (need - 3) + "\n"
        assert len(text.encode()) == size, (len(text.encode()), size)
        return text

    def _run_shape(self, old_da, old_role):
        shutil.rmtree(self.depts / "audio", ignore_errors=True)
        da = self.put("audio", "devils-advocate", old_da)
        role = self.put("audio", "01-closer", old_role)
        before_role = role.read_bytes()
        r = self.run_repair("--json")
        counts = json.loads(r.stdout.strip().splitlines()[-1])
        return da, role, before_role, r, counts

    def _assert_nothing_lost(self, da, old, r, counts):
        """Invariant, on BYTES: byte-identical (review) or the original byte string is contained exactly."""
        if isinstance(old, str):
            old = old.encode("utf-8")
        new = da.read_bytes()
        if new == old:
            self.assertIn("REVIEW audio/devils-advocate/how-to.md", r.stdout)
            self.assertEqual(counts["devils_advocate_filled"], 0)
            return "identical"
        self.assertEqual(counts["devils_advocate_filled"], 1, r.stdout)
        self.assertIn(old, new, "the ENTIRE original file is appended byte-for-byte")
        for line in old.splitlines(keepends=True):
            self.assertIn(line, new, f"original line lost: {line!r}")
        self.assertGreaterEqual(len(new), 3072)
        return "filled"

    def _put_bytes(self, dept, folder, data):
        d = self.depts / dept / folder
        d.mkdir(parents=True, exist_ok=True)
        (d / "how-to.md").write_bytes(data)
        return d / "how-to.md"

    def _run_bytes(self, data):
        shutil.rmtree(self.depts / "audio", ignore_errors=True)
        da = self._put_bytes("audio", "devils-advocate", data)
        r = self.run_repair("--json")
        return da, r, json.loads(r.stdout.strip().splitlines()[-1])

    def test_devils_advocate_never_loses_a_byte_in_any_shape(self):
        rules = [f"we always confirm vendor {i} in writing before paying" for i in range(60)]
        r20 = rules[:20]
        t = self.HDR.format(t="Devil's Advocate")
        shapes = {  # name -> (body, expected outcome)
            "plain lines (60)": ("".join(f"Client rule {i}: {x}.\n" for i, x in enumerate(rules)), "identical"),
            "what this role does (60)": ("## What This Role Does\n\n" + "".join(f"Client rule {i}: {x}.\n" for i, x in enumerate(rules)), "identical"),
            "what this role does (20, under floor)": ("## What This Role Does\n\n" + "".join(f"Client rule {i}: {x}.\n" for i, x in enumerate(r20)), "filled"),
            "persona override heading (60)": ("## Persona Governance Override\n\n" + "".join(f"{x}.\n" for x in rules), "identical"),
            "numbered checklist (20)": ("".join(f"{i + 1}. Check that {x}.\n" for i, x in enumerate(r20)), "filled"),
            "hash headings (20)": ("".join(f"### Client rule {i}: {x}\n" for i, x in enumerate(r20)), "filled"),
            "blockquotes (20)": ("".join(f"> Client rule {i}: {x}\n" for i, x in enumerate(r20)), "filled"),
            "parentheses (60)": ("".join(f"(Client rule {i}: {x})\n" for i, x in enumerate(rules)), "identical"),
            "four plain lines": ("".join(f"Client rule {i}: {x}.\n" for i, x in enumerate(rules[:4])), "identical"),
        }
        for name, (body, want) in shapes.items():
            with self.subTest(shape=name):
                old = t + body
                da, role, before_role, r, counts = self._run_shape(old, old.replace("Devil's Advocate", "Closer"))
                self.assertEqual(self._assert_nothing_lost(da, old, r, counts), want, f"{name}: {len(old.encode())} bytes")
        with self.subTest(shape="exactly 3072 bytes"):
            old = self._fixture_of_size("Devil's Advocate", 3072)
            da, role, before_role, r, counts = self._run_shape(old, self._fixture_of_size("Closer", 3072))
            self.assertEqual(len(old.encode()), 3072)
            self.assertEqual(self._assert_nothing_lost(da, old, r, counts), "identical", "3072 B is AT the floor: untouched")
            self.assertEqual(role.read_bytes(), before_role, "control: role how-to.md at the floor is untouched")
        with self.subTest(shape="3071 bytes"):
            old = self._fixture_of_size("Devil's Advocate", 3071)
            da, role, before_role, r, counts = self._run_shape(old, self._fixture_of_size("Closer", 3071))
            self.assertEqual(len(old.encode()), 3071)
            self.assertEqual(self._assert_nothing_lost(da, old, r, counts), "filled", "3071 B is under the floor: filled")
        with self.subTest(shape="above the floor (3500)"):
            old = self._fixture_of_size("Devil's Advocate", 3500)
            da, role, before_role, r, counts = self._run_shape(old, self._fixture_of_size("Closer", 3500))
            self.assertEqual(self._assert_nothing_lost(da, old, r, counts), "identical")

    def test_devils_advocate_owner_wording_is_kept_verbatim(self):
        old = STUB_OWNER.format(t="Devil's Advocate")
        da, role, before_role, r, counts = self._run_shape(old, STUB_OWNER.format(t="Closer"))
        self.assertEqual(self._assert_nothing_lost(da, old, r, counts), "filled")
        self.assertIn("Handle the quarterly vendor audit for the owner", da.read_text())

    def test_devils_advocate_routed_title_over_client_text_above_the_floor_is_untouched(self):
        old = ("# Devil's Advocate - how-to.md  [ROUTED - WORK HANDLED BY GENERAL-TASK]\n\n"
               + "".join(f"Client rule {i}: we always confirm vendor {i} in writing before paying.\n"
                         for i in range(60)) + "\n\n")
        self.assertEqual(len(old.encode()), 4255)
        da, role, before_role, r, counts = self._run_shape(old, old.replace("Devil's Advocate", "Closer"))
        self.assertEqual(da.read_text(), old)
        self.assertIn("REVIEW audio/devils-advocate/how-to.md", r.stdout)

    def test_devils_advocate_routed_notice_under_the_floor_is_filled_and_kept_verbatim(self):
        old = "# Devil's Advocate - how-to.md  [ROUTED - WORK HANDLED BY GENERAL-TASK]\n\nSee the router.\n"
        da, role, before_role, r, counts = self._run_shape(old, old)
        self.assertEqual(self._assert_nothing_lost(da, old, r, counts), "filled")

    def test_devils_advocate_pure_stub_is_filled_and_kept_verbatim(self):
        stub = STUB_HYPHEN.format(t="Devil's Advocate")
        da = self.put("audio", "devils-advocate", stub)
        r = self.run_repair("--json")
        text = da.read_text()
        self.assertGreaterEqual(len(text.encode()), 3072, r.stdout)
        self.assertIn(stub, text)
        self.assertIn("## Kept from the original file (verbatim)", text)
        # second run changes nothing
        again = da.read_bytes()
        self.run_repair("--json")
        self.assertEqual(da.read_bytes(), again)

    def test_crlf_file_above_the_floor_on_disk_but_below_it_with_cr_stripped_stays_identical(self):
        lines = ["# Devil's Advocate - how-to.md  [PENDING - FILL FROM LIBRARY]", ""]
        lines += [f"{i}. Check item {i} before paying anyone in full" for i in range(1, 44)] + ["(client note)"]
        raw = ("\r\n".join(lines) + "\r\n").encode()
        short = 3060 - len(raw.replace(b"\r", b""))  # stripped length 3060, on-disk length 3060 + 46 CR bytes
        lines[-1] += " " * short
        raw = ("\r\n".join(lines) + "\r\n").encode()
        self.assertGreaterEqual(len(raw), 3072)
        self.assertLess(len(raw.replace(b"\r", b"")), 3072)
        da, r, counts = self._run_bytes(raw)
        self.assertEqual(da.read_bytes(), raw)
        self.assertEqual(self._assert_nothing_lost(da, raw, r, counts), "identical")
        self.assertEqual(counts["needs_manual_review"], 1)

    def test_crlf_lone_cr_and_invalid_utf8_files_are_filled_and_kept_byte_for_byte(self):
        shapes = {
            "crlf pure stub": STUB_HYPHEN.format(t="Devil's Advocate").replace("\n", "\r\n").encode(),
            "crlf thin, no signature": b"We confirm vendors.\r\nIn writing.\r\n",
            "lone CR": b"Check vendor.\rConfirm in writing.\r",
            "invalid utf-8 (cp1252)": b"We say \x93always confirm\x94 at the caf\xe9 first.\n",
            "crlf, no trailing newline": b"We confirm vendors.\r\nIn writing.",
        }
        for name, raw in shapes.items():
            with self.subTest(shape=name):
                da, r, counts = self._run_bytes(raw)
                self.assertEqual(self._assert_nothing_lost(da, raw, r, counts), "filled")
                self.assertIn(raw, da.read_bytes())
                again = da.read_bytes()
                self.run_repair("--json")
                self.assertEqual(da.read_bytes(), again, "second run changes nothing")

    def test_residual_threshold_is_exactly_more_than_three_lines_with_a_signature(self):
        """Pins the rule: below the floor, review only when a placeholder signature AND more than 3 residual lines."""
        hdr = self.HDR.format(t="Devil's Advocate")
        plain = lambda n: "".join(f"Client rule {i}: we always confirm vendor {i} in writing.\n" for i in range(n))
        cases = {
            "signature + 3 residual lines": (hdr + plain(3), "filled"),
            "signature + 4 residual lines": (hdr + plain(4), "identical"),
            "signature + 2 residual lines": (hdr + plain(2), "filled"),
            "no signature + 10 residual lines": (plain(10), "filled"),
            "no signature + 30 residual lines": (plain(30), "filled"),
        }
        for name, (old, want) in cases.items():
            with self.subTest(case=name):
                self.assertLess(len(old.encode()), 3072)
                da, r, counts = self._run_bytes(old.encode())
                self.assertEqual(self._assert_nothing_lost(da, old, r, counts), want)

    def test_role_doc_problem_at_exactly_the_floor(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("rps_under_test", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(SCRIPT.parent))
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.path.pop(0)
        for size, want_none in ((3071, False), (3072, True), (3073, True)):
            p = self.depts / f"floor-{size}.md"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"Real client line.\n" + b"x" * (size - 18))
            self.assertEqual(p.stat().st_size, size)
            self.assertEqual(mod.role_doc_problem(p) is None, want_none, size)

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
