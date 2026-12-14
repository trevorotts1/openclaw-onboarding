#!/usr/bin/env python3
"""Fable F4 ready-check: four checks, one verdict (plan section 2).

Frozen-copy proof shape: READY control on current copy, NOT READY when one
SOP + one memory file deleted, pass1/pass2 READY zero changed.
Run: python3 -I tests/unit/fable-f4-ready-check.test.py
"""
import hashlib, json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "ready-check.py"
TEN = ["creative-media","customer-success","finance-legal","leadership-planning","marketing-growth",
       "operations-delivery","personal-assistance","quality-reliability","sales-partnerships","technology-automation"]
HEADS = ["dept-%s" % d for d in TEN] + ["dept-general-task"]
KEPT3 = ["dept-presentations", "dept-podcast", "dept-master-orchestrator"]
DESK = "dept-rescue-rangers"

def build(root: Path):
    (root / "workspace" / "departments").mkdir(parents=True)
    agents = {"main": {"name": "CEO"}, "remote-rescue": {"name": "Remote"}}
    for h in HEADS: agents[h] = {"name": "Head Of X"}
    agents["dept-daily-briefings"] = {"name": "Head Of Daily"}
    agents["custom-retired-one"] = {"name": "Retired One"}
    agents["custom-retired-two"] = {"name": "Retired Two"}
    for k in KEPT3: agents[k] = {"name": k}
    agents[DESK] = {"name": "Rescue Desk"}
    for aid, e in agents.items():
        ws = root / "agents" / aid / "workspace"; ws.mkdir(parents=True)
        (ws / "IDENTITY.md").write_text("id %s\n" % aid); (ws / "SOUL.md").write_text("soul\n"); (ws / "MEMORY.md").write_text("mem\n")
        e["workspace"] = str(ws)
    (root / "openclaw.json").write_text(json.dumps({"agents": {"entries": agents, "list": [{"id": k} for k in agents]}}))
    (root / "workspace" / ".workforce-build-state.json").write_text(json.dumps(
        {"interviewComplete": True, "departments": [{"slug": "daily-briefings", "name": "Daily Briefings"}]}))
    (root / "workspace" / ".core-company-convert.receipt.json").write_text(json.dumps(
        {"kept": [{"id": k, "reason": "kept by name"} for k in KEPT3]
                 + [{"id": DESK, "reason": "operator rescue desk"}]}))
    dept = root / "workspace" / "departments"
    for d in TEN + ["general"]:
        f = dept / d; f.mkdir(); (f / "how-to.md").write_text("sop %s\n" % d)
        (f / "AGENTS.md").write_text("shared\n")
        mem = f / "memory"; mem.mkdir(); (mem / "MEMORY.md").write_text("real memory %s\n" % d)
    cust = dept / "daily-briefing-dept"; cust.mkdir(); (cust / "how-to.md").write_text("custom sop\n")
    # P6 live-state fixtures: tick-rewritten state under supervisor/repair-desk trees.
    sup = dept / "quality-reliability" / "OpenClaw-Maintenance" / "recovery-supervisor"
    (sup / "state").mkdir(parents=True); (sup / "state" / "supervisor-state.json").write_text('{"tick": 1}\n')
    (sup / "SUPERVISOR_CHECKPOINT.md").write_text("# checkpoint tick 1\n")
    desk = dept / "quality-reliability" / "rescue-rangers" / "repair-desk"
    (desk / "state").mkdir(parents=True); (desk / "state" / "state.json").write_text('{"tick": 1}\n')
    (desk / "PLAYBOOK.md").write_text("# Playbook\nentry RR-1\n")
    # ponytail: no daily-briefings symlink — real copies carry only daily-briefing-dept.
    cc = root.parent / "ccfixture"; cc.mkdir(exist_ok=True); db = cc / "mission-control.db"
    conn = sqlite3.connect(str(db)); conn.execute("create table sops (id text, title text)")
    conn.executemany("insert into sops values (?,?)", [("s1", "a"), ("s2", "b")]); conn.commit(); conn.close()
    (cc / ".env.local").write_text("DATABASE_PATH=%s\n" % db)
    (root / "skills").mkdir(exist_ok=True); (root / "skills" / ".command-center-state").write_text("dir=%s\n" % cc)
    bp = root / "23-ai-workforce-blueprint"; bp.mkdir(exist_ok=True)
    shutil.copy2(REPO / "23-ai-workforce-blueprint" / "department-groups.json", bp / "department-groups.json")
    return root

class ReadyCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="f4ready-"))
        self.root = build(self.tmp / "box")
        self.env = dict(os.environ); self.env["PATH"] = "/usr/bin:/bin"
    def tearDown(self): shutil.rmtree(self.tmp, ignore_errors=True)
    def run_tool(self, *a):
        r = subprocess.run([sys.executable, "-I", str(TOOL), *a], capture_output=True, text=True, env=self.env, timeout=60)
        return r.returncode, r.stdout + r.stderr
    def snap(self, name, extra=()):
        p = self.tmp / name; rc, out = self.run_tool("snapshot", "--out", str(p), "--root", str(self.root), "--roll-id", "roll-f4", *extra)
        self.assertEqual(rc, 0, out); return p
    def verify(self, before, *extra):
        return self.run_tool("verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0", *extra)

    def test_ready_control_and_idempotent_pass2(self):
        before = self.snap("before.json")
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertIn("READY-CHECK: READY", out); self.assertNotIn("FAIL", out)
        p1 = self.snap("p1.json"); p2 = self.snap("p2.json")
        rc, out = self.verify(before, "--pass1", str(p1), "--pass2", str(p2))
        self.assertEqual(rc, 0, out); self.assertIn("READY-CHECK: READY", out)
        h1 = json.loads(p1.read_text())["hash_set"]; h2 = json.loads(p2.read_text())["hash_set"]
        self.assertEqual(h1, h2)
        # snapshot never reused: second snapshot to same out refused
        rc, out = self.run_tool("snapshot", "--out", str(before), "--root", str(self.root))
        self.assertNotEqual(rc, 0, out)

    def test_deleted_sop_and_memory_not_ready(self):
        before = self.snap("before.json")
        (self.root / "workspace/departments/marketing-growth/how-to.md").unlink()
        (self.root / "workspace/departments/sales-partnerships/memory/MEMORY.md").unlink()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("NOT READY", out); self.assertIn("FAIL 1 data-safe", out)

    def test_shared_restamp_is_not_loss(self):
        # Scoped contract (Z09-R01): each restamped file needs its own
        # same-directory .bak-unify sibling holding that file's old bytes;
        # one sibling elsewhere preserves only its own file.
        before = self.snap("before.json")
        for p in self.root.glob("workspace/departments/*/AGENTS.md"):
            old = p.read_bytes()
            p.write_text("restamped\n")
            p.with_name(p.name + ".bak-unify-1").write_bytes(old)
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out)

    def test_shipped_specialty_still_live_fails_counts(self):
        before = self.snap("before.json")
        cfg = json.loads((self.root / "openclaw.json").read_text())
        cfg["agents"]["entries"]["dept-sales"] = {"name": "Sales"}
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 3 counts", out)

    def test_resolved_custom_folder_missing_fails_counts(self):
        before = self.snap("before.json")
        shutil.rmtree(self.root / "workspace/departments/daily-briefing-dept")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 3 counts", out)
        self.assertIn("daily-briefings", out)

    def test_desk_uncovered_specialty_fails_counts(self):
        # dept-rescue-rangers live but receipt never keeps it -> specialty FAIL.
        (self.root / "workspace/.core-company-convert.receipt.json").write_text(json.dumps(
            {"kept": [{"id": k, "reason": "kept by name"} for k in KEPT3]}))
        before = self.snap("before.json")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 3 counts", out)
        self.assertIn(DESK, out)

    def test_agents_retired_preserved_scope_and_deletion_without_archive_fails(self):
        # k8 (a): duplicate leaving live scope for agents-retired/ counts
        # SAFE-ARCHIVED, not loss. Digest absent from BOTH live walk and
        # archive (deleted without archive) still FAILs data-safe (control).
        before = self.snap("before.json")
        before_digests = json.loads(before.read_text())["digests"]
        # Move one live memory file into agents-retired/ (preserved move).
        src = self.root / "workspace/departments/marketing-growth/memory/MEMORY.md"
        moved_digest = hashlib.sha256(src.read_bytes()).hexdigest()
        self.assertEqual(before_digests.get(moved_digest), 1)
        dst = self.root / "agents-retired/dept-video/memory"
        dst.mkdir(parents=True)
        shutil.move(str(src), str(dst / "MEMORY.md"))
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out)
        self.assertIn("SAFE-ARCHIVED: 1", out)
        self.assertIn("SAFE-VISIBLE", out)
        total = sum(before_digests.values())
        # P6: 3 excluded live-state digests no longer count as visible.
        self.assertIn("SAFE-VISIBLE: %d SOP/memory digests head-visible" % (total - 1 - 3), out)
        # Control: delete another memory file outright (no archive copy).
        (self.root / "workspace/departments/sales-partnerships/memory/MEMORY.md").unlink()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL 1 data-safe", out)

    def test_p5_carry_home_visible_and_legacy_excluded(self):
        # P5: pre-migration snapshot (legacy carry excluded) verifies
        # SAFE-VISIBLE after migration into workspace/memory/r1-carry/
        # (home counted). Control: deleting the home copy FAILs data-safe.
        before = self.snap("before.json")
        tech = self.root / "workspace/departments/technology-automation"
        legacy = tech / ".r1-carry/dept-product-development"
        legacy.mkdir(parents=True, exist_ok=True)
        (legacy / "MEMORY.md").write_text("p5-carry-memory\n")
        (legacy / "how-to.md").write_text("p5-carry-howto\n")
        # Home is counted even when snapshot predates it: home copy alone
        # must not break verify (extra digests are ignored).
        home = self.root / "workspace/memory/r1-carry/dept-technology-automation/dept-product-development"
        home.mkdir(parents=True, exist_ok=True)
        (home / "MEMORY.md").write_text("p5-carry-memory\n")
        (home / "how-to.md").write_text("p5-carry-howto\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out)
        # Post-migration snapshot counts home digests as visible scope:
        before2 = self.snap("before2.json")
        d2 = json.loads(before2.read_text())["digests"]
        mem_digest = hashlib.sha256(b"p5-carry-memory\n").hexdigest()
        self.assertEqual(d2.get(mem_digest), 1, d2)
        # Control: remove home copy -> its digest now missing vs before2.
        (home / "MEMORY.md").unlink()
        rc, out = self.verify(before2)
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL 1 data-safe", out)

    def test_live_state_tick_rewrite_is_not_loss(self):
        # P6 verdict: supervisor-state/SUPERVISOR_CHECKPOINT/repair-desk state
        # rewritten every tick must report EXCLUDED-LIVE-STATE and PASS.
        before = self.snap("before.json")
        snap = json.loads(before.read_text())
        self.assertIn("live_state", snap); self.assertIn("append_only", snap)
        dept = self.root / "workspace/departments/quality-reliability"
        (dept / "OpenClaw-Maintenance/recovery-supervisor/state/supervisor-state.json").write_text('{"tick": 2}\n')
        (dept / "OpenClaw-Maintenance/recovery-supervisor/SUPERVISOR_CHECKPOINT.md").write_text("# checkpoint tick 2\n")
        (dept / "rescue-rangers/repair-desk/state/state.json").write_text('{"tick": 2}\n')
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertIn("EXCLUDED-LIVE-STATE: 3", out)
        self.assertNotIn("FAIL 1 data-safe", out)

    def test_playbook_append_growth_is_safe(self):
        # P6: PLAYBOOK.md grew with old bytes as byte-prefix -> SAFE-APPEND.
        before = self.snap("before.json")
        pb = self.root / "workspace/departments/quality-reliability/rescue-rangers/repair-desk/PLAYBOOK.md"
        pb.write_text(pb.read_text() + "entry RR-2 appended\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertIn("SAFE-APPEND: 1", out)
        self.assertNotIn("FAIL 1 data-safe", out)

    def test_playbook_truncation_still_fails(self):
        # Teeth: rewritten non-prefix / truncated PLAYBOOK keeps old digest
        # in short -> FAIL 1 data-safe. Exclusion must not mask loss.
        before = self.snap("before.json")
        pb = self.root / "workspace/departments/quality-reliability/rescue-rangers/repair-desk/PLAYBOOK.md"
        pb.write_text("entry RR-2 only, history gone\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 1 data-safe", out)
        self.assertNotIn("SAFE-APPEND", out)

    def test_real_memory_loss_still_fails(self):
        # Control: real MEMORY.md deleted (not live-state, not append-only)
        # still FAILs even while live-state files churn.
        before = self.snap("before.json")
        (self.root / "workspace/departments/marketing-growth/memory/MEMORY.md").unlink()
        (self.root / "workspace/departments/quality-reliability/rescue-rangers/repair-desk/state/state.json").write_text('{"tick": 2}\n')
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 1 data-safe", out)
        self.assertIn("EXCLUDED-LIVE-STATE: 3", out)

    def test_old_snapshot_append_unverifiable_not_loss(self):
        # Old snapshot without prefix record: appended PLAYBOOK counts as
        # OLD-SNAPSHOT-APPEND-UNVERIFIABLE, never silent, never FAIL loss.
        before = self.snap("before.json")
        snap = json.loads(before.read_text())
        snap.pop("live_state", None); snap.pop("append_only", None)
        before.write_text(json.dumps(snap))
        pb = self.root / "workspace/departments/quality-reliability/rescue-rangers/repair-desk/PLAYBOOK.md"
        pb.write_text(pb.read_text() + "entry RR-2 appended\n")
        (self.root / "workspace/departments/quality-reliability/rescue-rangers/repair-desk/state/state.json").write_text('{"tick": 2}\n')
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out)
        self.assertIn("OLD-SNAPSHOT-APPEND-UNVERIFIABLE: 1", out)
        self.assertIn("EXCLUDED-LIVE-STATE: 3", out)
        self.assertNotIn("FAIL 1 data-safe", out)

    def test_large_playbook_tail_rewrite_beyond_64k_fails(self):
        # QC B2: rewrite beyond old 64KiB prefix + grow must FAIL.
        before = self.snap("before.json")
        pb = self.root / "workspace/departments/quality-reliability/rescue-rangers/repair-desk/PLAYBOOK.md"
        pb.write_bytes(b"A" * 70000 + b"ORIGINAL-TAIL-MARKER\n")
        before = self.snap("before2.json")
        data = bytearray(pb.read_bytes()); data[70000:70000 + 10] = b"CHANGED!!!"
        pb.write_bytes(bytes(data) + b"extra append\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 1 data-safe", out); self.assertNotIn("SAFE-APPEND", out)

    def test_large_playbook_genuine_append_beyond_64k_passes(self):
        pb = self.root / "workspace/departments/quality-reliability/rescue-rangers/repair-desk/PLAYBOOK.md"
        pb.write_bytes(b"A" * 70000 + b"ORIGINAL-TAIL-MARKER\n")
        before = self.snap("before.json")
        pb.write_bytes(pb.read_bytes() + b"genuine append\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertIn("SAFE-APPEND: 1", out); self.assertNotIn("FAIL 1 data-safe", out)
    def retire_live(self, aid, mode):
        cfg = json.loads((self.root / "openclaw.json").read_text())
        cfg["agents"]["entries"].pop(aid, None)
        cfg["agents"]["list"] = [r for r in cfg["agents"].get("list") or [] if r.get("id") != aid]
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        dest = self.root / "agents-retired" / aid; dest.mkdir(parents=True)
        if mode == "r2": (dest / "retire-receipt.json").write_text(json.dumps({"agentId": aid}))
        elif mode == "r1":
            receipt = self.root / "workspace" / ".agents-retired-folders.receipt.json"
            moved = [{"id": aid, "to": str(dest)}]
            if receipt.is_file():
                old = json.loads(receipt.read_text())
                moved = [r for r in old.get("moved") or [] if r.get("id") != aid] + moved
            receipt.write_text(json.dumps({"moved": moved}))

    def test_r2_retired_accepted_and_unreceipted_loss_fails(self):
        # P4: R2-retired (retire-receipt) and R1-archived (moved[] + dest)
        # customs leave live scope without counting as gone; same loss
        # with no receipt/dest still fails counts (control teeth).
        before = self.snap("before.json")
        self.retire_live("custom-retired-one", "r2")
        self.retire_live("custom-retired-two", "r1")
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertIn("READY-CHECK: READY", out)
        self.assertIn("R2-RETIRED accepted: 2", out)
        self.assertNotIn("non-shipped agents gone", out)
        shutil.rmtree(self.root / "agents-retired/custom-retired-two")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 3 counts", out)
        self.assertIn("custom-retired-two", out)
        self.assertIn("R2-RETIRED accepted: 1", out)

    def test_unreceipted_custom_loss_still_fails(self):
        before = self.snap("before.json")
        self.retire_live("custom-retired-one", "none")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 3 counts", out)
        self.assertIn("custom-retired-one", out); self.assertNotIn("R2-RETIRED accepted", out)


    def test_unread_receipt_is_warning_not_failure(self):
        before = self.snap("before.json")
        (self.root / "workspace/.core-company-convert.receipt.json").write_text("{not json")
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertNotIn("UNREAD", out)

    def test_archive_obligation_outstanding_blocks_retired_credit(self):
        # Z01 B4: the same classification decides retired credit. An archive
        # folder whose frozen obligation is unresolved keeps its bytes but
        # earns nothing -- the agent reads as gone (loss) until settled.
        before = self.snap("before.json")
        self.retire_live("custom-retired-one", "r1")
        receipt = self.root / "workspace" / ".agents-retired-folders.receipt.json"
        rec = json.loads(receipt.read_text())
        rec["obligations"] = {"custom-retired-one": {
            "id": "custom-retired-one", "frozen_at": "2026-12-01T00:00:00Z",
            "files": [{"rel": "MEMORY.md", "type": "file", "bytes": 3,
                       "sha256": "0" * 64}],
            "state": "unresolved", "held_reason": "no-surviving-copy"}}
        receipt.write_text(json.dumps(rec))
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 3 counts", out)
        self.assertIn("custom-retired-one", out)
        self.assertIn("ARCHIVE-OBLIGATION-OUTSTANDING: 1", out)
        self.assertIn("no-surviving-copy", out)
        # Settled (proven restore): the same folder earns its credit back.
        rec["obligations"]["custom-retired-one"]["state"] = "proven_restore"
        rec["obligations"]["custom-retired-one"]["held_reason"] = ""
        receipt.write_text(json.dumps(rec))
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertIn("R2-RETIRED accepted: 1", out)
        self.assertIn("READY-CHECK: READY", out)
        self.assertNotIn("ARCHIVE-OBLIGATION-OUTSTANDING", out)

    def test_legacy_archive_row_stays_accepted(self):
        # Control: no obligation row = legacy archive, unchanged rule. Z01 must
        # not retroactively fail every box that archived before the inventory.
        before = self.snap("before.json")
        self.retire_live("custom-retired-two", "r1")
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertIn("R2-RETIRED accepted: 1", out)
        self.assertNotIn("ARCHIVE-OBLIGATION-OUTSTANDING", out)
        self.assertIn("ARCHIVE-OBLIGATION-LEGACY: 1", out)
    def test_archive_state_reports_not_yet_classified(self):
        # Z01-D2: state 'archive' alone must surface a non-empty reason,
        # never a bare state=archive held= line.
        before = self.snap("before.json")
        self.retire_live("custom-retired-one", "r1")
        receipt = self.root / "workspace" / ".agents-retired-folders.receipt.json"
        rec = json.loads(receipt.read_text())
        rec["obligations"] = {"custom-retired-one": {
            "id": "custom-retired-one", "frozen_at": "2026-12-01T00:00:00Z",
            "files": [{"rel": "MEMORY.md", "type": "file", "bytes": 3,
                       "sha256": "0" * 64}],
            "state": "archive"}}
        receipt.write_text(json.dumps(rec))
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out)
        self.assertIn("state=archive held=not yet classified", out)

    def test_suffixed_archive_row_blocks_retired_credit(self):
        # Z01-D6: row keyed by suffixed dest folder <id>-2 with agent_id=<id>;
        # moved id=<id> to=<id>-2 must earn no credit until proven_restore.
        before = self.snap("before.json")
        aid, dest_name = "custom-retired-one", "custom-retired-one-2"
        self.retire_live(aid, "r1")
        dest = self.root / "agents-retired" / aid
        sdest = self.root / "agents-retired" / dest_name
        dest.rename(sdest)
        receipt = self.root / "workspace" / ".agents-retired-folders.receipt.json"
        rec = json.loads(receipt.read_text())
        rec["moved"] = [{"id": aid, "to": str(sdest)}]
        rec["obligations"] = {dest_name: {
            "id": dest_name, "agent_id": aid, "frozen_at": "2026-12-01T00:00:00Z",
            "files": [{"rel": "MEMORY.md", "type": "file", "bytes": 3,
                       "sha256": "0" * 64}],
            "state": "archive"}}
        receipt.write_text(json.dumps(rec))
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL 3 counts", out)
        self.assertNotIn("R2-RETIRED accepted", out)
        self.assertIn(dest_name, out)
        self.assertIn("state=archive held=not yet classified", out)
        # Unresolved variant also blocks.
        rec["obligations"][dest_name].update({"state": "unresolved", "held_reason": "no-surviving-copy"})
        receipt.write_text(json.dumps(rec))
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertNotIn("R2-RETIRED accepted", out)
        self.assertIn("no-surviving-copy", out)
        # Flips to credit only at proven_restore.
        rec["obligations"][dest_name].update({"state": "proven_restore", "held_reason": ""})
        receipt.write_text(json.dumps(rec))
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertIn("R2-RETIRED accepted: 1", out)
        self.assertIn("READY-CHECK: READY", out)


if __name__ == "__main__": unittest.main(verbosity=2)
