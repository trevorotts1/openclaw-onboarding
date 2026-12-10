#!/usr/bin/env python3
"""box-done.py - the one verdict a roll may not call a box done without (ROW P2).

Today's roll called the operator Mac's update finished while the box still had
70 agents and no consolidation marker. The done word was measured from "the
update finished", never from "the box is consolidated". This script is that
missing stop condition: it asks the repository's own converter for the box's
consolidation word and refuses DONE unless the box proves it.

    python3 -I scripts/box-done.py --root <box root> [--slug NAME] [--json]

Last line of standard output, always::

    BOX-DONE <slug>: DONE
    BOX-DONE <slug>: NOT DONE (<reason>; <reason>; ...)
    BOX-DONE <slug>: UNREAD (<what could not be read>)

Exit codes: 0 DONE, 1 NOT DONE, 2 UNREAD. UNREAD is never a pass.

What counts as DONE
-------------------
* ``consolidated`` from the converter AND ``marker=core-v1`` AND
  ``phase=retired`` AND the live roster equals the planner's expected roster
  (an empty expected list is NOT a match: a planner that cannot name the
  expected roster cannot prove anything).
* ``not-applicable`` ONLY when the box's build-state file exists, parses, and
  its ``interviewComplete`` is not ``true``. A box that says it finished its
  interview but has no departments tree is a fault, never "not applicable".
* Everything else - ``work``, ``refused``, ``retire-pending``, ``failed``, a
  missing or unparseable ``STATUS=`` line, a converter that cannot be found -
  is NOT DONE. A converter that is absent or unreadable is UNREAD (exit 2).

Read-only on the box: it writes nothing anywhere. It never prints a setting
value, a token, a chat id or a name - ids, counts, words and reasons only.

The converter that is run is the one beside this script (the checkout under
review), never the box's possibly-old copy. ``FCR_BD_CONVERT`` overrides it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONVERT = Path(os.environ.get("FCR_BD_CONVERT")
               or HERE.parent / "23-ai-workforce-blueprint" / "scripts" / "core-company-convert.py")
STATUS_RE = re.compile(
    r"core-convert: STATUS=(?P<word>[a-z-]+) live=(?P<live>\d+) expected=(?P<expected>\d+)"
    r" added=(?P<added>\d+) retired=(?P<retired>\d+) kept=(?P<kept>\d+) reason=(?P<reason>.*)")
TIMEOUT = 600


def emit(verdict, slug, reasons, word=None, live=None, expected=None, as_json=False):
    word_text = word or "unknown"
    if verdict == "DONE":
        line = "BOX-DONE %s: DONE" % slug
    elif verdict == "UNREAD":
        line = "BOX-DONE %s: UNREAD (%s)" % (slug, "; ".join(reasons))
    else:
        line = "BOX-DONE %s: NOT DONE (%s)" % (slug, "; ".join(reasons))
    if as_json:
        print(json.dumps({"slug": slug, "verdict": verdict, "word": word,
                          "live": live, "expected": expected,
                          "reasons": reasons, "line": line}, indent=2, sort_keys=True))
    print(line)
    return {"DONE": 0, "NOT DONE": 1, "UNREAD": 2}[verdict]


def read_state(root):
    """(state_or_None, problem_or_None). A state file that will not parse is a problem."""
    path = Path(root) / "workspace" / ".workforce-build-state.json"
    if not path.is_file():
        return None, "the build-state file is absent (%s)" % path
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "the build-state file will not parse"
    if not isinstance(data, dict):
        return None, "the build-state file is not an object"
    return data, None


def run_converter(root):
    """(stdout_text, None) or (None, unread_reason)."""
    if not CONVERT.is_file():
        return None, "the converter is not in this checkout (%s)" % CONVERT
    try:
        proc = subprocess.run([sys.executable, "-I", str(CONVERT), "--root", str(root),
                               "--status", "--json"],
                              capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, "the converter did not answer within %d seconds" % TIMEOUT
    out = proc.stdout or ""
    if not STATUS_RE.search(out):
        return None, "the converter printed no core-convert STATUS= line"
    return out, None


def decide(root, slug, as_json=False):
    state, state_problem = read_state(root)
    out, unread = run_converter(root)
    if unread:
        return emit("UNREAD", slug, [unread], as_json=as_json)

    match = None
    for match in STATUS_RE.finditer(out):
        pass
    word = match.group("word")
    live = int(match.group("live"))
    expected = int(match.group("expected"))
    reason = (match.group("reason") or "-").strip()

    if word == "consolidated":
        problems = []
        # The word alone is not enough: a converter that says consolidated
        # without a marker, without the final phase, or with counts that do not
        # match is exactly the false green this gate exists to stop.
        body = {}
        start = out.find("{")
        if start >= 0:
            try:
                body = json.loads(out[start:out.rindex("}") + 1])
            except ValueError:
                body = {}
        if not isinstance(body, dict):
            body = {}
        # The status object is the same data the STATUS line summarizes; when it
        # parses, its counts are the authoritative ones (a line and an object
        # that disagree is itself a fault the body check below will name).
        if isinstance(body.get("live"), int):
            live = body["live"]
        if isinstance(body.get("expected"), int):
            expected = body["expected"]
        if body.get("marker") != "core-v1":
            problems.append("no consolidation marker (marker=%s)" % (body.get("marker") or "none"))
        if str(body.get("phase") or "") != "retired":
            problems.append("not in the retired phase (phase=%s)" % (body.get("phase") or "none"))
        if expected <= 0:
            problems.append("the planner named no expected roster")
        elif live != expected:
            problems.append("live roster %d is not the expected %d" % (live, expected))
        if not body:
            problems.append("the converter printed no status object to check")
        if problems:
            return emit("NOT DONE", slug, problems, word=word, live=live,
                        expected=expected, as_json=as_json)
        return emit("DONE", slug, [], word=word, live=live, expected=expected,
                    as_json=as_json)

    if word == "not-applicable":
        if state_problem:
            return emit("UNREAD", slug, [state_problem], word=word, as_json=as_json)
        if state.get("interviewComplete") is True:
            return emit("NOT DONE", slug,
                        ["the interview is complete but the converter says not applicable (%s)"
                         % (reason or "no reason")], word=word, as_json=as_json)
        return emit("DONE", slug, [], word=word, live=live, expected=expected,
                    as_json=as_json)

    return emit("NOT DONE", slug, ["converter status %s (%s)" % (word, reason or "no reason")],
                word=word, live=live, expected=expected, as_json=as_json)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Box done = consolidated, or it is not done")
    parser.add_argument("--root", required=True, help="the box root (holds openclaw.json)")
    parser.add_argument("--slug", help="the box's name for the printed line")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    root = Path(args.root)
    slug = args.slug or root.name or "box"
    if not root.is_dir():
        return emit("UNREAD", slug, ["the box root is not a directory (%s)" % root],
                    as_json=args.json)
    return decide(root, slug, as_json=args.json)


if __name__ == "__main__":
    raise SystemExit(main())
