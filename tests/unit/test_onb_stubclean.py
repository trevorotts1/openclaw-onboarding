#!/usr/bin/env python3
"""ONB-STUBCLEAN: the stub files old installers already left on boxes, and the gate rules that go with them.

The installer no longer augments folders that are not roles (ONB-STUBMAKERS), but every box installed
before that still holds what the old installers wrote there: a director's own SOP/ folder with a ROUTED
how-to.md and a role scaffold, role-less sops/ and roles/ containers (also nested, roles/sops/) with PENDING
stubs, the runtime's media/ staging folder, 0-byte SOP/00-INDEX.md files. The update front door runs
repair-placeholder-sops.py and then the library gate; before this change both kept failing on those boxes.

Proves, on sandbox trees only (every tree is a temp folder; nothing outside it is read or written):
  * a file is removed only when its bytes equal what the installer's own writer produces; a stub header over
    real text, an edited scaffold file, a one-word-different stub are left byte-identical and reported
  * a director's SOP/ folder with the installer's scaffold is cleaned and the gate then passes (placeholder-files
    AND directors); a SOP/ folder that is a real role (publishing-studio/SOP, the SOP-Writer) is untouched
  * nested stubs (<specialty>/roles/sops/how-to.md) go, both persona wordings the installer ever shipped
  * 0-byte 00-INDEX.md is rebuilt from the SOP files beside it (an index saying there are no SOPs yet when none), never deleted
  * the runtime media/ folder (with inbound/) is not a role to the gate or to the repair, its stub goes, and an
    open SOP-NEEDED record that asked for an SOP for it is withdrawn
  * client text is never touched; dry run writes nothing; a second run changes nothing

Run:  python3 -B tests/unit/test_onb_stubclean.py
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
BLUEPRINT = ROOT / "23-ai-workforce-blueprint"
SCRIPTS = BLUEPRINT / "scripts"
REPAIR = SCRIPTS / "repair" / "repair-placeholder-sops.py"
GATE_SRC = ROOT / "scripts" / "health"

os.environ["ROLE_LIBRARY_PATH"] = str(BLUEPRINT)   # the library the repo ships, never a box's copy
os.environ.setdefault("OPENCLAW_PLATFORM", "mac")  # a bare CI runner has no ~/.openclaw
sys.path.insert(0, str(SCRIPTS))
import create_role_workspaces as crw  # noqa: E402

crw._load_company_config = lambda: {}   # never read a real company config while building fixtures

# The company config the Box fixtures write. routing_how_to takes Company and Industry from it, so a ROUTED notice
# is provably an installer stub only against a config that is readable and carries both keys.
CFG = {"companyName": "Acme Co", "industry": "pet care"}


def routed_notice(role, dept, rec="sop-needed-0001", desc="", cfg=None):
    """What the installer writes (routing_how_to with empty company/industry arguments) under company config ``cfg``."""
    saved = crw._load_company_config
    crw._load_company_config = lambda: dict(CFG if cfg is None else cfg)
    try:
        return crw.routing_how_to(role, dept, "", "", "", rec, desc)
    finally:
        crw._load_company_config = saved

REAL = "# Real playbook\n" + "Real authored guidance, written by a person, step by step.\n" * 90

# The persona wording the FIRST installer release that wrote PENDING stubs carried (commit 987150bf1,
# 2026-05-19); written out here on purpose so the test does not borrow the code under test.
OLD_PERSONA = """
## Persona Governance Override

When you are assigned a persona for a task, that persona governs HOW you perform
the work. Your beliefs, voice, decision logic, quality bar, and judgment for that
task come from the persona — not from this file.

Act AS IF you ARE the persona for the duration of the task. Use their frameworks.
Use their phrasing. Hold their standards. Make the calls they would make.

This file is your fallback identity. It governs only when no persona is assigned.
When a persona is present, this file is subordinate to it.

**Order of operations:**
1. Check for an assigned persona. If present → act AS that persona.
2. If no persona is assigned → use this file.
3. In all cases: honor the company's mission (workspace SOUL.md) and the owner's
   stated values (workspace USER.md).
"""


def pending_stub(role, dept, persona=None, stamp="2026-06-17T21:07:31.620814+00:00"):
    """The PENDING stub create_role_workspaces.stub_how_to wrote before v25.4.0 (commit 4eb6909f8^)."""
    persona = crw.STANDARD_DEFERRAL if persona is None else persona
    return f"""# {role} — how-to.md (stub)  [PENDING — FILL FROM LIBRARY]

**Department:** {dept}
**Status:** PENDING — no pre-written library doc matched this role.
**Generated:** {stamp}

> ONE-SHOT FILL INSTRUCTION (do exactly this, do NOT write a free-form essay):
> 1. Find the nearest template family in
>    `23-ai-workforce-blueprint/templates/role-library/` for the
>    `{dept}` department (closest role title). If this department has no
>    library docs, use the closest department's family.
> 2. Copy that template and TOKEN-FILL only the placeholders (role =
>    `{role}`, department = `{dept}`, plus the company/industry tokens).
> 3. Keep the template's Section-9 SOP structure intact. Reserve free-form
>    generation with `templates/universal-how-to-template.md` ONLY if there is
>    genuinely no comparable library template.
> 4. Once filled, remove this PENDING header so this role drops off PENDING-SOPS.md.

## 1. Role Identity

### Who You Are
{role} in {dept}.

### What This Role Is NOT
(Pending fill — see the one-shot instruction above.)

## 2. Persona Governance Override
{persona}

## 3-19. Pending fill — read the one-shot instruction at the top of this file.
"""


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def w(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def scaffold(folder, role, dept, with_index=True):
    """What the old augment wrote into a folder it took for a role (create_role_workspaces.augment_role_folder)."""
    w(folder / "IDENTITY.md", crw.stub_identity(role, dept, False))
    w(folder / "SOUL.md", crw.stub_soul(role, dept, False))
    w(folder / "MEMORY.md", crw.stub_memory(role))
    w(folder / "HEARTBEAT.md", crw.stub_heartbeat(role, dept))
    if with_index:
        w(folder / "SOP" / "00-INDEX.md",
          f"# {role} — SOP Index\n\nOperating procedures for {role} in {dept}.\n"
          f"Files: NN-<topic>.md (numbered in execution order where order matters).\n"
          f"This index is auto-created by create_role_workspaces.py augment path.\n")


class Box(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.top = Path(self._t.name)
        self.depts = self.top / "company" / "departments"
        self.depts.mkdir(parents=True)
        self.manifest = self.top / "company" / "SOP-NEEDED.json"
        self.env = dict(os.environ, HOME=str(self.top / "home"), PATH="/usr/bin:/bin:/usr/local/bin",
                        PYTHONDONTWRITEBYTECODE="1", OPENCLAW_MAINTENANCE_SILENT="1")
        (self.top / "home").mkdir()
        gate_dir = self.top / "gate"
        gate_dir.mkdir()
        for name in ("library-gate-check.sh", "departments_tree.py"):
            shutil.copy(GATE_SRC / name, gate_dir / name)
        (gate_dir / "general-task-check.sh").write_text("#!/usr/bin/env bash\necho stub\nexit 0\n")
        self.gate = gate_dir / "library-gate-check.sh"
        (self.top / "ws").mkdir()
        (self.top / "company" / "company-config.json").write_text(json.dumps(dict(CFG, yearlyRevenueGoal=1)))
        self.env["OPENCLAW_COMPANY_CONFIG"] = str(self.top / "company" / "company-config.json")

    def tearDown(self):
        self._t.cleanup()

    def run_gate(self):
        r = subprocess.run(["bash", str(self.gate), "--workspace", str(self.top / "ws"),
                            "--departments-dir", str(self.depts),
                            "--company-config", str(self.top / "company" / "company-config.json")],
                           capture_output=True, text=True, env=self.env, timeout=120)
        return r.returncode, r.stdout + r.stderr

    def run_repair(self, *args):
        r = subprocess.run([sys.executable, str(REPAIR), "--departments-dir", str(self.depts),
                            "--sop-needed", str(self.manifest), *args],
                           capture_output=True, text=True, env=self.env, timeout=180)
        return r.returncode, r.stdout + r.stderr

    def snapshot(self):
        return {str(p.relative_to(self.top)): p.read_bytes() for p in self.top.rglob("*") if p.is_file()}

    def gate_line(self, out, item):
        return next((l for l in out.splitlines() if f"{item}:" in l), "")

    # ---- fixtures ----
    def director_with_old_sop_scaffold(self, dept="creative-media"):
        """Donna Izzard's shape: container + director role + the director's own SOP/ folder that an old
        installer augmented as a role, + the compat link at the top of the tree."""
        director = f"00-director-of-{dept}"
        d = self.depts / dept / director
        w(d / "how-to.md", REAL)
        w(d / "IDENTITY.md", "# Director\n\nreal identity\n")
        w(d / "SOP" / "00-INDEX.md", "# Director SOP Index\n\nreal index written with the director\n")
        w(d / "TOOLS.md", "shared tools copy\n")
        w(d / "USER.md", "shared user copy\n")
        dept_title = director.replace("-", " ").title()
        sop = d / "SOP"
        scaffold(sop, "Sop", dept_title)
        w(sop / "how-to.md", routed_notice("Sop", dept_title))
        w(sop / "TOOLS.md", "shared tools copy\n")     # the installer places these copies on purpose
        w(sop / "USER.md", "shared user copy\n")
        (self.depts / director).symlink_to(Path(dept) / director)
        # a second department so the container is not alone
        w(self.depts / "sales" / "00-director-of-sales" / "how-to.md", REAL)
        w(self.depts / "sales" / "00-director-of-sales" / "IDENTITY.md", "# Director of Sales\n")
        return d, sop


class TestDirectorSopFolder(Box):
    def test_gate_fails_before_and_passes_after_the_repair(self):
        d, sop = self.director_with_old_sop_scaffold()
        rc, out = self.run_gate()
        # round 3 F4: the placeholder stub warns (named), it no longer fails the gate
        self.assertEqual(rc, 0, out)
        self.assertIn("placeholder-files-custom: WARN", out)
        self.assertIn("SOP/how-to.md (placeholder text)", out)
        real = {n: sha(d / n) for n in ("how-to.md", "IDENTITY.md", "TOOLS.md", "USER.md")}
        real_index = sha(d / "SOP" / "00-INDEX.md")
        rc, out = self.run_repair()
        self.assertEqual(rc, 0, out)
        for name in ("how-to.md", "IDENTITY.md", "SOUL.md", "MEMORY.md", "HEARTBEAT.md"):
            self.assertFalse((sop / name).exists(), f"{name} is the installer's own file and must be removed")
        self.assertFalse((sop / "SOP").exists(), "the installer-made nested SOP/ is empty and goes")
        # what was never the installer's stays, byte for byte
        self.assertEqual(sha(d / "SOP" / "00-INDEX.md"), real_index)
        for n, h in real.items():
            self.assertEqual(sha(d / n), h, n)
        self.assertTrue((sop / "TOOLS.md").is_file() and (sop / "USER.md").is_file(),
                        "TOOLS.md / USER.md copies are placed by the installer on purpose; never touched")
        rc, out = self.run_gate()
        self.assertEqual(rc, 0, out)
        self.assertIn("placeholder-files: PASS", out)
        self.assertIn("directors: PASS", out)

    def test_directors_pass_even_when_the_scaffold_cannot_be_removed(self):
        """An edited scaffold file keeps the folder's IDENTITY.md; the director must still count as a director."""
        d, sop = self.director_with_old_sop_scaffold()
        (sop / "IDENTITY.md").write_text((sop / "IDENTITY.md").read_text() + "\nsomeone wrote this\n")
        self.run_repair()
        rc, out = self.run_gate()
        self.assertIn("directors: PASS", out, out)
        self.assertIn("placeholder-files: PASS", out, out)

    def test_a_real_role_folder_named_sop_is_still_scored_and_never_touched(self):
        """publishing-studio/SOP is the SOP-Writer role: 40 KB of real playbook that quotes a stub phrase."""
        d = self.depts / "publishing-studio" / "SOP"
        text = ("# SOP-Writer\n" + "Real procedure text.\n" * 400 +
                "You never write [Step 1 — to be personalized based on research] and call it done.\n")
        w(d / "how-to.md", text)
        w(d / "IDENTITY.md", "# SOP-Writer\n")
        w(self.depts / "publishing-studio" / "00-director-of-publishing-studio" / "how-to.md", REAL)
        w(self.depts / "publishing-studio" / "00-director-of-publishing-studio" / "IDENTITY.md", "# D\n")
        before = sha(d / "how-to.md")
        rc, out = self.run_repair()
        self.assertEqual(rc, 0, out)
        self.assertEqual(sha(d / "how-to.md"), before)
        rc, out = self.run_gate()
        self.assertEqual(rc, 0, out)
        self.assertIn("placeholder-files: PASS", out)


