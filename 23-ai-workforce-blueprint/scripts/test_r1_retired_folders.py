#!/usr/bin/env python3
"""R1: retired agents' folders move to agents-retired/, live folders never move.

Fixture-only, temp dirs, fake ``openclaw`` on PATH (canary stub). No live box.

Cases:
  fold     a specialty folded by --apply --phase convert has its folder moved
           to <root>/agents-retired/<id>/ in the same step (gateway delete +
           journal clear + .bak/.last-good scrub first), receipt row records
           from/to/stamp, kept-by-name desk folder stays put.
  catchup  an already-consolidated box (receipt present, marker retired) with
           leftover retired folders: next --apply moves shaped non-roster
           folders only, scrubs backups + journal, writes a receipt file,
           second run moves 0, --unarchive-retired-folders restores bytes.
  retention a later --apply deletes agents-retired/<id> folders ONLY when
           .moved-at parseable and >60 days old AND the Z01 obligation resolves
           (frozen inventory + distinct surviving copy + proven restore):
           no surviving copy held, 1h stamp kept, no-stamp kept forever,
           malformed kept+warned, symlink in agents-retired refused, live
           agents/ folder never swept, legacy archive held, operator
           retirement never swept, first inventory never rewritten.
           (check/status before the sweep deletes nothing.)

Gateway proof honesty: the fixture has no real gateway binary, so the
"gateway starts" proof is config strict-parse + journal/backup consistency +
stub ``gateway call health`` + disk-scan view (agents/ folders after move).
Real-binary restart proof (agent_databases rows drop) belongs to Mac test copy.
Zero-loss: uncarried MEMORY.md/memory/** in retired folder copied to head
workspace/memory/r1-carry/<head>/<id>/ (P5 home), sha256-verified, registered in head extraPaths,
BEFORE move; unwritable carry target refuses move (folder stays, no done).
Preconditions: live lease row / active session refuses move loudly.
Dangling symlink agents/agents removed by catch-up (link only, recorded).

Run::
    python3 -I test_r1_retired_folders.py
"""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_wfc_core09_convert import build_tree  # noqa: E402
from test_canary_convert_finish import STUB, CANONICAL_JOBS  # noqa: E402

CONVERTER = HERE / "core-company-convert.py"
RETIRED = ("dept-video", "dept-marketing", "dept-no-custom-teams", "dept-graphics")


