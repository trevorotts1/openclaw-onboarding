#!/usr/bin/env python3
"""tests/unit/dec22-u21-book-writer-verify-no-board.test.py

REGRESSION GUARD — U21 (Dec 22): the Book Writer verify step must not create a
real Command Center task on a client box.

53-book-writer/verify.sh's golden pilot runs book-writer-entry.sh on a mktemp run
dir (run_dir.name = tmp.XXXX -> card "Book Writer — tmp.*"). run_book_writer.py's
_mc_board_begin -> mc_board.begin_run posts to the box's real Command Center
whenever COMMAND_CENTER_URL or MISSION_CONTROL_URL is in the env. On a client
box the Dec 22 roll's verify step created card b23f4cc2 ("Book Writer — tmp.*")
and the marketing-growth agent then worked it and appended a memory note.

WHAT THIS FILE PROVES:
  T1  verify.sh's golden pilot command runs with COMMAND_CENTER_URL and
      MISSION_CONTROL_URL unset and BOOK_WRITER_NO_BOARD=1 (static read).
  T2  behavioral: a staged copy of 53-book-writer (+ shared-utils) runs its real
      verify.sh with COMMAND_CENTER_URL and MISSION_CONTROL_URL pointing at a
      local listener; verify passes and the listener receives ZERO requests.
      On the pre-fix tree the golden pilot POSTs /api/tasks/ingest -> red.
  T3  control: _mc_board_begin with COMMAND_CENTER_URL set and the explicit
      guard OFF still opens a card (POST /api/tasks/ingest) — normal-run board
      behaviour is unchanged.

Run: python3 tests/unit/dec22-u21-book-writer-verify-no-board.test.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL = REPO_ROOT / "53-book-writer"
SHARED = REPO_ROOT / "shared-utils"


class _Listener:
    """Local HTTP listener that records every request the board client sends."""

    def __init__(self):
        self.hits = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def _handle(self):
                n = int(self.headers.get("Content-Length") or 0)
                if n:
                    self.rfile.read(n)
                outer.hits.append((self.command, self.path))
                if self.path.endswith("/api/tasks/ingest"):
                    out = json.dumps({"task_id": "TASK-TEST-1", "deduped": False}).encode()
                    self.send_response(201)
                elif self.command == "GET":
                    out = json.dumps({"task_id": "TASK-TEST-1", "status": "backlog"}).encode()
                    self.send_response(200)
                else:
                    out = b'{"ok": true}'
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            do_GET = do_POST = do_PATCH = do_PUT = _handle

            def log_message(self, *a):
                pass

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()


def t1_verify_cmd_unsets_board_env():
    src = (SKILL / "verify.sh").read_text(encoding="utf-8")
    logical = src.replace("\\\n", " ")
    cmds = [ln for ln in logical.splitlines()
            if "book-writer-entry.sh" in ln and "--run-dir" in ln]
    assert len(cmds) == 1, (
        "expected exactly one golden-pilot book-writer-entry.sh invocation in "
        "verify.sh, found %d" % len(cmds))
    cmd = cmds[0]
    for needle in ("env -u COMMAND_CENTER_URL", "-u MISSION_CONTROL_URL",
                   "BOOK_WRITER_NO_BOARD=1"):
        assert needle in cmd, (
            "verify.sh golden pilot command does not carry %r:\n  %s" % (needle, cmd))
    print("  PASS T1 verify.sh golden pilot unsets board env + sets BOOK_WRITER_NO_BOARD=1")


def t2_staged_verify_creates_no_card():
    stage = tempfile.mkdtemp(prefix="bw-verify-noboard-")
    listener = _Listener()
    try:
        staged_skill = Path(stage) / "53-book-writer"
        shutil.copytree(SKILL, staged_skill,
                        ignore=shutil.ignore_patterns("__pycache__"))
        os.symlink(str(SHARED), str(Path(stage) / "shared-utils"))

        env = dict(os.environ)
        env.pop("BOOK_WRITER_NO_BOARD", None)
        env["COMMAND_CENTER_URL"] = listener.base
        env["MISSION_CONTROL_URL"] = listener.base

        proc = subprocess.run(
            ["bash", str(staged_skill / "verify.sh")],
            cwd=stage, env=env, capture_output=True, text=True, timeout=300)
        tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-15:])
        assert proc.returncode == 0, (
            "staged verify.sh failed (rc=%d):\n%s" % (proc.returncode, tail))
        assert not listener.hits, (
            "verify.sh golden pilot hit the Command Center with %d request(s): %r"
            % (len(listener.hits), listener.hits))
        print("  PASS T2 verify.sh with board env set -> runner passed, ZERO requests")
    finally:
        listener.stop()
        shutil.rmtree(stage, ignore_errors=True)


def t3_control_plain_begin_still_posts():
    listener = _Listener()
    run_dir = tempfile.mkdtemp(prefix="bw-board-ctlr-")
    saved = {k: os.environ.get(k) for k in
             ("COMMAND_CENTER_URL", "MISSION_CONTROL_URL", "BOOK_WRITER_NO_BOARD")}
    try:
        os.environ.pop("BOOK_WRITER_NO_BOARD", None)
        os.environ["COMMAND_CENTER_URL"] = listener.base
        os.environ["MISSION_CONTROL_URL"] = listener.base
        spec = importlib.util.spec_from_file_location(
            "rbw_control_under_test", SKILL / "run_book_writer.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        tid = mod._mc_board_begin(Path(run_dir))
        assert tid == "TASK-TEST-1", (
            "plain _mc_board_begin returned %r (expected the listener task id)" % (tid,))
        assert any(m == "POST" and p.endswith("/api/tasks/ingest")
                   for m, p in listener.hits), (
            "plain _mc_board_begin did not POST /api/tasks/ingest; hits=%r"
            % (listener.hits,))
        print("  PASS T3 control: plain run with COMMAND_CENTER_URL still opens a card")
    finally:
        listener.stop()
        shutil.rmtree(run_dir, ignore_errors=True)
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def main():
    for fn in (t1_verify_cmd_unsets_board_env,
               t2_staged_verify_creates_no_card,
               t3_control_plain_begin_still_posts):
        fn()
    print("RESULT: PASS — Book Writer verify opens no Command Center card.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print("  FAIL:", exc)
        sys.exit(1)
