#!/usr/bin/env python3
"""
ad_selection.py — PICK-10 capture (the first human pause) and the concept-selection gate.

Captures the owner's `PICK: n,n,...` reply, checks it is exactly the locked count of
real, in-range, NON-duplicate choices, echoes the ten chosen overlay lines back to
confirm, and writes `working/s1-selection.json` ONCE per reply. A second reply REPLACES
the first (never adds) and moves the selection revision on. The written receipt binds
the selected creative ids (`creative-<overlay number>`), the owner's raw human reply and
the current S1 overlays (`overlays_sha256`, `s1_receipt_sha256`, `overlay_count`) so a
downstream step can tell a current owner pick from a stale or self-made one.

The existing S1 overlay generator's output (`working/s1-overlays.md` +
`working/checkpoints/s1-receipt.json`) is read as it is: `recommend()` ranks every overlay
line by fit to a goal and the offer, presents the top ten and keeps the full list
available, so the owner may reply with any ten numbers from the full set. A
recommendation is never written as a selection: only the owner's captured reply creates
`working/s1-selection.json` (no self-approval).

`generation_ready(run_dir)` / `assert_generation_ready(run_dir)` gate any paid generation:
they refuse until a current, human-captured PICK-10 selection is bound to the S1 overlays
AND the budget conditions hold (job-manifest cost_estimate_approved:true and
estimated_cost_usd <= money_ceiling_usd). No generation charge may be made before both.

The offline checkers `_chk_selection_count` / `_chk_selection_subset` validate the written
file; PICK-10 is a NON-skippable human gate.

CLI:
    python3 ad_selection.py --run-dir DIR --reply "PICK: 3,7,12,18,22,31,40,55,61,68"
    python3 ad_selection.py --run-dir DIR --recommend [--goal "..."] [--offer "..."]
    python3 ad_selection.py --run-dir DIR --check-generation
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ad_build_check as abc  # for the locked counts

SELECTION_SOURCE = "owner_pick10"
STOP_WORDS = frozenset((
    "the", "and", "for", "with", "that", "this", "your", "you", "from", "into", "are", "our", "will",
    "not", "but", "all", "can", "has", "have", "was", "were", "they", "them", "their", "its", "his",
    "her", "she", "him", "who", "what", "when", "where", "how", "why", "more", "most", "very", "just",
    "about", "over", "under", "then", "than", "also", "make", "made", "get", "got", "one", "two", "out",
    "use", "uses", "used", "new", "now", "today", "people", "person", "any", "each", "every", "own",
))


class GenerationBlocked(RuntimeError):
    """Paid generation may not start: the PICK-10 selection or the budget conditions are not met."""


def parse_reply(reply: str) -> list:
    """Pull the integers out of a 'PICK: 3,7,12,...' reply (tolerant of spacing and a
    missing 'PICK:' prefix). De-duplicates while preserving order."""
    body = re.sub(r"(?i)^\s*pick\s*:?", "", reply).strip()
    nums = [int(n) for n in re.findall(r"\d+", body)]
    seen, out = set(), []
    for n in nums:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def overlay_count(run_dir: Path) -> int:
    r = abc._s1_receipt(run_dir)
    if isinstance(r, dict) and isinstance(r.get("overlay_count"), int):
        return r["overlay_count"]
    return abc.OVERLAY_COUNT_LOCKED


def _overlay_texts(run_dir: Path) -> list:
    """The overlay lines in order, measured the way ad_build_check.measure_overlays counts them."""
    p = run_dir / "working" / "s1-overlays.md"
    if not p.exists():
        return []
    try:
        text = p.read_text()
    except OSError:
        return []
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or set(line) <= {"-", "*", "_", "="}:
            continue
        m = re.match(r"^\d+[.)]\s+(.*)$", line)
        body = m.group(1) if m else line
        body = re.sub(r"^[-*]\s+", "", body).strip()
        if body:
            out.append(body)
    return out


def overlay_lines(run_dir: Path) -> list:
    """Best-effort: read the numbered overlay lines from s1-overlays.md for the echo."""
    p = run_dir / "working" / "s1-overlays.md"
    lines = {}
    if p.exists():
        for ln in p.read_text().splitlines():
            m = re.match(r"\s*(\d+)[.)]\s*(.+)", ln)
            if m:
                lines[int(m.group(1))] = m.group(2).strip()
    return lines


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _line(text, fallback="Done.") -> str:
    clean = re.sub(r"[\r\n]+", " ", str(text or "")).strip()
    clean = re.sub(r"\s{2,}", " ", clean)
    return (clean or fallback)[:300]


def _s1_state(run_dir: Path):
    """(state, problem) for the current S1 overlays and their receipt."""
    overlay_path = run_dir / "working" / "s1-overlays.md"
    receipt_path = run_dir / "working" / "checkpoints" / "s1-receipt.json"
    if not overlay_path.exists():
        return None, "working/s1-overlays.md is absent — the S1 overlays have not been produced."
    try:
        overlay_raw = overlay_path.read_bytes()
    except OSError as exc:
        return None, f"working/s1-overlays.md cannot be read ({exc})."
    texts = _overlay_texts(run_dir)
    if not texts:
        return None, "working/s1-overlays.md holds no overlay lines."
    receipt_raw = None
    receipt = None
    if receipt_path.exists():
        try:
            receipt_raw = receipt_path.read_bytes()
            receipt = json.loads(receipt_raw.decode("utf-8"))
        except (OSError, ValueError) as exc:
            return None, f"working/checkpoints/s1-receipt.json is not readable JSON ({exc})."
        if not isinstance(receipt, dict):
            return None, "working/checkpoints/s1-receipt.json is not an object."
    count = receipt.get("overlay_count") if isinstance(receipt, dict) else None
    if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
        count = len(texts)
    if count != len(texts):
        return None, (f"the S1 receipt says overlay_count {count} but s1-overlays.md carries "
                      f"{len(texts)} line(s) — re-measure the overlays before picking.")
    return {
        "texts": texts,
        "count": count,
        "overlays_sha256": _sha256(overlay_raw),
        "s1_receipt_sha256": _sha256(receipt_raw) if receipt_raw is not None else None,
    }, None


def _tokens(text) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", str(text or "").lower())
            if len(w) >= 3 and w not in STOP_WORDS}


def _matches(a: str, b: str) -> bool:
    if a == b:
        return True
    if len(a) >= 4 and len(b) >= 4 and (a.startswith(b) or b.startswith(a)):
        return True
    return len(a) >= 5 and len(b) >= 5 and a[:5] == b[:5]


def _fit_line(score: int) -> str:
    if score:
        return f"Fits the goal and offer: shares {score} word(s)."
    return "Next in the overlay order: shares no goal words."


def rank_overlays(texts: list, *, goal: str = "", offer: str = "") -> list:
    """Every overlay line in fit order: more shared words with the goal and offer first,
    then the S1 order. A pure function of its inputs."""
    fit_tokens = _tokens(goal) | _tokens(offer)
    ranked = []
    for index, text in enumerate(texts, 1):
        words = _tokens(text)
        score = sum(1 for token in fit_tokens if any(_matches(token, word) for word in words))
        ranked.append({"overlay_index": index, "creative_id": f"creative-{index}", "overlay": text,
                       "score": score, "fit": _line(_fit_line(score), "Fits the offer.")})
    ranked.sort(key=lambda row: (-row["score"], row["overlay_index"]))
    return ranked


def recommend(run_dir: Path, *, goal: str = "", offer: str = "", count: int = None):
    """Present the top ten ranked overlay ideas and the full ranked set; writes nothing.
    The owner may swap any of the ten for another line by replying with any ten numbers
    from 1..overlay_count. Returns (answer, problem)."""
    s1, problem = _s1_state(run_dir)
    if problem:
        return None, problem
    count = abc.SELECTION_COUNT_LOCKED if count is None else count
    ranked = rank_overlays(s1["texts"], goal=goal, offer=offer)
    return {"overlay_count": s1["count"], "overlays_sha256": s1["overlays_sha256"],
            "recommended": ranked[:count], "all": ranked}, None


def _read_selection(run_dir: Path):
    p = run_dir / "working" / "s1-selection.json"
    if not p.exists():
        return None, None
    try:
        obj = json.loads(p.read_text())
    except (OSError, ValueError) as exc:
        return None, f"working/s1-selection.json is not readable JSON ({exc})."
    if not isinstance(obj, dict):
        return None, "working/s1-selection.json is not an object."
    return obj, None


def capture(run_dir: Path, reply: str, *, ad_set_id: str = None, ad_set_revision: int = None):
    """Returns (ok, message, picks). Writes s1-selection.json only when ok, binding the
    selected ids and the selection revision to the current S1 overlays and the owner's reply."""
    picks = parse_reply(reply)
    s1, problem = _s1_state(run_dir)
    if problem:
        return False, problem + " Reply PICK-10 after the overlays exist.", picks
    n = s1["count"]
    want = abc.SELECTION_COUNT_LOCKED
    out_of_range = [p for p in picks if p < 1 or p > n]
    if out_of_range:
        return False, (f"Out of range: {out_of_range}. Pick numbers 1..{n}. "
                       "Reply again with exactly "
                       f"{want} numbers."), picks
    if len(picks) != want:
        return False, (f"You picked {len(picks)} distinct number(s); I need exactly "
                       f"{want}. Reply again, e.g. PICK: 3,7,12,18,22,31,40,55,61,68."), picks
    existing, _ = _read_selection(run_dir)
    prior = existing.get("revision") if isinstance(existing, dict) else None
    revision = prior + 1 if isinstance(prior, int) and not isinstance(prior, bool) and prior >= 1 else 1
    receipt = {
        "selection": picks,
        "overlay_count": n,
        "selected_ids": [f"creative-{p}" for p in picks],
        "selected_overlays": [{"creative_id": f"creative-{p}", "overlay_index": p,
                               "overlay": s1["texts"][p - 1]} for p in picks],
        "overlays_sha256": s1["overlays_sha256"],
        "s1_receipt_sha256": s1["s1_receipt_sha256"],
        "revision": revision,
        "source": SELECTION_SOURCE,
        "human_reply": reply,
        "picked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if ad_set_id is not None:
        receipt["ad_set_id"] = ad_set_id
    if ad_set_revision is not None:
        receipt["ad_set_revision"] = ad_set_revision
    p = run_dir / "working" / "s1-selection.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(receipt, indent=2))
    os.replace(tmp, p)
    echo = "\n".join(f"  {i}. {s1['texts'][i - 1]}" for i in picks)
    return True, (f"Saved your top {want} (selection revision {revision}, bound to S1 overlay "
                  f"revision {s1['overlays_sha256'][:12]}). Confirm these are the ten:\n" + echo), picks


def selection_problems(run_dir: Path) -> list:
    """Every reason the saved selection is not a current owner PICK-10 receipt; [] when it is."""
    receipt, problem = _read_selection(run_dir)
    if problem:
        return [problem]
    if receipt is None:
        return ["working/s1-selection.json is absent — the owner has not replied PICK-10."]
    found = []
    s1, s1_problem = _s1_state(run_dir)
    if s1_problem:
        return [s1_problem]
    picks = receipt.get("selection")
    n = s1["count"]
    if not isinstance(picks, list) or any(not isinstance(p, int) or isinstance(p, bool) for p in picks):
        found.append("the selection is not a list of overlay numbers.")
        picks = []
    if len(picks) != abc.SELECTION_COUNT_LOCKED or len(set(picks)) != abc.SELECTION_COUNT_LOCKED:
        found.append(f"the selection does not hold {abc.SELECTION_COUNT_LOCKED} distinct picks.")
    if any(p < 1 or p > n for p in picks):
        found.append(f"a pick is outside the current S1 overlay range 1..{n}.")
    if receipt.get("source") != SELECTION_SOURCE or not isinstance(receipt.get("human_reply"), str) \
            or not receipt["human_reply"].strip():
        found.append("the selection was not captured from the owner's human PICK-10 reply.")
    reply = receipt.get("human_reply")
    if isinstance(reply, str) and reply.strip() and picks and parse_reply(reply) != picks:
        found.append("the owner's human PICK-10 reply does not match the recorded selection.")
    revision = receipt.get("revision")
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        found.append("the selection carries no revision.")
    if receipt.get("overlay_count") != n:
        found.append(f"the selection was made for overlay_count {receipt.get('overlay_count')!r}, not the current {n}.")
    if receipt.get("overlays_sha256") != s1["overlays_sha256"]:
        found.append("the S1 overlays changed after the owner picked; the PICK-10 approval is stale.")
    if receipt.get("s1_receipt_sha256") != s1["s1_receipt_sha256"]:
        found.append("the S1 receipt changed after the owner picked; the PICK-10 approval is stale.")
    if picks:
        expected_ids = [f"creative-{p}" for p in picks]
        expected_overlays = [{"creative_id": f"creative-{p}", "overlay_index": p,
                              "overlay": s1["texts"][p - 1]} for p in picks if 1 <= p <= n]
        if receipt.get("selected_ids") != expected_ids:
            found.append("the selected creative ids are not bound to the current picks.")
        if receipt.get("selected_overlays") != expected_overlays:
            found.append("the selected overlay words changed after the owner picked.")
    return found


def generation_ready(run_dir: Path) -> dict:
    """{"allowed": bool, "missing": [...]} before any paid generation. Both conditions must
    hold: a current human PICK-10 selection bound to the S1 overlays, and the budget
    conditions (cost estimate approved and within the money ceiling)."""
    missing = []
    for problem in selection_problems(run_dir):
        missing.append(_line("PICK-10 selection: " + problem, "PICK-10 selection is not ready."))
    budget = abc._chk_cost_ceiling(run_dir)
    if budget:
        missing.append(_line("budget: " + budget, "budget conditions are not met."))
    return {"allowed": not missing, "missing": missing}


def assert_generation_ready(run_dir: Path) -> dict:
    """Raise GenerationBlocked unless generation_ready is allowed; returns the answer."""
    answer = generation_ready(run_dir)
    if not answer["allowed"]:
        raise GenerationBlocked("Paid generation is blocked: " + " | ".join(answer["missing"]))
    return answer


def main():
    ap = argparse.ArgumentParser(
        description="PICK-10 capture (first human pause), concept ranking and the generation gate.")
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--reply", help="the owner's 'PICK: n,n,...' reply")
    ap.add_argument("--recommend", action="store_true",
                    help="rank the S1 overlays by fit, present the top ten and the full set; writes nothing")
    ap.add_argument("--goal", default="", help="the goal words to rank ideas by fit for")
    ap.add_argument("--offer", default="", help="the offer words to rank ideas by fit for")
    ap.add_argument("--ad-set-id", default=None, help="bind the selection to this offered ad set")
    ap.add_argument("--ad-set-revision", type=int, default=None,
                    help="bind the selection to this offered ad set revision")
    ap.add_argument("--check-generation", action="store_true",
                    help="check the PICK-10 and budget conditions before paid generation")
    args = ap.parse_args()
    run_dir = Path(args.run_dir).resolve()
    if args.reply is not None:
        ok, msg, picks = capture(run_dir, args.reply, ad_set_id=args.ad_set_id,
                                 ad_set_revision=args.ad_set_revision)
        print(msg)
        sys.exit(0 if ok else 2)
    if args.recommend:
        answer, problem = recommend(run_dir, goal=args.goal, offer=args.offer)
        if problem:
            print(problem, file=sys.stderr)
            sys.exit(2)
        print(f"Recommended top {len(answer['recommended'])} of {answer['overlay_count']} overlays:")
        for idea in answer["recommended"]:
            print(f"  {idea['overlay_index']}. {idea['overlay']}  [{idea['fit']}]")
        print(f"Full set: numbers 1..{answer['overlay_count']}. Swap any recommended line for "
              "another by replying PICK: with your ten numbers.")
        sys.exit(0)
    if args.check_generation:
        answer = generation_ready(run_dir)
        print(json.dumps(answer, indent=2))
        sys.exit(0 if answer["allowed"] else 2)
    ap.print_usage(sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    main()