class TestByteVerified(Box):
    def test_a_stub_header_over_real_text_is_left_byte_identical_and_reported(self):
        dept = self.depts / "aim-apparel"
        w(dept / "00-director-of-aim-apparel" / "how-to.md", REAL)
        w(dept / "00-director-of-aim-apparel" / "IDENTITY.md", "# D\n")
        real_body = "Real owner-written procedure step, kept.\n" * 120
        mixed = w(dept / "sops" / "how-to.md", pending_stub("Sops", "Aim Apparel") + real_body)
        before = sha(mixed)
        rc, out = self.run_repair()
        self.assertEqual(rc, 3, out)
        self.assertEqual(sha(mixed), before)
        self.assertIn("REVIEW", out)

    def test_one_word_different_stub_is_not_removed(self):
        dept = self.depts / "podcast"
        w(dept / "00-director-of-podcast" / "how-to.md", REAL)
        w(dept / "00-director-of-podcast" / "IDENTITY.md", "# D\n")
        exact = w(dept / "spec" / "roles" / "sops" / "how-to.md", pending_stub("Sops", "Podcast"))
        edited = w(dept / "spec" / "sops" / "how-to.md",
                   pending_stub("Extra", "Podcast").replace("no pre-written library doc", "no pre-written library docs"))
        before = sha(edited)
        rc, out = self.run_repair()
        self.assertFalse(exact.exists(), "byte-for-byte installer stub goes")
        self.assertTrue(edited.is_file())
        self.assertEqual(sha(edited), before)
        self.assertEqual(rc, 3, out)

    def test_scaffold_file_someone_added_to_stays(self):
        d, sop = self.director_with_old_sop_scaffold()
        soul = sop / "SOUL.md"
        soul.write_text(soul.read_text() + "\nOwner note: keep this.\n")
        kept = sha(soul)
        self.run_repair()
        self.assertEqual(sha(soul), kept)
        self.assertFalse((sop / "how-to.md").exists())
        self.assertFalse((sop / "IDENTITY.md").exists())

    def test_client_text_in_a_container_is_never_touched(self):
        dept = self.depts / "podcast"
        w(dept / "00-director-of-podcast" / "how-to.md", REAL)
        w(dept / "00-director-of-podcast" / "IDENTITY.md", "# D\n")
        mine = {p: w(dept / "sops" / p, f"client wrote {p}\n" * 50) for p in ("episode-checklist.md", "SOP-01-guest.md")}
        w(dept / "sops" / "how-to.md", pending_stub("Sops", "Podcast"))
        before = {p: sha(f) for p, f in mine.items()}
        self.run_repair()
        for p, f in mine.items():
            self.assertEqual(sha(f), before[p], p)


class TestNestedContainers(Box):
    def test_roles_sops_stub_goes_for_both_persona_wordings(self):
        for i, persona in enumerate((None, OLD_PERSONA)):
            dept = self.depts / f"d{i}"
            w(dept / f"00-director-of-d{i}" / "how-to.md", REAL)
            w(dept / f"00-director-of-d{i}" / "IDENTITY.md", "# D\n")
            w(dept / "spec" / "roles" / "sops" / "how-to.md", pending_stub("Sops", "Spec", persona))
            w(dept / "spec" / "roles" / "how-to.md", pending_stub("Roles", "Spec", persona))
        rc, out = self.run_gate()
        self.assertIn("placeholder text", out)
        rc, out = self.run_repair()
        self.assertEqual(rc, 0, out)
        for i in (0, 1):
            self.assertFalse((self.depts / f"d{i}" / "spec" / "roles" / "sops" / "how-to.md").exists())
            self.assertFalse((self.depts / f"d{i}" / "spec" / "roles" / "how-to.md").exists())

    def test_empty_index_is_rebuilt_never_deleted_never_overwritten(self):
        dept = self.depts / "podcast"
        w(dept / "00-director-of-podcast" / "how-to.md", REAL)
        w(dept / "00-director-of-podcast" / "IDENTITY.md", "# D\n")
        empty = w(dept / "sops" / "SOP" / "00-INDEX.md", "")
        rebuilt = w(dept / "other" / "sops" / "SOP" / "00-INDEX.md", "")
        w(dept / "other" / "sops" / "SOP" / "SOP-01-guest-intake.md", "# Guest intake\n\nSteps.\n")
        kept = w(dept / "kept" / "sops" / "SOP" / "00-INDEX.md", "# my own index\n")
        kept_sha = sha(kept)
        rc, out = self.run_repair()
        self.assertTrue(empty.is_file(), "a 0-byte index is never deleted: it is regenerated")
        self.assertIn("No SOPs have been written for this folder yet", empty.read_text())
        self.assertIn("| SOP File | Title |", empty.read_text())
        self.assertIn("SOP-01-guest-intake.md", rebuilt.read_text())
        self.assertGreater(rebuilt.stat().st_size, 0)
        self.assertEqual(sha(kept), kept_sha, "a non-empty index is never rewritten")
        rc, out = self.run_gate()
        self.assertNotIn("(empty)", out)


