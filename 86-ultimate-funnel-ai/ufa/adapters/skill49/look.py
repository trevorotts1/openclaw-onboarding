"""F23's look: every step page of a set is scored by Skill 71's look in its look-only mode (D11).

One run folder per step page (`page-set/<set_key>/looks/<page_key>/`), because visual_check.py
keeps one look per folder. pictures.py pictures the step page's HTML as Skill 71's look pictures a
page it built: phone and desktop, and the open popup form when the page has one; `visual_check.py
packet --look-only` makes the packet and the sight test; a Skill 71 reviewer session, never the
builder's, scores the page; `visual_check.py verify --look-only` applies the pass rule. Nothing
here invents a score: the status, average and failing lines are the result file's own. A look that
could not be taken is a `refused` draft, never a pass.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NotAvailable

from .steps import line_text

PICTURES = {role: f"render/{role}/{role.partition('-')[2]}.png"
            for role in ("full-390", "full-1440", "form-390", "form-1440")}  # where pictures.py leaves each one
STAGE = "look-only"


def _call(host, argv, folder, timeout):
    """One child through the host; a missing setting on this machine is a named failed child, not a crash."""
    try:
        return host.run_child(argv, folder=folder, timeout_seconds=float(timeout))
    except NotAvailable as exc:
        return {"exit_code": 1, "output": "", "error_output": f"a setting is missing on this machine: {exc}",
                "timed_out": False}


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _draft(status, round_no, average, failing_lines, automatic_fails):
    return {"status": status, "round": max(1, min(3, int(round_no))), "average": average,
            "failing_lines": [line_text(x) for x in list(failing_lines)[:12]],
            "automatic_fails": [line_text(x) for x in list(automatic_fails)[:12]]}


def _refused(reason):
    reason = line_text(reason)
    raw = records.canonical({"schema": "skill71-look-result/v1", "status": "refused", "reasons": [reason]}).encode("utf-8")
    return _draft("refused", 1, None, [reason], []), raw


def _output_lines(answer):
    lines = []
    for raw in (answer.get("output") or "").splitlines():
        text = raw.strip()
        if not text or text.startswith(("PREVIEW", "NOTE", "NEXT", "MODE=", "PASS", "RENDER OK")):
            continue
        lines.append(line_text(text))
    if not lines and (answer.get("error_output") or "").strip():
        lines = [line_text((answer.get("error_output") or "").strip().splitlines()[-1])]
    return lines[:8] or [f"exit code {answer.get('exit_code')}"]


def _draft_from_result(doc, looks_written):
    """The frozen look_receipt fields (except file and sha256) from visual_check.py's result.json."""
    status = doc.get("status") if isinstance(doc, dict) else None
    reasons = [line_text(x) for x in (doc.get("reasons") or [])] if isinstance(doc, dict) else []
    counted = [c for c in (doc.get("counted") or [])
               if isinstance(c, int) and not isinstance(c, bool) and 1 <= c <= 3] if isinstance(doc, dict) else []
    averages = doc.get("averages") if isinstance(doc, dict) and isinstance(doc.get("averages"), dict) else {}
    round_no = counted[-1] if counted else 1
    average = None
    if counted:
        for key in (str(round_no), round_no):
            if _number(averages.get(key)):
                average = round(float(averages[key]), 4)
                break
    failing = []
    for item in (doc.get("failing_lines") or []) if isinstance(doc, dict) else []:
        if isinstance(item, dict):
            name = item.get("line") or item.get("criterion") or "line"
            score = item.get("score")
            reason = item.get("reason") or item.get("note") or ""
            text = str(name) + (f" is {score:g}" if _number(score) else "") + (f": {reason}" if reason else "")
        else:
            text = str(item)
        failing.append(text)
    autos = []
    for item in (doc.get("automatic_fails") or []) if isinstance(doc, dict) else []:
        if isinstance(item, dict):
            fail = item.get("fail") or item.get("name") or str(item)
            look = item.get("look")
            autos.append(f"look {look}: {fail}" if look is not None else str(fail))
        else:
            autos.append(str(item))
    if status == "passed":
        mapped = "passed"
    elif status == "failed":
        mapped = "blocked" if looks_written >= 3 else "failed"
    elif status in ("third_look_needed", "no_sight", "refused"):
        mapped = status
    else:
        mapped = "refused"
    scores = [averages.get(str(c), averages.get(c)) for c in counted]
    if mapped == "passed" and not (scores and all(_number(s) and s >= 8.5 for s in scores)):
        mapped, failing, average = "refused", ["the look reported a pass without a passing average"], None
    elif mapped == "passed" and (failing or autos):
        mapped, failing = "refused", ["the look reported a pass with a failing line or an automatic fail", *failing]
    if mapped != "passed" and not failing:
        failing = reasons or [f"the look is {mapped}"]
    return _draft(mapped, round_no, average, failing, autos)


def _start_reviewer(host, client_id, run_id, look_dir, steps, what, builder_session):
    """Start a Skill 71 reviewer session (never the builder's); None when started, else the reason."""
    instructions = ("You are the reviewer for one step page of a multi-step page set (the look, look-only). "
                    f"Work in your own session, never the builder's session ({builder_session}). "
                    f"{what} Follow the packet's steps: " + " | ".join(steps) + f"\nlook_dir={look_dir}")
    try:
        worker = host.start_skill71_worker(client_id, run_id, "reviewer", instructions)
    except NotAvailable as exc:
        return f"a reviewer session could not start: {exc}"
    if not isinstance(worker, dict) or worker.get("state") != "started":
        return "a reviewer session could not start: " + str((worker or {}).get("line") or "not started")
    return None


