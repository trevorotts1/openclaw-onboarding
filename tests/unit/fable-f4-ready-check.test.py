#!/usr/bin/env python3
"""Fable F4 ready-check: four checks, one verdict (plan section 2).

Frozen-copy proof shape: READY control on current copy, NOT READY when one
SOP + one memory file deleted, pass1/pass2 READY zero changed.
Run: python3 -I tests/unit/fable-f4-ready-check.test.py
"""
import hashlib, json, os, shutil, sqlite3, subprocess, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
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

class _OK(BaseHTTPRequestHandler):
    def do_GET(self):
        # D01: only the single-suffix /healthz answers 200; a doubled suffix 404s.
        self.send_response(200 if self.path == "/healthz" else 404); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a): pass

class _CCJSON(BaseHTTPRequestHandler):
    # F4: a CC whose /api/health body is the JSON the test set on the server.
    def do_GET(self):
        if self.path == "/api/health": payload = getattr(self.server, "cc_payload", b"{}")
        elif self.path == "/healthz": payload = b"ok"
        else: self.send_response(404); self.end_headers(); return
        self.send_response(200); self.end_headers(); self.wfile.write(payload)
    def log_message(self, *a): pass

class ReadyCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="f4ready-"))
        self.root = build(self.tmp / "box")
        # Z07/B2: services are mandatory evidence now, so the control path
        # needs a channels probe that answers. A stub openclaw on PATH reports
        # one connected channel; a test that wants the unproven branch calls
        # verify_raw() with no stub.
        self.bin = self.tmp / "bin"; self.bin.mkdir(exist_ok=True)
        stub = self.bin / "openclaw"
        stub.write_text("#!/bin/sh\necho '{\"channels\":{\"telegram\":{\"configured\":true,\"connected\":true}}}'\n")
        stub.chmod(0o755)
        self.env = dict(os.environ); self.env["PATH"] = "%s:/usr/bin:/bin" % self.bin
        # Item 5: cc_paths candidates read $HOME (~/projects/...); hermetic
        # HOME keeps operator-Mac DBs out of fixture runs (resolver leak).
        self.env["HOME"] = str(self.tmp)
        # Z07/B2: services and downtime are mandatory evidence now. Serve a real
        # 200 so the gateway and Command Center halves have proof, and feed a
        # 0-second downtime. A test that wants the missing-evidence branch
        # passes --pass1/--pass2 itself or calls verify_raw().
        self.httpd = HTTPServer(("127.0.0.1", 0), _OK)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/healthz" % self.httpd.server_address[1]
    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)
    def run_tool(self, *a):
        r = subprocess.run([sys.executable, "-I", str(TOOL), *a], capture_output=True, text=True, env=self.env, timeout=60)
        return r.returncode, r.stdout + r.stderr
    def snap(self, name, extra=()):
        p = self.tmp / name; rc, out = self.run_tool("snapshot", "--out", str(p), "--root", str(self.root), "--roll-id", "roll-f4", *extra)
        self.assertEqual(rc, 0, out); return p
    def verify_raw(self, before, *extra):
        return self.run_tool("verify", "--before", str(before), "--root", str(self.root), *extra)
    def verify(self, before, *extra):
        """The control path: every mandatory proof supplied, second pass included.
        Snapshots are never reused, so each call takes fresh pass files (the
        caller's own --pass1/--pass2 win when it passes them)."""
        self._passn = getattr(self, "_passn", 0) + 1
        args = ["--updater-rc", "0", "--downtime-seconds", "0",
                "--health-url", self.url, "--cc-health-url", self.url]
        if not any(x in ("--pass1", "--pass2") for x in extra):
            args += ["--pass1", str(self.snap("ctrl-p1-%d.json" % self._passn)),
                     "--pass2", str(self.snap("ctrl-p2-%d.json" % self._passn))]
        return self.run_tool("verify", "--before", str(before), "--root", str(self.root), *args, *extra)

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

    def test_empty_main_instruction_file_not_ready(self):
        # 2026-12-31: main/canonical TOOLS.md sat at 0 bytes for two runs and the
        # receipt never flagged it. A present-but-empty main instruction file
        # must fail the ready check; a non-empty one passes again.
        before = self.snap("before-empty-tools.json")
        (self.root / "workspace" / "TOOLS.md").write_text("", encoding="utf-8")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out)
        self.assertIn("main instruction file is EMPTY (TOOLS.md", out)
        (self.root / "workspace" / "TOOLS.md").write_text("tools text\n", encoding="utf-8")
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("main instruction file is EMPTY", out)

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
        (self.root / "agents-retired/dept-video/retire-receipt.json").write_text(json.dumps({"agentId": "dept-video"}))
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


    # ------------------------------------------------------------------ Z07 ---
    # Every false green named in the card gets a named failing predicate. Each
    # test proves BOTH halves: the defective box is NOT READY for the stated
    # reason, and the repaired box is READY, so the check discriminates rather
    # than failing everything.
    def test_z07_ceo_missing_is_not_ready(self):
        # False green 1: no CEO. The old gate only walked dept heads.
        before = self.snap("before.json")
        self.retire_live("main", "none")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("expected CEO agent missing", out)
        self.assertIn("READY-CHECK: NOT READY", out)

    # U35: the shape every converted box in the Dec 23 roll showed: build-state marker core-v1/retired, receipt
    # completed, live == expected, and a kept list without dept-master-orchestrator because it IS the CEO there.
    def consolidate(self, phase="retired", completed=True, drop_main=True):
        cfgp = self.root / "openclaw.json"; cfg = json.loads(cfgp.read_text())
        if drop_main:
            del cfg["agents"]["entries"]["main"]
            cfg["agents"]["list"] = [r for r in cfg["agents"]["list"] if r["id"] != "main"]
            cfgp.write_text(json.dumps(cfg))
        sp = self.root / "workspace" / ".workforce-build-state.json"
        sp.write_text(json.dumps(dict(json.loads(sp.read_text()), rosterModel="core-v1", coreCompanyPhase=phase)))
        rp = self.root / "workspace" / ".core-company-convert.receipt.json"; rec = json.loads(rp.read_text())
        rec["kept"] = [k for k in rec["kept"] if k["id"] != "dept-master-orchestrator"]
        rp.write_text(json.dumps(dict(rec, completed=completed)))
    def test_u35_consolidated_box_ceo_is_the_master_orchestrator(self):
        self.consolidate()
        rc, out = self.verify(self.snap("before.json"))
        self.assertEqual(rc, 0, out); self.assertIn("READY-CHECK: READY", out)
    def test_u35_consolidated_box_ceo_is_the_older_dept_ceo_id(self):
        # #4756 residue: core_roster CEO_CAPABLE_DEPT_IDS names dept-ceo too; a
        # converted box whose CEO id is dept-ceo (no main) is READY, not a
        # missing CEO. Same protection: a main live before still fails.
        self.consolidate()
        cfgp = self.root / "openclaw.json"; cfg = json.loads(cfgp.read_text())
        cfg["agents"]["entries"]["dept-ceo"] = cfg["agents"]["entries"].pop("dept-master-orchestrator")
        cfg["agents"]["list"] = [{"id": ("dept-ceo" if r["id"] == "dept-master-orchestrator" else r["id"])} for r in cfg["agents"]["list"]]
        cfgp.write_text(json.dumps(cfg))
        old = self.root / "agents" / "dept-master-orchestrator"; new = self.root / "agents" / "dept-ceo"
        if old.exists(): old.rename(new)
        rc, out = self.verify(self.snap("before.json"))
        self.assertEqual(rc, 0, out); self.assertIn("READY-CHECK: READY", out)
    def test_u35_consolidated_box_with_main_beside_the_ceo_is_ready(self):
        self.consolidate(drop_main=False)
        rc, out = self.verify(self.snap("before.json"))
        self.assertEqual(rc, 0, out); self.assertNotIn("shipped specialty agents still live", out)
    def test_u35_unfinished_conversion_still_needs_main(self):
        for phase, completed in (("retired", False), ("added", True)):
            with self.subTest(phase=phase, completed=completed):
                self.tearDown(); self.setUp()
                self.consolidate(phase, completed)
                rc, out = self.verify(self.snap("before.json"))
                self.assertEqual(rc, 1, out); self.assertIn("expected CEO agent missing (main)", out)
                self.assertIn("shipped specialty agents still live: dept-master-orchestrator", out)
    def test_u35_consolidated_box_that_lost_main_or_kept_a_stray_is_not_ready(self):
        self.consolidate(drop_main=False)
        before = self.snap("before.json")
        self.consolidate()                       # `main` was live before the roll and is gone after it
        cfgp = self.root / "openclaw.json"; cfg = json.loads(cfgp.read_text())
        cfg["agents"]["entries"]["dept-graphics"] = {"name": "Graphics"}; cfgp.write_text(json.dumps(cfg))
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("expected CEO agent missing (main)", out)
        self.assertRegex(out, r"shipped specialty agents still live: dept-graphics(\n|$)")

    def test_z07_retained_presentations_missing_is_not_ready(self):
        # False green 2: retained Presentations gone. The old gate used `kept`
        # only to EXEMPT, never to require.
        before = self.snap("before.json")
        self.retire_live("dept-presentations", "none")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("retained identities missing", out)
        self.assertIn("dept-presentations", out)
        # Control: with a recorded pre-migration reason the absence is optional.
        s = json.loads(before.read_text())
        s["optional_absent"] = {"kept:dept-presentations": "retired pre-migration 2026-12-01 by operator"}
        before.write_text(json.dumps(s))
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertNotIn("retained identities missing", out)

    def test_z07_missing_cc_database_is_not_ready(self):
        # False green 3: missing DB was a WARN. An active DB is mandatory.
        before = self.snap("before.json")
        (self.root.parent / "ccfixture" / "mission-control.db").unlink()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("recorded CC database missing now", out)
        # Control: a recorded pre-migration reason makes the absence optional.
        s = json.loads(before.read_text())
        s["optional_absent"] = {"cc_db": "Command Center migrated off-box pre-migration 2026-11-20"}
        before.write_text(json.dumps(s))
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertIn("OPTIONAL-ABSENT cc_db", out)

    def test_z07_no_cc_database_anywhere_is_not_ready(self):
        # The same defect with no recorded path at all: previously silent.
        self.root.joinpath("skills", ".command-center-state").unlink()
        before = self.snap("before.json")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("no active Command Center database", out)

    def test_z07_lost_job_binding_shows_as_missing_identity(self):
        # False green 4: a lost job plus its binding. At ready-check's level that
        # is a custom identity gone from the live roster with no receipt.
        before = self.snap("before.json")
        cfg = json.loads((self.root / "openclaw.json").read_text())
        cfg["agents"]["entries"].pop("dept-daily-briefings", None)
        cfg["agents"]["list"] = [r for r in cfg["agents"].get("list") or [] if r.get("id") != "dept-daily-briefings"]
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("non-shipped agents gone", out)
        self.assertIn("dept-daily-briefings", out)

    def test_z07_blank_sop_fails_data_safe(self):
        # False green 5: a blanked SOP body. Same digest set, different bytes.
        before = self.snap("before.json")
        (self.root / "workspace/departments/marketing-growth/how-to.md").write_text("")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 1 data-safe", out)

    def test_z07_overwritten_sop_body_fails_data_safe(self):
        # False green 6: an SOP body overwritten in place (same path, new bytes).
        # NOTE: AGENTS/TOOLS/USER client-byte hashing is Z09's assigned
        # contract (SHARED is excluded from ready-check's digest scope here by
        # design); this test proves the SOP half, which is Z07's scope.
        before = self.snap("before.json")
        p = self.root / "workspace/departments/creative-media/how-to.md"
        p.write_text("totally different instructions\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 1 data-safe", out)
        # Control: the shared-core restamp of identical bytes stays safe
        # (test_shared_restamp_is_not_loss proves that half).

    def test_z07_memory_tail_removed_fails_data_safe(self):
        # False green 7: the learned memory tail removed. (The bare deletion
        # case is covered above and must keep failing.)
        p = self.root / "workspace/departments/finance-legal/memory/MEMORY.md"
        p.write_text("learned line 1\nlearned line 2\nlearned line 3\n")
        before = self.snap("before.json")
        p.write_text("learned line 1\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 1 data-safe", out)

    def test_z07_archive_only_memory_is_not_visible(self):
        # False green 8: memory that only exists in the archive. Covered by the
        # SAFE-ARCHIVED/SAFE-VISIBLE split; a digest in NEITHER still fails.
        before = self.snap("before.json")
        src = self.root / "workspace/departments/marketing-growth/memory/MEMORY.md"
        dst = self.root / "agents-retired/dept-archive/memory"; dst.mkdir(parents=True)
        shutil.move(str(src), str(dst / "MEMORY.md"))
        (self.root / "agents-retired/dept-archive/retire-receipt.json").write_text(json.dumps({"agentId": "dept-archive"}))
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertIn("SAFE-ARCHIVED: 1", out)
        (dst / "MEMORY.md").unlink()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 1 data-safe", out)

    def test_z07_missing_pass_proof_is_not_ready(self):
        # B4: an unchecked second pass cannot produce READY.
        before = self.snap("before.json")
        rc, out = self.verify_raw(before, "--updater-rc", "0", "--downtime-seconds", "0",
                                  "--health-url", self.url, "--cc-health-url", self.url)
        self.assertEqual(rc, 1, out); self.assertIn("pass1/pass2 not supplied", out)

    def test_z07_pass_from_another_attempt_is_not_ready(self):
        # B4: the wrong attempt's pass files never satisfy the check.
        before = self.snap("before.json")
        p1 = self.tmp / "other-p1.json"; p2 = self.tmp / "other-p2.json"
        for p in (p1, p2):
            rc, out = self.run_tool("snapshot", "--out", str(p), "--root", str(self.root), "--roll-id", "roll-OTHER")
            self.assertEqual(rc, 0, out)
        rc, out = self.verify(before, "--pass1", str(p1), "--pass2", str(p2))
        self.assertEqual(rc, 1, out); self.assertIn("wrong schema or attempt", out)

    def test_z07_blank_output_with_rc0_is_not_ready(self):
        # Z07.2: a pass file that parses but carries no hash_set is blank output
        # at rc 0 - it must not read as agreement.
        before = self.snap("before.json")
        p1 = self.snap("blank-p1.json"); p2 = self.snap("blank-p2.json")
        for p in (p1, p2):
            d = json.loads(p.read_text()); d["hash_set"] = {}; p.write_text(json.dumps(d))
        rc, out = self.verify(before, "--pass1", str(p1), "--pass2", str(p2))
        self.assertEqual(rc, 1, out); self.assertIn("no hash_set", out)

    def test_z07_missing_service_proof_is_not_ready(self):
        # B2: absent gateway/CC/downtime proof is a failure, not a warning.
        before = self.snap("before.json")
        rc, out = self.verify_raw(before, "--updater-rc", "0")
        self.assertEqual(rc, 1, out)
        self.assertIn("gateway health URL not supplied", out)
        self.assertIn("CC health url not supplied", out)
        self.assertIn("downtime seconds not supplied", out)
        # The one valid optional exception: a recorded reason.
        s = json.loads(before.read_text())
        s["optional_absent"] = {"cc_health": "CC health probe retired pre-migration 2026-11-20",
                                "downtime": "box was never restarted pre-migration"}
        before.write_text(json.dumps(s))
        rc, out = self.verify_raw(before, "--updater-rc", "0", "--health-url", self.url)
        self.assertNotIn("CC health url not supplied", out); self.assertNotIn("downtime seconds not supplied", out)

    def test_z07_missing_updater_rc_is_not_ready(self):
        before = self.snap("before.json")
        rc, out = self.verify_raw(before, "--downtime-seconds", "0", "--health-url", self.url, "--cc-health-url", self.url)
        self.assertEqual(rc, 1, out); self.assertIn("updater rc not supplied", out)
        # Nonzero child still fails with its own diagnostic.
        rc, out = self.verify_raw(before, "--updater-rc", "1", "--downtime-seconds", "0",
                                  "--health-url", self.url, "--cc-health-url", self.url)
        self.assertEqual(rc, 1, out); self.assertIn("updater rc=1", out)

    def test_z07_result_json_is_one_versioned_verdict(self):
        # B1: every consumer reads one versioned result with the contract keys.
        before = self.snap("before.json")
        out_json = self.tmp / "result.json"
        r = subprocess.run([sys.executable, "-I", str(TOOL), "verify", "--before", str(before),
                            "--root", str(self.root), "--updater-rc", "0", "--downtime-seconds", "0",
                            "--health-url", self.url, "--cc-health-url", self.url,
                            "--pass1", str(self.snap("r-p1.json")), "--pass2", str(self.snap("r-p2.json"))],
                           capture_output=True, text=True, timeout=60,
                           env=dict(self.env, READY_CHECK_RESULT_OUT=str(out_json)))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        res = json.loads(out_json.read_text())
        for k in ("tool", "version", "mode", "client", "attempt", "pins", "scope",
                  "evidence", "checks", "reasons", "verdict", "pending_work"):
            self.assertIn(k, res)
        self.assertEqual(res["verdict"], "READY"); self.assertEqual(res["attempt"], "roll-f4")
        self.assertEqual(res["pending_work"], [])
        self.assertTrue(res["evidence"]["snapshot_sha256"])
        # The same result on a failing box names the reasons and the pending work.
        (self.root / "workspace/departments/marketing-growth/how-to.md").unlink()
        r = subprocess.run([sys.executable, "-I", str(TOOL), "verify", "--before", str(before),
                            "--root", str(self.root), "--updater-rc", "0", "--downtime-seconds", "0",
                            "--health-url", self.url, "--cc-health-url", self.url],
                           capture_output=True, text=True, timeout=60,
                           env=dict(self.env, READY_CHECK_RESULT_OUT=str(out_json)))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        res = json.loads(out_json.read_text())
        self.assertEqual(res["verdict"], "NOT READY")
        self.assertTrue(any("data-safe" in x for x in res["reasons"]))
        self.assertEqual(res["reasons"], res["pending_work"])


    # --- correction closures D01-D12 ---
    def test_d01_gateway_single_healthz_suffix(self):
        # URL already ending /healthz must not be probed as /healthz/healthz.
        before = self.snap("before.json")
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertNotIn("gateway health 404", out)

    def test_d03_snapshot_without_roll_id_rejects_other_roll_passes(self):
        p0 = self.tmp / "noroll-snap.json"
        rc, out = self.run_tool("snapshot", "--out", str(p0), "--root", str(self.root))
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(p0.read_text()).get("roll_id"), "", "precondition: empty roll_id")
        po1 = self.tmp / "other1.json"; po2 = self.tmp / "other2.json"
        for pp in (po1, po2):
            rc, out = self.run_tool("snapshot", "--out", str(pp), "--root", str(self.root), "--roll-id", "roll-OTHER")
            self.assertEqual(rc, 0, out)
        rc, out = self.verify(p0, "--pass1", str(po1), "--pass2", str(po2))
        self.assertEqual(rc, 1, out); self.assertIn("wrong schema or attempt", out)

    def test_d04_unreadable_receipt_at_snapshot_fails_retained(self):
        (self.root / "workspace/.core-company-convert.receipt.json").write_text("{not json")
        before = self.snap("before.json")
        self.assertFalse(json.loads(before.read_text()).get("receipt_readable"))
        self.retire_live("dept-presentations", "none")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("converter receipt unreadable at snapshot", out)

    def test_d05_lost_job_and_binding_fails(self):
        cfg = json.loads((self.root / "openclaw.json").read_text())
        cfg["cron"] = {"jobs": [{"name": "job-a", "agentId": "main"}, {"name": "job-b", "agentId": "dept-sales-partnerships"}]}
        cfg["bindings"] = [{"agentId": "main", "channel": "telegram", "peer": {"id": "1"}}]
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        before = self.snap("before.json")
        cfg2 = json.loads((self.root / "openclaw.json").read_text())
        cfg2["cron"]["jobs"] = [j for j in cfg2["cron"]["jobs"] if j["name"] != "job-b"]
        cfg2["bindings"] = []
        (self.root / "openclaw.json").write_text(json.dumps(cfg2))
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("job(s) gone", out); self.assertIn("job-b", out)
        self.assertIn("bindings changed or lost", out)

    def test_d08_external_shared_map_overwrite_fails(self):
        ag = self.root / "workspace/departments/creative-media/AGENTS.md"
        ext = {"creative-media/AGENTS.md|AGENTS.md": hashlib.sha256(ag.read_bytes()).hexdigest()}
        before = self.tmp / "ext2.json"
        r = subprocess.run([sys.executable, "-I", str(TOOL), "snapshot", "--out", str(before), "--root", str(self.root), "--roll-id", "roll-f4"], capture_output=True, text=True, env=dict(self.env, READY_CHECK_SHARED_DIGESTS=json.dumps(ext)), timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ag.write_text("overwritten client bytes\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("overwritten shared-core client bytes", out)

    def test_d09_archive_only_without_receipt_fails(self):
        before = self.snap("before.json")
        src = self.root / "workspace/departments/marketing-growth/memory/MEMORY.md"
        dst = self.root / "agents-retired/dept-archive/memory"; dst.mkdir(parents=True)
        shutil.move(str(src), str(dst / "MEMORY.md"))
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("archive-only without retirement receipt", out)

    def test_d11_result_carries_optional_absent(self):
        before = self.snap("before.json")
        s = json.loads(before.read_text())
        s["optional_absent"] = {"cc_health": "retired pre-migration 2026-11-20"}
        before.write_text(json.dumps(s))
        out_json = self.tmp / "opt-result.json"
        r = subprocess.run([sys.executable, "-I", str(TOOL), "verify", "--before", str(before), "--root", str(self.root), "--updater-rc", "0", "--downtime-seconds", "0", "--health-url", self.url, "--pass1", str(self.snap("oa-p1.json")), "--pass2", str(self.snap("oa-p2.json"))], capture_output=True, text=True, timeout=60, env=dict(self.env, READY_CHECK_RESULT_OUT=str(out_json)))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        res = json.loads(out_json.read_text())
        self.assertEqual(res.get("optional_absent"), {"cc_health": "retired pre-migration 2026-11-20"})

    def test_master_files_layout_loss_fails_and_intact_reads_ready(self):
        # Item 4 (Fable proof): departments live ONLY under the master-files
        # company tree (converter layout). trees_of must resolve it via
        # companyRoot, intact reads READY (no false FAIL), and deleting
        # every SOP+memory+the custom dept must FAIL naming the loss.
        import shutil as _sh
        company = self.tmp / "company-root"
        depts = company / "departments"; depts.mkdir(parents=True)
        shutil.rmtree(self.root / "workspace/departments")
        for d in TEN + ["general"]:
            f = depts / d; f.mkdir(); (f / "how-to.md").write_text("sop %s\n" % d)
            (f / "AGENTS.md").write_text("shared\n")
            mem = f / "memory"; mem.mkdir(); (mem / "MEMORY.md").write_text("real memory %s\n" % d)
        cust = depts / "daily-briefing-dept"; cust.mkdir()
        (cust / "how-to.md").write_text("custom sop\n")
        (cust / "memory").mkdir(); (cust / "memory/MEMORY.md").write_text("custom mem\n")
        stp = self.root / "workspace/.workforce-build-state.json"
        st = json.loads(stp.read_text())
        st["companyRoot"] = str(company)
        stp.write_text(json.dumps(st))
        before = self.snap("mf-before.json")
        self.assertIn(str(depts), json.loads(before.read_text()).get("trees") or [], "master-files tree resolved")
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertIn("READY-CHECK: READY", out)
        for f in list(depts.rglob("how-to.md")) + list(depts.rglob("MEMORY.md")):
            f.unlink()
        _sh.rmtree(depts / "daily-briefing-dept")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("NOT READY", out)
        self.assertIn("FAIL 1 data-safe", out)

    def _layout_tree(self, depts):
        # Move the departments tree to `depts`, name it via companySlug only.
        depts.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(self.root / "workspace/departments"), str(depts))
        stp = self.root / "workspace/.workforce-build-state.json"
        st = json.loads(stp.read_text()); st["companySlug"] = "fixture-co"
        stp.write_text(json.dumps(st))
        trees = json.loads(self.snap("lay-before.json").read_text()).get("trees") or []
        self.assertIn(str(depts), trees)

    def test_clawd_home_layout_resolves(self):
        # ~/clawd on Macs: root is ~/.openclaw, so clawd is its sibling.
        self._layout_tree(Path(self.env["HOME"]) / "clawd/zero-human-company/fixture-co/departments")

    def test_clawd_beside_root_layout_resolves(self):
        # /data/clawd on Docker boxes: sibling of the .openclaw root, not $HOME.
        self.env["HOME"] = str(self.tmp / "other-home")
        self._layout_tree(self.root.parent / "clawd/zero-human-company/fixture-co/departments")

    def test_in_root_master_files_layout_resolves(self):
        self._layout_tree(self.root / "openclaw-master-files/zero-human-company/fixture-co/departments")

    def test_no_departments_tree_resolved_fails_not_warns(self):
        # Item 4: no tree anywhere is a FAIL (was WARN-only, READY on loss).
        shutil.rmtree(self.root / "workspace/departments")
        before = self.snap("notree-before.json")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("NOT READY", out)
        self.assertIn("no departments tree resolved", out)

    def test_d12_core05_tail_truncation_fails(self):
        p = self.root / "workspace/departments/finance-legal/memory/MEMORY.md"
        p.write_text("learned head\nCORE-05:BEGIN MEMORY\ngenerated index\nCORE-05:END MEMORY\nlearned tail line\n")
        before = self.snap("before.json")
        p.write_text("learned head\nCORE-05:BEGIN MEMORY\ngenerated index\nCORE-05:END MEMORY\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("FAIL 1 data-safe", out)

    # --- F4 (RC4): identity fallback to the box's own selected company ---
    # The rosters carry no CC company id, so verify must compare the health
    # body against the box's selected company (deployment client: COMPANY_SLUG
    # else build-state companySlug/clientSlug) when NO --cc-identity /
    # READY_CHECK_CC_IDENTITY is supplied, instead of failing every box.
    def _cc_fixture(self, slug, body):
        stp = self.root / "workspace/.workforce-build-state.json"
        st = json.loads(stp.read_text())
        for k in ("companySlug", "clientSlug"): st.pop(k, None)
        if slug is not None: st["companySlug"] = slug
        stp.write_text(json.dumps(st))
        # Seed the box company row so deployment() does not wrong-company-fail.
        db = self.root.parent / "ccfixture" / "mission-control.db"
        conn = sqlite3.connect(str(db))
        conn.execute("create table if not exists companies (id text, slug text unique, name text)")
        conn.execute("delete from companies where slug=?", (slug,)) if slug else None
        if slug: conn.execute("insert or ignore into companies values (?,?,?)", (slug, slug, slug.title()))
        conn.commit(); conn.close()
        httpd = HTTPServer(("127.0.0.1", 0), _CCJSON)
        httpd.cc_payload = json.dumps(body).encode()
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.shutdown); self.addCleanup(httpd.server_close)
        return "http://127.0.0.1:%d/api/health" % httpd.server_address[1]

    def test_f4_fallback_slug_passes_when_body_names_box(self):
        # (1) no identity supplied + build-state companySlug + body names the
        # box's own company -> the identity check passes (READY).
        url = self._cc_fixture("fixture-co", {"company": {"configured": "default", "majority": "fixture-co"}})
        before = self.snap("f4-before-1.json")
        rc, out = self.verify(before, "--cc-health-url", url)
        self.assertEqual(rc, 0, out); self.assertIn("READY-CHECK: READY", out)

    def test_f4_fallback_slug_norm_match_passes(self):
        # Fallback slug in a different separator case still counts as the body.
        url = self._cc_fixture("fixture_co", {"company": {"configured": "fixture-co", "majority": "fixture-co"}})
        before = self.snap("f4-before-norm.json")
        rc, out = self.verify(before, "--cc-health-url", url)
        self.assertEqual(rc, 0, out); self.assertIn("READY-CHECK: READY", out)

    def test_f4_fallback_client_slug_passes(self):
        # clientSlug alone (the pre-companySlug key) also supplies the fallback.
        stp = self.root / "workspace/.workforce-build-state.json"
        st = json.loads(stp.read_text()); st.pop("companySlug", None); st["clientSlug"] = "fixture-co"
        stp.write_text(json.dumps(st))
        db = self.root.parent / "ccfixture" / "mission-control.db"
        conn = sqlite3.connect(str(db))
        conn.execute("create table if not exists companies (id text, slug text unique, name text)")
        conn.execute("insert or ignore into companies values ('fixture-co','fixture-co','Fixture Co')")
        conn.commit(); conn.close()
        httpd = HTTPServer(("127.0.0.1", 0), _CCJSON)
        httpd.cc_payload = json.dumps({"company": {"configured": "fixture-co", "majority": "fixture-co"}}).encode()
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.shutdown); self.addCleanup(httpd.server_close)
        url = "http://127.0.0.1:%d/api/health" % httpd.server_address[1]
        before = self.snap("f4-before-client.json")
        rc, out = self.verify(before, "--cc-health-url", url)
        self.assertEqual(rc, 0, out); self.assertIn("READY-CHECK: READY", out)

    def test_f4_fallback_mismatch_fails(self):
        # (2) no identity supplied + body names another company -> FAIL.
        url = self._cc_fixture("fixture-co", {"company": {"configured": "someoneelse", "majority": "someoneelse"}})
        before = self.snap("f4-before-2.json")
        rc, out = self.verify_raw(before, "--updater-rc", "0", "--downtime-seconds", "0",
                                  "--health-url", self.url, "--cc-health-url", url,
                                  "--pass1", str(self.snap("f4-p1-2.json")), "--pass2", str(self.snap("f4-p2-2.json")))
        self.assertEqual(rc, 1, out); self.assertIn("Command Center identity fixture-co is not this box", out)

    def test_f4_fallback_empty_body_fails(self):
        # No identity supplied + body carries no company at all -> FAIL.
        url = self._cc_fixture("fixture-co", {"status": "ok"})
        before = self.snap("f4-before-empty.json")
        rc, out = self.verify_raw(before, "--updater-rc", "0", "--downtime-seconds", "0",
                                  "--health-url", self.url, "--cc-health-url", url,
                                  "--pass1", str(self.snap("f4-p1-e.json")), "--pass2", str(self.snap("f4-p2-e.json")))
        self.assertEqual(rc, 1, out); self.assertIn("carries no company identity", out)

    def test_f4_no_slug_fails_not_supplied(self):
        # (3) no identity supplied + no companySlug in build state -> FAIL
        # with today's not-supplied message.
        url = self._cc_fixture(None, {"company": {"configured": "fixture-co", "majority": "fixture-co"}})
        before = self.snap("f4-before-3.json")
        rc, out = self.verify_raw(before, "--updater-rc", "0", "--downtime-seconds", "0",
                                  "--health-url", self.url, "--cc-health-url", url,
                                  "--pass1", str(self.snap("f4-p1-3.json")), "--pass2", str(self.snap("f4-p2-3.json")))
        self.assertEqual(rc, 1, out); self.assertIn("Command Center identity not supplied", out)

    def test_f4_explicit_identity_wrong_still_fails(self):
        # (4) explicit identity supplied and wrong -> FAIL as today, even
        # though the box's own slug WOULD have matched the body.
        url = self._cc_fixture("fixture-co", {"company": {"configured": "fixture-co", "majority": "fixture-co"}})
        before = self.snap("f4-before-4.json")
        rc, out = self.verify_raw(before, "--updater-rc", "0", "--downtime-seconds", "0",
                                  "--health-url", self.url, "--cc-health-url", url, "--cc-identity", "wantedcompany",
                                  "--pass1", str(self.snap("f4-p1-4.json")), "--pass2", str(self.snap("f4-p2-4.json")))
        self.assertEqual(rc, 1, out); self.assertIn("Command Center identity wantedcompany is not this box", out)

    def test_oneshot_jobs_vanishing_is_not_loss_but_recurring_is(self):
        # Rescue Rangers rr-check-* run once and delete themselves. The snapshot's own
        # schedule kind / deleteAfterRun says so; a recurring job that vanishes still fails.
        cfg = json.loads((self.root / "openclaw.json").read_text())
        cfg["cron"] = {"jobs": [
            {"name": "rr-check-A", "agentId": "main", "deleteAfterRun": True, "schedule": {"kind": "at", "at": "2026-12-12T12:00:00Z"}},
            {"name": "rr-wake-B", "agentId": "main", "deleteAfterRun": True, "schedule": {"kind": "on-exit"}},
            # one-shot NAME and delete flag but a recurring schedule: OpenClaw never deletes it.
            {"name": "rr-check-C", "agentId": "main", "deleteAfterRun": True, "schedule": {"kind": "every", "everyMs": 60000}},
            # one-shot schedule kept after run (deleteAfterRun false): it stays, disabled.
            {"name": "rr-check-D", "agentId": "main", "deleteAfterRun": False, "schedule": {"kind": "at", "at": "2026-12-12T12:00:00Z"}},
            {"name": "rr-poll", "agentId": "main", "schedule": {"kind": "every", "everyMs": 300000}}]}
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        rc_ = json.loads((self.root / "workspace/.core-company-convert.receipt.json").read_text())
        rc_["kept"] += [{"id": n, "kind": "job", "reason": "operator rescue desk"} for n in ("rr-check-A", "rr-poll")]
        (self.root / "workspace/.core-company-convert.receipt.json").write_text(json.dumps(rc_))
        before = self.snap("before.json")
        self.assertEqual(json.loads(before.read_text())["oneshot_jobs"], ["rr-check-A", "rr-wake-B"])
        cfg["cron"]["jobs"] = [j for j in cfg["cron"]["jobs"] if j["name"] not in ("rr-check-A", "rr-wake-B")]
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertNotIn("job(s) gone", out); self.assertNotIn("retained identities missing", out)
        cfg["cron"]["jobs"] = []
        (self.root / "openclaw.json").write_text(json.dumps(cfg))
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("3 job(s) gone: rr-check-C, rr-check-D, rr-poll", out)

    def test_cc_db_found_now_when_snapshot_predates_resolver(self):
        # Snapshot taken before shared-utils/cc_paths.py was rolled: deployment null, no db recorded.
        before = self.snap("before.json")
        s = json.loads(before.read_text())
        s.update({"deployment": None, "cc_db_path": None, "sop_row_ids": []}); before.write_text(json.dumps(s))
        rc, out = self.verify(before)
        self.assertEqual(rc, 0, out); self.assertIn("CC-DB-FOUND-NOW", out); self.assertNotIn("no active Command Center database", out)
        # Control: the resolver sees no database now either -> still NOT READY.
        (self.root.parent / "ccfixture" / "mission-control.db").unlink()
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("no active Command Center database", out)

if __name__ == "__main__": unittest.main(verbosity=2)