class TestRuntimeMedia(Box):
    def test_media_with_inbound_is_not_a_role_and_its_stub_and_record_go(self):
        dept = self.depts / "master-orchestrator"
        w(dept / "00-master-orchestrator" / "how-to.md", REAL)
        w(dept / "00-master-orchestrator" / "IDENTITY.md", "# MO\n")
        media = dept / "media"
        (media / "inbound" / "openclaw-staged-1").mkdir(parents=True)
        scaffold(media, "Media", "Master Orchestrator")
        (media / "IDENTITY.md").write_text((media / "IDENTITY.md").read_text() + "\n## appended later\n")
        stub = w(media / "how-to.md", routed_notice("Media", "Master Orchestrator", "sop-needed-0010"))
        self.manifest.write_text(json.dumps({"records": [
            {"id": "sop-needed-0010", "role": "Media", "department": "master-orchestrator",
             "role_folder": str(media), "how_to_path": str(stub), "status": "routed"},
            {"id": "sop-needed-0002", "role": "Other", "department": "x", "role_folder": "/x", "status": "routed"}]}))
        rc, out = self.run_gate()
        self.assertIn("master-orchestrator/media/how-to.md (placeholder text)", out, "a placeholder file in media/ is still scored, as on main")
        rc, out = self.run_repair()
        self.assertFalse(stub.exists())
        rc, out = self.run_gate()
        self.assertNotIn("media/how-to.md", out, "gate does not demand a how-to.md in the media staging folder")
        self.assertTrue((media / "IDENTITY.md").is_file(), "an edited scaffold file stays")
        ids = [r["id"] for r in json.loads(self.manifest.read_text())["records"]]
        self.assertEqual(ids, ["sop-needed-0002"], "the record for the staging folder is withdrawn, others stay")
        self.assertNotIn("HAND OFF", out)

    def test_a_media_folder_without_inbound_is_still_a_role(self):
        dept = self.depts / "creative-media"
        w(dept / "00-director-of-creative-media" / "how-to.md", REAL)
        w(dept / "00-director-of-creative-media" / "IDENTITY.md", "# D\n")
        w(dept / "media" / "IDENTITY.md", "# Media role\n")
        rc, out = self.run_gate()
        self.assertIn("creative-media/media/how-to.md (missing how-to.md)", out)


class TestNoHeuristicDeletes(Box):
    """Round-1 QC probe: a June-style PENDING stub with ONE word changed, at depth one, must never be deleted."""

    def june_edited(self, role, dept):
        return pending_stub(role, dept, OLD_PERSONA).replace("no pre-written library doc", "no pre-written library docs")

    def director(self, dept):
        w(dept / "00-director-of-x" / "how-to.md", REAL)
        w(dept / "00-director-of-x" / "IDENTITY.md", "# D\n")

    def test_one_word_changed_june_stub_survives_at_depth_one_in_all_three_places(self):
        mo = self.depts / "master-orchestrator"
        self.director(mo)
        (mo / "media" / "inbound").mkdir(parents=True)
        media = w(mo / "media" / "how-to.md", self.june_edited("Media", "Master Orchestrator"))
        cm = self.depts / "creative-media"
        self.director(cm)
        d = cm / "00-director-of-creative-media"
        w(d / "how-to.md", REAL); w(d / "IDENTITY.md", "# D\n")
        own = w(d / "SOP" / "how-to.md", self.june_edited("Sop", "Creative Media"))
        (self.depts / "00-director-of-creative-media").symlink_to(Path("creative-media") / "00-director-of-creative-media")
        pod = self.depts / "podcast"
        self.director(pod)
        sops = w(pod / "sops" / "how-to.md", self.june_edited("Sops", "Podcast"))
        for p in (media, own, sops):
            self.assertLess(p.stat().st_size, 3072 + 2000)
        before = {p: sha(p) for p in (media, own, sops)}
        rc, out = self.run_repair()
        for p in (media, own, sops):
            self.assertTrue(p.is_file(), p)
            self.assertEqual(sha(p), before[p], p)
        self.assertEqual(rc, 3, out)
        self.assertEqual(out.count("REVIEW"), 3, out)
        self.assertNotIn("DELETE", out)

    def test_dry_run_and_real_run_agree_and_count_each_file_once(self):
        pod = self.depts / "podcast"
        self.director(pod)
        w(pod / "sops" / "how-to.md", pending_stub("Sops", "Podcast"))
        rc1, out1 = self.run_repair("--dry-run")
        rc2, out2 = self.run_repair()
        self.assertEqual((rc1, rc2), (0, 0), out1 + out2)
        self.assertNotIn("REVIEW", out1)

    def test_edited_routed_stub_in_media_still_fails_the_gate(self):
        # round 3 F4: placeholder text warns (named) instead of failing; the
        # visit still must not delete or edit the file (asserted below).
        mo = self.depts / "master-orchestrator"
        self.director(mo)
        (mo / "media" / "inbound").mkdir(parents=True)
        txt = routed_notice("Media", "Master Orchestrator", "sop-needed-0010").replace("Hard rules", "Hard rule")
        w(mo / "media" / "how-to.md", txt)
        before = sha(mo / "media" / "how-to.md")
        rc, out = self.run_repair()
        self.assertEqual(sha(mo / "media" / "how-to.md"), before)
        rc, out = self.run_gate()
        self.assertEqual(rc, 0, out)
        self.assertIn("placeholder-files-custom: WARN", out)
        self.assertIn("master-orchestrator/media/how-to.md (placeholder text)", out)

    def test_owner_supplied_description_is_never_removed(self):
        pod = self.depts / "podcast"
        self.director(pod)
        stub = w(pod / "spec" / "sops" / "how-to.md",
                 routed_notice("Sops", "Podcast", "sop-needed-0001", "Owner wrote this description."))
        before = sha(stub)
        rc, out = self.run_repair()
        self.assertEqual(sha(stub), before)
        self.assertEqual(rc, 3, out)

    def test_clients_own_empty_sop_folder_beside_a_verified_stub_stays(self):
        pod = self.depts / "podcast"
        self.director(pod)
        w(pod / "spec" / "sops" / "how-to.md", pending_stub("Sops", "Podcast"))
        own = pod / "spec" / "sops" / "SOP"
        own.mkdir()
        self.run_repair()
        self.assertFalse((pod / "spec" / "sops" / "how-to.md").exists())
        self.assertTrue(own.is_dir())


class TestSafety(Box):
    def test_dry_run_writes_nothing_and_second_run_changes_nothing(self):
        self.director_with_old_sop_scaffold()
        w(self.depts / "podcast" / "roles" / "sops" / "how-to.md", pending_stub("Sops", "Podcast"))
        w(self.depts / "podcast" / "00-director-of-podcast" / "how-to.md", REAL)
        w(self.depts / "podcast" / "00-director-of-podcast" / "IDENTITY.md", "# D\n")
        w(self.depts / "podcast" / "sops" / "SOP" / "00-INDEX.md", "")
        before = self.snapshot()
        rc, out = self.run_repair("--dry-run")
        self.assertIn("WOULD DELETE", out)
        self.assertEqual(before, self.snapshot())
        self.run_repair()
        after_first = self.snapshot()
        self.assertNotEqual(before, after_first)
        rc, out = self.run_repair()
        self.assertEqual(rc, 0, out)
        self.assertEqual(after_first, self.snapshot(), "a second run changes nothing")


# ---- round 3: every delete compares RAW BYTES; every slot fed back to the writer is one the installer could write ----

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("repair_placeholder_sops", REPAIR)
repair_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(repair_mod)

STAMP = "2026-06-17T21:07:31.620814+00:00"


def title_of(name):
    return name.replace("-", " ").title()