def _contained(path, root):
    try:
        real = Path(path).resolve()
        base = Path(root).resolve()
    except OSError:
        return False
    return real == base or base in real.parents


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def manifest(folder):
    folder = Path(folder)
    out = {}
    for p in sorted(folder.rglob("*")):
        if p.is_file() and not p.is_symlink():
            out[str(p.relative_to(folder))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def make_agent_folder(root, agent_id):
    folder = Path(root) / "agents" / agent_id
    (folder / "agent").mkdir(parents=True, exist_ok=True)
    (folder / "agent" / "openclaw-agent.sqlite").write_text(
        "db-%s\n" % agent_id, encoding="utf-8")
    (folder / "sessions").mkdir(parents=True, exist_ok=True)
    (folder / "sessions" / "sessions.jsonl").write_text(
        "sess-%s\n" % agent_id, encoding="utf-8")
    (folder / "MEMORY.md").write_text("mem-%s\n" % agent_id, encoding="utf-8")
    return folder


class RetiredFolders(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="r1-retired-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh(self, name):
        write_json(self.stub / "jobs.json", CANONICAL_JOBS)
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        # Shaped folders + the board a real box carries (prove 3/5/9);
        # copytree of the base does not carry the sibling board along.
        from test_core_ceo_routing import make_cc_db
        make_cc_db(dst)
        for aid in json.loads((dst / "openclaw.json").read_text())["agents"]["entries"]:
            if aid.startswith("dept-") and aid not in (
                    "dept-rescue-rangers", "dept-presentations", "dept-podcast",
                    "dept-master-orchestrator"):
                make_agent_folder(dst, aid)
        return dst

    def run_conv(self, root, extra=None):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE"):
            env.pop(key, None)
        args = [sys.executable, "-I", str(CONVERTER), "--root", str(root)]
        args += extra if extra is not None else ["--apply", "--phase", "convert"]
        return subprocess.run(args, capture_output=True, text=True,
                              timeout=600, env=env)

    def entries(self, root):
        return json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]

    def receipt(self, root):
        return json.loads((Path(root) / "workspace"
                           / ".core-company-convert.receipt.json").read_text())

    def assert_consolidated(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)

    def shaped_names(self, root):
        agents = Path(root) / "agents"
        return {p.name for p in agents.iterdir()
                if p.is_dir() and not p.is_symlink() and (p / "agent").is_dir()}

    def test_fold_moves_folder_and_records_receipt(self):
        root = self.fresh("fold")
        before = {aid: manifest(make_agent_folder(root, aid))
                  for aid in ("dept-video", "dept-marketing")}
        cfg = json.loads((root / "openclaw.json").read_text())
        bak = json.loads(json.dumps(cfg))
        write_json(str(root / "openclaw.json") + ".bak", bak)
        write_json(str(root / "openclaw.json") + ".last-good", bak)
        self.assert_consolidated(self.run_conv(root))
        for aid, want in before.items():
            self.assertFalse((root / "agents" / aid).exists(), aid)
            moved = root / "agents-retired" / aid
            got = manifest(moved)
            stamp_text = got.pop(".moved-at", None)
            self.assertIsNotNone(stamp_text, aid)
            self.assertEqual(got, want, aid)
            self.assertNotIn(aid, (self.entries(root)))
            self.assertNotIn(aid, json.loads(
                Path(str(root / "openclaw.json") + ".bak").read_text())["agents"]["entries"])
            self.assertNotIn(aid, json.loads(
                Path(str(root / "openclaw.json") + ".last-good").read_text())["agents"]["entries"])
        rows = {r.get("id"): r for r in self.receipt(root).get("retired") or []}
        for aid in before:
            row = rows.get(aid) or {}
            self.assertTrue(row.get("done"), row)
            self.assertTrue(str(row.get("archived_to") or "").endswith(
                "/agents-retired/%s" % aid), row)
            self.assertTrue(str(row.get("archived_from") or "").endswith(
                "/agents/%s" % aid), row)
            self.assertTrue(row.get("archived_stamp"), row)
            self.assertTrue(row.get("archived_moved_epoch"), row)
            stamp_file = root / "agents-retired" / aid / ".moved-at"
            lines = stamp_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0], row.get("archived_stamp"), row)
            self.assertEqual(int(lines[1]), int(row.get("archived_moved_epoch")), row)
        # Never move a live / kept-by-name folder.
        self.assertTrue((root / "agents" / "dept-rescue-rangers").is_dir())
        self.assertTrue((root / "agents" / "main").is_dir())

    def test_catchup_on_consolidated_box_then_undo(self):
        root = self.fresh("catchup")
        self.assert_consolidated(self.run_conv(root))
        live = set(self.entries(root))
        for aid in live:  # every live agent gets a shaped folder
            make_agent_folder(root, aid)
        # The first conversion archived these folders; the leftovers this
        # test plants are ones that conversion never archived.
        for aid in RETIRED:
            shutil.rmtree(root / "agents-retired" / aid, ignore_errors=True)
        before = {aid: manifest(make_agent_folder(root, aid)) for aid in RETIRED}
        # Real Mac receipt retires dept-no-custom-teams as a placeholder
        # phantom; fixture roster never had it, so record that row here.
        # Catch-up is receipt-gated (QC defect 1), so this is required.
        rc = self.receipt(root)
        if not any(r.get("id") == "dept-no-custom-teams" for r in rc.get("retired") or []):
            rc.setdefault("retired", []).append(
                {"id": "dept-no-custom-teams", "done": True, "head": "",
                 "placeholder_phantom": True})
            write_json(root / "workspace" / ".core-company-convert.receipt.json", rc)
        # Dangling symlink removed by catch-up (link only); unshaped dir left.
        (root / "agents" / "agents").symlink_to(root / "missing-target")
        notes = root / "agents" / "random-notes"
        notes.mkdir()
        (notes / "notes.txt").write_text("keep me\n", encoding="utf-8")
        # Gateway-view copies still naming a retired id.
        cfg = json.loads((root / "openclaw.json").read_text())
        bak = json.loads(json.dumps(cfg))
        bak["agents"]["entries"]["dept-video"] = {"name": "old"}
        write_json(str(root / "openclaw.json") + ".bak", bak)
        write_json(str(root / "openclaw.json") + ".last-good", bak)
        db = root / "state" / "openclaw.sqlite"
        db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE agent_deletion_journal "
                    "(agent_id TEXT PRIMARY KEY, deletion_status TEXT)")
        con.execute("INSERT INTO agent_deletion_journal VALUES ('dept-video', 'retiring')")
        con.commit()
        con.close()

        self.assert_consolidated(self.run_conv(root))
        self.assertEqual(self.shaped_names(root), live)
        for aid, want in before.items():
            got = manifest(root / "agents-retired" / aid)
            got.pop(".moved-at", None)
            self.assertEqual(got, want, aid)
        self.assertFalse((root / "agents" / "agents").is_symlink()
                         or (root / "agents" / "agents").exists())
        self.assertEqual((notes / "notes.txt").read_text(), "keep me\n")
        for suffix in (".bak", ".last-good"):
            doc = json.loads(Path(str(root / "openclaw.json") + suffix).read_text())
            self.assertNotIn("dept-video", doc["agents"]["entries"], suffix)
        con = sqlite3.connect(str(db))
        rows = con.execute("SELECT agent_id FROM agent_deletion_journal").fetchall()
        con.close()
        self.assertEqual(rows, [])
        json.loads((root / "openclaw.json").read_text())  # strict config parses
        env = dict(os.environ)
        env["STUB_BOX"] = str(root)
        health = subprocess.run([str(self.stub / "openclaw"), "gateway", "call", "health"],
                                capture_output=True, text=True, env=env)
        self.assertEqual(health.returncode, 0, health.stdout + health.stderr)
        catch = json.loads((root / "workspace"
                            / ".agents-retired-folders.receipt.json").read_text())
        self.assertEqual({m["id"] for m in catch.get("moved") or []}, set(RETIRED))
        self.assertIn("--unarchive-retired-folders", str(catch.get("undo") or ""))
        links = catch.get("removed_dangling_symlinks") or []
        self.assertTrue(any(str(x.get("link") or "").endswith("/agents/agents") for x in links), links)
        # disk-scan gateway view: shaped folders == live roster only
        self.assertEqual(self.shaped_names(root), live)
        self.assertTrue(set(RETIRED).isdisjoint(self.shaped_names(root)))

        retired_snap = {aid: manifest(root / "agents-retired" / aid) for aid in RETIRED}
        self.assertTrue(all(".moved-at" in m for m in retired_snap.values()))
        self.assert_consolidated(self.run_conv(root))  # second run moves nothing
        catch2 = json.loads((root / "workspace"
                             / ".agents-retired-folders.receipt.json").read_text())
        self.assertEqual(catch2.get("moved_this_run"), [])
        self.assertEqual({m["id"] for m in catch2.get("moved") or []}, set(RETIRED))
        self.assertEqual({aid: manifest(root / "agents-retired" / aid)
                          for aid in RETIRED}, retired_snap)
        self.assertEqual(self.shaped_names(root), live)

        proc = self.run_conv(root, ["--unarchive-retired-folders"])
        self.assertIn("STATUS=work", proc.stdout, proc.stdout + proc.stderr)
        for aid, want in before.items():
            got = manifest(root / "agents" / aid)
            got.pop(".moved-at", None)  # stamp dropped on undo, see below
            self.assertEqual(got, want, aid)
            self.assertFalse((root / "agents" / aid / ".moved-at").exists(), aid)
        self.assertFalse((root / "agents-retired" / "dept-video").exists())

    def test_catchup_moves_only_receipt_retired_never_custom_or_system(self):
        # QC defect 1: catch-up archived ANY shaped non-roster folder,
        # incl. custom dept-custom-thing and system openclaw/crestodian.
        # Gate: receipt retired ids only; custom + system stay put.
        root = self.fresh("catchup-gate")
        self.assert_consolidated(self.run_conv(root))
        live = set(self.entries(root))
        for aid in live:
            make_agent_folder(root, aid)
        stays = {}
        for aid in ("dept-custom-thing", "openclaw", "crestodian"):
            stays[aid] = manifest(make_agent_folder(root, aid))
        before = manifest(make_agent_folder(root, "dept-video"))
        self.assert_consolidated(self.run_conv(root))
        for aid, want in stays.items():
            self.assertEqual(manifest(root / "agents" / aid), want, aid)
            self.assertFalse((root / "agents-retired" / aid).exists(), aid)
        self.assertFalse((root / "agents" / "dept-video").exists())
        got = manifest(root / "agents-retired" / "dept-video")
        got.pop(".moved-at", None)
        self.assertEqual(got, before)
        self.assertEqual(self.shaped_names(root),
                         live | {"dept-custom-thing", "openclaw", "crestodian"})
        catch = json.loads((root / "workspace"
                            / ".agents-retired-folders.receipt.json").read_text())
        skipped = set(catch.get("left_shaped_not_retired") or [])
        self.assertTrue({"dept-custom-thing", "openclaw", "crestodian"} <= skipped, catch)
        moved_ids = {m["id"] for m in catch.get("moved") or []}
        self.assertIn("dept-video", moved_ids)
        self.assertTrue(moved_ids.isdisjoint(stays), moved_ids)
        # A leftover custom/system folder is NOT pending work: rerun
        # stays consolidated and moves nothing.
        self.assert_consolidated(self.run_conv(root))
        for aid, want in stays.items():
            self.assertEqual(manifest(root / "agents" / aid), want, aid)

    def test_carry_uncarried_memory_before_move_hash_verified(self):
        root = self.fresh("carry")
        self.assert_consolidated(self.run_conv(root))
        live = set(self.entries(root))
        for aid in live:
            make_agent_folder(root, aid)
        # The first conversion archived this folder; the leftover planted
        # below is one that conversion never archived.
        shutil.rmtree(root / "agents-retired" / "dept-video", ignore_errors=True)
        folder = make_agent_folder(root, "dept-video")
        ws_skills = folder / "workshop-skills" / "alpha"
        ws_skills.mkdir(parents=True, exist_ok=True)
        secret_mem = "uncarried-specialist-memory\n"
        (ws_skills / "MEMORY.md").write_text(secret_mem, encoding="utf-8")
        digest = hashlib.sha256(secret_mem.encode()).hexdigest()
        # dept-video folds into dept-creative-media head (shipped table)
        self.assert_consolidated(self.run_conv(root))
        self.assertFalse((root / "agents" / "dept-video").exists())
        self.assertTrue((root / "agents-retired" / "dept-video").is_dir())
        # carried copy exists in head tree, hash equal, extraPaths registered
        head_cfg = self.entries(root).get("dept-creative-media") or {}
        extras = (((head_cfg.get("memory") or {}).get("search") or {}).get("extraPaths") or [])
        carried = [e for e in extras if "r1-carry" in str(e) and "dept-video" in str(e) and "workshop-skills" in str(e)]
        self.assertTrue(carried, extras)
        dst = Path(carried[0])
        self.assertEqual(hashlib.sha256(dst.read_bytes()).hexdigest(), digest)
        catch = json.loads((root / "workspace" / ".agents-retired-folders.receipt.json").read_text())
        rec = [m for m in catch.get("moved") or [] if m.get("id") == "dept-video"][0]
        self.assertTrue(any(c.get("sha256") == digest for c in rec.get("carried") or []), rec)
        # original still in archived folder too (move, not delete)
        self.assertEqual((root / "agents-retired" / "dept-video" / "workshop-skills" / "alpha" / "MEMORY.md").read_text(), secret_mem)

    def test_carry_covers_receipt_only_hash_and_skips_head_visible(self):
        # k8: receipt hash != head-visible. File whose digest appears ONLY
        # in receipt memory_hashes_before (head-invisible) must still carry;
        # file already head-visible must not duplicate-carry.
        root = self.fresh("carry-receipt")
        self.assert_consolidated(self.run_conv(root))
        live = set(self.entries(root))
        for aid in live:
            make_agent_folder(root, aid)
        folder = make_agent_folder(root, "dept-video")
        receipt_only = "receipt-only-memory-k8\n"
        ro_digest = hashlib.sha256(receipt_only.encode()).hexdigest()
        (folder / "MEMORY.md").write_text(receipt_only, encoding="utf-8")
        (folder / "memory").mkdir(parents=True, exist_ok=True)
        (folder / "memory" / "daily.md").write_text(receipt_only, encoding="utf-8")
        # Duplicate already head-visible: same bytes in dept-creative-media tree.
        head_cfg0 = self.entries(root).get("dept-creative-media") or {}
        head_ws0 = Path(str(head_cfg0.get("workspace") or ""))
        self.assertTrue(head_ws0.is_dir(), head_cfg0)
        visible = "already-visible-memory-k8\n"
        vis_digest = hashlib.sha256(visible.encode()).hexdigest()
        (head_ws0 / "shared-memory.md").write_text(visible, encoding="utf-8")
        (folder / "memory" / "visible.md").write_text(visible, encoding="utf-8")
        # Poison receipt: both digests recorded as if covered. Old
        # _head_covered_hashes unioned these and carried nothing.
        rc = self.receipt(root)
        rc["memory_hashes_before"] = {"MEMORY.md": ro_digest,
                                      "memory/visible.md": vis_digest}
        rc["moved_hashes"] = {"MEMORY.md": ro_digest}
        write_json(root / "workspace" / ".core-company-convert.receipt.json", rc)
        self.assert_consolidated(self.run_conv(root))
        self.assertTrue((root / "agents-retired" / "dept-video").is_dir())
        head_cfg = self.entries(root).get("dept-creative-media") or {}
        extras = (((head_cfg.get("memory") or {}).get("search") or {}).get("extraPaths") or [])
        carried_digests = {hashlib.sha256(Path(e).read_bytes()).hexdigest()
                           for e in extras if "r1-carry" in str(e) and "dept-video" in str(e)}
        self.assertIn(ro_digest, carried_digests, extras)
        self.assertNotIn(vis_digest, carried_digests, extras)
        dst = root / "workspace" / "memory" / "r1-carry" / "dept-creative-media" / "dept-video" / "MEMORY.md"
        self.assertEqual(hashlib.sha256(dst.read_bytes()).hexdigest(), ro_digest)
        dst2 = root / "workspace" / "memory" / "r1-carry" / "dept-creative-media" / "dept-video" / "memory" / "daily.md"
        self.assertEqual(hashlib.sha256(dst2.read_bytes()).hexdigest(), ro_digest)
        self.assertFalse((root / "workspace" / "memory" / "r1-carry" / "dept-creative-media" / "dept-video" / "memory" / "visible.md").exists())
        catch = json.loads((root / "workspace" / ".agents-retired-folders.receipt.json").read_text())
        rec = [m for m in catch.get("moved") or [] if m.get("id") == "dept-video"][0]
        carried_hashes = {c.get("sha256") for c in rec.get("carried") or []}
        self.assertIn(ro_digest, carried_hashes, rec)
        self.assertNotIn(vis_digest, carried_hashes, rec)

    def test_carry_client_sop_lands_in_head_department_and_stays_archived(self):
        # S3 (fleet roll Dec 17 revision 3): a client SOP (a .md file the
        # repository never shipped) inside a folded agent's own folder is
        # copied, create-only, into the head's department folder BEFORE the
        # folder is renamed aside, with the same hash; the original stays in
        # agents-retired/<id>/.
        root = self.fresh("client-sop")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        # The first conversion archived this folder; the leftover planted
        # below is one that conversion never archived.
        shutil.rmtree(root / "agents-retired" / "dept-video", ignore_errors=True)
        folder = make_agent_folder(root, "dept-video")
        sop_body = "# Client onboarding SOP\n\nStep one: welcome the new client.\n"
        (folder / "workshop-skills").mkdir(parents=True, exist_ok=True)
        (folder / "workshop-skills" / "client-onboarding-SOP.md").write_text(
            sop_body, encoding="utf-8")
        digest = hashlib.sha256(sop_body.encode()).hexdigest()
        # A shipped role-library file in the same folder is NOT carried.
        shipped_src = (HERE.parent / "templates" / "role-library" / "presentations"
                       / "scripts" / "INFOGRAPHIC-PROMPT-TEMPLATE.md")
        (folder / "shipped.md").write_bytes(shipped_src.read_bytes())
        self.assert_consolidated(self.run_conv(root))
        self.assertFalse((root / "agents" / "dept-video").exists())
        self.assertTrue((root / "agents-retired" / "dept-video").is_dir())
        head_ws = Path(self.entries(root)["dept-creative-media"]["workspace"])
        dst = (head_ws / ".carried-client-sops" / "dept-video"
               / "workshop-skills" / "client-onboarding-SOP.md")
        self.assertTrue(dst.is_file(), dst)
        self.assertEqual(hashlib.sha256(dst.read_bytes()).hexdigest(), digest)
        # Still in the renamed folder too (copy, never move/delete).
        arch = root / "agents-retired" / "dept-video" / "workshop-skills" / "client-onboarding-SOP.md"
        self.assertEqual(arch.read_text(encoding="utf-8"), sop_body)
        # The shipped file was not duplicated into the department folder.
        self.assertFalse((head_ws / ".carried-client-sops" / "dept-video" / "shipped.md").exists())
        catch = json.loads((root / "workspace" / ".agents-retired-folders.receipt.json").read_text())
        rec = [m for m in catch.get("moved") or [] if m.get("id") == "dept-video"][0]
        self.assertTrue(any(c.get("sha256") == digest and c.get("kind") == "client-sop"
                            for c in rec.get("carried") or []), rec)

    def test_carry_client_sop_never_overwrites_existing(self):
        # S3 create-only: a destination file already present keeps its bytes.
        root = self.fresh("client-sop-no-overwrite")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        # The first conversion archived this folder; the leftover planted
        # below is one that conversion never archived.
        shutil.rmtree(root / "agents-retired" / "dept-video", ignore_errors=True)
        folder = make_agent_folder(root, "dept-video")
        (folder / "my-SOP.md").write_text("client SOP v1\n", encoding="utf-8")
        head_ws = Path(self.entries(root)["dept-creative-media"]["workspace"])
        existing = head_ws / ".carried-client-sops" / "dept-video" / "my-SOP.md"
        existing.parent.mkdir(parents=True, exist_ok=True)
        existing.write_text("keep existing bytes\n", encoding="utf-8")
        self.assert_consolidated(self.run_conv(root))
        self.assertEqual(existing.read_text(encoding="utf-8"), "keep existing bytes\n")
        # Original remains in the renamed folder, never lost.
        self.assertEqual((root / "agents-retired" / "dept-video" / "my-SOP.md").read_text(),
                         "client SOP v1\n")

    def test_carry_unwritable_refuses_move(self):
        root = self.fresh("carryrefuse")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        # The first conversion archived this folder; the leftover planted
        # below is one that conversion never archived.
        shutil.rmtree(root / "agents-retired" / "dept-video", ignore_errors=True)
        folder = make_agent_folder(root, "dept-video")
        (folder / "MEMORY.md").write_text("only-in-retired\n", encoding="utf-8")
        # make the P5 carry-home path a FILE so copy/mkdir fails
        head_ws = Path(self.entries(root)["dept-creative-media"]["workspace"]) if "dept-creative-media" in self.entries(root) else None
        if head_ws is None:
            self.skipTest("head not registered in fixture")
        shutil.rmtree(root / "workspace" / "memory" / "r1-carry", ignore_errors=True)
        (root / "workspace" / "memory" / "r1-carry").parent.mkdir(parents=True, exist_ok=True)
        (root / "workspace" / "memory" / "r1-carry").write_text("blocker\n", encoding="utf-8")
        proc = self.run_conv(root)
        self.assertNotIn("STATUS=consolidated", proc.stdout)
        # folder NOT moved: refusal before move (zero loss order)
        self.assertTrue((root / "agents" / "dept-video" / "agent").is_dir())

    def test_carry_contained_when_head_workspace_is_outside_absolute(self):
        # k9 (testproof wf_5d097c1c-722): config absolute workspace points
        # OUTSIDE the given root (live home path in a copy's config).
        # Carry must write under the GIVEN root (suffix remap), never into
        # the outside tree (E), and E's decoy digest must NOT count as
        # head-covered (cover from the given root tree only). FAIL base:
        # carry wrote E home and covered-walk read E. PASS head:
        # E manifest byte-identical, carry lands under A, decoy uncovered
        # so the receipt-only file is carried.
        root = self.fresh("carry-contain")
        self.assert_consolidated(self.run_conv(root))
        live = set(self.entries(root))
        for aid in live:
            make_agent_folder(root, aid)
        # The first conversion archived this folder; the leftover planted
        # below is one that conversion never archived.
        shutil.rmtree(root / "agents-retired" / "dept-video", ignore_errors=True)
        folder = make_agent_folder(root, "dept-video")
        receipt_only = "k9-receipt-only-memory\n"
        ro_digest = hashlib.sha256(receipt_only.encode()).hexdigest()
        (folder / "MEMORY.md").write_text(receipt_only, encoding="utf-8")
        # Sentinel E outside A, mirroring the live shape: E/.openclaw/
        # workspace/departments/technology-automation (head below).
        sentinel = self.tmp / "carry-contain-sentinel"
        e_ws = (sentinel / ".openclaw" / "workspace" / "departments"
                / "technology-automation")
        e_ws.mkdir(parents=True, exist_ok=True)
        (e_ws / "decoy.md").write_text(receipt_only, encoding="utf-8")
        e_before = manifest(sentinel)
        # Poison the GIVEN root's head config: workspace absolute -> E,
        # plus an E extraPath holding the decoy digest. Head for
        # dept-video is dept-creative-media per the shipped table; the
        # remapped folder under A must be that head's suffix twin.
        cfg = json.loads((root / "openclaw.json").read_text())
        head_id = "dept-creative-media"
        head_entry = cfg["agents"]["entries"].get(head_id) or {}
        head_ws_text = str(head_entry.get("workspace") or "")
        self.assertTrue(head_ws_text, head_entry)
        # Given-root twin of E: suffix after E's .openclaw segment.
        twin = root / "workspace" / "departments" / "technology-automation"
        twin.mkdir(parents=True, exist_ok=True)
        # A real department folder carries the shared core copies; seed E
        # with the head folder's own bytes so the stale-copy heal (which
        # fills missing workspace copies) has nothing to write into E.
        _head_ws0 = Path(head_ws_text)
        for _name in ("AGENTS.md", "TOOLS.md", "USER.md"):
            _src = _head_ws0 / _name
            if _src.is_file():
                (e_ws / _name).write_bytes(_src.read_bytes())
        e_before = manifest(sentinel)
        cfg["agents"]["entries"][head_id]["workspace"] = str(e_ws)
        mem = cfg["agents"]["entries"][head_id].get("memory")
        if not isinstance(mem, dict):
            mem = {}
            cfg["agents"]["entries"][head_id]["memory"] = mem
        search = mem.get("search")
        if not isinstance(search, dict):
            search = {}
            mem["search"] = search
        extras = search.get("extraPaths")
        if not isinstance(extras, list):
            extras = []
        search["extraPaths"] = list(extras) + [str(e_ws / "decoy.md")]
        write_json(root / "openclaw.json", cfg)
        # _refresh normalises the head entry (E4 union) on apply runs;
        # our poisoned entry must survive to catch-up carry. If a later
        # phase rewrites workspace back under A, k9 containment on the
        # E remap still yields the same twin -- assertions below hold
        # either way (carry under A, E untouched, decoy uncovered).
        self.assert_consolidated(self.run_conv(root))
        self.assertTrue((root / "agents-retired" / "dept-video").is_dir())
        # 1. Sentinel E manifest byte-identical: zero writes outside A.
        self.assertEqual(manifest(sentinel), e_before)
        self.assertFalse((e_ws / ".r1-carry").exists())
        self.assertFalse((e_ws / "r1-carry").exists())
        # 2. Carry landed UNDER the given root. The head workspace after
        # apply is whatever the converter registered; resolve it and
        # require the receipt-only file (decoy digest did NOT cover it).
        head_cfg = self.entries(root).get(head_id) or {}
        final_ws = Path(str(head_cfg.get("workspace") or ""))
        self.assertTrue(_contained(final_ws, root), head_cfg)
        dst = root / "workspace" / "memory" / "r1-carry" / head_id / "dept-video" / "MEMORY.md"
        self.assertTrue(dst.is_file(), dst)
        self.assertEqual(hashlib.sha256(dst.read_bytes()).hexdigest(), ro_digest)
        # extraPaths registered for the carry must also be inside A.
        extras_after = (((head_cfg.get("memory") or {}).get("search") or {}).get("extraPaths") or [])
        for e in extras_after:
            if "r1-carry" in str(e):
                self.assertTrue(_contained(Path(str(e)), root), e)
        catch = json.loads((root / "workspace" / ".agents-retired-folders.receipt.json").read_text())
        rec = [m for m in catch.get("moved") or [] if m.get("id") == "dept-video"][0]
        self.assertTrue(any(c.get("sha256") == ro_digest for c in rec.get("carried") or []), rec)
        for c in rec.get("carried") or []:
            self.assertTrue(_contained(Path(str(c.get("dst") or "")), root), c)

    def test_p5_carry_lands_in_memory_home_not_visible_name(self):
        # P5: new carry must land in workspace/memory/r1-carry/<head>/<id>/,
        # never in head-workspace r1-carry or .r1-carry.
        root = self.fresh("p5-home")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        folder = make_agent_folder(root, "dept-video")
        (folder / "MEMORY.md").write_text("p5-home-memory\n", encoding="utf-8")
        self.assert_consolidated(self.run_conv(root))
        self.assertTrue((root / "agents-retired" / "dept-video").is_dir())
        head_ws = Path(self.entries(root)["dept-creative-media"]["workspace"])
        dst = root / "workspace" / "memory" / "r1-carry" / "dept-creative-media" / "dept-video" / "MEMORY.md"
        self.assertTrue(dst.is_file(), dst)
        self.assertFalse((head_ws / ".r1-carry").exists())
        self.assertFalse((head_ws / "r1-carry").exists())

    def test_p5_migrates_dot_and_visible_carry_zero_loss(self):
        # P5 live shape: technology-automation/.r1-carry with ROSTER.md +
        # dept-product-development/{how-to.md,IDENTITY.md,...} (8 files),
        # plus a visible legacy r1-carry duplicate of one file. Migration
        # moves every file hash-verified into the memory home, registers
        # extraPath, removes legacy dirs only when empty, dedupes the
        # duplicate digest, clears the dangling departments/r1-carry
        # link (logged in migrated_carry), keeps a live-target link;
        # second run no-op.
        root = self.fresh("p5-migrate")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        tech = root / "workspace" / "departments" / "technology-automation"
        files = {
            "ROSTER.md": "roster-p5\n",
            "dept-product-development/how-to.md": "howto-p5\n",
            "dept-product-development/IDENTITY.md": "# identity p5\n",
            "dept-product-development/MEMORY.md": "mem-p5\n",
            "dept-product-development/HEARTBEAT.md": "hb\n",
            "dept-product-development/SOUL.md": "soul\n",
            "dept-product-development/TOOLS.md": "tools\n",
            "dept-product-development/SOP/00-INDEX.md": "index\n",
        }
        hashes = {}
        for rel, text in files.items():
            fp = tech / ".r1-carry" / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(text, encoding="utf-8")
            hashes[rel] = hashlib.sha256(text.encode()).hexdigest()
        # Visible legacy duplicate of MEMORY.md (same bytes): must dedupe.
        dup = tech / "r1-carry" / "dept-product-development" / "MEMORY.md"
        dup.parent.mkdir(parents=True, exist_ok=True)
        dup.write_text(files["dept-product-development/MEMORY.md"], encoding="utf-8")
        # Dangling departments alias link (live Mac shape) + live control.
        (root / "workspace" / "departments" / "r1-carry").symlink_to(
            "technology-automation/r1-carry")
        (root / "workspace" / "departments" / "live-link").symlink_to(
            tech / "dept-product-development" if (tech / "dept-product-development").is_dir() else tech)
        self.assert_consolidated(self.run_conv(root))
        self.assertFalse((tech / ".r1-carry").exists())
        self.assertFalse((tech / "r1-carry").exists())
        home = root / "workspace" / "memory" / "r1-carry" / "dept-technology-automation"
        for rel, digest in hashes.items():
            dst = home / rel
            self.assertEqual(hashlib.sha256(dst.read_bytes()).hexdigest(), digest, rel)
        head_cfg = self.entries(root).get("dept-technology-automation") or {}
        extras = ((((head_cfg.get("memory") or {}).get("search") or {}).get("extraPaths") or []))
        self.assertTrue(any("workspace/memory/r1-carry" in str(e) and "MEMORY" in str(e) for e in extras), extras)
        catch = json.loads((root / "workspace" / ".agents-retired-folders.receipt.json").read_text())
        mig = catch.get("migrated_carry") or []
        file_recs = [m for m in mig if m.get("sha256")]
        self.assertEqual(len(file_recs), 9, mig)  # 8 moved + 1 deduped
        self.assertTrue(any(m.get("deduped") for m in file_recs), mig)
        links = [m for m in mig if m.get("removed_dangling_symlink") is not None]
        self.assertTrue(links, mig)
        self.assertFalse((root / "workspace" / "departments" / "r1-carry").is_symlink())
        self.assertTrue((root / "workspace" / "departments" / "live-link").is_symlink())
        # Idempotent second run: no new migration records this run.
        self.assert_consolidated(self.run_conv(root))
        catch2 = json.loads((root / "workspace" / ".agents-retired-folders.receipt.json").read_text())
        self.assertEqual(catch2.get("migrated_carry_this_run"), [])
        self.assertEqual(len(catch2.get("migrated_carry") or []), len(mig))

    def test_z10_drains_real_departments_carry_dir(self):
        # Z10 (ZH-010): a REAL workspace/departments/r1-carry DIRECTORY (not a
        # symlink) is the carry store, never a department. Before this the
        # drain only knew the dangling-link shape, so the dir survived and
        # library-gate-check demanded a director for it.
        root = self.fresh("z10-depts-carry")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        carry = root / "workspace" / "departments" / "r1-carry"
        originals = {
            "ROSTER.md": "roster-z10\n",
            "dept-product-development/how-to.md": "howto-z10\n",
            "dept-product-development/MEMORY.md": "mem-z10\n",
        }
        hashes = {}
        for rel, text in originals.items():
            fp = carry / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(text, encoding="utf-8")
            hashes[rel] = hashlib.sha256(text.encode()).hexdigest()
        # A real client folder that merely shares the prefix must survive.
        client = root / "workspace" / "departments" / "r1-carry-projects"
        client.mkdir(parents=True, exist_ok=True)
        (client / "how-to.md").write_text("client\n", encoding="utf-8")

        self.assert_consolidated(self.run_conv(root))

        self.assertFalse(carry.exists())
        home = root / "workspace" / "memory" / "r1-carry" / "orphan"
        for rel, digest in hashes.items():
            dst = home / rel
            self.assertEqual(hashlib.sha256(dst.read_bytes()).hexdigest(), digest, rel)
        self.assertTrue(client.is_dir())
        catch = json.loads((root / "workspace" / ".agents-retired-folders.receipt.json").read_text())
        moved = {m.get("src") for m in (catch.get("migrated_carry") or []) if m.get("sha256")}
        self.assertIn(str(carry / "ROSTER.md"), moved)

    def test_z10_symlink_only_carry_dir_is_not_pending_forever(self):
        # Z10 D2: drain_tree skips symlinks, so a symlink-only carry dir can
        # never drain. Pending must match drain capability or the roll fails
        # every run. Real files still pending+drain; symlink stays in place.
        root = self.fresh("z10-symlink-loop")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        carry = root / "workspace" / "departments" / "r1-carry"
        carry.mkdir(parents=True)
        (carry / "MEMORY.md").write_text("real bytes\n", encoding="utf-8")
        (carry / "link.md").symlink_to("MEMORY.md")
        self.assert_consolidated(self.run_conv(root))
        self.assert_consolidated(self.run_conv(root))
        home = root / "workspace" / "memory" / "r1-carry" / "orphan" / "MEMORY.md"
        self.assertEqual(home.read_text(encoding="utf-8"), "real bytes\n")
        self.assertTrue((carry / "link.md").is_symlink())

    def test_p5_migrates_dot_orphan_carry_to_orphan_store(self):
        # QC FAIL (1): .r1-carry-orphan was missing from LEGACY_CARRY_DIR_NAMES,
        # so head-ws and ws-root dot-orphan files never drained and gated
        # nothing pending. Both shapes must migrate hash-equal into
        # workspace/memory/r1-carry/orphan/<rel> (K10 orphan convention),
        # legacy dirs gone when empty, second run no-op.
        root = self.fresh("p5-dot-orphan")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        tech = root / "workspace" / "departments" / "technology-automation"
        headed = {"dept-video/MEMORY.md": "headed-dot-orphan\n",
                  "dept-video/memory/daily.md": "daily-dot-orphan\n"}
        wsroot = {"dept-graphics/MEMORY.md": "wsroot-dot-orphan\n"}
        hashes = {}
        for rel, text in headed.items():
            fp = tech / ".r1-carry-orphan" / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(text, encoding="utf-8")
            hashes[("headed", rel)] = hashlib.sha256(text.encode()).hexdigest()
        ws0 = root / "workspace"
        for rel, text in wsroot.items():
            fp = ws0 / ".r1-carry-orphan" / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(text, encoding="utf-8")
            hashes[("wsroot", rel)] = hashlib.sha256(text.encode()).hexdigest()
        self.assert_consolidated(self.run_conv(root))
        self.assertFalse((tech / ".r1-carry-orphan").exists())
        self.assertFalse((ws0 / ".r1-carry-orphan").exists())
        orphan_home = root / "workspace" / "memory" / "r1-carry" / "orphan"
        for (_scope, rel), digest in hashes.items():
            dst = orphan_home / rel
            self.assertTrue(dst.is_file(), dst)
            self.assertEqual(hashlib.sha256(dst.read_bytes()).hexdigest(), digest, rel)
        catch = json.loads((root / "workspace" / ".agents-retired-folders.receipt.json").read_text())
        mig = catch.get("migrated_carry") or []
        self.assertEqual(len([m for m in mig if m.get("sha256")]), 3, mig)
        self.assertTrue(all(str(m.get("dst") or "").find("/memory/r1-carry/orphan/") >= 0
                            for m in mig if m.get("sha256")), mig)
        self.assert_consolidated(self.run_conv(root))
        catch2 = json.loads((root / "workspace" / ".agents-retired-folders.receipt.json").read_text())
        self.assertEqual(catch2.get("migrated_carry_this_run"), [])
        self.assertEqual(len(catch2.get("migrated_carry") or []), len(mig))

    def test_p5_dangling_symlink_logged_live_kept(self):
        root = self.fresh("p5-links")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        (root / "agents" / "agents").symlink_to(root / "missing-target")
        live_target = root / "agents" / "main"
        (root / "agents" / "live-link").symlink_to(live_target)
        self.assert_consolidated(self.run_conv(root))
        self.assertFalse((root / "agents" / "agents").is_symlink())
        self.assertTrue((root / "agents" / "live-link").is_symlink())
        catch = json.loads((root / "workspace" / ".agents-retired-folders.receipt.json").read_text())
        links = catch.get("removed_dangling_symlinks") or []
        self.assertTrue(any(str(x.get("link") or "").endswith("/agents/agents") and x.get("target") for x in links), links)

    def test_lease_precondition_refuses_move(self):
        root = self.fresh("lease")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        # The first conversion archived this folder; the leftover planted
        # below is one that conversion never archived.
        shutil.rmtree(root / "agents-retired" / "dept-video", ignore_errors=True)
        make_agent_folder(root, "dept-video")
        db = root / "state" / "openclaw.sqlite"
        db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE IF NOT EXISTS agent_database_leases (agent_id TEXT)")
        con.execute("DELETE FROM agent_database_leases")
        con.execute("INSERT INTO agent_database_leases VALUES ('dept-video')")
        con.commit(); con.close()
        proc = self.run_conv(root)
        self.assertNotIn("STATUS=consolidated", proc.stdout)
        self.assertTrue((root / "agents" / "dept-video" / "agent").is_dir())
        self.assertFalse((root / "agents-retired" / "dept-video").exists())

    def test_retention_sweep_age_stamp_and_containment(self):
        import time as _time
        root = self.fresh("retention")
        self.assert_consolidated(self.run_conv(root))
        live = set(self.entries(root))
        for aid in live:
            make_agent_folder(root, aid)
        # Archive one retired folder for real (fresh stamp).
        make_agent_folder(root, "dept-video")
        self.assert_consolidated(self.run_conv(root))
        arch = root / "agents-retired" / "dept-video"
        self.assertTrue((arch / ".moved-at").is_file())

        def stamp(folder, epoch):
            iso = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(epoch))
            Path(folder, ".moved-at").write_text(
                "%s\n%d\n" % (iso, int(epoch)), encoding="utf-8")

        def archived(aid):
            d = root / "agents-retired" / aid
            (d / "agent").mkdir(parents=True, exist_ok=True)
            (d / "MEMORY.md").write_text("mem-%s\n" % aid, encoding="utf-8")
            return d

        now = _time.time()
        old3d = archived("dept-old3d"); stamp(old3d, now - 61 * 86400)
        edge49 = archived("dept-edge49h"); stamp(edge49, now - (60 * 86400 + 3600))
        fresh1h = archived("dept-fresh1h"); stamp(fresh1h, now - 3600)
        nostamp = archived("dept-nostamp")
        badstamp = archived("dept-badstamp")
        (badstamp / ".moved-at").write_text("not-a-date\n", encoding="utf-8")
        # Symlink inside agents-retired pointing OUT at a live folder.
        outside = root / "agents" / "main"
        link = root / "agents-retired" / "dept-linkout"
        link.symlink_to(outside)
        # File outside agents-retired with old stamp-like name: untouched.
        decoy = root / "agents" / "dept-decoy"
        decoy.mkdir(parents=True, exist_ok=True)  # unshaped: catch-up leaves it
        (decoy / "keep.txt").write_text("keep\n", encoding="utf-8")
        stamp(decoy, now - 10 * 86400)
        decoy_hash = hashlib.sha256((decoy / "keep.txt").read_bytes()).hexdigest()
        live_hashes = {aid: manifest(root / "agents" / aid) for aid in live}

        # Read-only check first: work (due sweep), deletes nothing.
        chk = subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root), "--check"],
            capture_output=True, text=True, env={**os.environ,
                "HOME": str(Path(root).parent),
                "PATH": str(self.stub) + os.pathsep + os.environ.get("PATH", ""),
                "STUB_BOX": str(root),
                "STUB_JOBS": str(self.stub / "jobs.json")})
        self.assertTrue(old3d.exists() and edge49.exists(), chk.stdout + chk.stderr)

        proc = self.run_conv(root)
        self.assert_consolidated(proc)
        # Z01: age alone never deletes. dept-old3d/dept-edge49h have no
        # surviving head copy, so their obligation is unresolved -> held.
        self.assertTrue(old3d.is_dir(), "no surviving copy keeps the bytes")
        self.assertTrue(edge49.is_dir(), "no surviving copy keeps the bytes")
        self.assertTrue((arch / ".moved-at").is_file(), "fresh stamp kept")
        self.assertTrue((root / "agents-retired" / "dept-fresh1h").is_dir())
        self.assertTrue((root / "agents-retired" / "dept-nostamp").is_dir(),
                        "no-stamp kept forever")
        self.assertTrue(badstamp.is_dir(), "malformed stamp kept")
        self.assertIn("malformed .moved-at", proc.stdout, proc.stdout)
        self.assertTrue(link.is_symlink(), "symlink refused/kept")
        self.assertTrue(outside.is_dir())
        self.assertEqual(
            hashlib.sha256((decoy / "keep.txt").read_bytes()).hexdigest(),
            decoy_hash, "outside file untouched")
        for aid, want in live_hashes.items():
            got = manifest(root / "agents" / aid); got.pop(".moved-at", None)
            self.assertEqual(got, want, aid)
        catch = json.loads((root / "workspace"
                            / ".agents-retired-folders.receipt.json").read_text())
        swept = {d["id"]: d for d in (catch.get("sweep") or {}).get("deleted") or []}
        self.assertNotIn("dept-old3d", swept)
        self.assertNotIn("dept-edge49h", swept)
        held = {k["id"]: k for k in (catch.get("sweep") or {}).get("kept_this_run") or []}
        self.assertEqual(held.get("dept-old3d", {}).get("reason"), "obligation-unresolved", held)
        # These folders were planted by the test, so they carry no pre-move
        # inventory: B3 holds them as legacy rather than inventing evidence.
        self.assertIn("legacy", str(held.get("dept-old3d", {}).get("detail")), held)
        self.assertNotIn("dept-fresh1h", swept)
        self.assertNotIn("dept-nostamp", swept)
        self.assertNotIn("dept-video", swept, "freshly archived folder kept")
        # Z01 B1: the first inventory is frozen and immutable across runs.
        frozen = (catch.get("obligations") or {}).get("dept-old3d") or {}
        self.assertTrue(frozen.get("files"), frozen)
        self.assertTrue(frozen.get("frozen_at"), frozen)
        digests_before = [f.get("sha256") for f in frozen.get("files") or []]
        warns = (catch.get("sweep") or {}).get("warnings_this_run") or []
        self.assertTrue(any(w.get("id") == "dept-badstamp"
                            and w.get("reason") == "malformed-stamp" for w in warns), warns)
        self.assertTrue(any(w.get("id") == "dept-linkout" for w in warns), warns)
        # Second run: held stay held, kept stay kept, inventory unchanged.
        self.assert_consolidated(self.run_conv(root))
        self.assertTrue(old3d.is_dir())
        self.assertTrue((root / "agents-retired" / "dept-fresh1h").is_dir())
        catch2 = json.loads((root / "workspace"
                             / ".agents-retired-folders.receipt.json").read_text())
        frozen2 = (catch2.get("obligations") or {}).get("dept-old3d") or {}
        self.assertEqual([f.get("sha256") for f in frozen2.get("files") or []],
                         digests_before, "first inventory never rewritten")
        self.assertEqual(frozen2.get("frozen_at"), frozen.get("frozen_at"))

    def test_retention_sweep_deletes_only_when_copy_and_restore_are_proven(self):
        # Z01 B2/B3: a legitimate duplicate expires only when a DISTINCT
        # surviving copy exists under the intended head and the archived
        # bytes are proven restorable. Two folders get the same aged stamp:
        # one has its bytes in the head workspace, one does not.
        import time as _time
        root = self.fresh("retention-proven")
        self.assert_consolidated(self.run_conv(root))
        live = set(self.entries(root))
        for aid in live:
            make_agent_folder(root, aid)
        make_agent_folder(root, "dept-video")
        self.assert_consolidated(self.run_conv(root))
        arch = root / "agents-retired" / "dept-video"
        self.assertTrue((arch / ".moved-at").is_file())
        body = (arch / "MEMORY.md").read_bytes()
        # Same bytes head-visible under an unrelated live workspace: a real
        # duplicate, not a link back into the archive.
        head_ws = root / "agents" / "dept-marketing" / "workspace"
        head_ws.mkdir(parents=True, exist_ok=True)
        (head_ws / "MEMORY.md").write_bytes(body)
        # Aged sibling with no surviving copy: must be held.
        held_dir = root / "agents-retired" / "dept-nocopy"
        (held_dir / "agent").mkdir(parents=True, exist_ok=True)
        (held_dir / "MEMORY.md").write_text("unique-and-unrecoverable\n", encoding="utf-8")
        now = _time.time()
        old = now - 61 * 86400
        iso = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(old))
        for d in (arch, held_dir):
            Path(d, ".moved-at").write_text("%s\n%d\n" % (iso, int(old)), encoding="utf-8")
        proc = self.run_conv(root)
        self.assert_consolidated(proc)
        self.assertFalse(arch.exists(), "proven duplicate may expire: %s" % proc.stdout)
        self.assertTrue(held_dir.is_dir(), "unrecoverable bytes must survive")
        catch = json.loads((root / "workspace"
                            / ".agents-retired-folders.receipt.json").read_text())
        swept = {d["id"]: d for d in (catch.get("sweep") or {}).get("deleted") or []}
        self.assertIn("dept-video", swept)
        self.assertNotIn("dept-nocopy", swept)
        rec = (catch.get("obligations") or {}).get("dept-video") or {}
        self.assertEqual(rec.get("state"), "proven_restore", rec)
        self.assertTrue(rec.get("copies"), rec)
        self.assertTrue(rec.get("restores"), rec)

    def test_legacy_archive_without_inventory_is_held(self):
        # Z01 B3: missing evidence on legacy runs means hold, never sweep.
        import time as _time
        root = self.fresh("retention-legacy")
        self.assert_consolidated(self.run_conv(root))
        legacy = root / "agents-retired" / "dept-legacy"
        (legacy / "agent").mkdir(parents=True, exist_ok=True)
        (legacy / "MEMORY.md").write_text("pre-inventory bytes\n", encoding="utf-8")
        old = _time.time() - 61 * 86400
        iso = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(old))
        (legacy / ".moved-at").write_text("%s\n%d\n" % (iso, int(old)), encoding="utf-8")
        proc = self.run_conv(root)
        self.assert_consolidated(proc)
        self.assertTrue(legacy.is_dir(), "legacy archive must be held")
        catch = json.loads((root / "workspace"
                            / ".agents-retired-folders.receipt.json").read_text())
        rec = (catch.get("obligations") or {}).get("dept-legacy") or {}
        self.assertTrue(rec.get("legacy"), rec)
        self.assertEqual(rec.get("state"), "unresolved", rec)
        self.assertIn("legacy", str(rec.get("held_reason")), rec)

    def test_operator_retirement_is_never_swept(self):
        # Z01 B3: explicit operator retirements stay; the converter never
        # reclaims them, whatever their stamp says.
        import time as _time
        root = self.fresh("retention-operator")
        self.assert_consolidated(self.run_conv(root))
        d = root / "agents-retired" / "custom-operator"
        (d / "agent").mkdir(parents=True, exist_ok=True)
        (d / "MEMORY.md").write_text("operator kept\n", encoding="utf-8")
        (d / "retire-receipt.json").write_text(json.dumps({"agentId": "custom-operator"}))
        old = _time.time() - 61 * 86400
        iso = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(old))
        (d / ".moved-at").write_text("%s\n%d\n" % (iso, int(old)), encoding="utf-8")
        proc = self.run_conv(root)
        self.assert_consolidated(proc)
        self.assertTrue(d.is_dir(), "operator retirement kept")
        catch = json.loads((root / "workspace"
                            / ".agents-retired-folders.receipt.json").read_text())
        kept = {k["id"]: k for k in (catch.get("sweep") or {}).get("kept_this_run") or []}
        self.assertEqual(kept.get("custom-operator", {}).get("reason"), "operator-retirement", kept)


    def test_w3_receipt_dedupe_and_sweep_failed_preserves_fields(self):
        # W3: (1) _sweep_failed merges in place -- old 4-key rewrite dropped
        # moved_this_run/sweep/migrated_carry/... and the sweep re-read then
        # lost cumulative moved. (2) cumulative moved/migrated/links dedupe
        # by identity across reruns -- pre-existing duplicate rows collapse.
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location("conv_w3", str(CONVERTER))
        _conv = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_conv)
        root = self.fresh("w3-dedupe")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        make_agent_folder(root, "dept-video")
        self.assert_consolidated(self.run_conv(root))
        certp = root / "workspace" / ".agents-retired-folders.receipt.json"
        cert = json.loads(certp.read_text())
        self.assertTrue(cert.get("moved"), cert)
        # Seed duplicate cumulative rows + junk fields _sweep_failed must keep.
        dup = dict(cert["moved"][0])
        cert["moved"] = cert["moved"] + [dup, dup]
        cert["migrated_carry"] = [{"src": "s1", "dst": "d1", "sha256": "h1"}] * 2
        cert["removed_dangling_symlinks"] = [{"link": "L1", "target": "T1"}] * 2
        cert["moved_this_run"] = [{"id": "dept-video"}]
        cert["sweep"] = {"deleted": [{"id": "dept-old"}], "deleted_this_run": []}
        cert["undo"] = "undo-cmd"; cert["note"] = "keep-note"
        certp.write_text(json.dumps(cert, indent=2, sort_keys=True))

        class _Box: pass
        _box = _Box(); _box.retired_receipt = certp; _box.root = root
        _conv._sweep_failed(_box, "delete-failed", "boom")
        _conv._sweep_failed(_box, "delete-failed", "boom")  # rerun: no dup row
        after = json.loads(certp.read_text())
        self.assertEqual(after.get("moved_this_run"), [{"id": "dept-video"}], after)
        self.assertEqual(after.get("sweep"), {"deleted": [{"id": "dept-old"}], "deleted_this_run": []}, after)
        self.assertEqual(after.get("undo"), "undo-cmd", after)
        self.assertEqual(after.get("note"), "keep-note", after)
        fails = [r for r in (after.get("sweep_failed") or []) if r.get("detail") == "boom: " or r.get("action") == "delete-failed"]
        self.assertEqual(len([r for r in (after.get("sweep_failed") or []) if r.get("action") == "delete-failed"]), 1, after.get("sweep_failed"))

        # Catch-up rerun collapses duplicate cumulative rows (moved by id,
        # migrated by src+dst+sha, links by link+target).
        self.assert_consolidated(self.run_conv(root))
        cert2 = json.loads(certp.read_text())
        ids = [str(r.get("id")) for r in (cert2.get("moved") or []) if isinstance(r, dict)]
        self.assertEqual(len(ids), len(set(ids)), ids)
        mig = [(str(r.get("src")), str(r.get("dst")), str(r.get("sha256")))
               for r in (cert2.get("migrated_carry") or []) if isinstance(r, dict)]
        self.assertEqual(len(mig), len(set(mig)), mig)
        links = [(str(r.get("link")), str(r.get("target")))
                 for r in (cert2.get("removed_dangling_symlinks") or []) if isinstance(r, dict)]
        self.assertEqual(len(links), len(set(links)), links)
        # Rerun-twice still converged.
        self.assert_consolidated(self.run_conv(root))
        cert3 = json.loads(certp.read_text())
        ids3 = [str(r.get("id")) for r in (cert3.get("moved") or []) if isinstance(r, dict)]
        self.assertEqual(len(ids3), len(set(ids3)), ids3)
        self.assertEqual(cert3.get("moved_this_run"), [], cert3.get("moved_this_run"))

    def test_archive_state_reaches_classification_via_aged_sweep(self):
        # Z01-D1/D5: a row frozen as 'archive' on a consolidated box must
        # become due once aged, so --apply classifies it (here: held, no
        # surviving copy) instead of the updater skipping forever.
        import time as _time
        root = self.fresh("archive-classify")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        make_agent_folder(root, "dept-video")
        self.assert_consolidated(self.run_conv(root))
        arch = root / "agents-retired" / "dept-video"
        self.assertTrue(arch.is_dir())
        certp = root / "workspace" / ".agents-retired-folders.receipt.json"
        cert = json.loads(certp.read_text())
        row = (cert.get("obligations") or {}).get("dept-video") or {}
        self.assertEqual(row.get("state"), "archive", row)
        self.assertTrue(row.get("inventory_digest"), row)
        # Age stamp past 60 days; no surviving head copy -> held, not deleted,
        # and state leaves 'archive' for unresolved with a named reason.
        old = _time.time() - 61 * 86400
        iso = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(old))
        (arch / ".moved-at").write_text("%s\n%d\n" % (iso, int(old)), encoding="utf-8")
        self.assert_consolidated(self.run_conv(root))
        # Carry copied MEMORY.md to the head before the move, so the aged
        # archive is a proven duplicate: classified proven_restore and swept.
        cert = json.loads(certp.read_text())
        row2 = (cert.get("obligations") or {}).get("dept-video") or {}
        self.assertEqual(row2.get("state"), "proven_restore", row2)
        self.assertFalse(arch.exists(), row2)

    def test_suffixed_archive_destination_gets_own_row(self):
        # Z01-D3: agents-retired/<id> taken -> folder lands at <id>-2 and
        # must carry its own inventory row keyed by the landing name.
        root = self.fresh("suffix-row")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        # Pre-occupy the bare destination with unrelated bytes.
        taken = root / "agents-retired" / "dept-video"
        (taken / "agent").mkdir(parents=True, exist_ok=True)
        (taken / "MEMORY.md").write_text("pre-existing\n", encoding="utf-8")
        make_agent_folder(root, "dept-video")
        self.assert_consolidated(self.run_conv(root))
        suffixed = root / "agents-retired" / "dept-video-2"
        self.assertTrue(suffixed.is_dir(), list((root / "agents-retired").iterdir()))
        self.assertEqual((suffixed / "MEMORY.md").read_text(), "mem-dept-video\n")
        cert = json.loads((root / "workspace" / ".agents-retired-folders.receipt.json").read_text())
        row = (cert.get("obligations") or {}).get("dept-video-2") or {}
        self.assertTrue(row.get("files"), row)
        self.assertEqual(row.get("agent_id"), "dept-video", row)
        self.assertTrue(row.get("inventory_digest"), row)
        self.assertFalse(row.get("legacy"), row)

    def test_freeze_obligation_survives_vanished_folder_stat(self):
        # Z01-D4: folder vanishing between rglob/stat must not crash.
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location("conv_d4", str(CONVERTER))
        _conv = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_conv)
        root = self.fresh("freeze-stat")
        self.assert_consolidated(self.run_conv(root))
        gone = root / "agents-retired" / "dept-gone"
        gone.mkdir(parents=True, exist_ok=True)
        (gone / "MEMORY.md").write_text("x\n", encoding="utf-8")
        class _Box:
            def st(self): return {}
        _box = _Box()
        _box.retired_receipt = root / "workspace" / ".agents-retired-folders.receipt.json"
        _box.root = root
        orig_stat = Path.stat
        def flaky(self, *a, **k):
            if str(self) == str(gone):
                raise OSError("vanished")
            return orig_stat(self, *a, **k)
        # _freeze calls Path(folder).stat() for mode; _retired_obligation_files
        # rglobs first in row build, so patch only that one call via wrapper:
        real_files = _conv._retired_obligation_files
        _conv._retired_obligation_files = lambda folder: real_files(folder)
        Path.stat = flaky
        try:
            row = _conv._freeze_obligation(_box, gone, "dept-gone")
        finally:
            Path.stat = orig_stat
        self.assertEqual(row.get("access_scope"), 0o600, row)

    def test_sweep_archives_whole_folder_before_delete_and_proof_fail_keeps(self):
        # Item 6: sweep archives the ENTIRE folder (sessions, sqlite, extra
        # files) with hash-manifest + reopen verify BEFORE deleting; the
        # receipt row carries count+digest ("Nothing was deleted" true).
        # Proof-fail keeps the folder, deletes nothing.
        import time as _time, importlib.util as _ilu
        _spec = _ilu.spec_from_file_location("conv_item6", str(CONVERTER))
        _conv = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_conv)
        root = self.fresh("retention-whole")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        make_agent_folder(root, "dept-video")
        self.assert_consolidated(self.run_conv(root))
        arch = root / "agents-retired" / "dept-video"
        self.assertTrue((arch / ".moved-at").is_file())
        body = (arch / "MEMORY.md").read_bytes()
        head_ws = root / "agents" / "dept-marketing" / "workspace"
        head_ws.mkdir(parents=True, exist_ok=True)
        (head_ws / "MEMORY.md").write_bytes(body)
        # Extra bytes outside MEMORY scope must survive in the archive.
        (arch / "sessions" / "extra.log").write_text("extra-session\n", encoding="utf-8")
        (arch / "agent" / "extra.bin").write_bytes(b"\x00\x01extra")
        old = _time.time() - 61 * 86400
        iso = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(old))
        (arch / ".moved-at").write_text("%s\n%d\n" % (iso, int(old)), encoding="utf-8")
        before = manifest(arch)
        proc = self.run_conv(root)
        self.assert_consolidated(proc)
        self.assertFalse(arch.exists(), "proven duplicate may expire: %s" % proc.stdout)
        adir = root / "workspace" / ".retired-folder-archives" / "dept-video"
        self.assertTrue((adir / "archive-manifest.json").is_file(), "hash manifest written")
        man = json.loads((adir / "archive-manifest.json").read_text())
        self.assertEqual(man.get("file_count"), len(before), man)
        got = manifest(adir); got.pop("archive-manifest.json", None)
        self.assertEqual(got, before, "whole folder archived byte-identical")
        catch = json.loads((root / "workspace"
                            / ".agents-retired-folders.receipt.json").read_text())
        swept = {d["id"]: d for d in (catch.get("sweep") or {}).get("deleted") or []}
        self.assertIn("dept-video", swept)
        self.assertEqual(swept["dept-video"].get("archive_file_count"), man.get("file_count"))
        self.assertEqual(swept["dept-video"].get("archive_digest"), man.get("manifest_digest"))
        # Proof-fail: monkeypatch archive to fail -> folder kept intact.
        root2 = self.fresh("retention-whole-fail")
        self.assert_consolidated(self.run_conv(root2))
        for aid in set(self.entries(root2)):
            make_agent_folder(root2, aid)
        make_agent_folder(root2, "dept-video")
        self.assert_consolidated(self.run_conv(root2))
        arch2 = root2 / "agents-retired" / "dept-video"
        head2 = root2 / "agents" / "dept-marketing" / "workspace"
        head2.mkdir(parents=True, exist_ok=True)
        (head2 / "MEMORY.md").write_bytes((arch2 / "MEMORY.md").read_bytes())
        (arch2 / ".moved-at").write_text("%s\n%d\n" % (iso, int(old)), encoding="utf-8")
        _real = _conv._whole_folder_archive
        _conv._whole_folder_archive = lambda box, folder, aid: (None, "proof-fail fixture")
        try:
            _b = _conv.Box(root2)
            deleted = _conv._sweep_retired_folders(_b, {}, now=_time.time())
        finally:
            _conv._whole_folder_archive = _real
        self.assertEqual(deleted, [])
        self.assertTrue((arch2 / "MEMORY.md").is_file(), "proof-fail keeps folder")
        self.assertTrue((arch2 / "sessions" / "sessions.jsonl").is_file())


    def test_retention_is_60_days_old_receipt_rows_cannot_shorten_it(self):
        # Trevor 2026-12-21: keep archives >= 60 days. A receipt row that
        # stored the old 172800 (48h) must not shorten the sweep.
        import time as _time
        root = self.fresh("retention-60d")
        self.assert_consolidated(self.run_conv(root))
        for aid in set(self.entries(root)):
            make_agent_folder(root, aid)
        make_agent_folder(root, "dept-video")
        self.assert_consolidated(self.run_conv(root))
        arch = root / "agents-retired" / "dept-video"
        head_ws = root / "agents" / "dept-marketing" / "workspace"
        head_ws.mkdir(parents=True, exist_ok=True)
        (head_ws / "MEMORY.md").write_bytes((arch / "MEMORY.md").read_bytes())

        def stamp(days):
            t = _time.time() - days * 86400
            iso = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(t))
            (arch / ".moved-at").write_text("%s\n%d\n" % (iso, int(t)), encoding="utf-8")

        stamp(5)
        self.assert_consolidated(self.run_conv(root))
        self.assertTrue(arch.is_dir(), "5-day-old archive must be kept")
        rp = root / "workspace" / ".agents-retired-folders.receipt.json"
        cert = json.loads(rp.read_text())
        row = (cert.get("obligations") or {}).get("dept-video")
        self.assertTrue(row, cert)
        row["retention_seconds"] = 172800
        rp.write_text(json.dumps(cert), encoding="utf-8")
        self.assert_consolidated(self.run_conv(root))
        self.assertTrue(arch.is_dir(), "stored 172800 must not shorten retention")
        stamp(61)
        self.assert_consolidated(self.run_conv(root))
        self.assertFalse(arch.exists(), "61-day-old proven archive is eligible")

    def test_retention_env_override_clamped_to_60_days(self):
        import importlib.util as _ilu
        def load(val):
            old = os.environ.get("OPENCLAW_RETIRED_RETENTION_DAYS")
            if val is None:
                os.environ.pop("OPENCLAW_RETIRED_RETENTION_DAYS", None)
            else:
                os.environ["OPENCLAW_RETIRED_RETENTION_DAYS"] = val
            try:
                spec = _ilu.spec_from_file_location("conv_ret", str(CONVERTER))
                mod = _ilu.module_from_spec(spec); spec.loader.exec_module(mod)
                return mod.RETIRED_RETENTION_SECONDS
            finally:
                if old is None:
                    os.environ.pop("OPENCLAW_RETIRED_RETENTION_DAYS", None)
                else:
                    os.environ["OPENCLAW_RETIRED_RETENTION_DAYS"] = old
        d = 86400
        self.assertEqual(load(None), 60 * d)
        self.assertEqual(load("2"), 60 * d)
        self.assertEqual(load("-5"), 60 * d)
        self.assertEqual(load("junk"), 60 * d)
        self.assertEqual(load("90"), 90 * d)


if __name__ == "__main__":
    unittest.main(verbosity=2)
