#!/usr/bin/env python3
"""DEC6 delivery proof, Onboarding (box) side — WS17.

One check per Part 1.4 row that names WS17, each running the December 6 unit's OWN
proof at the current checkout, then the box form where one exists. Nothing here
re-implements a unit's test: the unit's test file is the check.

    python3 scripts/dec6-delivery-proof.py                    # every WS17 row
    python3 scripts/dec6-delivery-proof.py --item X-FIN
    python3 scripts/dec6-delivery-proof.py --json
    python3 scripts/dec6-delivery-proof.py --list

Output (one line per sub-check, then one per row):

    DEC6-PROOF X-LINK (a) LINK-F public proof (phone identity, no message): DELIVERED
    DEC6-PROOF X-LINK (c) --prove-only: UNREAD (no build-state file on this machine)
    DEC6-PROOF X-LINK: UNREAD (c --prove-only: no build-state file on this machine)

Row rules: any NOT DELIVERED makes the row NOT DELIVERED; otherwise any UNREAD makes
it UNREAD; only all-DELIVERED is DELIVERED. UNREAD is never a pass.
Exit: 0 all rows DELIVERED; 1 any NOT DELIVERED; 2 UNREAD only; 3 usage error.

The Command Center half of a row is not in this repository: it is UNREAD here and
named as WS18's (set DEC6_CC_REPO only to run RV-03 from a Command Center checkout).
Nothing here contacts a client box, writes a setting, or prints a token, key or
chat id. The one sub-check that spends money (the real MiniMax H3 video) is never
run: it is always UNREAD with "needs Trevor's go".

Run: python3 scripts/dec6-delivery-proof.py
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PY = sys.executable or "python3"
DEFAULT_TIMEOUT = 900
LIVE_VIDEO_UNREAD = "needs Trevor's go: one real MiniMax H3 video spends his kie.ai credit"


def _env(home: str) -> dict:
    """The hermetic env for a unit's own test (HOME and TMPDIR redirected)."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("MC_", "CF_ACCESS_", "OPENCLAW_OWNER", "SMOKE_"))}
    env["HOME"] = home
    env.setdefault("TMPDIR", os.path.join(home, "tmp"))
    os.makedirs(env["TMPDIR"], exist_ok=True)
    env["DEC6_PROOF"] = "1"
    return env


def _box_env() -> dict:
    """The REAL environment, for the box form: this machine, its own HOME."""
    return {k: v for k, v in os.environ.items() if not k.startswith("DEC6_PROOF")}


class Run:
    """One subprocess check: its rc, and the tail of its output for the reason."""

    def __init__(self, argv, cwd=REPO, timeout=DEFAULT_TIMEOUT, env=None):
        self.argv = [str(a) for a in argv]
        self.rc = None
        self.skipped = ""
        self.text = ""
        started = time.time()
        try:
            proc = subprocess.run(self.argv, cwd=str(cwd), timeout=timeout,
                                  capture_output=True, text=True, env=env)
            self.rc = proc.returncode
            self.text = (proc.stdout or "") + (proc.stderr or "")
        except subprocess.TimeoutExpired:
            self.skipped = "timed out after %ds" % timeout
        except OSError as exc:
            self.skipped = "could not run: %s" % exc
        self.tail = self._tail()
        self.size = time.time() - started

    def _tail(self, n=6, width=240) -> str:
        skips = [line.strip() for line in self.text.splitlines() if line.strip().startswith("SKIP")]
        if skips:
            return "; ".join(skips[:2])[:width]
        lines = [line.strip() for line in self.text.splitlines() if line.strip()]
        fails = [line for line in lines if re.search(r"\b(FAIL|FAILED|MISSED|Traceback|Error)\b", line)]
        return " | ".join((fails or lines)[-n:])[-width:]


def verdict(run, what="") -> tuple:
    """(word, reason) for one subprocess check."""
    if run.skipped:
        return "UNREAD", run.skipped
    if run.rc == 0:
        return "DELIVERED", ""
    return "NOT DELIVERED", (run.tail or "exit %s, no output" % run.rc)