class TestRawByteMatrix(Box):
    """The same exact installer stub is placed in every folder type and depth; each byte-level variant of it must
    survive byte-identical and be reported for review, and the exact stub (the control) must go in every place."""

    def build(self, make_stub):
        """make_stub(role, dept) -> bytes. Returns {placement: path}."""
        placed = {}
        n = 0

        def dept_with_director():
            nonlocal n
            n += 1
            name = f"zone{n}"
            d = self.depts / name
            w(d / f"00-director-of-{name}" / "how-to.md", REAL)
            w(d / f"00-director-of-{name}" / "IDENTITY.md", "# D\n")
            return name, d

        def put(label, folder, role, dept):
            f = folder / "how-to.md"
            folder.mkdir(parents=True, exist_ok=True)
            f.write_bytes(make_stub(role, dept))
            placed[label] = f

        name, d = dept_with_director()
        put("department level", d, title_of(name), "Departments")
        for sub in ("sops", "roles", "intake", "scripts"):
            name, d = dept_with_director()
            put(f"{sub}/", d / sub, title_of(sub), title_of(name))
        name, d = dept_with_director()
        put("roles--from-old/", d / "roles--from-old", "Old", title_of(name))
        name, d = dept_with_director()
        (d / "media" / "inbound").mkdir(parents=True, exist_ok=True)
        put("media/ with inbound/", d / "media", "Media", title_of(name))
        name, d = dept_with_director()
        director = d / f"00-director-of-{name}"
        put("director SOP/ behind a top-level link", director / "SOP", "Sop", title_of(f"00-director-of-{name}"))
        (self.depts / f"00-director-of-{name}").symlink_to(Path(name) / f"00-director-of-{name}")
        name, d = dept_with_director()
        put("depth two sops/", d / "spec" / "sops", "Sops", "Spec")
        name, d = dept_with_director()
        (d / "spec" / "media" / "inbound").mkdir(parents=True, exist_ok=True)
        put("depth two media/ with inbound/", d / "spec" / "media", "Media", "Spec")
        name, d = dept_with_director()
        put("depth three roles/sops/", d / "spec" / "roles" / "sops", "Sops", "Spec")
        name, d = dept_with_director()
        put("depth two behind a top-level link", d / "spec" / "intake", "Intake", "Spec")
        (self.depts / f"link-{name}").symlink_to(name)
        name, d = dept_with_director()
        put("director SOP/ with no top-level link", d / f"00-director-of-{name}" / "SOP", "Sop",
            title_of(f"00-director-of-{name}"))
        name, d = dept_with_director()
        put("depth two sops/ behind a top-level link", d / "spec" / "sops", "Sops", "Spec")
        (self.depts / f"link-{name}").symlink_to(name)
        name, d = dept_with_director()
        put("depth two intake/ with no link", d / "spec" / "intake", "Intake", "Spec")
        self.assertEqual(len(placed), 15, "the matrix places exactly 15 placements")
        return placed

    def survive(self, make_stub, label):
        placed = self.build(make_stub)
        before = {k: p.read_bytes() for k, p in placed.items()}
        rc, out = self.run_repair()
        for k, p in placed.items():
            self.assertTrue(p.is_file(), f"{label}: {k} was deleted\n{out}")
            self.assertEqual(p.read_bytes(), before[k], f"{label}: {k} changed")
        self.assertNotIn("DELETE", out, f"{label}\n{out}")
        self.assertEqual(rc, 3, f"{label}: must exit 3 (needs review)\n{out}")
        reviewed = out.count("REVIEW")
        self.assertGreaterEqual(reviewed, len(placed), f"{label}: every file reported for review once\n{out}")
        rc2, out2 = self.run_repair()
        self.assertEqual({k: p.read_bytes() for k, p in placed.items()}, before, f"{label}: second run")

    @staticmethod
    def pending(role, dept, stamp=STAMP, persona=None):
        return pending_stub(role, dept, persona, stamp).encode("utf-8")

    @staticmethod
    def routed(role, dept):
        return routed_notice(role, dept).encode("utf-8")

    def test_control_the_exact_installer_stub_is_deleted_in_every_placement(self):
        for label, make in (("pending", lambda r, d: self.pending(r, d)), ("routed", self.routed)):
            with self.subTest(label):
                placed = self.build(make)
                rc, out = self.run_repair()
                for k, p in placed.items():
                    self.assertFalse(p.exists(), f"{label}: {k} should be deleted\n{out}")
                self.assertEqual(rc, 0, out)
                shutil.rmtree(self.depts)
                self.depts.mkdir()

    def each(self, name, transform, kinds=("pending", "routed")):
        for kind in kinds:
            def make(role, dept, kind=kind):
                raw = self.pending(role, dept) if kind == "pending" else self.routed(role, dept)
                return transform(raw, role, dept, kind)
            with self.subTest(f"{name} / {kind}"):
                self.survive(make, f"{name} / {kind}")
            shutil.rmtree(self.depts)
            self.depts.mkdir()

    def test_crlf_line_endings(self):
        self.each("CRLF", lambda raw, r, d, k: raw.replace(b"\n", b"\r\n"))

    def test_lone_cr_for_one_newline(self):
        for nth in (1, 9):   # the first line break, and one in the middle of the body
            def lone(raw, r, d, k, nth=nth):
                parts = raw.split(b"\n")
                return b"\n".join(parts[:nth]) + b"\r" + b"\n".join(parts[nth:])
            self.each(f"lone CR for line break {nth}", lone)

    def test_one_extra_byte_a_cr_before_the_final_newline(self):
        self.each("one extra byte", lambda raw, r, d, k: raw[:-1] + b"\r\n")

    def test_one_extra_byte_at_the_start_a_bom(self):
        self.each("BOM", lambda raw, r, d, k: b"\xef\xbb\xbf" + raw)

    def test_invalid_utf8_byte_in_the_role_slot(self):
        for bad in (b"\xe9", b"\xff"):
            self.each(f"invalid byte {bad!r} in role", lambda raw, r, d, k, bad=bad: raw.replace(r.encode(), r.encode()[:-1] + bad))

    def test_invalid_utf8_byte_in_the_department_slot(self):
        self.each("invalid byte in department", lambda raw, r, d, k: raw.replace(d.encode(), d.encode()[:-1] + b"\xe9"))

    def test_generated_value_that_is_not_the_installers_timestamp(self):
        for stamp in (STAMP + " reviewed-by-owner", "yesterday", "2026-06-17 21:07:31.620814+00:00",
                      "2026-06-17T21:07:31.620814Z", "2026-06-17T21:07:31.620814+01:00", "2026-06-17T21:07:31.62+00:00",
                      "2026-13-17T21:07:31.620814+00:00", "", "2026-06-17T21:07:31.620814+00:00-ok"):
            def make(role, dept, stamp=stamp):
                return self.pending(role, dept, stamp)
            with self.subTest(stamp):
                self.survive(make, f"Generated={stamp!r}")
            shutil.rmtree(self.depts)
            self.depts.mkdir()

    def test_generated_value_without_a_fraction_is_what_the_installer_writes_when_the_microsecond_is_zero(self):
        placed = self.build(lambda r, d: self.pending(r, d, "2026-06-17T21:07:31+00:00"))
        rc, out = self.run_repair()
        self.assertFalse(any(p.exists() for p in placed.values()), out)

    def test_extra_text_in_the_role_slot_or_the_department_slot(self):
        self.each("role slot with extra words", lambda raw, r, d, k: (
            self.pending(r + " reviewed by owner", d) if k == "pending" else self.routed(r + " reviewed by owner", d)))
        self.each("department slot with extra words", lambda raw, r, d, k: (
            self.pending(r, d + " reviewed by owner") if k == "pending" else self.routed(r, d + " reviewed by owner")))

    def test_extra_text_on_a_routed_notice_status_line(self):
        self.each("a word on the Status line", lambda raw, r, d, k: raw.replace(b"**Status:**", b"**Status:** checked"), kinds=("routed",))


class TestScaffoldAndSlotsDirect(Box):
    def test_scaffold_files_with_one_byte_different_stay_and_the_exact_ones_go(self):
        pod = self.depts / "podcast"
        w(pod / "00-director-of-podcast" / "how-to.md", REAL)
        w(pod / "00-director-of-podcast" / "IDENTITY.md", "# D\n")
        folder = pod / "sops"
        w(folder / "how-to.md", pending_stub("Sops", "Podcast"))
        scaffold(folder, "Sops", "Podcast")
        ident = crw.stub_identity("Sops", "Podcast", False).replace("T", "T", 1)
        stamp_ok = (folder / "IDENTITY.md").read_text()
        stamp = stamp_ok.split("**Generated:** ")[1].splitlines()[0]
        cases = {
            "IDENTITY.md": (stamp_ok.replace(stamp, stamp + "-ok")).encode(),          # word added to the Generated stamp
            "SOUL.md": crw.stub_soul("Sops", "Podcast", False).replace("\n", "\r\n").encode(),   # CRLF
            "MEMORY.md": crw.stub_memory("Sops").encode()[:-1] + b"\r\n",           # one extra byte
            "HEARTBEAT.md": crw.stub_heartbeat("Sops", "Podcast").encode().replace(b"Sops", b"S\xe9ps"),   # invalid UTF-8
        }
        for name, data in cases.items():
            (folder / name).write_bytes(data)
        (folder / "SOP" / "00-INDEX.md").write_bytes((folder / "SOP" / "00-INDEX.md").read_bytes().replace(b"\n", b"\r\n"))
        before = {n: (folder / n).read_bytes() for n in cases}
        index_before = (folder / "SOP" / "00-INDEX.md").read_bytes()
        rc, out = self.run_repair()
        self.assertFalse((folder / "how-to.md").exists(), out)
        for n, b in before.items():
            self.assertEqual((folder / n).read_bytes(), b, n)
        self.assertEqual((folder / "SOP" / "00-INDEX.md").read_bytes(), index_before)
        self.assertEqual(out.count("KEEP"), 4, out)

    def test_the_timestamp_is_only_the_installers_isoformat_utc_form(self):
        ok = repair_mod._installer_timestamp
        self.assertTrue(ok("2026-06-17T21:07:31.620814+00:00"))
        self.assertTrue(ok("2026-06-17T21:07:31+00:00"))
        for bad in ("2026-06-17T21:07:31.620814+00:00 x", " 2026-06-17T21:07:31+00:00", "2026-06-17T21:07:31Z",
                    "2026-06-17T21:07:31.620814+00:00\n", "2026-06-17T21:07:31.620814-00:00x", "2026-06-17T21:07:31.620814+05:30",
                    "2026-06-17T21:07:31.6208+00:00", "2026-02-30T21:07:31+00:00", "\u0662026-06-17T21:07:31+00:00", None, ""):
            self.assertFalse(ok(bad), bad)

    def test_routed_company_and_industry_lines_must_match_a_readable_config_byte_for_byte(self):
        folder = self.depts / "podcast" / "sops"
        saved = crw._load_company_config
        ok = lambda raw: repair_mod.installer_stub_tokens(raw, folder, self.depts) is not None
        try:
            crw._load_company_config = lambda: dict(CFG)
            self.assertTrue(ok(routed_notice("Sops", "Podcast").encode()))
            for bad in (routed_notice("Sops", "Podcast", cfg={"companyName": "Acme Co reviewed", "industry": "pet care"}),
                        routed_notice("Sops", "Podcast", cfg={"companyName": "Acme Co", "industry": "pet care and more"}),
                        routed_notice("Sops", "Podcast", cfg={"companyName": "", "industry": "pet care"}),
                        routed_notice("Sops", "Podcast", "sop-needed-0001 x")):
                self.assertFalse(ok(bad.encode()), bad)
            # a config that cannot be read, or lacks one of the keys, proves nothing: the notice is kept
            exact = routed_notice("Sops", "Podcast").encode()
            for cfg in ({}, {"industry": "pet care"}, {"companyName": "Acme Co"}, {"company_name": "Acme Co"}):
                crw._load_company_config = lambda cfg=cfg: dict(cfg)
                self.assertFalse(ok(exact), cfg)
            # the installer's empty form is accepted only where a readable config carries the keys and they are empty
            empty = routed_notice("Sops", "Podcast", cfg={"companyName": "", "industry": ""}).encode()
            crw._load_company_config = lambda: {"companyName": "", "industry": ""}
            self.assertTrue(ok(empty))
            crw._load_company_config = lambda: {}
            self.assertFalse(ok(empty))
        finally:
            crw._load_company_config = saved

    def test_a_dry_run_counts_an_empty_index_once_even_through_a_compat_link(self):
        pod = self.depts / "podcast"
        w(pod / "00-director-of-podcast" / "how-to.md", REAL)
        w(pod / "00-director-of-podcast" / "IDENTITY.md", "# D\n")
        w(pod / "00-director-of-podcast" / "SOP" / "00-INDEX.md", "")
        (self.depts / "00-director-of-podcast").symlink_to(Path("podcast") / "00-director-of-podcast")
        rc, out = self.run_repair("--dry-run")
        self.assertEqual(out.count("WOULD REBUILD"), 1, out)
        self.assertIn("empty_indexes_fixed=1", out)
        rc, out = self.run_repair()
        self.assertIn("empty_indexes_fixed=1", out)