def _misread(record):
    """True when this packet's code word was read wrong and never right."""
    try:
        sight = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(sight.get("failed")) and not sight.get("passed")


def _averages_average(doc):
    if not isinstance(doc, dict):
        return None
    averages = doc.get("averages") if isinstance(doc.get("averages"), dict) else {}
    counted = [c for c in (doc.get("counted") or []) if isinstance(c, int) and not isinstance(c, bool) and 1 <= c <= 3]
    if counted:
        for key in (str(counted[-1]), counted[-1]):
            if _number(averages.get(key)):
                return round(float(averages[key]), 4)
    return None


def score_page(host, skill71_folder, client_id, run_id, run_dir, set_key, page_key, html_path, builder_session, *,
               timeout=600):
    """Score one step page with Skill 71's look-only look.

    Returns (draft, raw_result_bytes, pictures): draft holds the look_receipt fields except file
    and sha256; raw_result_bytes is what is kept as the receipt's file; pictures is
    [("phone", bytes), ("desktop", bytes)] when the page was pictured, else [].
    """
    scripts = Path(skill71_folder) / "scripts"
    visual_check = scripts / "visual_check.py"
    look_dir = Path(run_dir) / "page-set" / set_key / "looks" / page_key
    look_dir.mkdir(parents=True, exist_ok=True)
    if not visual_check.is_file() or not (scripts / "render_page.py").is_file():
        draft, raw = _refused("Skill 71's visual_check.py or render_page.py is missing: the look cannot be taken")
        return draft, raw, []
    shutil.rmtree(look_dir / "render", ignore_errors=True)
    if (look_dir / "render").exists():
        draft, raw = _refused("the pictures of an earlier build of this page could not be removed, so nobody looked at it")
        return draft, raw, []
    answer = _call(host, [sys.executable, str(Path(__file__).with_name("pictures.py")), str(scripts), str(look_dir),
                          str(html_path)], str(look_dir), timeout)
    # Its copy of the page with the form open. Removed here, not there: a child stopped for time cannot tidy up.
    (look_dir / "open-form.html").unlink(missing_ok=True)
    made = {role: rel for role, rel in PICTURES.items() if (look_dir / rel).is_file()}
    pictures = [(view, (look_dir / made[role]).read_bytes())
                for view, role in (("phone", "full-390"), ("desktop", "full-1440")) if role in made]
    if answer.get("timed_out") or answer.get("exit_code") != 0:
        why = "no answer in time" if answer.get("timed_out") else "; ".join(_output_lines(answer))
        draft, raw = _refused("the page could not be pictured, so nobody looked at it: " + why)
        return draft, raw, pictures
    packet_argv = [sys.executable, str(visual_check), "packet", str(look_dir), "--look-only",
                   "--builder-session", builder_session]
    for role, rel in made.items():
        packet_argv += ["--picture", f"{role}={rel}"]
    packet_path = look_dir / "private" / "visual-check" / STAGE / "packet.json"
    for _ in range(2):  # a misread code word brings one second reviewer, on a new packet with a new word
        answer = _call(host, packet_argv, str(look_dir), timeout)
        if answer.get("timed_out"):
            draft, raw = _refused("visual_check.py packet did not answer in time")
            return draft, raw, pictures
        if answer.get("exit_code") != 0 or not packet_path.is_file():
            draft, raw = _refused("visual_check.py packet refused the look: " + "; ".join(_output_lines(answer)))
            return draft, raw, pictures
        try:
            packet = json.loads(packet_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            packet = None
        steps = [str(s) for s in (packet.get("steps") or [])] if isinstance(packet, dict) else []
        if not steps:
            draft, raw = _refused("the look packet carries no reviewer steps")
            return draft, raw, pictures
        reason = _start_reviewer(host, client_id, run_id, look_dir, steps, "Score the page and write visual-check-1 and visual-check-2.", builder_session)
        if not _misread(packet_path.with_name("sight-test.json")):
            break
    if reason:
        draft, raw = _refused(reason)
        return draft, raw, pictures
    result_path = look_dir / "private" / "visual-check" / STAGE / "result.json"

    def verify():
        ans = _call(host, [sys.executable, str(visual_check), "verify", str(look_dir), "--look-only"],
                    str(look_dir), timeout)
        if ans.get("timed_out"):
            return None, None, "visual_check.py verify did not answer in time"
        if ans.get("exit_code") not in (0, 1):
            return None, None, "visual_check.py verify refused the look: " + "; ".join(_output_lines(ans))
        try:
            raw = result_path.read_bytes()
            doc = json.loads(raw.decode("utf-8"))
        except (OSError, ValueError):
            return None, None, "visual_check.py verify wrote no readable result file"
        return doc, raw, None

    doc, raw, problem = verify()
    if problem:
        draft, raw = _refused(problem)
        return draft, raw, pictures
    if isinstance(doc, dict) and doc.get("status") == "third_look_needed":
        third = _start_reviewer(host, client_id, run_id, look_dir, steps,
                                "Take the third look the packet asked for and write visual-check-3.", builder_session)
        if third:
            draft = _draft("third_look_needed", 2, _averages_average(doc),
                           [line_text(x) for x in (doc.get("reasons") or [])] or ["a third look is needed"], [])
            return draft, raw, pictures
        doc, raw, problem = verify()
        if problem:
            draft, fallback = _refused(problem)
            return draft, fallback, pictures
    reviews = look_dir / "private" / "reviews" / STAGE
    looks_written = len(list(reviews.glob("visual-check-*.review.json"))) if reviews.is_dir() else 0
    return _draft_from_result(doc, looks_written), raw, pictures