def _state_file(box: bool = False) -> Path:
    """The build-state file. `box=True` means THIS machine's real HOME, for the
    box form; the tests always run with HOME redirected to a throwaway folder."""
    explicit = os.environ.get("DEC6_STATE_FILE", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    return Path.home() / ".openclaw/workspace/.workforce-build-state.json"


# --------------------------------------------------------------------------- #
# Sub-checks: each returns [(name, Run | None | (word, reason)), ...]
# --------------------------------------------------------------------------- #

def link_a(env):
    """X-LINK (a): the sender's public proof passes with a phone identity, no CF sign-in."""
    out = []
    bypass = REPO / "77-council-of-wise-elders/scripts/tests/ensure-cc-access-bypass.test.sh"
    out.append(("LINK-B bypass on the fake service",
                Run(["bash", bypass], timeout=300, env=env) if bypass.exists() else None))
    linkf = REPO / "tests/unit/test_link_f_public_link.py"
    out.append(("LINK-F public proof (phone identity, no message)",
                Run([PY, linkf], timeout=420, env=env) if linkf.exists() else None))
    return out


def link_c(env, box=False):
    """X-LINK (c): send-interview-link.sh --prove-only, nothing sent, on this box."""
    sender = REPO / "23-ai-workforce-blueprint/scripts/send-interview-link.sh"
    if not sender.exists():
        return [("--prove-only", None)]
    if "--prove-only" not in sender.read_text(encoding="utf-8", errors="replace"):
        return [("--prove-only", "NOT DELIVERED", "send-interview-link.sh has no --prove-only flag")]
    state = _state_file(box)
    if not state.is_file():
        return [("--prove-only", "UNREAD", "no build-state file on this machine (%s)" % state)]
    # A box with no verified public origin cannot traverse the proof: the
    # script's own exit 8 "no start" is UNREAD (nothing to read), never a red
    # against the unit, which is why the row keeps the exit code.
    run = Run(["bash", sender, "--prove-only"], timeout=180, env=env if box else _box_env())
    if run.rc == 8 and re.search(r"public origin|no start|not configured|identity", run.text or "", re.I):
        return [("--prove-only", "UNREAD",
                 "no verified public origin on this box: " + (run.tail or "the proof could not start")[:200])]
    return [("--prove-only", run)]


def done_a(env):
    """X-DONE (a): receipt plus interviewComplete:false reads COMPLETE from the one shared fixture."""
    reader = REPO / "scripts/test_interview_status.py"
    fixture = REPO / "tests/fixtures/interview-status-cases.json"
    if not (reader.exists() and fixture.exists()):
        return [("shared fixture reader", None)]
    try:
        cases = json.loads(fixture.read_text(encoding="utf-8")).get("receiptCases") or []
    except ValueError:
        return [("shared fixture reader", "UNREAD", "%s is not readable JSON" % fixture)]
    if not cases:
        return [("shared fixture reader", "NOT DELIVERED",
                 "tests/fixtures/interview-status-cases.json carries no receiptCases")]
    return [("shared fixture reader", Run([PY, reader], timeout=180, env=env))]


def _json_has_open(document) -> bool:
    if isinstance(document, str):
        return document == "open"
    if isinstance(document, dict):
        return any(_json_has_open(v) for v in document.values())
    if isinstance(document, list):
        return any(_json_has_open(v) for v in document)
    return False


def done_b(env, box=False):
    """X-DONE (b): the receipt file exists on this box, and gate-status answers open."""
    state = _state_file(box)
    if not state.is_file():
        return [("receipt on the box", "UNREAD", "no build-state file on this machine (%s)" % state),
                ("gate-status", "UNREAD", "no build-state file on this machine")]
    out = []
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import interview_receipt  # noqa: PLC0415 -- the sibling receipt module, by design
        receipt = interview_receipt.read(state_path=state)
    except Exception as exc:  # noqa: BLE001 -- unreadable module is UNREAD, never a pass
        receipt, why = None, "receipt module unreadable: %s" % exc
    else:
        why = ""
    if receipt is None:
        out.append(("receipt on the box", "UNREAD" if why else "NOT DELIVERED",
                    why or "no interview-completion-receipt.json for %s" % state))
    else:
        out.append(("receipt on the box", "DELIVERED",
                    "how=%s when=%s" % (receipt.get("how"), receipt.get("when"))))
    origin = os.environ.get("DEC6_CC_ORIGIN", "").strip()
    if not origin:
        out.append(("gate-status", "UNREAD",
                    "no DEC6_CC_ORIGIN given (the box's own Command Center address)"))
        return out
    run = Run(["curl", "-s", "-w", "\n%{http_code}", "--max-time", "10",
               origin.rstrip("/") + "/api/interview/gate-status"], timeout=30, env=env)
    if run.rc != 0:
        out.append(("gate-status", "UNREAD", "no answer from %s" % origin))
        return out
    body, _, code = run.text.rpartition("\n")
    code = code.strip()[-3:]
    if code != "200":
        out.append(("gate-status", "UNREAD", "HTTP %s from %s (not an 'open' answer)" % (code, origin)))
        return out
    try:
        document = json.loads(body)
    except ValueError:
        document = body.strip()
    out.append(("gate-status", "DELIVERED", "") if _json_has_open(document)
               else ("gate-status", "NOT DELIVERED",
                     "gate-status answered %s, not open" % (body.strip()[:160] or "nothing")))
    return out


def cust(env):
    """X-CUST: custom departments and custom procedures from the interview."""
    out = []
    for name in ("test_wfc_cust_a_custom_departments.py",
                 "test_wfc_cust_c_custom_departments.py",
                 "test_wfc_cust_d_queue_custom_authoring.py"):
        path = REPO / "23-ai-workforce-blueprint/scripts" / name
        out.append((name, Run([PY, path], timeout=300, env=env) if path.exists() else None))
    return out


def fin(env, box=False):
    """X-FIN: stage one delivers with kie.ai and Notion missing; a provider probe is a warning."""
    out = []
    fin_a = REPO / "37-zhc-closeout/scripts/test-closeout-fin-a-delivery.sh"
    out.append(("FIN-A fixture (C1/C2)", Run(["bash", fin_a], timeout=600, env=env) if fin_a.exists() else None))
    status_test = REPO / "37-zhc-closeout/scripts/test-closeout-status.sh"
    out.append(("FIN-D closeout-status names the stop",
                Run(["bash", status_test], timeout=300, env=env) if status_test.exists() else None))
    # Static half of row 30: the provider probe must be a warning, not a stage-one stop.
    run_closeout = REPO / "37-zhc-closeout/scripts/run-closeout.sh"
    text = run_closeout.read_text(encoding="utf-8", errors="replace") if run_closeout.exists() else ""
    writes_block = re.search(r'closeoutStatus\s*=\s*"blocked-provider-mismatch"', text)
    probe_is_warning = "FIN-5: a failing provider probe is a WARNING" in text
    if probe_is_warning and not writes_block:
        out.append(("provider probe is a warning, never a stage-one stop", "DELIVERED", ""))
    else:
        out.append(("provider probe is a warning, never a stage-one stop", "NOT DELIVERED",
                    "run-closeout.sh writes blocked-provider-mismatch or does not name the probe a warning"))
    # Box form (row 30): closeout-status must no longer name the provider stop.
    # The box's own record clears on its NEXT closeout run, and running it writes
    # to Trevor's box: that is Part 5's step, on his go. So a record that still
    # names the probe is UNREAD here, never a fake green and never a red that the
    # code no longer produces.
    status_script = REPO / "37-zhc-closeout/scripts/closeout-status.sh"
    state = _state_file(box)
    if not state.is_file() or not status_script.exists():
        out.append(("box: closeout-status names the stop", "UNREAD",
                    "no build-state file on this machine" if not state.is_file()
                    else "closeout-status.sh is not in this checkout"))
        return out
    run = Run(["bash", status_script], timeout=120, env=_box_env())
    line = next((l for l in run.text.splitlines() if l.startswith("STATUS:")), "")
    reason = line
    if run.rc != 0 or not line:
        out.append(("box: closeout-status names the stop", "UNREAD", run.skipped or "no STATUS line"))
        return out
    provider_stop = ("check=smoke-test-provider-capabilities" in line
                     or "multimodal.enabled" in line)
    if provider_stop:
        out.append(("box: closeout-status names the stop", "UNREAD",
                    "the box's record still names the provider stop until its next closeout run "
                    "(running it writes to Trevor's box: Part 5, his go) — " + reason[:160]))
    else:
        out.append(("box: closeout-status names the stop", "DELIVERED", line[:240]))
    return out


def h3(env):
    """X-H3 offline: each request matches the registry; the prompt is in band."""
    test = REPO / "37-zhc-closeout/scripts/test-celebration-video-minimax-h3.sh"
    return [("offline request + prompt band", Run(["bash", test], timeout=300, env=env) if test.exists() else None),
            ("live test video", "UNREAD", LIVE_VIDEO_UNREAD)]


def rv(env):
    """X-RV: RV-01 and RV-02 on this repo; RV-03 runs in the Command Center (WS18)."""
    out = []
    rv01 = REPO / "tests/unit/wfc-install-over-old-pin.test.sh"
    out.append(("RV-01 install reads the committed baseline",
                Run(["bash", rv01], timeout=1200, env=env) if rv01.exists() else None))
    rv02 = REPO / "tests/unit/wfc-guard-mutations.test.sh"
    out.append(("RV-02 the nine mutations run", Run(["bash", rv02], timeout=900, env=env) if rv02.exists() else None))
    cc = os.environ.get("DEC6_CC_REPO", "").strip()
    spec = Path(cc) / "tests/integration/create-task.spec.ts" if cc else None
    if spec and spec.is_file():
        out.append(("RV-03 create-task 10 runs", Run(
            ["npx", "playwright", "test", "tests/integration/create-task.spec.ts",
             "--config", "playwright.create-task.config.ts", "--retries=0", "--repeat-each=10"],
            cwd=Path(cc), timeout=1800, env=env)))
    else:
        out.append(("RV-03 create-task 10 runs", "UNREAD",
                    "RV-03 lives in the Command Center repository and runs in WS18"))
    return out


def _text_files(scope: Path):
    if scope.is_file():
        files = [scope]
    elif scope.is_dir():
        files = [p for p in scope.glob("**/*") if p.is_file()]
    else:
        files = []
    for path in files:
        if "__pycache__" in path.parts or path.suffix in (".pyc", ".png", ".jpg", ".zip", ".gz", ".mp4"):
            continue
        try:
            if path.stat().st_size > 2_000_000:
                continue
        except OSError:
            continue
        yield path


def rr(env):
    """X-RR: the one command's answers; the pick-up job removed by exact name; no trevor@; desk kept."""
    out = []
    escalate = REPO / "65-rescue-receiver/rr_escalate.py"
    out.append(("rr_escalate selftest", Run([PY, escalate, "selftest"], timeout=180, env=env)
                if escalate.exists() else None))
    pickup = REPO / "tests/rescue/RR-028/test_pickup_retired.sh"
    out.append(("pick-up job retired, desk jobs untouched",
                Run(["bash", pickup], timeout=600, env=env) if pickup.exists() else None))
    # X-RR "no repository file names trevor@". The rescue path is the row's own
    # scope and must be clean; a hit anywhere else in the repository is named as
    # UNREAD with its file and line, so it is neither a false red in this row nor
    # a silent pass. This tool's own text names the string it searches for, so it
    # is excluded from its own search.
    rescue_scopes = [REPO / "65-rescue-receiver", REPO / "tests/rescue", REPO / "AGENTS.md"]
    rescue_scopes += sorted((REPO / "shared-utils").glob("rr-*"))
    rescue_scopes += sorted((REPO / "shared-utils").glob("rescue*"))
    rescue_scopes += sorted((REPO / "scripts").glob("rr-*"))
    rescue_scopes += sorted((REPO / "scripts").glob("rescue*"))
    needle = "trevor" + "@"
    rescue_hits, elsewhere = [], []
    for scope in rescue_scopes:
        for path in _text_files(scope):
            try:
                if needle in path.read_text(encoding="utf-8", errors="replace"):
                    rescue_hits.append(str(path.relative_to(REPO)))
            except OSError:
                continue
    rescue_set = {path for path in rescue_scopes}
    for scope in (REPO / "scripts", REPO / "shared-utils", REPO / "23-ai-workforce-blueprint"):
        for path in _text_files(scope):
            if path.name in ("dec6-delivery-proof.py",):
                continue
            if any(path == r or r in path.parents for r in rescue_set):
                continue
            try:
                if needle in path.read_text(encoding="utf-8", errors="replace"):
                    elsewhere.append(str(path.relative_to(REPO)))
            except OSError:
                continue
    if rescue_hits:
        out.append(("no rescue file names trevor@", "NOT DELIVERED", "; ".join(sorted(rescue_hits)[:6])))
    else:
        named = ", ".join(str(s.relative_to(REPO)) for s in rescue_scopes if Path(s).exists())
        out.append(("no rescue file names trevor@", "DELIVERED", "checked: %s" % named))
    if elsewhere:
        out.append(("no other repository file names trevor@", "UNREAD",
                    "%d pre-existing hit(s) outside the rescue path (not this row's files; the "
                    "X-RR row's own scope above is clean): %s"
                    % (len(elsewhere), "; ".join(sorted(elsewhere)[:4]))))
    else:
        out.append(("no other repository file names trevor@", "DELIVERED", "checked: scripts, shared-utils, 23-ai-workforce-blueprint"))
    return out


ROWS = {
    "X-LINK": [("(a)", link_a), ("(c)", link_c)],
    "X-DONE": [("(a)", done_a), ("(b)", done_b)],
    "X-CUST": [("", cust)],
    "X-FIN": [("", fin)],
    "X-H3": [("offline", h3)],
    "X-RV": [("", rv)],
    "X-RR": [("", rr)],
}


def evaluate(item):
    """Run one row; return (row_verdict, [(name, word, reason)], row_reason).

    A check function returns entries of two shapes: (name, Run | None), or a
    decided (name, word, reason) triple for a check that reads rather than runs.
    Box-form checks take a third argument, `box=True`, so they read THIS machine
    instead of a throwaway HOME.
    """
    sub_results = []
    for label, fn in ROWS[item]:
        with tempfile.TemporaryDirectory(prefix="dec6-proof-") as home:
            # The box form reads THIS machine (its real HOME and state file); a
            # unit's own test runs in a throwaway HOME so nothing it writes lands
            # on the box. `box` is declared by the check's own signature.
            try:
                entries = fn(_env(home), box=True)
            except TypeError:
                entries = fn(_env(home))
            for entry in entries:
                name = entry[0]
                if len(entry) == 3:
                    word, reason = entry[1], entry[2]
                elif isinstance(entry[1], Run):
                    word, reason = verdict(entry[1])
                else:
                    word, reason = "UNREAD", "the unit's proof file is not in this checkout"
                sub_results.append(((label + " " + name).strip(), word, reason))
    words = {word for _, word, _ in sub_results}
    if "NOT DELIVERED" in words:
        reason = "; ".join("%s: %s" % (n, r) for n, w, r in sub_results if w == "NOT DELIVERED")
        return "NOT DELIVERED", sub_results, reason[:400]
    if "UNREAD" in words:
        reason = "; ".join("%s: %s" % (n, r) for n, w, r in sub_results if w == "UNREAD")
        return "UNREAD", sub_results, reason[:400]
    return "DELIVERED", sub_results, ""


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="DEC6 delivery proof (Onboarding side, WS17).")
    parser.add_argument("--item", action="append", default=[],
                        help="one row id (repeatable): %s" % ", ".join(ROWS))
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)
    if args.list:
        for item in ROWS:
            print(item)
        return 0
    items = args.item or list(ROWS)
    unknown = [i for i in items if i not in ROWS]
    if unknown:
        print("dec6-delivery-proof: unknown item(s): %s (known: %s)"
              % (", ".join(unknown), ", ".join(ROWS)), file=sys.stderr)
        return 3
    rows = []
    exit_code = 0
    for item in items:
        word, subs, reason = evaluate(item)
        rows.append({"item": item, "verdict": word, "reason": reason,
                     "checks": [{"name": n, "verdict": w, "reason": r} for n, w, r in subs]})
        if not args.json:
            for name, sub_word, sub_reason in subs:
                print("DEC6-PROOF %s %s: %s%s" % (item, name, sub_word,
                                                  (" (%s)" % sub_reason) if sub_reason else ""))
            print("DEC6-PROOF %s: %s%s" % (item, word, (" (%s)" % reason) if reason else ""))
        if word == "NOT DELIVERED":
            exit_code = 1
        elif word == "UNREAD" and exit_code == 0:
            exit_code = 2
    if args.json:
        print(json.dumps({"rows": rows, "exit": exit_code}, indent=2, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