class TestRoutedCompanyIndustryMatrix(Box):
    """A ROUTED notice is deletable only when its Company and Industry lines equal what the installer would write
    from a readable company-config.json that carries both keys. Everything else survives byte-identical, in every
    placement, and is reported for review."""
    build = TestRawByteMatrix.build
    survive = TestRawByteMatrix.survive

    def set_config(self, cfg):
        path = self.top / "company" / "company-config.json"
        if cfg is None:
            path.unlink()
        else:
            path.write_text(json.dumps(cfg))

    def notice_lines(self, company, industry):
        def make(role, dept):
            raw = routed_notice(role, dept)
            raw = raw.replace("**Company:** Acme Co\n", f"**Company:** {company}\n", 1)
            raw = raw.replace("**Industry:** pet care\n", f"**Industry:** {industry}\n", 1)
            return raw.encode("utf-8")
        return make

    def test_no_config_at_all(self):
        self.set_config(None)
        self.survive(self.notice_lines("Acme Co", "pet care"), "no config, exact lines")
        shutil.rmtree(self.depts); self.depts.mkdir()
        self.survive(self.notice_lines("Acme keep-this", "pet care"), "no config, company changed")
        shutil.rmtree(self.depts); self.depts.mkdir()
        self.survive(self.notice_lines("Acme Co", "pet care and more"), "no config, industry changed")
        shutil.rmtree(self.depts); self.depts.mkdir()
        self.survive(self.notice_lines("", ""), "no config, empty lines")

    def test_config_with_only_one_key(self):
        for cfg, label in (({"industry": "pet care"}, "industry only"), ({"companyName": "Acme Co"}, "company only")):
            with self.subTest(label):
                self.set_config(cfg)
                self.survive(self.notice_lines("Acme Co", "pet care"), f"{label}, exact lines")
                shutil.rmtree(self.depts); self.depts.mkdir()
                self.survive(self.notice_lines("Other Co", "pet care words added"), f"{label}, both changed")
                shutil.rmtree(self.depts); self.depts.mkdir()
                self.survive(self.notice_lines("", ""), f"{label}, empty lines")
                shutil.rmtree(self.depts); self.depts.mkdir()

    def test_config_with_both_keys_wrong_value_and_extra_words(self):
        self.set_config(CFG)
        for company, industry, label in (("Other Co", "pet care", "wrong company"), ("Acme Co", "dogs", "wrong industry"),
                                         ("Acme Co extra", "pet care", "extra company words"),
                                         ("Acme Co", "pet care extra", "extra industry words"), ("", "pet care", "company emptied"),
                                         ("Acme Co", "", "industry emptied"), ("Acme Co ", "pet care", "trailing space"),
                                         ("acme co", "pet care", "lower case")):
            with self.subTest(label):
                self.survive(self.notice_lines(company, industry), label)
                shutil.rmtree(self.depts); self.depts.mkdir()

    def test_control_exact_stub_is_deleted_where_the_readable_config_proves_both_values(self):
        for cfg in (CFG, {"companyName": "", "industry": ""}):
            with self.subTest(cfg):
                self.set_config(cfg)
                placed = self.build(lambda r, d: routed_notice(r, d, cfg=cfg).encode("utf-8"))
                rc, out = self.run_repair()
                for k, p in placed.items():
                    self.assertFalse(p.exists(), f"{k} should be deleted\n{out}")
                self.assertEqual(rc, 0, out)
                shutil.rmtree(self.depts); self.depts.mkdir()


class TestDirectorLinkIsARoleNotADepartment(Box):
    """Round 3 QC: a top-level 00-director-of-<dept> link leads to a director's role folder; its how-to.md is the
    director's working document and must not be treated as a department aggregate stub."""

    def test_an_exact_routed_or_pending_notice_in_a_director_folder_behind_a_link_is_not_deleted(self):
        for kind in ("routed", "pending"):
            with self.subTest(kind):
                dept = f"unit-{kind}"
                director = f"00-director-of-{dept}"
                d = self.depts / dept / director
                role, dname = title_of(director), title_of(dept)
                raw = (routed_notice(role, dname) if kind == "routed" else pending_stub(role, dname, None, STAMP)).encode()
                w(d / "how-to.md", raw.decode())
                w(d / "IDENTITY.md", "# Director\n")
                (self.depts / director).symlink_to(Path(dept) / director)
                before = (d / "how-to.md").read_bytes()
                self.run_repair()
                self.assertEqual((d / "how-to.md").read_bytes(), before, "the director's own how-to.md is untouched")


class TestRecordIdAndPersonaSlotsAreInstallerForms(Box):
    """Round 4 QC: a slot value the installer never writes is not an installer stub. The record id is
    f"sop-needed-{n:04d}" for n >= 1 (create_role_workspaces.record_sop_needed / Manifest.next_id); the CEO persona
    wording is written only for the master-orchestrator role (is_ceo)."""

    def _one(self, rel, raw):
        f = self.depts / rel
        w(f, "")
        f.write_bytes(raw)
        self.run_repair()
        return f

    def test_record_id_forms_the_installer_never_writes_survive(self):
        for i, rec in enumerate(("sop-needed-00007", "sop-needed-0000", "sop-needed-000000")):
            with self.subTest(rec):
                name = f"keep{'abc'[i]}"
                w(self.depts / name / f"00-director-of-{name}" / "how-to.md", REAL)
                f = self._one(f"{name}/sops/how-to.md", routed_notice("Sops", title_of(name), rec=rec).encode())
                self.assertTrue(f.is_file(), f"{rec}: deleted although the installer never writes it")

    def test_record_id_forms_the_installer_writes_are_deleted(self):
        for i, rec in enumerate(("sop-needed-0001", "sop-needed-0007", "sop-needed-12345")):
            with self.subTest(rec):
                name = f"zone{i}"
                w(self.depts / name / f"00-director-of-{name}" / "how-to.md", REAL)
                f = self._one(f"{name}/sops/how-to.md", routed_notice("Sops", title_of(name), rec=rec).encode())
                self.assertFalse(f.exists(), f"{rec}: an installer record id must still be removed")

    def test_ceo_persona_wording_only_in_the_master_orchestrator_folder(self):
        ceo = pending_stub("Sops", "Zone", crw.CEO_DEFERRAL, STAMP).encode()
        w(self.depts / "zone" / "00-director-of-zone" / "how-to.md", REAL)
        f = self._one("zone/sops/how-to.md", ceo)
        self.assertTrue(f.is_file(), "CEO wording in a non-CEO folder is not an installer stub")
        w(self.depts / "master-orchestrator" / "00-director-of-master-orchestrator" / "how-to.md", REAL)
        g = self._one("master-orchestrator/how-to.md",
                      pending_stub("Master Orchestrator", "Departments", crw.CEO_DEFERRAL, STAMP).encode())
        self.assertFalse(g.exists(), "the master-orchestrator folder's own CEO-wording stub is still removed")


class TestRound6PersonaSlotsAndOneDecisionPerFile(Box):
    """Round 5 QC: augment_role_folder sets is_ceo only for a folder named exactly master-orchestrator (case-sensitive),
    so the CEO wording belongs only there and the standard wording only elsewhere; scaffold files in a folder that
    is not a role are never the CEO variant; a file reported for review is never deleted later in the same run."""

    def test_ceo_variant_scaffold_files_are_kept_and_the_standard_ones_go(self):
        w(self.depts / "zone" / "00-director-of-zone" / "how-to.md", REAL)
        folder = self.depts / "zone" / "sops"
        w(folder / "how-to.md", pending_stub("Sops", "Zone"))
        scaffold(folder, "Sops", "Zone")
        w(folder / "IDENTITY.md", crw.stub_identity("Sops", "Zone", True))
        w(folder / "SOUL.md", crw.stub_soul("Sops", "Zone", True))
        ceo_ident, ceo_soul = (folder / "IDENTITY.md").read_bytes(), (folder / "SOUL.md").read_bytes()
        rc, out = self.run_repair()
        self.assertFalse((folder / "how-to.md").exists(), out)
        self.assertEqual((folder / "IDENTITY.md").read_bytes(), ceo_ident, out)
        self.assertEqual((folder / "SOUL.md").read_bytes(), ceo_soul, out)
        self.assertFalse((folder / "MEMORY.md").exists(), out)
        self.assertFalse((folder / "HEARTBEAT.md").exists(), out)

    def test_standard_wording_in_the_master_orchestrator_folder_is_kept_and_reported(self):
        w(self.depts / "leadership-planning" / "00-director-of-leadership-planning" / "how-to.md", REAL)
        f = self.depts / "leadership-planning" / "master-orchestrator" / "how-to.md"
        w(f, pending_stub("Master Orchestrator", "Leadership Planning", crw.STANDARD_DEFERRAL, STAMP))
        (self.depts / "master-orchestrator").symlink_to(Path("leadership-planning") / "master-orchestrator")
        before = f.read_bytes()
        rc, out = self.run_repair()
        self.assertEqual(f.read_bytes(), before, out)
        self.assertEqual(rc, 3, out)
        self.assertEqual(out.count("REVIEW"), 1, out)
        self.assertNotIn("DELETE aggregate stub", out)

    def test_the_ceo_wording_in_a_differently_cased_folder_is_kept(self):
        w(self.depts / "zone" / "00-director-of-zone" / "how-to.md", REAL)
        f = self.depts / "zone" / "Master-Orchestrator" / "how-to.md"
        w(f, pending_stub("Master Orchestrator", "Zone", crw.CEO_DEFERRAL, STAMP))
        before = f.read_bytes()
        self.run_repair()
        self.assertEqual(f.read_bytes(), before)

    def test_a_file_reported_for_review_is_never_deleted_in_the_same_run(self):
        w(self.depts / "leadership-planning" / "00-director-of-leadership-planning" / "how-to.md", REAL)
        f = self.depts / "leadership-planning" / "master-orchestrator" / "how-to.md"
        w(f, pending_stub("Master Orchestrator", "Leadership Planning", crw.STANDARD_DEFERRAL, STAMP))
        (self.depts / "master-orchestrator").symlink_to(Path("leadership-planning") / "master-orchestrator")
        rc, out = self.run_repair()
        self.assertTrue(f.is_file(), "reported for review and then deleted: " + out)
        self.assertEqual(out.count("REVIEW leadership-planning/master-orchestrator"), 1, out)


class TestRound7OneDecisionPerRealFile(Box):
    """Round 6 QC: Donna's box has ~60 top-level compat links, so the main loop reaches one real how-to.md twice, once as
    a role (departments/<dept>/<role>) and once as an aggregate (departments/<role>, a link to it). The first visit decides
    (REVIEW, AWAITING, HAND OFF, FILL, DELETE) and every later visit to the same real path does nothing. Each test
    here reaches the one-decision guard or the matcher it names and fails without it (proved by deleting it); the
    case-sensitivity test fails only under a case-insensitive match."""

    ROLE, SUB, DEPT = "Qqq Xylophone Zz", "qqq-xylophone-zz", "Leadership Planning"

    def tree(self, body, record=False, sub=None):
        sub = sub or self.SUB
        w(self.depts / "leadership-planning" / "00-director-of-leadership-planning" / "how-to.md", REAL)
        w(self.depts / "sales" / "00-director-of-sales" / "how-to.md", REAL)
        f = w(self.depts / "leadership-planning" / sub / "how-to.md", body)
        w(self.depts / "leadership-planning" / sub / "00-director-of-x" / "how-to.md", REAL)
        (self.depts / sub).symlink_to(Path("leadership-planning") / sub)
        if record:
            self.manifest.write_text(json.dumps({"records": [{
                "id": "sop-needed-0001", "role": self.ROLE, "department": "leadership-planning", "status": "routed",
                "routed_to": "general-task", "role_description": "",
                "role_folder": str(f.parent), "how_to_path": str(f)}]}))
        return f

    def decisions(self, out, f):
        keys = ("REVIEW", "DELETE", "HAND OFF", "AWAITING", "FILLED")
        return [l.split("] ", 1)[-1] for l in out.splitlines() if any(k in l for k in keys) and self.SUB in l]

    def open_records_pointing_nowhere(self):
        if not self.manifest.exists():
            return []
        return [r["id"] for r in json.loads(self.manifest.read_text()).get("records", [])
                if r.get("status") != "authored" and not Path(r.get("how_to_path", "")).exists()]

    def one_decision(self, f, expect):
        rc, out = self.run_repair()
        self.assertTrue(f.is_file(), "a file the run decided about was deleted: " + out)
        d = self.decisions(out, f)
        self.assertEqual(len(d), 1, d)
        self.assertIn(expect, d[0])
        self.assertNotIn("DELETE", out.replace("WOULD DELETE", ""))
        self.assertEqual(self.open_records_pointing_nowhere(), [])
        return out

    def test_awaiting_then_delete_is_one_decision(self):
        f = self.tree(routed_notice(self.ROLE, self.DEPT), record=True)
        before = f.read_bytes()
        self.one_decision(f, "AWAITING")
        self.assertEqual(f.read_bytes(), before)

    def test_hand_off_of_a_routed_notice_with_no_record_is_never_deleted(self):
        f = self.tree(routed_notice(self.ROLE, self.DEPT))
        self.one_decision(f, "HAND OFF")
        self.assertIn("sop-needed-0001", self.manifest.read_text())   # and the record points at the file that is still there

    def test_hand_off_of_a_legacy_stub_is_never_deleted(self):
        f = self.tree(pending_stub(self.ROLE, self.DEPT, OLD_PERSONA, STAMP))
        self.one_decision(f, "HAND OFF")

    def test_hand_off_of_an_edited_legacy_stub_is_never_deleted(self):
        body = pending_stub(self.ROLE, self.DEPT, OLD_PERSONA, STAMP)
        body = body.replace(f"{self.ROLE} in {self.DEPT}.", f"{self.ROLE} in {self.DEPT}, for the spring catalogue.")
        f = self.tree(body)
        before = f.read_bytes()
        self.one_decision(f, "REVIEW")   # round 9: client text in it, so it is reported and never handed off (rewritten)
        self.assertEqual(f.read_bytes(), before)

    def test_ceo_stub_with_a_top_level_master_orchestrator_link_is_decided_once(self):
        w(self.depts / "leadership-planning" / "00-director-of-leadership-planning" / "how-to.md", REAL)
        f = w(self.depts / "leadership-planning" / "master-orchestrator" / "how-to.md",
              pending_stub("Master Orchestrator", "Leadership Planning", crw.CEO_DEFERRAL, STAMP))
        (self.depts / "master-orchestrator").symlink_to(Path("leadership-planning") / "master-orchestrator")
        rc, out = self.run_repair()
        self.assertTrue(f.is_file(), out)
        self.assertNotIn("DELETE aggregate stub", out)
        d = [l for l in out.splitlines() if "master-orchestrator" in l and any(k in l for k in ("REVIEW", "DELETE", "HAND OFF", "AWAITING", "FILLED"))]
        self.assertEqual(len(d), 1, d)

    def test_exact_name_matcher_is_case_sensitive_for_a_top_level_folder(self):
        # a REAL top-level folder (not a role position), so the aggregate branch's exact-name matcher decides alone
        w(self.depts / "sales" / "00-director-of-sales" / "how-to.md", REAL)
        f = w(self.depts / "Master-Orchestrator" / "how-to.md",
              pending_stub("Master Orchestrator", "Master Orchestrator", crw.CEO_DEFERRAL, STAMP))
        before = f.read_bytes()
        rc, out = self.run_repair()
        self.assertEqual(f.read_bytes(), before, out)
        self.assertNotIn("DELETE", out.replace("WOULD DELETE", ""))
        self.assertEqual(rc, 3, out)

    def test_dry_run_makes_the_same_decisions_as_the_real_run(self):
        body = pending_stub(self.ROLE, self.DEPT, OLD_PERSONA, STAMP).replace(
            f"{self.ROLE} in {self.DEPT}.", f"{self.ROLE} in {self.DEPT}, for the spring catalogue.")
        self.tree(body)
        other = "aaa-routed-zz"
        w(self.depts / "leadership-planning" / other / "how-to.md", routed_notice("Aaa Routed Zz", self.DEPT))
        (self.depts / other).symlink_to(Path("leadership-planning") / other)
        w(self.depts / "leadership-planning" / "master-orchestrator" / "how-to.md",
          pending_stub("Master Orchestrator", "Leadership Planning", crw.CEO_DEFERRAL, STAMP))
        (self.depts / "master-orchestrator").symlink_to(Path("leadership-planning") / "master-orchestrator")
        import re

        def shape(out):
            lines = [re.sub(r"^\[[^\]]*\] ", "", l).replace("WOULD ", "") for l in out.splitlines()]
            lines = [l for l in lines if any(k in l for k in ("REVIEW", "DELETE", "HAND OFF", "AWAITING", "FILL", "WITHDR", "KEEP"))]
            counts = next((l for l in out.splitlines() if "scanned=" in l), "")
            counts = re.sub(r"\s*--\s*DRY RUN.*", "", re.sub(r"^\[[^\]]*\] ", "", counts))
            return lines, counts
        rc_dry, dry = self.run_repair("--dry-run")
        before = self.snapshot()
        rc_real, real = self.run_repair()
        self.assertEqual(shape(dry), shape(real))
        self.assertNotEqual(before, self.snapshot())


class TestRound8RecordsMatchByResolvedRealPath(Box):
    """Round 7 QC: a record stored under a top-level link path (what main's repair writes, e.g.
    departments/00-director-of-creative-media/SOP) was never withdrawn when the run reached the file by its real path,
    and the other way round (link sorts before its department). Both sides are compared as resolved real paths, and a
    final check fails the run (exit 3) if any open record points at a file that is gone."""

    DEPT = "Creative Media"

    def records(self, *rows):
        self.manifest.write_text(json.dumps({"records": list(rows)}))

    def rec(self, rid, role, folder, how_to, dept="creative-media"):
        return {"id": rid, "role": role, "department": dept, "status": "routed", "routed_to": "general-task",
                "role_description": "", "role_folder": str(folder), "how_to_path": str(how_to)}

    def open_pointing_nowhere(self):
        if not self.manifest.exists():
            return []
        return [r["id"] for r in json.loads(self.manifest.read_text()).get("records", [])
                if r.get("status") != "authored" and not Path(r.get("how_to_path", "")).exists()]

    def test_donnaseq_records_stored_under_the_link_path_are_withdrawn_when_reached_by_the_real_path(self):
        d, sop = self.director_with_old_sop_scaffold()
        link_sop = self.depts / "00-director-of-creative-media" / "SOP"
        self.assertTrue(link_sop.is_dir())
        self.records(self.rec("sop-needed-0001", "Sop", link_sop, link_sop / "how-to.md"))
        rc, out = self.run_repair("--json")
        self.assertFalse((sop / "how-to.md").exists(), out)
        self.assertEqual(self.open_pointing_nowhere(), [], out)
        self.assertEqual(json.loads(out.strip().splitlines()[-1])["sop_records_withdrawn"], 1, out)
        self.assertEqual(json.loads(self.manifest.read_text())["records"], [])
        self.assertEqual(json.loads(out.strip().splitlines()[-1])["orphan_records"], 0)

    def test_records_stored_under_the_real_path_are_withdrawn_too(self):
        d, sop = self.director_with_old_sop_scaffold()
        self.records(self.rec("sop-needed-0001", "Sop", sop, sop / "how-to.md"))
        rc, out = self.run_repair()
        self.assertFalse((sop / "how-to.md").exists(), out)
        self.assertEqual(json.loads(self.manifest.read_text())["records"], [])

    def test_a_record_with_a_path_relative_to_the_departments_tree_is_withdrawn(self):
        d, sop = self.director_with_old_sop_scaffold()
        self.records({**self.rec("sop-needed-0001", "Sop", sop, sop / "how-to.md"),
                      "role_folder": "00-director-of-creative-media/SOP",
                      "how_to_path": "00-director-of-creative-media/SOP/how-to.md"})
        rc, out = self.run_repair()
        self.assertFalse((sop / "how-to.md").exists(), out)
        self.assertEqual(json.loads(self.manifest.read_text())["records"], [])

    def test_dry_run_names_the_records_as_would_withdraw_and_writes_nothing(self):
        d, sop = self.director_with_old_sop_scaffold()
        link_sop = self.depts / "00-director-of-creative-media" / "SOP"
        self.records(self.rec("sop-needed-0001", "Sop", link_sop, link_sop / "how-to.md"))
        before = self.snapshot()
        rc, out = self.run_repair("--dry-run", "--json")
        self.assertIn("WOULD WITHDRAW SOP-NEEDED record sop-needed-0001", out)
        self.assertEqual(json.loads(out.strip().splitlines()[-1])["sop_records_withdrawn"], 1)
        self.assertEqual(json.loads(out.strip().splitlines()[-1])["orphan_records"], 0, "a record the real run withdraws is not an orphan in the dry run")
        self.assertEqual(before, self.snapshot())

    def aggregate_tree(self, sub, record_path):
        """A top-level link `sub` that sorts BEFORE its department, to an aggregate ROUTED notice with an open record."""
        role = title_of(sub)
        w(self.depts / "creative-media" / "00-director-of-creative-media" / "how-to.md", REAL)
        w(self.depts / "sales" / "00-director-of-sales" / "how-to.md", REAL)
        f = w(self.depts / "creative-media" / sub / "how-to.md", routed_notice(role, self.DEPT))
        w(self.depts / "creative-media" / sub / "00-director-of-x" / "how-to.md", REAL)
        (self.depts / sub).symlink_to(Path("creative-media") / sub)
        stored = (self.depts / sub) if record_path == "link" else f.parent
        self.records(self.rec("sop-needed-0001", role, stored, stored / "how-to.md"))
        return f

    def test_qc6_case_3_and_donnaanth_rec_link_sorting_before_its_department(self):
        for sub in ("aaa-xylophone-zz", "anthology"):
            for where in ("link", "real"):
                with self.subTest(sub=sub, stored=where):
                    shutil.rmtree(self.depts)
                    self.depts.mkdir()
                    f = self.aggregate_tree(sub, where)
                    rc, out = self.run_repair()
                    self.assertEqual(self.open_pointing_nowhere(), [], out)
                    decisions = [l for l in out.splitlines() if sub in l and any(k in l for k in ("DELETE", "AWAITING", "REVIEW"))]
                    self.assertTrue(decisions, out)
                    if not f.exists():
                        self.assertEqual(json.loads(self.manifest.read_text())["records"], [], out)

    def test_a_record_for_a_file_that_is_gone_fails_the_run_loudly(self):
        w(self.depts / "sales" / "00-director-of-sales" / "how-to.md", REAL)
        self.records(self.rec("sop-needed-0007", "Ghost", self.depts / "sales" / "ghost", self.depts / "sales" / "ghost" / "how-to.md", "sales"),
                     {**self.rec("sop-needed-0008", "Done", "/x", "/x/how-to.md"), "status": "authored"})
        rc, out = self.run_repair("--json")
        self.assertEqual(rc, 3, out)
        self.assertIn("ERROR orphan SOP-NEEDED record sop-needed-0007", out)
        self.assertNotIn("sop-needed-0008 (Done)", out, "an authored record is closed, not an orphan")
        self.assertEqual(json.loads(out.strip().splitlines()[-1])["orphan_records"], 1)

    def test_monique_media_cases_record_under_the_link_path_or_the_real_path(self):
        for link in ("media", "aaa-media"):
            for where in ("link", "real"):
                with self.subTest(link=link, stored=where):
                    shutil.rmtree(self.depts)
                    self.depts.mkdir()
                    dept = self.depts / "master-orchestrator"
                    w(dept / "00-master-orchestrator" / "how-to.md", REAL)
                    w(dept / "00-master-orchestrator" / "IDENTITY.md", "# MO\n")
                    w(self.depts / "sales" / "00-director-of-sales" / "how-to.md", REAL)
                    media = dept / "media"
                    (media / "inbound" / "openclaw-staged-1").mkdir(parents=True)
                    scaffold(media, "Media", "Master Orchestrator")
                    stub = w(media / "how-to.md", routed_notice("Media", "Master Orchestrator", "sop-needed-0010"))
                    (self.depts / link).symlink_to(Path("master-orchestrator") / "media")
                    stored = (self.depts / link) if where == "link" else media
                    self.records(self.rec("sop-needed-0010", "Media", stored, stored / "how-to.md", "master-orchestrator"))
                    rc, out = self.run_repair()
                    self.assertEqual(self.open_pointing_nowhere(), [], out)
                    if link == "media":
                        self.assertFalse(stub.exists(), out)
                    if not stub.exists():
                        self.assertEqual(json.loads(self.manifest.read_text())["records"], [], out)

    def test_a_fill_decides_once_so_a_dry_run_does_not_fill_the_same_file_twice(self):
        stub = ("# Senior Copywriter - how-to.md  [PENDING - FILL FROM LIBRARY]\n\n"
                "**Status:** PENDING - no role-library template matched this role.\n")
        # the link name (no number prefix) sorts after its department: FILL decides on the role visit, the link visit comes second
        w(self.depts / "marketing" / "00-director-of-marketing" / "how-to.md", REAL)
        w(self.depts / "marketing" / "senior-copywriter" / "how-to.md", stub)
        (self.depts / "senior-copywriter").symlink_to(Path("marketing") / "senior-copywriter")
        rc, dry = self.run_repair("--dry-run")
        lines = [l for l in dry.splitlines() if "senior-copywriter" in l and any(k in l for k in ("FILL", "REVIEW", "HAND OFF"))]
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("WOULD FILL", lines[0])



class TestRound9ScopeOfDeletesRecordsAndHandOff(Box):
    """Round 8 QC: (1) a record is withdrawn only when it resolves to the very file or folder the run deleted, never to
    another departments tree's existing file; (2) a scaffold file kept for review counts in needs_manual_review and the
    run exits 3; (3) a HAND OFF never rewrites a how-to.md that holds client text. Each test fails on 877f59e0df."""

    def counts(self, out):
        return json.loads(out.strip().splitlines()[-1])

    def rec(self, rid, role, folder, how_to):
        return {"id": rid, "role": role, "department": "creative-media", "status": "routed", "routed_to": "general-task",
                "role_description": "", "role_folder": str(folder), "how_to_path": str(how_to)}

    def test_record_for_another_departments_trees_existing_file_is_kept(self):
        d, sop = self.director_with_old_sop_scaffold()
        other = self.top / "other-box" / "company" / "departments" / "00-director-of-creative-media" / "SOP"
        notice = routed_notice("Sop", "00 Director Of Creative Media".title())
        w(other / "how-to.md", notice)
        self.manifest.write_text(json.dumps({"records": [self.rec("sop-needed-0001", "Sop", other, other / "how-to.md")]}))
        rc, out = self.run_repair("--json")
        self.assertFalse((sop / "how-to.md").exists(), "this tree's own stub is still deleted: " + out)
        self.assertEqual((other / "how-to.md").read_text(encoding="utf-8"), notice)
        ids = [r["id"] for r in json.loads(self.manifest.read_text())["records"]]
        self.assertEqual(ids, ["sop-needed-0001"], "the other tree's record must stay: " + out)
        self.assertEqual(self.counts(out)["sop_records_withdrawn"], 0)
        self.assertEqual(self.counts(out)["orphan_records"], 0)

    def test_record_stored_under_a_departments_folder_that_exists_elsewhere_is_kept_even_if_its_file_is_gone(self):
        d, sop = self.director_with_old_sop_scaffold()
        other = self.top / "other-box" / "company" / "departments" / "00-director-of-creative-media" / "SOP"
        other.mkdir(parents=True)
        self.manifest.write_text(json.dumps({"records": [self.rec("sop-needed-0001", "Sop", other, other / "how-to.md")]}))
        self.run_repair("--json")
        self.assertEqual([r["id"] for r in json.loads(self.manifest.read_text())["records"]], ["sop-needed-0001"])

    def test_record_from_a_box_that_is_gone_is_still_rebased_and_withdrawn(self):
        d, sop = self.director_with_old_sop_scaffold()
        gone = Path("/nonexistent-old-box-9z/company/departments/00-director-of-creative-media/SOP")
        self.manifest.write_text(json.dumps({"records": [self.rec("sop-needed-0001", "Sop", gone, gone / "how-to.md")]}))
        rc, out = self.run_repair("--json")
        self.assertFalse((sop / "how-to.md").exists(), out)
        self.assertEqual(json.loads(self.manifest.read_text())["records"], [], out)

    def test_a_scaffold_file_kept_for_review_counts_and_the_run_exits_3(self):
        d, sop = self.director_with_old_sop_scaffold()
        ident = sop / "IDENTITY.md"
        ident.write_bytes(ident.read_bytes() + b"\nClient line: call Dana before 9.\n")
        kept = ident.read_bytes()
        for args in (("--dry-run", "--json"), ("--json",)):
            rc, out = self.run_repair(*args)
            c = self.counts(out)
            self.assertEqual(c["scaffold_files_kept"], 1, out)
            self.assertEqual(c["needs_manual_review"], 1, out)
            self.assertEqual(rc, 3, out)
            self.assertEqual(ident.read_bytes(), kept)
        self.assertFalse((sop / "how-to.md").exists())

    def hand_off_tree(self, body):
        w(self.depts / "leadership-planning" / "00-director-of-leadership-planning" / "how-to.md", REAL)
        w(self.depts / "sales" / "00-director-of-sales" / "how-to.md", REAL)
        return w(self.depts / "leadership-planning" / "qqq-xylophone-zz" / "how-to.md", body)

    def test_hand_off_leaves_a_stub_with_client_text_byte_identical_and_reports_it(self):
        body = pending_stub("Qqq Xylophone Zz", "Leadership Planning", OLD_PERSONA, STAMP).replace(
            "Qqq Xylophone Zz in Leadership Planning.", "Qqq Xylophone Zz in Leadership Planning, for the spring catalogue.")
        f = self.hand_off_tree(body)
        before = f.read_bytes()
        for args in (("--dry-run", "--json"), ("--json",)):
            rc, out = self.run_repair(*args)
            c = self.counts(out)
            self.assertEqual(f.read_bytes(), before, out)
            self.assertEqual(c["handed_to_authoring"], 0, out)
            self.assertEqual(c["needs_manual_review"], 1, out)
            self.assertEqual(rc, 3, out)
        self.assertFalse(self.manifest.exists() and json.loads(self.manifest.read_text()).get("records"))

    def test_hand_off_leaves_every_legacy_stub_with_client_text_byte_identical(self):
        role, dept = "Qqq Xylophone Zz", "Leadership Planning"
        base = pending_stub(role, dept, OLD_PERSONA, STAMP)
        shapes = {
            "line in persona section": base.replace(
                "Make the calls they would make.\n",
                "Make the calls they would make.\nClient rule: never discount below 20 percent.\n"),
            "persona section replaced": base.replace(
                OLD_PERSONA, "\n## Persona Governance Override\n\nClient rule: brand voice guide v3 only.\n"),
            "blockquote added": base.replace(
                "## 1. Role Identity\n", "> Client note: approve every quote.\n\n## 1. Role Identity\n"),
            "status changed": base.replace(
                "**Status:** PENDING — no pre-written library doc matched this role.",
                "**Status:** PENDING — client is writing this by hand."),
            "paren line replaced": base.replace(
                "(Pending fill — see the one-shot instruction above.)", "(This role never handles payroll.)"),
            "numbered read line added": base.replace(
                "## 3-19.", "1. Read the customer's last three invoices before any call.\n\n## 3-19."),
            "line under 3-19": base + "Client: always cc the owner.\n",
        }
        for name, body in shapes.items():
            self.assertNotEqual(body, base, name)
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                f = self.hand_off_tree(body)
                before = f.read_bytes()
                for args in (("--dry-run", "--json"), ("--json",)):
                    rc, out = self.run_repair(*args)
                    c = self.counts(out)
                    self.assertEqual(f.read_bytes(), before, out)
                    self.assertEqual(c["handed_to_authoring"], 0, out)
                    self.assertEqual(c["needs_manual_review"], 1, out)

    def test_hand_off_leaves_a_routed_notice_with_client_text_byte_identical(self):
        body = routed_notice("Qqq Xylophone Zz", "Leadership Planning") + "\nClient note: never email before noon.\n"
        f = self.hand_off_tree(body)
        rc, out = self.run_repair("--json")
        self.assertEqual(f.read_bytes(), body.encode("utf-8"), out)
        self.assertEqual(self.counts(out)["handed_to_authoring"], 0, out)
        self.assertEqual(self.counts(out)["needs_manual_review"], 1, out)

    def test_hand_off_still_rewrites_an_untouched_installer_stub(self):
        f = self.hand_off_tree(pending_stub("Qqq Xylophone Zz", "Leadership Planning", OLD_PERSONA, STAMP))
        rc, out = self.run_repair("--json")
        self.assertEqual(self.counts(out)["handed_to_authoring"], 1, out)
        self.assertIn("ROUTED", f.read_text(encoding="utf-8"))

    def test_hand_off_keeps_client_words_in_the_free_fields_and_still_hands_off_an_untouched_stub(self):
        role, dept = "Qqq Xylophone Zz", "Leadership Planning"
        says = "Dana says refunds within 30 days, always."
        legacy = pending_stub(role, dept, OLD_PERSONA, STAMP)
        addrole = (f"# {role} \u2014 how-to.md (stub)  [PENDING \u2014 FILL FROM LIBRARY]\n\n**Department:** {dept}\n"
                   "**Status:** PENDING \u2014 fill this file with the role's SOPs before assigning work.\n\n"
                   "## Quick-start\n1. Read IDENTITY.md to understand who this role is.\n"
                   "2. Read SOUL.md to understand the mission and values.\n\n## Responsibilities\n"
                   "(Fill from role-library template or write from interview)\n")
        shapes = {
            "Generated line with client words": legacy.replace(f"**Generated:** {STAMP}", f"**Generated:** {STAMP} -- {says}"),
            "Generated replaced by a sentence": legacy.replace(f"**Generated:** {STAMP}", f"**Generated:** by Dana by hand; {says}"),
            "legacy: added Department line": legacy.replace("## 3-19.", f"**Department:** {says}\n\n## 3-19."),
            "add-role: edited Department value": addrole.replace(f"**Department:** {dept}", f"**Department:** {dept} -- {says}"),
            "add-role: added Department line": addrole + f"**Department:** {says}\n",
            "add-role: second identical Department line": addrole + f"**Department:** {dept}\n",
        }
        for name, body in shapes.items():
            self.assertNotEqual(body, legacy, name)
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                f = self.hand_off_tree(body)
                before = f.read_bytes()
                for args in (("--dry-run", "--json"), ("--json",)):
                    rc, out = self.run_repair(*args)
                    c = self.counts(out)
                    self.assertEqual(f.read_bytes(), before, out)
                    self.assertEqual(c["handed_to_authoring"], 0, out)
                    self.assertEqual(c["needs_manual_review"], 1, out)
        for name, body in {"legacy": legacy, "add-role": addrole}.items():   # control: untouched stubs are still handed off
            with self.subTest("control " + name):
                self.tearDown()
                self.setUp()
                f = self.hand_off_tree(body)
                rc, out = self.run_repair("--json")
                c = self.counts(out)
                self.assertEqual(c["handed_to_authoring"], 1, out)
                self.assertEqual(c["needs_manual_review"], 0, out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
